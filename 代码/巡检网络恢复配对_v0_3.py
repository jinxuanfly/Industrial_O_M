"""单次网络恢复：curl传输、相同模型正文，H01两分支最多12次，无循环重试。"""
import json
from pathlib import Path
import subprocess
import time

import 巡检修正版配对运行_v0_3 as runner

ORIGINAL=runner.STAGE
RECOVERY=ORIGINAL.parent/'修正版组织流程_v0.3_网络恢复01'


def curl_transport(url,key,payload=None,timeout=60):
    # 密钥只经子进程stdin传递，不写磁盘、不放在命令行，不启用verbose输出。
    index=len(list((RECOVERY/'传输原件').glob('payload_*.json')))+1
    folder=RECOVERY/'传输原件'
    body=folder/f'payload_{index:02}.json'; response=folder/f'body_{index:02}.txt'
    with body.open('x',encoding='utf-8') as f: json.dump(payload,f,ensure_ascii=False)
    escaped=key.replace('\\','\\\\').replace('"','\\"')
    config='header = "Authorization: Bearer '+escaped+'"\n'
    command=['curl.exe','--config','-','--request','POST','--url',url,
             '--header','Content-Type: application/json','--data-binary','@'+str(body.resolve()),
             '--output',str(response.resolve()),'--write-out','%{http_code}',
             '--connect-timeout','10','--max-time',str(timeout),'--silent','--show-error']
    start=time.perf_counter()
    result=subprocess.run(command,input=config,text=True,capture_output=True,timeout=timeout+10)
    status=int(result.stdout.strip()) if result.stdout.strip().isdigit() else None
    return {'transport_ok':result.returncode==0 and status is not None and 200<=status<300,
            'status':status,'seconds':round(time.perf_counter()-start,3),
            'response_text':response.read_text(encoding='utf-8') if response.exists() else '',
            'error':result.stderr[:500] if result.returncode else None,
            'transport_client':'curl.exe','transport_exit_code':result.returncode,
            'sent_payload_file':runner.base.rel(body),'sent_payload_sha256':runner.base.sha(body)}


def main():
    runner.check()
    if RECOVERY.exists(): raise FileExistsError('恢复轮已有记录，不重试')
    RECOVERY.mkdir(); (RECOVERY/'传输原件').mkdir()
    (RECOVERY/'输入登记.json').write_bytes((ORIGINAL/'输入登记.json').read_bytes())
    profile=runner.base.read(ORIGINAL/'事前设置.json')
    profile.update(order=[['H01','fixed'],['H01','roles']],max_total_new_calls=12,
                   scope='网络故障后单次恢复的H01开发配对；不覆盖原轮次，不按模型结果选择',
                   historical_cost_estimate=[0.28188,0.56376],
                   network_recovery={'reason':'Python TLS EOF且只读模型列表握手超时；curl GET同地址返回401，TLS连接可用',
                                     'original_failed_request_attempts':1,'original_model_responses':0,
                                     'transport_change_only':True,'max_recovery_attempts':1,
                                     'driver_sha256':runner.base.sha(Path(__file__))})
    runner.save(RECOVERY/'事前设置.json',profile)
    runner.save(RECOVERY/'网络恢复登记.json',profile['network_recovery'])
    runner.STAGE=RECOVERY
    runner.base.api_request=curl_transport
    runner.run()


if __name__=='__main__': main()
