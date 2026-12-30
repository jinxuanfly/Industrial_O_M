"""机制消融三臂离线验收（不调用 API）。"""
import json
from copy import deepcopy
from pathlib import Path

import 扩样机制消融三臂运行器_20261229_恢复01 as runner
import 巡检机制消融控制_v0_1 as ablate
import 巡检修正版_v0_3 as core

ROOT = runner.ROOT
OUT = ROOT / '论文/机制消融三臂离线验收_20261229_恢复01.json'
checks = []


def check(name, cond, detail=None):
    checks.append({'name': name, 'passed': bool(cond), 'detail': detail})
    if not cond:
        raise AssertionError(name + (': ' + str(detail) if detail else ''))


def task(tid, field, criterion, assignee):
    return {'task_id': tid, 'field': field, 'criterion_ids': [criterion],
            'question': '验证' + field, 'assignee': assignee,
            'image_ids': ['visible', 'infrared']}


def plan_for(arm_id):
    if arm_id == 'C2_sufficiency':
        return {'tasks': [
            task('t_target', 'target', 'R01_T', 'evidence_verifier'),
            task('t_candidate', 'candidate', 'R01_C', 'evidence_verifier'),
            task('t_same', 'same_section', 'R01_S', 'evidence_verifier'),
            task('t_suff', 'evidence_sufficiency', 'R01_E', 'rule_verifier'),
            task('t_screen', 'screening', 'R01_D', 'rule_verifier'),
        ], 'batch_plan': [['t_target', 't_candidate', 't_same'], ['t_suff', 't_screen']]}
    if arm_id == 'C2_ledger_exit':
        return {'tasks': [
            task('t_target', 'target', 'R01_T', 'evidence_verifier'),
            task('t_candidate', 'candidate', 'R01_C', 'evidence_verifier'),
            task('t_same', 'same_section', 'R01_S', 'evidence_verifier'),
            task('t_prot', 'protective_function', 'R01_P', 'evidence_verifier'),
            task('t_screen', 'screening', 'R01_D', 'rule_verifier'),
        ], 'batch_plan': [['t_target', 't_candidate', 't_same', 't_prot'], ['t_screen']]}
    return {'tasks': [
        task('t_target', 'target', 'R01_T', 'evidence_verifier'),
        task('t_candidate', 'candidate', 'R01_C', 'evidence_verifier'),
        task('t_same', 'same_section', 'R01_S', 'evidence_verifier'),
        task('t_screen', 'screening', 'R01_D', 'rule_verifier'),
    ], 'batch_plan': [['t_target', 't_candidate', 't_same'], ['t_screen']]}


package = runner.build_package()
check('build_package:60点', len(package['cases']) == 60)
check('build_package:无人工参考', package['human_reference_included'] is False)
baseline, shared = runner.load_shared_observations(package)
check('shared:60份ok', len(shared) == 60 and all(v['status'] == 'ok' for v in shared.values()))
check('shared:未新增调用', baseline['script_completed'] is True)

cid = package['cases'][0]['id']
check('common_context:输入为原始共享观察', 'parsed' in shared[cid] and runner.common_context_for_arm(shared[cid], 'C2_sufficiency')['claim_refs']['target']['literal_value'] == shared[cid]['parsed']['target']['state'])
for arm_id in ('C2_sufficiency', 'C2_ledger_exit', 'C2_minus_gate'):
    w = ablate.ArmWorkflow(package, cid, arm_id)
    p = plan_for(arm_id)
    w.set_plan(p, origin='model_coordinator')
    check(arm_id + ':合法计划通过', w.validate_plan(p) == [], w.validate_plan(p))
    bad = deepcopy(p)
    bad['tasks'] = bad['tasks'][:-1]
    bad['batch_plan'] = [b for b in bad['batch_plan'] if set(b) & {t['task_id'] for t in bad['tasks']}]
    # 仅确认缺项被拒绝，不要求后续批次仍合法。
    check(arm_id + ':缺项计划被拒绝', bool(w.validate_plan(bad)))

# Sufficiency 分批：最后一批必须同时含充分性和筛查
w = ablate.ArmWorkflow(package, cid, 'C2_sufficiency')
p = plan_for('C2_sufficiency')
bad = deepcopy(p)
bad['batch_plan'] = [['t_target', 't_candidate', 't_same', 't_suff'], ['t_screen']]
check('Sufficiency:最后一批缺充分性被拒绝', bool(w.validate_plan(bad)))
bad = deepcopy(p)
bad['batch_plan'] = [['t_target', 't_candidate', 't_same'], ['t_suff'], ['t_screen']]
check('Sufficiency:充分性不在最后一批被拒绝', bool(w.validate_plan(bad)))
# LedgerExit 分批：screening 必须单独最后
w = ablate.ArmWorkflow(package, cid, 'C2_ledger_exit')
p = plan_for('C2_ledger_exit')
bad = deepcopy(p)
bad['batch_plan'] = [['t_target', 't_candidate', 't_same'], ['t_prot', 't_screen']]
check('LedgerExit:screening混批被拒绝', bool(w.validate_plan(bad)))
# Gate 原规则
w = ablate.ArmWorkflow(package, cid, 'C2_minus_gate')
p = plan_for('C2_minus_gate')
check('Gate:合法计划通过', w.validate_plan(p) == [])
bad = deepcopy(p)
bad['batch_plan'] = [['t_target', 't_candidate', 't_same', 't_screen'], []]
check('Gate:空批次被拒绝', bool(w.validate_plan(bad)))

# screening 规则
base_ready = {'target': 'localized', 'candidate': 'localized', 'same_section': 'supported'}
check('Sufficiency:充分→ready', ablate.screening_for_arm('C2_sufficiency', {**base_ready, 'evidence_sufficiency': 'sufficient'}) == 'ready_for_clause_review')
check('Sufficiency:不足→insufficient', ablate.screening_for_arm('C2_sufficiency', {**base_ready, 'evidence_sufficiency': 'insufficient'}) == 'insufficient_evidence')
check('Sufficiency:缺充分性→None', ablate.screening_for_arm('C2_sufficiency', {**base_ready}) is None)
check('LedgerExit:防护未证实不影响筛查', ablate.screening_for_arm('C2_ledger_exit', {**base_ready, 'protective_function': 'unverified', 'screening': 'ready_for_clause_review'}) == 'ready_for_clause_review')

# 判据卡：基础四项必须与C2原版完全一致，只允许按臂追加新判据
check('判据卡:基础四项与C2一致', ablate.BASE_CRITERIA == ablate.legacy.CRITERIA)
check('判据卡:Sufficiency仅追加R01_E', set(ablate.ARM_SPECS['C2_sufficiency']['criteria']) == set(ablate.legacy.CRITERIA) | {'R01_E'})
check('判据卡:LedgerExit仅追加R01_P', set(ablate.ARM_SPECS['C2_ledger_exit']['criteria']) == set(ablate.legacy.CRITERIA) | {'R01_P'})
check('Sufficiency计划Schema:末批示例含充分性与筛查', len(ablate.plan_schema_for_arm('C2_sufficiency')['batch_plan'][-1]) == 2)

# 分派准备：新臂 criteria 与 arm_id 必须进入上下文和摘要
w = ablate.ArmWorkflow(package, cid, 'C2_sufficiency')
w.set_plan(plan_for('C2_sufficiency'), origin='model_coordinator')
dispatch = w.prepare_dispatch(w.next_batch())
check('Sufficiency分派:上下文含R01_E', 'R01_E' in dispatch['context']['criteria'] and dispatch['context'].get('arm_id') == 'C2_sufficiency')
check('Sufficiency分派:摘要已更新', dispatch['context_sha256'] == w.dispatches[dispatch['dispatch_id']]['context_sha256'])

# 核验校验：Sufficiency 禁止 retain；LedgerExit 允许 protective_function retain
w = ablate.ArmWorkflow(package, cid, 'C2_sufficiency')
w.set_plan(plan_for('C2_sufficiency'), origin='model_coordinator')
w.dispatches['d1'] = {'task_ids': ['t_suff', 't_screen'], 'images': [{'image_id': 'visible'}, {'image_id': 'infrared'}]}
rev = {'reviews': [
    {'task_id': 't_suff', 'action': 'retain', 'state': 'insufficient', 'basis': 'x', 'citations': [{'image_id': 'visible', 'location': 'x'}], 'recheck_question': None},
    {'task_id': 't_screen', 'action': 'qualify', 'state': 'insufficient_evidence', 'basis': 'x', 'citations': [{'image_id': 'visible', 'location': 'x'}], 'recheck_question': None},
]}
check('Sufficiency:retain被拒绝', any('禁止retain' in x for x in w.validate_reviews(rev, 'd1')), w.validate_reviews(rev, 'd1'))
rev['reviews'][0]['action'] = 'qualify'
check('Sufficiency:qualify通过', w.validate_reviews(rev, 'd1') == [], w.validate_reviews(rev, 'd1'))

w = ablate.ArmWorkflow(package, cid, 'C2_ledger_exit')
w.set_plan(plan_for('C2_ledger_exit'), origin='model_coordinator')
w.dispatches['d1'] = {'task_ids': ['t_prot'], 'images': [{'image_id': 'visible'}, {'image_id': 'infrared'}]}
rev = {'reviews': [{'task_id': 't_prot', 'action': 'retain', 'state': 'unverified', 'basis': 'x', 'citations': [{'image_id': 'visible', 'location': 'x'}], 'recheck_question': None}]}
check('LedgerExit:protective retain通过', w.validate_reviews(rev, 'd1') == [], w.validate_reviews(rev, 'd1'))

# 手工写入任务结果，构造台账
def set_reviews(w, vals):
    for tid, status, action, state, basis in vals:
        w.tasks[tid]['status'] = status
        w.tasks[tid]['latest_review'] = {'action': action, 'state': state, 'basis': basis,
                                         'citations': [{'image_id': 'visible', 'location': 'x'}],
                                         'recheck_question': basis if action == 'return' else None}


def handoff_obj(ledger, decision, task_ids, gaps):
    return json.dumps({'field_states': ledger['field_states'], 'decision': decision,
                       'basis': '依据说明', 'task_refs': task_ids,
                       'unresolved_items': gaps}, ensure_ascii=False)


# Sufficiency 台账：三对象满足但充分性不足
w = ablate.ArmWorkflow(package, cid, 'C2_sufficiency')
w.set_plan(plan_for('C2_sufficiency'), origin='model_coordinator')
set_reviews(w, [
    ('t_target', 'completed', 'retain', 'localized', 'ok'),
    ('t_candidate', 'completed', 'retain', 'localized', 'ok'),
    ('t_same', 'completed', 'qualify', 'supported', 'ok'),
    ('t_suff', 'completed', 'qualify', 'insufficient', '跨视图不足'),
    ('t_screen', 'completed', 'qualify', 'insufficient_evidence', '筛查不足'),
])
led = w.handoff_ledger()
check('Sufficiency台账:筛查=insufficient', led['screening_expected_from_reported_states'] == 'insufficient_evidence')
check('Sufficiency台账:充分性入未决', any(x['task_id'] == 't_suff' for x in led['unresolved_items']))
check('Sufficiency预检:通过', ablate.precheck_for_arm('C2_sufficiency', led)['input_states_consistent'] is True)
gaps = ['t_suff: 跨视图不足', 't_screen: 筛查不足']
raw = handoff_obj(led, 'insufficient_evidence', list(w.tasks), gaps)
val = ablate.evaluate_handoff_arm('C2_sufficiency', raw, 'stop', {'field_states': led['field_states'], 'task_ids': list(w.tasks), 'unresolved_task_ids': [x['task_id'] for x in led['unresolved_items']]}, led)
check('Sufficiency评价:结构与轨迹通过', val['structure_valid'] and val['trace_consistent'], val['hard_issues'])

# Sufficiency 冲突（对象满足但筛查标 ready）应被预检拒绝
badled = deepcopy(led)
badled['field_states']['screening'] = 'ready_for_clause_review'
try:
    ablate.precheck_for_arm('C2_sufficiency', badled)
    check('Sufficiency预检:冲突被拒绝', False)
except ValueError as exc:
    check('Sufficiency预检:冲突被拒绝', '筛查结论与已声明前提矛盾' in str(exc), str(exc))

# LedgerExit 台账：防护未证实，筛查仍 ready
w = ablate.ArmWorkflow(package, cid, 'C2_ledger_exit')
w.set_plan(plan_for('C2_ledger_exit'), origin='model_coordinator')
set_reviews(w, [
    ('t_target', 'completed', 'retain', 'localized', 'ok'),
    ('t_candidate', 'completed', 'retain', 'localized', 'ok'),
    ('t_same', 'completed', 'qualify', 'supported', 'ok'),
    ('t_prot', 'completed', 'qualify', 'unverified', '防护未证实'),
    ('t_screen', 'completed', 'qualify', 'ready_for_clause_review', 'ok'),
])
led = w.handoff_ledger()
check('LedgerExit台账:筛查仍ready', led['screening_expected_from_reported_states'] == 'ready_for_clause_review')
check('LedgerExit台账:防护入未决', any(x['task_id'] == 't_prot' for x in led['unresolved_items']))
raw = handoff_obj(led, 'ready_for_clause_review', list(w.tasks), ['t_prot: 防护功能未证实'])
val = ablate.evaluate_handoff_arm('C2_ledger_exit', raw, 'stop', {'field_states': led['field_states'], 'task_ids': list(w.tasks), 'unresolved_task_ids': [x['task_id'] for x in led['unresolved_items']]}, led)
check('LedgerExit评价:通过', val['trace_consistent'], val['hard_issues'])
raw2 = handoff_obj(led, 'ready_for_clause_review', list(w.tasks), [])
val2 = ablate.evaluate_handoff_arm('C2_ledger_exit', raw2, 'stop', {'field_states': led['field_states'], 'task_ids': list(w.tasks), 'unresolved_task_ids': [x['task_id'] for x in led['unresolved_items']]}, led)
check('LedgerExit评价:漏未决被拒绝', not val2['trace_consistent'] and any('未决任务被遗漏' in x for x in val2['hard_issues']), val2['hard_issues'])

# Gate：跳过检查时，结构有效与轨迹一致分开
w = core.CorrectedWorkflow(package, cid, 'roles')
w.set_plan(plan_for('C2_minus_gate'), origin='model_coordinator')
set_reviews(w, [
    ('t_target', 'completed', 'retain', 'localized', 'ok'),
    ('t_candidate', 'completed', 'retain', 'localized', 'ok'),
    ('t_same', 'returned', 'return', None, '需复核'),
    ('t_screen', 'pending', 'hold', None, '待定'),
])
led = w.handoff_ledger()
raw = handoff_obj(led, 'insufficient_evidence', list(w.tasks), ['t_same: 需复核', 't_screen: 待定'])
val = ablate.evaluate_handoff_arm('C2_minus_gate', raw, 'stop', {'field_states': led['field_states'], 'task_ids': list(w.tasks), 'unresolved_task_ids': [x['task_id'] for x in led['unresolved_items'] if x.get('task_id')]}, led)
check('Gate:结构可有效但轨迹不一致', val['structure_valid'] and not val['trace_consistent'], val['hard_issues'])

# 共同观察上下文：LedgerExit 增加 protective_function 引用
common = runner.common_context_for_arm(shared[cid], 'C2_ledger_exit')
check('LedgerExit共同引用:含protective_function', common['claim_refs'].get('protective_function', {}).get('literal_value') == 'unverified')
common_s = runner.common_context_for_arm(shared[cid], 'C2_sufficiency')
check('Sufficiency共同引用:不含evidence_sufficiency', 'evidence_sufficiency' not in common_s['claim_refs'])

# 停止分类
check('分类:筛查冲突', ablate.classify_stop('当前条件停止，不重试: 交接前停止：筛查结论与已声明前提矛盾', False) == 'gate_screening_conflict')
check('分类:任务未完成', ablate.classify_stop('当前条件停止，不重试: 交接前停止：任务未完成或状态无效', False) == 'gate_incomplete_or_invalid')
check('分类:协议动作', ablate.classify_stop('当前条件停止，不重试: 核验状态与任务字段不符', False) == 'protocol_or_action')
check('分类:正文格式', ablate.classify_stop('模型正文格式失败，不重试: truncated', False) == 'protocol_or_action')

OUT.write_text(json.dumps({'all_passed': all(c['passed'] for c in checks), 'n_checks': len(checks),
                           'new_API_calls': 0, 'checks': checks}, ensure_ascii=False, indent=2) + '\n',
                encoding='utf-8')
print(json.dumps({'all_passed': all(c['passed'] for c in checks), 'n_checks': len(checks),
                  'output': str(OUT)}, ensure_ascii=False))