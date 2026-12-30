"""供另版运行登记使用的HTTPS长连接传输；一次请求、不自动重连/重试。"""
import hashlib
import http.client
import json
from pathlib import Path
import ssl
import time
from urllib.parse import urlsplit

VERSION = 'persistent-https-no-retry-v0.1'


class PersistentTransport:
    def __init__(self, endpoint, key, folder, timeout=65):
        u = urlsplit(endpoint)
        if u.scheme != 'https' or u.username or u.password or u.query or u.fragment:
            raise ValueError('只接受不含凭据的HTTPS接口地址')
        self.path = u.path
        self.models_path = u.path.rsplit('/chat/completions', 1)[0]+'/models'
        self.key, self.folder = key, Path(folder)
        self.connection = http.client.HTTPSConnection(u.hostname, u.port or 443, timeout=timeout,
                                                     context=ssl.create_default_context())
        self.socket = None
        self.preflight_done = False
        self.broken = False
        self.count = 0

    def close(self):
        self.connection.close()
        self.broken = True

    def preflight(self, requested_model):
        if self.preflight_done or self.broken:
            raise RuntimeError('前检只运行一次，不自动重试')
        self.preflight_done = True
        start = time.perf_counter()
        try:
            self.connection.request('GET', self.models_path, headers={'Authorization': 'Bearer '+self.key, 'Connection': 'keep-alive'})
            response = self.connection.getresponse()
            body = response.read()
            data = json.loads(body) if response.status == 200 else {}
            self.socket = self.connection.sock
            listed = any(x.get('id') == requested_model for x in data.get('data', []) if isinstance(x, dict))
            ok = response.status == 200 and listed and not response.will_close and self.socket is not None
            result = {'transport_version': VERSION, 'http_status': response.status, 'requested_model_listed': listed,
                      'connection_reusable': ok, 'seconds': round(time.perf_counter()-start, 3),
                      'generation_calls': 0, 'certificate_verification_enabled': True}
            if not ok: self.close()
            return result
        except Exception as exc:
            self.close()
            return {'transport_version': VERSION, 'connection_reusable': False, 'error_type': type(exc).__name__,
                    'seconds': round(time.perf_counter()-start, 3), 'generation_calls': 0}

    def __call__(self, payload):
        # 确认同一socket仍存在；关闭后不让http.client静默建立第二条连接。
        if not self.preflight_done or self.broken or self.socket is None or self.connection.sock is not self.socket:
            self.close()
            return {'transport_ok': False, 'transport_version': VERSION, 'error_type': 'no_reusable_connection',
                    'response_text': '', 'billing_status': 'unknown'}
        self.folder.mkdir(parents=True, exist_ok=True)
        self.count += 1
        path = self.folder/('payload_'+str(self.count).zfill(2)+'.json')
        raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        with path.open('xb') as f: f.write(raw)
        record = {'transport_version': VERSION, 'sent_payload_file': str(path.resolve()),
                  'sent_payload_sha256': hashlib.sha256(raw).hexdigest(), 'automatic_retries': 0,
                  'same_connection_as_preflight': True}
        start = time.perf_counter()
        try:
            self.connection.request('POST', self.path, body=raw,
                headers={'Authorization': 'Bearer '+self.key, 'Content-Type': 'application/json', 'Connection': 'keep-alive'})
            response = self.connection.getresponse()
            content = response.read().decode('utf-8')
            record.update(transport_ok=200 <= response.status < 300, status=response.status,
                          response_text=content, seconds=round(time.perf_counter()-start, 3),
                          connection_will_close=response.will_close)
            if response.will_close or not record['transport_ok']: self.close()
            return record
        except Exception as exc:
            self.close()
            record.update(transport_ok=False, status=None, response_text='', error_type=type(exc).__name__,
                          seconds=round(time.perf_counter()-start, 3), billing_status='unknown; no automatic retry')
            return record
