"""H02固定分支技术恢复；复用真实初审、保留失败预算，最多4个新请求。"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import 巡检限次返查_v0_4 as dev
import 巡检持续连接传输 as transport_module

base, core, ROOT = dev.base, dev.core, dev.ROOT
STAGE = dev.STAGE/'固定分支持续连接恢复01'
SOURCE = dev.STAGE/'运行结果/H02_fixed'


def sources():
    names = ['01_initial_review_请求.json', '01_initial_review_原始响应.json', '01_initial_review_结果.json',
             '02_verification_请求.json', '02_verification_原始响应.json', '02_verification_结果.json', '分支汇总.json']
    paths = [SOURCE/name for name in names] + [dev.STAGE/name for name in ('输入登记.json', '事前设置.json', '软件检查.json')]
    return {base.rel(p): base.sha(p) for p in paths}


def code_hashes():
    return dev.code_hashes() | {base.rel(Path(transport_module.__file__)): base.sha(Path(transport_module.__file__)),
                               base.rel(Path(__file__)): base.sha(Path(__file__))}


def restore():
    p = dev.check(); packet = base.read(dev.STAGE/'输入登记.json')
    initial = core.inspect_transport(base.read(SOURCE/'01_initial_review_原始响应.json'), p['expected_returned_model'])
    initial_saved = base.read(SOURCE/'01_initial_review_结果.json')
    if initial['category'] != 'ok' or any(initial[k] != initial_saved[k] for k in initial):
        raise ValueError('真实初审与原始响应不一致')
    failed = base.read(SOURCE/'02_verification_请求.json')
    failed_transport = base.read(SOURCE/'02_verification_原始响应.json')
    if core.inspect_transport(failed_transport, p['expected_returned_model'])['category'] != 'transport_error':
        raise ValueError('恢复点不是登记的连接中断')
    old = base.read(SOURCE/'分支汇总.json')
    if old['calls_used'] != 2 or old['budget_attempts'] != {'initial_review': 1, 'verification': 1, 'handoff': 0} or old['reviews']:
        raise ValueError('恢复点状态变化，不重新挑选起点')
    w = dev.BoundedWorkflow(packet['images_and_rule'], 'H02', 'fixed', packet['common']['H02'])
    w.set_plan(initial['parsed'], origin='model_initial_review')
    d = w.prepare_dispatch(w.next_batch())
    body, _ = core.prepare_request(d['context'], d['images'], w.dispatches[d['dispatch_id']]['role'], p,
        source_kinds=['public_original', 'registered_criterion', 'real_model_call'], phase='verification', dispatch_id=d['dispatch_id'])
    if d['context'] != failed['context'] or core.digest_object(body) != failed['serialized_request_sha256']:
        raise ValueError('中断请求不能按原提示重建')
    first = w.dispatches[d['dispatch_id']]
    first.update(aborted_transport=True, delivery_confirmed=False,
                 original_request_file=base.rel(SOURCE/'02_verification_请求.json'),
                 original_response_file=base.rel(SOURCE/'02_verification_原始响应.json'))
    for tid in first['task_ids']:
        w.tasks[tid]['status'] = 'pending'
    w.events.append({'event': 'technical_recovery_from_saved_interruption', 'dispatch_id': d['dispatch_id'],
                     'source_request_sha256': base.sha(SOURCE/'02_verification_请求.json'),
                     'original_failure_still_counted': True, 'is_model_return': False, 'is_new_model_answer': False})
    budget = core.BranchCallBudget(); budget.attempts.update(old['budget_attempts'])
    return p, w, budget, failed['serialized_request_sha256']


def prepare():
    if STAGE.exists(): raise FileExistsError('已有恢复登记，不覆盖')
    p, w, budget, first_hash = restore()
    STAGE.mkdir()
    dev.save(STAGE/'恢复登记.json', {'created_utc': datetime.now(timezone.utc).isoformat(),
        'scope': 'H02固定分支技术恢复；不重新初审，不将角色答案输入固定分支，不重判失败轮',
        'workflow_revision': dev.VERSION, 'transport_version': transport_module.VERSION,
        'model_requested': p['model_requested'], 'expected_returned_model': p['expected_returned_model'],
        'budget_attempts_on_entry': budget.attempts, 'max_new_requests': 4, 'cumulative_fixed_limit': 6,
        'max_verification_dispatches_including_failure': 4, 'automatic_retries': 0,
        'first_resumed_payload_expected_sha256': first_hash, 'source_sha256': sources(), 'code_sha256': code_hashes(),
        'historical_cost_estimate': [0.09396, 0.18792], 'assumed_input_tokens_per_call': 12000,
        'currency': '历史页面金额单位，币种和实际扣费待账单', 'actual_charge': None,
        'independent_semantic_score': None,
        'stop': '一次只读前检，失败不生成；任何传输/协议/模型标识异常停恢复轮，不重连；内容或预算失败保留未决'})
    dev.save(STAGE/'恢复点核对.json', {'source_initial_is_real_response': True,
        'failed_request_reconstructed_exactly': True, 'new_API_calls': 0, 'new_research_answers': 0,
        'budget_attempts': budget.attempts, 'remaining_verification_batches': 3, 'remaining_handoff_calls': 1,
        'failed_dispatch_preserved': len(w.dispatches) == 1 and w.dispatches['dispatch_01']['aborted_transport'],
        'restoration_is_program_state_reconstruction_not_agent_activity': True})
    print('恢复点与失败请求完全一致，原2次预算保留，最多4个新请求；准备0次API。')


def check():
    p = base.read(STAGE/'恢复登记.json')
    if p['source_sha256'] != sources() or p['code_sha256'] != code_hashes():
        raise ValueError('恢复来源或代码变化')
    restore()
    return p


def run():
    p = check(); _, w, budget, first_hash = restore()
    folder = STAGE/'运行结果'
    if folder.exists(): raise FileExistsError('已有恢复执行，不重复调用')
    folder.mkdir(); local = folder/'H02_fixed'; local.mkdir()
    (folder/'恢复登记.json').write_bytes((STAGE/'恢复登记.json').read_bytes())
    snapshots = folder/'代码快照'; snapshots.mkdir()
    for relative in p['code_sha256']:
        (snapshots/Path(relative).name).write_bytes((ROOT/relative).read_bytes())
    summary = {'started_utc': datetime.now(timezone.utc).isoformat(), 'case_id': 'H02', 'method': 'fixed',
        'workflow_revision': dev.VERSION, 'transport_version': transport_module.VERSION, 'calls': [],
        'prior_attempts_counted': 2, 'source_initial_response_file': base.rel(SOURCE/'01_initial_review_原始响应.json'),
        'source_failed_request_file': base.rel(SOURCE/'02_verification_请求.json'), 'script_completed': False,
        'fatal': False, 'stop_reason': None, 'final_raw': None, 'validation': None, 'semantic_score': None, 'actual_charge': None}
    def journal():
        summary.update(events=w.events, reviews=w.reviews, task_ledger=w.handoff_ledger(),
                       budget_attempts=budget.attempts, returns_used=w.returns_used,
                       cumulative_attempts=2+len(summary['calls']))
        (folder/'运行汇总.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    client = transport_module.PersistentTransport(base.ENDPOINT, base.get_key(), STAGE/'传输原件')
    journal()
    try:
        preflight = client.preflight(p['model_requested']); dev.save(folder/'连接前检.json', preflight)
        if not preflight.get('connection_reusable'):
            summary['fatal'] = True; summary['stop_reason'] = '只读前检失败，未发送生成请求'; journal(); return
        def invoke(ctx, images, role, phase, did=None):
            if len(summary['calls']) >= 4: raise ValueError('恢复请求上限4次，不重置失败预算')
            body, meta = core.prepare_request(ctx, images, role, p,
                source_kinds=['public_original', 'registered_criterion', 'real_model_call'], phase=phase, dispatch_id=did)
            if not summary['calls'] and core.digest_object(body) != first_hash:
                raise ValueError('恢复首请求与中断原请求不同，不发送')
            meta.update(system_prompt=body['messages'][0]['content'], workflow_revision=dev.VERSION,
                        transport_version=transport_module.VERSION, recovery_source=base.rel(SOURCE))
            label = str(3+len(summary['calls'])).zfill(2)+'_'+phase
            try:
                row = core.safe_invoke(local, label, body, meta, client, p['expected_returned_model'], budget=budget)
            except core.FatalResponseError as exc:
                summary['calls'].append(exc.record); journal(); raise
            summary['calls'].append(row); journal()
            print(json.dumps({'new_call': len(summary['calls']), 'cumulative_fixed_attempts': 2+len(summary['calls']),
                              'phase': phase, 'category': row['category']}, ensure_ascii=False), flush=True)
            if row['category'] != 'ok': raise ValueError('模型正文格式无效，不自动重试')
            return row
        while True:
            ids = w.next_batch()
            if not ids:
                if w.request_gate_recheck(): continue
                break
            if len(w.dispatches) >= 4: raise ValueError('原失败占用批次后，剩余核验预算已用完')
            d = w.prepare_dispatch(ids); did = d['dispatch_id']
            answer = invoke(d['context'], d['images'], w.dispatches[did]['role'], 'verification', did)
            w.confirm_delivery(did, request_file=answer['request_file'], response_file=answer['response_file'])
            w.accept_reviews(did)
        ledger = w.handoff_ledger(); dev.guard.require_ready_for_handoff(ledger)
        ctx = {'case_id': 'H02', 'version': core.VERSION, 'workflow_revision': dev.VERSION,
            'historical_rule': w.service.rule_card('historical_R01'), 'field_states': ledger['field_states'],
            'task_ids': list(w.tasks), 'unresolved_task_ids': [x['task_id'] for x in ledger['unresolved_items']],
            'review_records': w.reviews,
            'instruction': 'Return only exact top-level field_states, decision, basis, task_refs, unresolved_items. Copy actual accepted states; cite all task IDs. Each unresolved string starts with task ID and colon and states the evidence gap and next check. Preserve material limitations and do not invent completed checks. Prefer basis within 600 characters and each gap within 120; length is presentation only. No wrapper or review echo.'}
        final = invoke(ctx, w.service.cases['H02']['images'], 'central_reviewer', 'handoff')
        summary['final_raw'] = final['raw']
        summary['validation'] = core.evaluate_handoff(final['raw'], final['finish_reason'], ctx)
        summary['stop_reason'] = '恢复执行完成，结构和内容分别评价'
        summary['script_completed'] = True
    except core.FatalResponseError as exc:
        summary['fatal'] = True; summary['stop_reason'] = str(exc)
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        summary['stop_reason'] = '恢复停止: '+str(exc)
    finally:
        client.close(); journal()


def audit():
    p = check(); s = base.read(STAGE/'运行结果/运行汇总.json'); checks = []; calls = []
    out = STAGE/'运行后核查.json'
    if out.exists(): raise FileExistsError('核查原件不覆盖')
    def add(name, ok): checks.append({'name': name, 'passed': bool(ok)})
    known = {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}; seconds = 0
    for rp in sorted((STAGE/'运行结果').rglob('*_请求.json')):
        req = base.read(rp); stem = rp.name.removesuffix('_请求.json')
        t = base.read(rp.with_name(stem+'_原始响应.json')); record = base.read(rp.with_name(stem+'_结果.json'))
        body, meta = core.prepare_request(req['context'], req['images'], req['role'], p,
            source_kinds=req['source_kinds'], phase=req['phase'], dispatch_id=req['dispatch_id'])
        add(stem+'请求可重建', core.digest_object(body) == req['serialized_request_sha256'] and meta['context_sha256'] == req['context_sha256'])
        if not calls: add('恢复首请求与原中断正文一致', core.digest_object(body) == p['first_resumed_payload_expected_sha256'])
        if t.get('sent_payload_file'):
            sent = Path(t['sent_payload_file'])
            add(stem+'实际发送一致', base.sha(sent) == t['sent_payload_sha256'] and core.digest_object(base.read(sent)) == core.digest_object(body))
        parsed = core.inspect_transport(t, p['expected_returned_model'])
        add(stem+'响应与解析一致', all(parsed[k] == record[k] for k in parsed))
        if parsed['usage'] is not None:
            for k in known: known[k] += parsed['usage'][k]
        if t.get('seconds') is not None: seconds += t['seconds']
        calls.append({'request_file': base.rel(rp), 'phase': req['phase'], 'received': parsed['raw'] is not None,
                      'model': parsed['returned_model'], 'category': parsed['category'], 'usage': parsed['usage'],
                      'seconds': t.get('seconds'), 'same_connection_as_preflight': t.get('same_connection_as_preflight')})
    add('原失败及初审预算未重置', s['budget_attempts']['initial_review'] == 1 and s['budget_attempts']['verification'] >= 1 and s['prior_attempts_counted'] == 2)
    add('新请求与累计预算合规', len(calls) == len(s['calls']) <= 4 and s['cumulative_attempts'] <= 6)
    add('失败分派仍在轨迹中', any(e['event'] == 'technical_recovery_from_saved_interruption' and e['original_failure_still_counted'] for e in s['events']))
    add('无自动重试且评分空值', p['automatic_retries'] == 0 and s['semantic_score'] is None)
    if s['final_raw']:
        request = next((STAGE/'运行结果/H02_fixed').glob('*_handoff_请求.json'))
        add('终稿验收可重算', core.evaluate_handoff(s['final_raw'], 'stop', base.read(request)['context']) == s['validation'])
    baseline = base.read(ROOT/'论文/实验回溯审计_20261126_核查记录.json')['source_sha256']
    add('277份历史来源不变', all(base.sha(ROOT/name) == h for name,h in baseline.items()))
    report = {'new_requests': len(calls), 'received_answers': sum(c['received'] for c in calls),
              'fixed_attempts_including_prior': s['cumulative_attempts'], 'final_received': s['final_raw'] is not None,
              'checks_passed': sum(c['passed'] for c in checks), 'checks_total': len(checks), 'checks': checks,
              'calls': calls, 'known_new_usage': known, 'unknown_new_usage_attempts': sum(c['usage'] is None for c in calls),
              'seconds_known_new_requests': round(seconds, 3), 'known_new_cost_estimate': base.cost(known, base.read(base.PRICES)),
              'prior_failed_cost': None, 'actual_charge': None, 'new_calls_during_audit': 0, 'semantic_score': None}
    dev.save(out, report)
    print(json.dumps({k: report[k] for k in ('new_requests', 'received_answers', 'fixed_attempts_including_prior', 'final_received', 'checks_passed', 'checks_total', 'known_new_usage')}, ensure_ascii=False))
    if not all(c['passed'] for c in checks): raise SystemExit('核查存在失败，见记录，不改来源')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument('mode', choices=['prepare', 'check', 'run', 'audit'])
    globals()[ap.parse_args().mode]()
