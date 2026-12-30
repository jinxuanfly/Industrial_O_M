"""恢复02原件、真实调用及交接前检查的离线核对；禁止付费调用。"""
import ast
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

import 巡检修正版配对运行_v0_3 as r
from 巡检交接前检查_v0_3_1 import require_ready_for_handoff

STAGE = r.STAGE.parent/'修正版组织流程_v0.3_网络恢复02'
OUT = STAGE/'运行后核查与费用.json'


def main():
    if OUT.exists():
        raise FileExistsError('已有核查结果，不覆盖')
    r.check()
    p = r.base.read(STAGE/'事前设置.json')
    packet = r.base.read(STAGE/'输入登记.json')
    s = r.base.read(STAGE/'运行结果/运行汇总.json')
    checks = []
    def check(name, passed):
        checks.append({'name': name, 'passed': bool(passed)})
    baseline = r.base.read(r.ROOT/'论文/实验回溯审计_20261126_核查记录.json')['source_sha256']
    check('277份历史来源不变', all(r.base.sha(r.ROOT/k) == h for k, h in baseline.items()))
    check('冻结输入不变', r.base.sha(STAGE/'输入登记.json') == p['input_sha256'])
    check('冻结代码不变', all(r.base.sha(r.ROOT/k) == h and r.base.sha(STAGE/'运行结果'/Path(k).name) == h
                         for k, h in p['code_sha256'].items()))
    for key, name in [('driver_sha256', '巡检网络恢复02_v0_3.py'), ('transport_driver_sha256', '巡检网络恢复配对_v0_3.py')]:
        check('恢复驱动一致：'+name, r.base.sha(r.ROOT/'代码'/name) == p['network_recovery'][key])
    calls = []
    requests = sorted((STAGE/'运行结果').rglob('*_请求.json'))
    known = {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}
    seconds = 0
    for request_path in requests:
        req = r.base.read(request_path)
        stem = request_path.name.removesuffix('_请求.json')
        transport = r.base.read(request_path.with_name(stem+'_原始响应.json'))
        result = r.base.read(request_path.with_name(stem+'_结果.json'))
        row_key = request_path.parent.name+'/'+stem
        body, metadata = r.core.prepare_request(req['context'], req['images'], req['role'], p,
                        source_kinds=req['source_kinds'], phase=req['phase'], dispatch_id=req['dispatch_id'])
        sent_path = r.ROOT/transport['sent_payload_file']
        check(row_key+'：请求正文可重建', r.core.digest_object(body) == req['serialized_request_sha256'] ==
              r.core.digest_object(r.base.read(sent_path)) and r.base.sha(sent_path) == transport['sent_payload_sha256'])
        check(row_key+'：上下文及原图一致', req['context_sha256'] == metadata['context_sha256'] and
              req['image_sha256'] == metadata['image_sha256'])
        check(row_key+'：材料类别受限', req['human_reference_included'] is False and
              set(req['source_kinds']) == {'public_original', 'registered_criterion', 'real_model_call'})
        if req['phase'] != 'handoff':
            check(row_key+'：共同观察原封复用', req['context']['common_observation'] == packet['common'][req['case_id']])
        parsed = r.core.inspect_transport(transport, p['expected_returned_model'])
        check(row_key+'：响应与解析结果一致', all(parsed[k] == result[k] for k in parsed))
        seconds += transport.get('seconds', 0)
        if parsed['usage'] is not None:
            for k in known:
                known[k] += parsed['usage'][k]
        calls.append({'request_file': r.base.rel(request_path), 'phase': req['phase'], 'role': req['role'],
                      'category': parsed['category'], 'model_response_received': parsed['raw'] is not None,
                      'finish_reason': parsed['finish_reason'], 'model': parsed['returned_model'],
                      'reported_usage': parsed['usage'], 'seconds': transport.get('seconds'),
                      'error': transport.get('error'), 'response_file_sha256': r.base.sha(request_path.with_name(stem+'_原始响应.json'))})
    check('原件数与调用账一致', len(requests) == len(s['calls']) == 8)
    check('异常调用后已停止', s['calls'][-1]['fatal'] is True and not s['script_completed'] and
          len(list((STAGE/'传输原件').glob('payload_*.json'))) == len(requests))
    branch_rows = []
    for b in s['branches']:
        ledger = b['task_ledger']
        states_before = deepcopy(ledger)
        guard_pass = True
        try:
            require_ready_for_handoff(ledger)
        except ValueError:
            guard_pass = False
        check(b['method']+'：检查不修改历史账本', ledger == states_before)
        check(b['method']+'：交接前检查符合实际状态一致性', guard_pass == (b['method'] == 'fixed'))
        if b['final_raw']:
            req = r.base.read(STAGE/'运行结果'/('H01_'+b['method'])/'04_handoff_请求.json')
            validation = r.core.evaluate_handoff(b['final_raw'], 'stop', req['context'])
            check(b['method']+'：终稿验收可重算', validation == b['validation'])
            check(b['method']+'：交接输入使用实际核验', req['context']['review_records'] == b['reviews'] and
                  req['context']['field_states'] == ledger['field_states'])
        else:
            check(b['method']+'：未收到交接不补造', b['validation'] is None)
        branch_rows.append({'method': b['method'], 'calls_attempted': b['calls_used'],
                            'received_responses': sum(c['model_response_received'] for c in calls if '/H01_'+b['method']+'/' in c['request_file']),
                            'field_states': ledger['field_states'],
                            'screening_consistent_with_reported_states': ledger['screening_consistent_with_reported_states'],
                            'batch_plan': next(e['batch_plan'] for e in b['events'] if e['event'] == 'plan_registered'),
                            'model_return_events': sum(e['event'] == 'return_registered' for e in b['events']),
                            'final_received': b['final_raw'] is not None, 'validation': b['validation'],
                            'new_pre_handoff_check_pass_on_saved_ledger': guard_pass,
                            'check_is_offline_replay_not_model_correction': True,
                            'semantic_score': None, 'business_usefulness': None})
    # 失败轮账本是实际请求中断后的程序状态，仍不是独立参考或模拟模型回答。
    failed_ledger = r.base.read(r.STAGE/'运行结果/运行汇总.json')['branches'][0]['task_ledger']
    stopped = False
    try:
        require_ready_for_handoff(failed_ledger)
    except ValueError:
        stopped = True
    check('未运行完的真实账本会在交接前停止', stopped)
    for name in ('巡检交接前检查_v0_3_1.py', '巡检修正版配对运行_v0_3_1.py'):
        ast.parse((r.ROOT/'代码'/name).read_text(encoding='utf-8-sig'))
        check('新入口语法有效：'+name, True)
    report = {'created_utc': datetime.now(timezone.utc).isoformat(),
              'checks_passed': sum(c['passed'] for c in checks), 'checks_total': len(checks), 'checks': checks,
              'attempts': len(calls), 'received_model_responses': sum(c['model_response_received'] for c in calls),
              'failed_transport_attempts': sum(c['category'] == 'transport_error' for c in calls),
              'completed_model_handoffs': sum(b['final_received'] for b in branch_rows),
              'reported_usage_known_calls_only': known,
              'unknown_usage_attempts': sum(c['reported_usage'] is None for c in calls),
              'transport_seconds_all_attempts': round(seconds, 3),
              'known_usage_cost_estimate': r.base.cost(known, r.base.read(r.base.PRICES)),
              'total_actual_charge': None, 'includes_earlier_two_failed_attempts': False,
              'new_calls_during_audit': 0, 'independent_semantic_scores_added': 0,
              'calls': calls, 'branches': branch_rows,
              'new_guard_scope': 'v0.3.1将已有最终门槛一致性检查前移；只阻止矛盾输入继续交接，不修改状态、评分或冒充模型退回。未执行新API，不重判v0.3结果。',
              'guard_script_sha256': r.base.sha(r.ROOT/'代码/巡检交接前检查_v0_3_1.py')}
    with OUT.open('x', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(json.dumps({k: report[k] for k in ('checks_passed', 'checks_total', 'attempts', 'received_model_responses',
              'completed_model_handoffs', 'reported_usage_known_calls_only', 'transport_seconds_all_attempts')}, ensure_ascii=False))
    if not all(c['passed'] for c in checks):
        raise SystemExit('记录存在核查失败，保留原件并查看检查项')


if __name__ == '__main__':
    main()
