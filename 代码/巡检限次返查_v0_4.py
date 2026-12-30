"""H02开发验收：真实上游退回、程序门槛反馈及交接，最多12次，无重试。"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import urllib.request

import 巡检修正版配对运行_v0_3 as prior
import 巡检网络恢复配对_v0_3 as network
import 巡检交接前检查_v0_3_1 as guard

core, base, ROOT = prior.core, prior.base, prior.ROOT
VERSION = 'bounded-recheck-development-v0.4'
STAGE = ROOT/'实验/预实验/限次返查开发_v0.4'
MEANINGS = (
    'Use the registered criteria as the meaning of each state, not merely the existence of an image region. '
    'Check that each state agrees with its basis. If identity or relation required by the criterion is uncertain, '
    'use its uncertainty state or leave it unresolved; do not silently weaken the meaning of a positive state. '
    'Do not add prerequisites absent from R01. Ground material gaps in the supplied evidence. '
    'retain preserves the latest accepted state (or the common source state if not yet reviewed); '
    'qualify explicitly revises or limits it. No human reference or sample diagnosis is supplied.'
)


def save(path, obj):
    prior.save(Path(path), obj)


def packet():
    p = prior.source_packet()
    p['images_and_rule']['cases'] = [c for c in p['images_and_rule']['cases'] if c['id'] == 'H02']
    p['common'] = {'H02': p['common']['H02']}
    return p


class BoundedWorkflow(core.CorrectedWorkflow):
    def __init__(self, package, case_id, method, common):
        super().__init__(package, case_id, method)
        self.common = deepcopy(common)
        self.gate_feedback = None

    def planning_context(self):
        ctx = super().planning_context()
        ctx['workflow_revision'] = VERSION
        ctx['common_observation'] = deepcopy(self.common)
        ctx['instruction'] += ' '+MEANINGS+' Return only tasks'+(' and batch_plan.' if self.method == 'roles' else '.')
        ctx['return_budget'] = {'transactions': 1, 'verification_batches_total': 4,
                               'upstream_recheck_requires_two_remaining_batches': True}
        return ctx

    def latest_state(self, tid):
        for item in reversed(self.reviews):
            rev = item['review']
            if rev['task_id'] == tid and rev['action'] in ('retain', 'qualify'):
                return rev['state']
        return self.common['claim_refs'][self.tasks[tid]['spec']['field']]['literal_value']

    def next_batch(self):
        # 一次退回事务可以重查多个同类视觉任务，随后重做筛查，仍各占一批。
        visual = [tid for tid, t in self.tasks.items() if t['status'] == 'returned' and t['spec']['field'] != 'screening']
        if visual:
            return visual
        return super().next_batch()

    def prepare_dispatch(self, ids):
        d = super().prepare_dispatch(ids)
        ctx = d['context']
        ctx['workflow_revision'] = VERSION
        ctx['common_observation'] = deepcopy(self.common)
        ctx['retain_state_by_task'] = {tid: self.latest_state(tid) for tid in ids}
        ctx['instruction'] += ' '+MEANINGS+' Reply only with top-level reviews, no schema wrapper.'
        if len(ids) == 1 and self.tasks[ids[0]]['spec']['field'] == 'screening':
            ctx['upstream_recheck_schema'] = {'task_ids': ['completed visual task IDs'], 'question': 'specific inconsistency and evidence check'}
            ctx['instruction'] += (
                ' Audit the upstream states and their stated reasons before applying R01_D. '
                'If a material upstream state/reason conflict requires evidence re-examination, return your screening task '
                'with state null, a specific recheck_question, and a top-level upstream_recheck object naming the visual '
                'task IDs and the concrete recheck question. This is optional; omit upstream_recheck otherwise. '
                'One upstream transaction is allowed only if two verification batches remain, one for evidence and one '
                'for screening. If unavailable, hold rather than invent a resolved result.')
            ctx['upstream_recheck_available'] = self.returns_used == 0 and len(self.dispatches)+2 <= 4
            if self.gate_feedback:
                ctx['controller_feedback'] = deepcopy(self.gate_feedback)
        self.dispatches[d['dispatch_id']]['context_sha256'] = core.digest_object(ctx)
        return d

    def accept_reviews(self, did):
        dispatch = self.dispatches[did]
        if not dispatch['delivery_confirmed']:
            raise ValueError('未核对真实请求/响应，不接收核验')
        obj = core.strict_loads(dispatch['source_answer'])
        issues = self.validate_reviews(obj, did)
        if issues:
            raise ValueError('; '.join(issues))
        for rev in obj['reviews']:
            if rev['action'] == 'retain' and rev['state'] != self.latest_state(rev['task_id']):
                raise ValueError('retain改变最新已接受状态，不自动改动作')
        up = obj.get('upstream_recheck')
        if up is not None:
            if not isinstance(up, dict) or set(up) != {'task_ids', 'question'}:
                raise ValueError('上游退回格式无效')
            ids, question = up['task_ids'], up['question']
            if (not isinstance(ids, list) or not ids or any(not isinstance(i, str) for i in ids) or
                len(ids) != len(set(ids)) or not isinstance(question, str) or not question.strip()):
                raise ValueError('上游退回缺少任务或具体问题')
            if any(i not in self.tasks or self.tasks[i]['status'] != 'completed' or
                   self.tasks[i]['spec']['field'] == 'screening' for i in ids):
                raise ValueError('只能退回本点位已完成的视觉任务')
            if (len(dispatch['task_ids']) != 1 or self.tasks[dispatch['task_ids'][0]]['spec']['field'] != 'screening' or
                obj['reviews'][0]['action'] != 'return' or self.returns_used != 0 or len(self.dispatches)+2 > 4):
                raise ValueError('上游退回角色、动作或剩余预算不符')
        super().accept_reviews(did)
        if up is not None:
            for tid in up['task_ids']:
                old_question = self.tasks[tid]['spec']['question']
                self.tasks[tid]['status'] = 'returned'
                self.tasks[tid]['spec']['question'] = up['question']
                self.events.append({'event': 'upstream_recheck_requested_by_model', 'task_id': tid,
                                    'source_dispatch_id': did, 'source_role': dispatch['role'],
                                    'source_response_sha256': dispatch['response_sha256'],
                                    'original_question': old_question, 'question': up['question'],
                                    'model_answer_generated_by_program': False})

    def request_gate_recheck(self):
        ledger = self.handoff_ledger()
        if ledger['screening_consistent_with_reported_states'] is not False:
            return False
        if self.returns_used >= 1 or len(self.dispatches) >= 4:
            return False
        tid = next(tid for tid, t in self.tasks.items() if t['spec']['field'] == 'screening')
        if self.tasks[tid]['status'] != 'completed':
            return False
        self.returns_used += 1
        self.tasks[tid]['status'] = 'returned'
        self.gate_feedback = {'origin': 'deterministic_controller_check',
                              'reported_states': ledger['field_states'],
                              'issue': 'Screening state is inconsistent with the registered R01_D gate applied to reported states. Re-examine states and reasons. Do not silently modify upstream states or invent reference evidence.',
                              'is_model_judgment': False}
        self.events.append({'event': 'controller_gate_recheck', 'task_id': tid,
                            'feedback': deepcopy(self.gate_feedback), 'model_return': False,
                            'existing_return_budget_used': True})
        return True


def code_hashes():
    modules = (core, core.legacy, core.legacy.evidence, core.legacy.evidence.shared, base, prior, network, guard)
    return {base.rel(Path(m.__file__)): base.sha(Path(m.__file__)) for m in modules} | {base.rel(Path(__file__)): base.sha(Path(__file__))}


def prepare():
    if STAGE.exists():
        raise FileExistsError('已有登记，不覆盖')
    p = packet()
    previous = [prior.STAGE, prior.STAGE.parent/'修正版组织流程_v0.3_网络恢复01', prior.STAGE.parent/'修正版组织流程_v0.3_网络恢复02']
    earlier = sum(len(base.read(x/'运行结果/运行汇总.json')['calls']) for x in previous)
    if earlier+12 > 24:
        raise ValueError('本系列24次原开发尝试预算不足')
    STAGE.mkdir()
    save(STAGE/'输入登记.json', p)
    save(STAGE/'事前设置.json', {'created_utc': datetime.now(timezone.utc).isoformat(), 'workflow_revision': VERSION,
         'transport_controller_version': core.VERSION, 'order': [['H02', 'roles'], ['H02', 'fixed']],
         'business_output': '历史R01资料筛查及可追溯复核交接，不作合规或维修认定',
         'scope': '已见H02开发资料的限次返查机制验收，不构成独立效果测试',
         'model_requested': base.DEFAULT_MODEL, 'expected_returned_model': prior.old.EXPECTED_MODEL,
         'phase_budget': core.BranchCallBudget.QUOTAS, 'max_calls_per_branch': 6, 'max_new_calls': 12,
         'max_return_transactions_each_branch': 1, 'automatic_retries': 0,
         'earlier_series_attempts': earlier, 'max_cumulative_series_attempts': earlier+12,
         'human_reference_in_input': False, 'author_sample_diagnosis_in_input': False,
         'common_policy': '无损复用H02原共同观察，不使用H01分支结果；不计新视觉取证',
         'feedback_policy': '判据角色可请求上游重查；程序门槛反馈显式另记。均占同一次事务预算，不强制改成指定结论。',
         'code_sha256': code_hashes(), 'input_sha256': base.sha(STAGE/'输入登记.json'),
         'prices_sha256': base.sha(base.PRICES), 'historical_cost_estimate': [0.28188, 0.56376],
         'estimate_assumed_input_tokens_each_call': 12000, 'currency': '历史页面金额单位，币种待账单',
         'hard_charge_cap': False, 'actual_charge': None, 'semantic_scores': None,
         'stop': '连接/协议/模型变化/非正常结束停整轮，任务失败停分支；次数用完仍不一致则停止，不循环到成功'})


def check():
    p = base.read(STAGE/'事前设置.json')
    if p['code_sha256'] != code_hashes() or p['input_sha256'] != base.sha(STAGE/'输入登记.json') or p['prices_sha256'] != base.sha(base.PRICES):
        raise ValueError('冻结来源或代码变化')
    if packet() != base.read(STAGE/'输入登记.json'):
        raise ValueError('公开来源或共同观察变化')
    return p


def run():
    p = check()
    tests = base.read(STAGE/'软件检查.json')
    if not tests['passed'] or tests['code_sha256'] != code_hashes():
        raise ValueError('软件检查未通过或代码变化')
    if (STAGE/'运行结果').exists() or (STAGE/'连接前检.json').exists():
        raise FileExistsError('已有执行或前检记录，不重试')
    key = base.get_key()
    try:
        req = urllib.request.Request(base.ENDPOINT.rsplit('/chat/completions', 1)[0]+'/models', headers={'Authorization': 'Bearer '+key})
        with urllib.request.urlopen(req, timeout=10) as response:
            data = json.loads(response.read())
            preflight = {'status': response.status, 'requested_model_listed': any(x.get('id') == p['model_requested'] for x in data.get('data', [])), 'generation_calls': 0}
    except Exception as exc:
        preflight = {'status': None, 'error_type': type(exc).__name__, 'generation_calls': 0}
    save(STAGE/'连接前检.json', preflight)
    if preflight.get('status') != 200 or not preflight.get('requested_model_listed'):
        print('连接前检未通过，未发送生成请求。'); return
    folder = STAGE/'运行结果'; folder.mkdir(); (STAGE/'传输原件').mkdir()
    for f in ('事前设置.json', '输入登记.json', '软件检查.json'):
        (folder/f).write_bytes((STAGE/f).read_bytes())
    snapshot = folder/'代码快照'; snapshot.mkdir()
    for name in p['code_sha256']:
        (snapshot/Path(name).name).write_bytes((ROOT/name).read_bytes())
    pack = base.read(STAGE/'输入登记.json')
    summary = {'workflow_revision': VERSION, 'calls': [], 'branches': [], 'script_completed': False,
               'semantic_scores': None, 'actual_charge': None, 'started_utc': datetime.now(timezone.utc).isoformat()}
    def journal():
        (folder/'运行汇总.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    network.RECOVERY = STAGE
    def send(body):
        try:
            return network.curl_transport(base.ENDPOINT, key, body)
        except subprocess.TimeoutExpired:
            return {'transport_ok': False, 'error_type': 'subprocess_timeout', 'billing_status': 'unknown', 'response_text': ''}
    journal()
    for cid, method in p['order']:
        w = BoundedWorkflow(pack['images_and_rule'], cid, method, pack['common'][cid])
        budget = core.BranchCallBudget(); calls = []; final = None; validation = None; fatal = False; stop = None
        local = folder/(cid+'_'+method); local.mkdir()
        def invoke(ctx, images, role, phase, did=None):
            label = str(len(calls)+1).zfill(2)+'_'+phase
            body, meta = core.prepare_request(ctx, images, role, p, source_kinds=['public_original', 'registered_criterion', 'real_model_call'], phase=phase, dispatch_id=did)
            meta.update(system_prompt=body['messages'][0]['content'], workflow_revision=VERSION)
            try:
                answer = core.safe_invoke(local, label, body, meta, send, p['expected_returned_model'], budget=budget)
            except core.FatalResponseError as exc:
                calls.append(exc.record); summary['calls'].append(exc.record); journal(); raise
            calls.append(answer); summary['calls'].append(answer); journal()
            print(json.dumps({'case': cid, 'method': method, 'phase': phase, 'call': len(summary['calls']), 'category': answer['category']}, ensure_ascii=False), flush=True)
            if answer['category'] != 'ok':
                raise ValueError('模型正文无效，当前分支停止')
            return answer
        try:
            a = invoke(w.planning_context(), w.service.cases[cid]['images'], 'review_coordinator' if method == 'roles' else 'central_reviewer', 'initial_review')
            w.set_plan(a['parsed'], origin='model_coordinator' if method == 'roles' else 'model_initial_review')
            while True:
                ids = w.next_batch()
                if not ids:
                    if w.request_gate_recheck():
                        continue
                    break
                if len(w.dispatches) >= 4:
                    raise ValueError('核验预算用完，未决状态保留')
                d = w.prepare_dispatch(ids); did = d['dispatch_id']
                answer = invoke(d['context'], d['images'], w.dispatches[did]['role'], 'verification', did)
                w.confirm_delivery(did, request_file=answer['request_file'], response_file=answer['response_file'])
                w.accept_reviews(did)
            ledger = w.handoff_ledger(); guard.require_ready_for_handoff(ledger)
            ctx = {'case_id': cid, 'version': core.VERSION, 'workflow_revision': VERSION,
                   'historical_rule': w.service.rule_card('historical_R01'), 'field_states': ledger['field_states'],
                   'task_ids': list(w.tasks), 'unresolved_task_ids': [x['task_id'] for x in ledger['unresolved_items']],
                   'review_records': w.reviews,
                   'instruction': 'Return only exact top-level field_states, decision, basis, task_refs, unresolved_items. Copy actual accepted states; cite all task IDs. Each unresolved string starts with task ID and colon and states the evidence gap and next check. Preserve material limitations and do not invent completed checks. Prefer basis within 600 characters and each gap within 120; length is presentation only. No wrapper or review echo.'}
            final = invoke(ctx, w.service.cases[cid]['images'], 'handoff_summarizer' if method == 'roles' else 'central_reviewer', 'handoff')
            validation = core.evaluate_handoff(final['raw'], final['finish_reason'], ctx)
            stop = '交接调用完成，内容待独立评价' if not validation['hard_issues'] else '终稿硬错误，保留原话'
        except core.FatalResponseError as exc:
            stop = str(exc); fatal = True
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            stop = '当前分支停止: '+str(exc)
        row = {'case_id': cid, 'method': method, 'calls_used': len(calls), 'budget_attempts': budget.attempts,
               'returns_used': w.returns_used, 'events': w.events, 'reviews': w.reviews, 'task_ledger': w.handoff_ledger(),
               'final_raw': final['raw'] if final else None, 'validation': validation, 'stop_reason': stop,
               'fatal': fatal, 'semantic_score': None, 'complete_handoff_pass': None}
        save(local/'分支汇总.json', row); summary['branches'].append(row); journal()
        if fatal:
            return
    summary['script_completed'] = True; journal()


class SoftwareChecks(unittest.TestCase):
    """仅软件夹具与真实旧账本回读；不发送模型请求，不产生研究回答。"""
    def setUp(self):
        self.pack = packet()
        self.w = BoundedWorkflow(self.pack['images_and_rule'], 'H02', 'roles', self.pack['common']['H02'])
        plan = core.legacy.ClauseWorkflow(self.pack['images_and_rule'], 'H02', 'fixed').fixed_plan()
        plan['batch_plan'] = [['check_target', 'check_candidate', 'check_same_section'], ['check_screening']]
        self.w.set_plan(plan, origin='model_coordinator')

    def fixture_delivery(self, ids, reviews, upstream=None):
        d = self.w.prepare_dispatch(ids); did = d['dispatch_id']
        obj = {'reviews': reviews}
        if upstream is not None:
            obj['upstream_recheck'] = upstream
        self.w.dispatches[did].update(delivery_confirmed=True, source_answer=json.dumps(obj), response_sha256='SOFTWARE_CONTROL_ONLY')
        return did

    def review(self, tid, state, action='qualify'):
        return {'task_id': tid, 'action': action, 'state': state, 'basis': 'SOFTWARE_CONTROL_ONLY',
                'citations': [{'image_id': 'visible', 'location': 'SOFTWARE_CONTROL_ONLY'}],
                'recheck_question': 'SOFTWARE_CONTROL_ONLY: recheck registered evidence' if action == 'return' else None}

    def finish_visual_fixture(self):
        ids = self.w.next_batch()
        did = self.fixture_delivery(ids, [self.review(i, 'supported' if 'same_section' in i else 'localized') for i in ids])
        self.w.accept_reviews(did)

    def test_real_ledger_inconsistency_does_not_become_reference(self):
        s = base.read(prior.STAGE.parent/'修正版组织流程_v0.3_网络恢复02/运行结果/运行汇总.json')
        before = deepcopy(s['branches'][1]['task_ledger'])
        with self.assertRaises(ValueError): guard.require_ready_for_handoff(before)
        self.assertEqual(before, s['branches'][1]['task_ledger'])

    def test_upstream_transaction_rechecks_evidence_then_screening(self):
        self.finish_visual_fixture()
        did = self.fixture_delivery(['check_screening'], [self.review('check_screening', None, 'return')],
             {'task_ids': ['check_target', 'check_same_section'], 'question': 'SOFTWARE_CONTROL_ONLY: verify state and basis'})
        self.w.accept_reviews(did)
        self.assertEqual(self.w.returns_used, 1)
        self.assertEqual(self.w.next_batch(), ['check_target', 'check_same_section'])
        did = self.fixture_delivery(self.w.next_batch(), [self.review('check_target', 'uncertain'), self.review('check_same_section', 'uncertain')])
        self.w.accept_reviews(did)
        self.assertEqual(self.w.next_batch(), ['check_screening'])
        did = self.fixture_delivery(self.w.next_batch(), [self.review('check_screening', 'insufficient_evidence')])
        self.w.accept_reviews(did)
        self.assertEqual(len(self.w.dispatches), 4)
        self.assertTrue(guard.require_ready_for_handoff(self.w.handoff_ledger())['input_states_consistent'])

    def test_cross_task_return_is_rejected_before_mutation(self):
        self.finish_visual_fixture()
        did = self.fixture_delivery(['check_screening'], [self.review('check_screening', None, 'return')],
                                   {'task_ids': ['OTHER_CASE'], 'question': 'SOFTWARE_CONTROL_ONLY'})
        prior_count = len(self.w.reviews)
        with self.assertRaises(ValueError): self.w.accept_reviews(did)
        self.assertEqual(self.w.returns_used, 0)
        self.assertEqual(len(self.w.reviews), prior_count)

    def test_controller_gate_feedback_is_not_model_return_or_answer(self):
        self.finish_visual_fixture()
        did = self.fixture_delivery(['check_screening'], [self.review('check_screening', 'insufficient_evidence')])
        self.w.accept_reviews(did)
        before = deepcopy(self.w.reviews)
        self.assertTrue(self.w.request_gate_recheck())
        self.assertEqual(before, self.w.reviews)
        self.assertFalse(self.w.events[-1]['model_return'])
        self.assertEqual(self.w.returns_used, 1)
        self.assertFalse(self.w.request_gate_recheck())

    def test_retain_preserves_latest_review_not_old_common(self):
        self.finish_visual_fixture()
        tid = 'check_target'; self.w.tasks[tid]['status'] = 'returned'
        did = self.fixture_delivery([tid], [self.review(tid, 'uncertain', 'retain')])
        with self.assertRaises(ValueError): self.w.accept_reviews(did)
        self.assertEqual(self.w.latest_state(tid), 'localized')


def test():
    check()
    path = STAGE/'软件检查.json'
    if path.exists():
        raise FileExistsError('已有软件检查，不覆盖')
    with patch.object(base, 'get_key', side_effect=RuntimeError('软件检查禁止密钥')), patch.object(base, 'api_request', side_effect=RuntimeError('软件检查禁止API')):
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(SoftwareChecks))
    save(path, {'created_utc': datetime.now(timezone.utc).isoformat(), 'passed': result.wasSuccessful(),
                'software_tests': result.testsRun, 'code_sha256': code_hashes(), 'real_API_calls': 0,
                'new_research_answers': 0, 'fixture_policy': 'SOFTWARE_CONTROL_ONLY内存协议夹具，与研究输出隔离；真实旧账本仅核对不改写'})
    if not result.wasSuccessful():
        raise SystemExit('软件检查未通过，不运行')


def audit():
    p = check(); s = base.read(STAGE/'运行结果/运行汇总.json'); checks = []; calls = []
    out = STAGE/'运行后核查.json'
    if out.exists(): raise FileExistsError('已有核查，不覆盖')
    def add(name, ok): checks.append({'name': name, 'passed': bool(ok)})
    known = {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}; seconds = 0
    for rp in sorted((STAGE/'运行结果').rglob('*_请求.json')):
        req = base.read(rp); prefix = rp.name.removesuffix('_请求.json')
        transport = base.read(rp.with_name(prefix+'_原始响应.json')); result = base.read(rp.with_name(prefix+'_结果.json'))
        body, meta = core.prepare_request(req['context'], req['images'], req['role'], p, source_kinds=req['source_kinds'], phase=req['phase'], dispatch_id=req['dispatch_id'])
        add(rp.parent.name+'/'+prefix+'请求可重建', core.digest_object(body) == req['serialized_request_sha256'] and meta['context_sha256'] == req['context_sha256'])
        if transport.get('sent_payload_file'):
            sent = ROOT/transport['sent_payload_file']
            add(prefix+'实际发送一致', base.sha(sent) == transport['sent_payload_sha256'] and core.digest_object(base.read(sent)) == core.digest_object(body))
        parsed = core.inspect_transport(transport, p['expected_returned_model'])
        add(prefix+'响应一致', all(parsed[k] == result[k] for k in parsed))
        if parsed['usage'] is not None:
            for k in known: known[k] += parsed['usage'][k]
        if transport.get('seconds') is not None: seconds += transport['seconds']
        calls.append({'request_file': base.rel(rp), 'category': parsed['category'], 'model': parsed['returned_model'],
                      'usage': parsed['usage'], 'response_received': parsed['raw'] is not None, 'seconds': transport.get('seconds')})
    add('调用账数量一致且不超12次', len(calls) == len(s['calls']) <= 12)
    add('每分支预算不超过6次', all(b['calls_used'] <= 6 and b['returns_used'] <= 1 for b in s['branches']))
    add('独立评分未补造', all(b['semantic_score'] is None and b['complete_handoff_pass'] is None for b in s['branches']))
    baseline = base.read(ROOT/'论文/实验回溯审计_20261126_核查记录.json')['source_sha256']
    add('277份历史来源不变', all(base.sha(ROOT/k) == h for k,h in baseline.items()))
    for b in s['branches']:
        if b['final_raw']:
            rps = [x for x in (STAGE/'运行结果'/('H02_'+b['method'])).glob('*_handoff_请求.json')]
            ctx = base.read(rps[0])['context']
            add(b['method']+'终稿验收可重算', core.evaluate_handoff(b['final_raw'], 'stop', ctx) == b['validation'])
    report = {'workflow_revision': VERSION, 'checks_passed': sum(c['passed'] for c in checks), 'checks_total': len(checks),
              'checks': checks, 'calls': calls, 'attempts': len(calls), 'answers_received': sum(c['response_received'] for c in calls),
              'handoffs_received': sum(b['final_raw'] is not None for b in s['branches']), 'known_usage_only': known,
              'unknown_usage_attempts': sum(c['usage'] is None for c in calls), 'seconds_known': round(seconds, 3),
              'known_usage_cost_estimate': base.cost(known, base.read(base.PRICES)), 'actual_charge': None,
              'new_API_calls_during_audit': 0, 'semantic_scores': None}
    save(out, report)
    print(json.dumps({k: report[k] for k in ('attempts', 'answers_received', 'handoffs_received', 'checks_passed', 'checks_total', 'known_usage_only', 'seconds_known')}, ensure_ascii=False))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__); ap.add_argument('mode', choices=['prepare', 'check', 'test', 'run', 'audit'])
    globals()[ap.parse_args().mode]()
