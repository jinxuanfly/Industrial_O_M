"""核对v0.3两次网络中断的真实请求；只读来源、离线重建，不调用API。"""
import ast
import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import 巡检修正版配对运行_v0_3 as runner

ROOT = runner.ROOT
OUT = runner.STAGE / '运行后核查.json'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    if OUT.exists():
        raise FileExistsError('已有核查原件，不覆盖')
    runner.check()
    checks = []

    def check(name, condition):
        checks.append({'name': name, 'passed': bool(condition)})

    baseline = read(ROOT / '论文/实验回溯审计_20261126_核查记录.json')['source_sha256']
    changed = [p for p, h in baseline.items() if not (ROOT/p).exists() or sha(ROOT/p) != h]
    check('277份历史来源不变', len(baseline) == 277 and not changed)
    for name in ('巡检修正版配对运行_v0_3.py', '巡检网络恢复配对_v0_3.py', Path(__file__).name):
        ast.parse((ROOT/'代码'/name).read_text(encoding='utf-8-sig'))
        check('语法有效：'+name, True)

    rows = []
    payload_hashes = []
    for stage in (runner.STAGE, runner.STAGE.parent/'修正版组织流程_v0.3_网络恢复01'):
        profile = read(stage/'事前设置.json')
        summary = read(stage/'运行结果/运行汇总.json')
        requests = sorted((stage/'运行结果').rglob('*_请求.json'))
        transports = sorted((stage/'运行结果').rglob('*_原始响应.json'))
        check(stage.name+'：仅尝试初审一次', len(requests) == len(transports) == len(summary['calls']) == 1)
        check(stage.name+'：致命错误后无后续调用', not summary['script_completed'] and
              len(summary['branches']) == 1 and summary['branches'][0]['fatal'] is True and
              summary['calls'][0]['category'] == 'transport_error')
        check(stage.name+'：输入登记与冻结摘要一致', sha(stage/'输入登记.json') == profile['input_sha256'])
        check(stage.name+'：代码快照与冻结摘要一致', all(
            sha(stage/'运行结果'/Path(p).name) == h for p, h in profile['code_sha256'].items()))
        for path in requests:
            request = read(path)
            stem = path.name.removesuffix('_请求.json')
            transport = read(path.with_name(stem+'_原始响应.json'))
            result = read(path.with_name(stem+'_结果.json'))
            payload, metadata = runner.core.prepare_request(
                request['context'], request['images'], request['role'], profile,
                source_kinds=request['source_kinds'], phase=request['phase'], dispatch_id=request['dispatch_id'])
            canonical = runner.core.digest_object(payload)
            payload_hashes.append(canonical)
            check(stage.name+'：请求可由原登记无损重建', canonical == request['serialized_request_sha256'])
            check(stage.name+'：上下文摘要一致', metadata['context_sha256'] == request['context_sha256'])
            check(stage.name+'：没有人工参考或软件夹具输入',
                  request['human_reference_included'] is False and
                  set(request['source_kinds']) == {'public_original', 'registered_criterion', 'real_model_call'} and
                  request['context']['common_observation'] == read(stage/'输入登记.json')['common']['H01'])
            image_parts = [p for p in payload['messages'][1]['content'] if p['type'] == 'image_url']
            check(stage.name+'：嵌入图片与登记原图逐字节一致', len(image_parts) == len(request['images']) and all(
                hashlib.sha256(base64.b64decode(part['image_url']['url'].split(',', 1)[1])).hexdigest() == image['sha256']
                for part, image in zip(image_parts, request['images'])))
            check(stage.name+'：网络失败没有补造回答/用量/分数', transport['transport_ok'] is False and
                  not transport.get('response_text') and all(result[k] is None for k in
                      ('raw', 'parsed', 'usage', 'semantic_score', 'returned_model')))
            if 'sent_payload_file' in transport:
                sent = ROOT / transport['sent_payload_file']
                check(stage.name+'：curl正文原件与登记请求一致', sha(sent) == transport['sent_payload_sha256'] and
                      runner.core.digest_object(read(sent)) == canonical)
            rows.append({'stage': runner.base.rel(stage), 'request_file': runner.base.rel(path),
                         'request_sha256': sha(path), 'transport_file': runner.base.rel(path.with_name(stem+'_原始响应.json')),
                         'attempts': 1, 'model_responses_received': 0,
                         'transport_seconds': transport.get('seconds'), 'error': transport.get('error'),
                         'reported_tokens': None, 'estimated_cost_from_reported_usage': None,
                         'actual_charge': None, 'semantic_score': None})
    check('恢复轮模型、图像、提示与原请求完全一致', len(payload_hashes) == 2 and len(set(payload_hashes)) == 1)
    recovery_profile = read(runner.STAGE.parent/'修正版组织流程_v0.3_网络恢复01/事前设置.json')
    check('恢复驱动与事前登记一致', sha(ROOT/'代码/巡检网络恢复配对_v0_3.py') ==
          recovery_profile['network_recovery']['driver_sha256'])
    check('来源及代码在核查期间未变', not any(sha(ROOT/p) != h for p, h in baseline.items()))
    report = {'created_utc': datetime.now(timezone.utc).isoformat(), 'status': 'network_blocked_no_model_answer',
              'checks_passed': sum(c['passed'] for c in checks), 'checks_total': len(checks), 'checks': checks,
              'historical_protected_files': len(baseline), 'changed_historical_files': changed,
              'attempts_in_these_two_runs': len(rows), 'new_model_responses': 0,
              'new_completed_handoffs': 0, 'reported_tokens': None, 'actual_charge': None,
              'semantic_scores': None, 'independent_semantic_scores_added': 0,
              'API_calls_during_this_audit': 0, 'rows': rows,
              'interpretation': '两个真实请求尝试均在连接处失败；real_model_call标签不等于收到模型回答。失败不作模型语义错误，未报告用量与费用不补0。没有新增研究样本或模拟研究结果。',
              'check_script_sha256': sha(__file__)}
    with OUT.open('x', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(json.dumps({k: report[k] for k in ('status', 'checks_passed', 'checks_total', 'attempts_in_these_two_runs',
                                          'new_model_responses', 'API_calls_during_this_audit')}, ensure_ascii=False))
    if not all(c['passed'] for c in checks):
        raise SystemExit('核查有失败，见原始核查记录；不修改来源来通过')


if __name__ == '__main__':
    main()
