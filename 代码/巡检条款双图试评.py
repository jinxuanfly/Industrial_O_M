"""R01新版双图开发试评。每点一次，保存真实响应。"""
import base64
import hashlib
import json
from pathlib import Path

import cv2
import 巡检视觉自动取证 as base

ROOT = base.PROJECT
OUT = ROOT / '实验/预实验/巡检条款双图试评_v0.2'
PROMPT = '''Prepare an inspection handoff using historical screening card R01. Locate the belt or idler and visible candidate structure such as a railing or mesh. Assess separately (1) whether these can be localized within the same visible equipment section and (2) whether actual protective function is established. A railing can be a candidate even if its protective function is unverified. Do not require that function for screening. Compare the supplied visible and thermal views using physical landmarks. Same source ID does not establish same coverage or synchronization. If a view adds no usable evidence, explain why. Set decision to ready_for_clause_review only if both objects and their same-section relation have visual support; otherwise insufficient_evidence. Return JSON with decision, evidence (array of {image_id, location, observation}), same_visible_section (supported or uncertain, with reason), protective_function (established or unverified, with reason), critical_gap (nonempty if insufficient), and next_check. The next check must specify an actionable item and the applicable evidence limitation. No compliance decision. Human answers are absent.'''


def main():
    if OUT.exists():
        raise FileExistsError('本版已有登记，保留现有结果')
    key = base.get_key()
    OUT.mkdir()
    requests = []
    for cid, point in [('Q08', '000563'), ('Q03', '000792')]:
        stem = 'coal_conveyor-Level04-SuspendedRail-' + point
        source = ROOT / '数据/InspecSafe-V1/data/train/DATA_PATH/train/Other_modalities' / stem
        parts = [{'type': 'text', 'text': PROMPT}]
        images = []
        for modality in ('visible', 'infrared'):
            video = source / f'{stem}-{modality}.mp4'
            cap = cv2.VideoCapture(str(video))
            try:
                ok, frame = cap.read()
            finally:
                cap.release()
            if not ok:
                raise ValueError(f'{cid} {modality} 首帧解码失败')
            png = OUT / f'{cid}_{modality}.png'
            ok, encoded = cv2.imencode('.png', frame)
            if not ok:
                raise ValueError('PNG编码失败')
            data = encoded.tobytes()
            png.write_bytes(data)
            images.append({'image_id': modality, 'video': base.rel(video), 'video_sha256': base.sha(video),
                           'frame_index': 0, 'file': base.rel(png), 'sha256': base.sha(png)})
            parts += [{'type': 'text', 'text': 'image_id=' + modality}, {'type': 'image_url', 'image_url': {
                'url': 'data:image/png;base64,' + base64.b64encode(data).decode('ascii'), 'detail': 'high'}}]
        payload = {'model': base.DEFAULT_MODEL, 'temperature': 0, 'max_tokens': 1200, 'thinking': {'type': 'disabled'},
                   'response_format': {'type': 'json_object'}, 'messages': [{'role': 'user', 'content': parts}]}
        digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()
        requests.append((cid, payload, {'case_id': cid, 'images': images, 'serialized_request_sha256': digest}))
    base.save(OUT/'事前登记.json', {'prompt': PROMPT, 'model': base.DEFAULT_MODEL, 'max_tokens': 1200,
              'temperature': 0, 'max_calls': 2, 'automatic_retries': 0, 'requests': [r for _, _, r in requests],
              'human_reference_in_input': False, 'scope': '已见点位，版本与供图同时改变的开发试评'}, exclusive=True)
    for cid, payload, _ in requests:
        raw = base.api_request(base.ENDPOINT, key, payload)
        base.save(OUT/f'{cid}_原始响应.json', raw, exclusive=True)
        if not raw['transport_ok']:
            break
        obj = json.loads(raw['response_text'])
        choice = obj['choices'][0]
        prices = base.read(base.PRICES)
        base.save(OUT/f'{cid}_结果.json', {'answer': choice['message']['content'], 'finish_reason': choice.get('finish_reason'),
                  'model': obj.get('model'), 'usage': obj.get('usage'), 'cost': base.cost(obj.get('usage') or {}, prices)}, exclusive=True)


if __name__ == '__main__':
    main()
