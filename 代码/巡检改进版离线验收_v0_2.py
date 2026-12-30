"""改进版两版本离线验收（不调用 API，不改动 v0.1 冻结文件）。"""
from copy import deepcopy
import json
from pathlib import Path

import 巡检改进版控制_v0_2 as imp
import 巡检机制消融控制_v0_1 as ablate
import 巡检修正版_v0_3 as core
import 扩样改进版两版本运行器_v0_2_20261229 as runner

ROOT = runner.ROOT
OUT_SUFF = ROOT / '论文/改进版Sufficiency提示隔离离线验收_20261229.json'
OUT_C2 = ROOT / '论文/改进版C2_v0_2离线验收_20261229.json'
checks = []


def check(name, cond, detail=None):
    checks.append({'name': name, 'passed': bool(cond),
                   'detail': None if detail is None else str(detail)})
    if not cond:
        raise AssertionError(name + (': ' + str(detail) if detail is not None else ''))


def task(tid, field, criterion, assignee):
    return {'task_id': tid, 'field': field, 'criterion_ids': [criterion],
            'question': '验证' + field, 'assignee': assignee,
            'image_ids': ['visible', 'infrared']}


def suff_plan():
    return {'tasks': [
        task('t_target', 'target', 'R01_T', 'evidence_verifier'),
        task('t_candidate', 'candidate', 'R01_C', 'evidence_verifier'),
        task('t_same', 'same_section', 'R01_S', 'evidence_verifier'),
        task('t_suff', 'evidence_sufficiency', 'R01_E', 'rule_verifier'),
        task('t_screen', 'screening', 'R01_D', 'rule_verifier'),
    ], 'batch_plan': [['t_target', 't_candidate', 't_same'], ['t_suff', 't_screen']]}


def handoff(states, decision, gaps, refs=None):
    return json.dumps({
        'field_states': states,
        'decision': decision,
        'basis': 'visible image supports the claims; limitations are recorded in unresolved_items',
        'task_refs': list(imp.TASK_REFS) if refs is None else refs,
        'unresolved_items': gaps,
    }, ensure_ascii=False)


package = runner.build_package()
check('输入包:60点', len(package['cases']) == 60)
check('输入包:无人参参考', package['human_reference_included'] is False)
baseline, shared = runner.load_shared_observations(package)
check('共享观察:60份ok', len(shared) == 60 and all(v['status'] == 'ok' for v in shared.values()))
cid = package['cases'][0]['id']

# 原 v0.1 冻结对象不可变
check('v0.1控制模块未改',
      runner.base.sha(ROOT / '代码/巡检机制消融控制_v0_1.py') ==
      'f19949b9ecfe2e2cdd0f6ec071cd57b38b0dddbd53319b40ba27c3adcd93a396')
check('v0.1恢复版运行器未改',
      runner.base.sha(ROOT / '代码/扩样机制消融三臂运行器_20261229_恢复01.py') ==
      '79ef54a97f64dd8dd140bddd3136ee0ccdf1a6131d3589fbca4a2001349202ee')
check('原基线汇总未改',
      runner.base.sha(runner.BASELINE_SUMMARY) ==
      '95d7a90bd39ce1398c0889388dbbbcff275d4744bcbb5ed9589d226b65f4e254')

# ---------------- Sufficiency 提示隔离 ----------------
w = imp.SufficiencyIsolatedWorkflow(package, cid)
p = suff_plan()
check('Sufficiency-v0.2:计划与v0.1一致通过', w.validate_plan(p) == [], w.validate_plan(p))
check('Sufficiency-v0.2:字段沿用v0.1',
      tuple(w.arm['fields']) == tuple(ablate.ARM_SPECS['C2_sufficiency']['fields']))
check('Sufficiency-v0.2:判据沿用v0.1',
      w.arm['criteria'] == ablate.ARM_SPECS['C2_sufficiency']['criteria'])
w.set_plan(p, origin='model_coordinator')
dispatch1 = w.prepare_dispatch(w.next_batch())
ctx1 = dispatch1['context']
check('Sufficiency:证据核验上下文只含R01_T/C/S',
      set(ctx1['criteria']) == {'R01_T', 'R01_C', 'R01_S'}, sorted(ctx1['criteria']))
check('Sufficiency:证据核验不泄露未分派字段',
      all(x not in ctx1['instruction'] for x in ('evidence_sufficiency', 'screening')),
      ctx1['instruction'])
check('Sufficiency:证据核验含明确任务ID',
      ctx1.get('directed_task_ids') == ['t_target', 't_candidate', 't_same'])
check('Sufficiency:证据核验任务单只含本批',
      [t['task_id'] for t in ctx1['tasks']] == ['t_target', 't_candidate', 't_same'])
check('Sufficiency:证据核验上下文摘要已更新',
      dispatch1['context_sha256'] == w.dispatches['dispatch_01']['context_sha256'])

# 走完第一批的模拟接收，直接准备第二批
w.dispatches['dispatch_01'].update(
    delivery_confirmed=True,
    source_answer=json.dumps({'reviews': [
        {'task_id': 't_target', 'action': 'retain', 'state': 'localized', 'basis': 'ok',
         'citations': [{'image_id': 'visible', 'location': 'x'}], 'recheck_question': None},
        {'task_id': 't_candidate', 'action': 'retain', 'state': 'localized', 'basis': 'ok',
         'citations': [{'image_id': 'visible', 'location': 'x'}], 'recheck_question': None},
        {'task_id': 't_same', 'action': 'retain', 'state': 'supported', 'basis': 'ok',
         'citations': [{'image_id': 'visible', 'location': 'x'}], 'recheck_question': None},
    ]}, ensure_ascii=False))
# 用真实共同观察状态填充，避免retain状态被误判
common_ctx = runner.v01_runner.common_context_for_arm(shared[cid], 'C2_sufficiency')
for item in json.loads(w.dispatches['dispatch_01']['source_answer'])['reviews']:
    field = w.tasks[item['task_id']]['spec']['field']
    item['state'] = common_ctx['claim_refs'][field]['literal_value']
w.dispatches['dispatch_01']['source_answer'] = json.dumps(
    {'reviews': json.loads(w.dispatches['dispatch_01']['source_answer'])['reviews']},
    ensure_ascii=False)
w._apply_valid_reviews('dispatch_01', json.loads(w.dispatches['dispatch_01']['source_answer']))
dispatch2 = w.prepare_dispatch(w.next_batch())
ctx2 = dispatch2['context']
check('Sufficiency:规则核验上下文只含R01_E/D',
      set(ctx2['criteria']) == {'R01_E', 'R01_D'}, sorted(ctx2['criteria']))
check('Sufficiency:规则核验不泄露未分派字段',
      all(x not in ctx2['instruction'] for x in ('target', 'candidate', 'same_section')),
      ctx2['instruction'])
check('Sufficiency:规则核验含明确任务ID',
      ctx2.get('directed_task_ids') == ['t_suff', 't_screen'])
check('Sufficiency:禁retain规则保留',
      w.validate_reviews({'reviews': [
          {'task_id': 't_suff', 'action': 'retain', 'state': 'sufficient', 'basis': 'x',
           'citations': [{'image_id': 'visible', 'location': 'x'}], 'recheck_question': None},
          {'task_id': 't_screen', 'action': 'qualify', 'state': 'ready_for_clause_review', 'basis': 'x',
           'citations': [{'image_id': 'visible', 'location': 'x'}], 'recheck_question': None}
      ]}, 'dispatch_02') != [])

# ---------------- C2 v0.2 基础规则 ----------------
check('C2v0.2:五个字段', tuple(imp.C2V02_FIELDS) ==
      ('target', 'candidate', 'same_section', 'protective_function', 'screening'))
check('C2v0.2:五个固定任务ID', len(imp.TASK_REFS) == 5 and len(set(imp.TASK_REFS)) == 5)
check('C2v0.2:基础判据保留', all(k in imp.C2V02_CRITERIA for k in ('R01_T', 'R01_C', 'R01_S', 'R01_D')))
check('C2v0.2:新增仅R01_P', set(imp.C2V02_CRITERIA) == set(core.legacy.CRITERIA) | {'R01_P'})
base_ready = {'target': 'localized', 'candidate': 'localized', 'same_section': 'supported'}
check('C2v0.2:防护未证实不阻断筛查',
      imp.screening_v02({**base_ready, 'protective_function': 'unverified',
                         'screening': 'ready_for_clause_review'}) == 'ready_for_clause_review')
check('C2v0.2:目标不确定导致筛查不足',
      imp.screening_v02({'target': 'uncertain', 'candidate': 'localized', 'same_section': 'supported'})
      == 'insufficient_evidence')
check('C2v0.2:缺字段返回None', imp.screening_v02({'target': 'localized'}) is None)
check('C2v0.2:ready不升级核验',
      imp.needs_verification_fields({**base_ready, 'protective_function': 'unverified',
                                     'screening': 'ready_for_clause_review'}) == [])
check('C2v0.2:目标不确定触发核验',
      imp.needs_verification_fields({'target': 'uncertain', 'candidate': 'localized',
                                     'same_section': 'supported', 'protective_function': 'unverified',
                                     'screening': 'insufficient_evidence'}) == ['target'])

common_v02 = imp.common_context_v02(shared[cid])
check('C2v0.2:共同观察含protective_function',
      common_v02['claim_refs']['protective_function']['literal_value'] == 'unverified')
filtered = imp.filter_common_context(common_v02, ['target'])
check('C2v0.2:核验共同观察只含被分派字段',
      set(filtered['model_claims']) == {'target'} and set(filtered['claim_refs']) == {'target'})
ver_ctx = imp.verification_context_v02(cid, package['rule_card'], common_v02, ['target'])
check('C2v0.2:核验上下文只含R01_T', set(ver_ctx['criteria']) == {'R01_T'})
check('C2v0.2:核验上下文只含目标任务',
      [t['task_id'] for t in ver_ctx['tasks']] == ['review_target'])
check('C2v0.2:核验提示不出现未分派字段名',
      'screening' not in ver_ctx['instruction'] and 'candidate' not in ver_ctx['instruction'],
      ver_ctx['instruction'])

states_direct = {**base_ready, 'protective_function': 'unverified',
                 'screening': 'ready_for_clause_review'}
gaps_direct = ['review_protective_function: 防护功能未证实; next check: 现场核查']
raw_direct = handoff(states_direct, 'ready_for_clause_review', gaps_direct)
val_direct = imp.evaluate_v02_handoff(raw_direct, 'stop')
check('C2v0.2:直接交接结构/轨迹通过',
      val_direct['structure_valid'] and val_direct['trace_consistent'] and val_direct['gate_consistent'],
      val_direct['hard_issues'])
val_missing_prot = imp.evaluate_v02_handoff(
    handoff(states_direct, 'ready_for_clause_review', []), 'stop')
check('C2v0.2:防护未证实漏台账被拒绝',
      not val_missing_prot['trace_consistent'] and
      any('防护功能未证实但未进入未决台账' in x for x in val_missing_prot['hard_issues']),
      val_missing_prot['hard_issues'])
bad_gate_states = {**states_direct, 'target': 'uncertain'}
val_gate = imp.evaluate_v02_handoff(
    handoff(bad_gate_states, 'ready_for_clause_review',
            gaps_direct + ['review_target: 目标不确定; next check: 换视角']), 'stop')
check('C2v0.2:筛查门控冲突被拒绝',
      not val_gate['gate_consistent'] and
      any('筛查门槛与声明不一致' in x for x in val_gate['hard_issues']),
      val_gate['hard_issues'])
val_refs = imp.evaluate_v02_handoff(
    handoff(states_direct, 'ready_for_clause_review', gaps_direct, refs=list(imp.TASK_REFS)[:-1]), 'stop')
check('C2v0.2:任务引用不全被拒绝', not val_refs['structure_valid'])
val_prefix = imp.evaluate_v02_handoff(
    handoff(states_direct, 'ready_for_clause_review', ['未加前缀的缺口']), 'stop')
check('C2v0.2:未决项无任务前缀被拒绝',
      not val_prefix['trace_consistent'] and
      any('未决项缺少有效任务前缀' in x for x in val_prefix['hard_issues']),
      val_prefix['hard_issues'])

# 升级路径
states_esc = {'target': 'uncertain', 'candidate': 'localized', 'same_section': 'supported',
              'protective_function': 'unverified', 'screening': 'insufficient_evidence'}
gaps_esc = ['review_target: 目标在当前视角不清晰; next check: 获取俯视或近景图',
            'review_protective_function: 防护功能未证实; next check: 现场核查']
raw_esc = handoff(states_esc, 'insufficient_evidence', gaps_esc)
val_esc = imp.evaluate_v02_handoff(raw_esc, 'stop')
check('C2v0.2:待核验首轮交接有效', val_esc['trace_consistent'], val_esc['hard_issues'])
ledger0 = imp.ledger_from_initial(json.loads(raw_esc))
ver_ok = {
    'reviews': [{
        'task_id': 'review_target', 'state': 'localized',
        'basis': '目标在可见图中可定位，但红外图没有可用结构细节',
        'citations': [{'image_id': 'visible', 'location': '左侧皮带机'},
                      {'image_id': 'infrared', 'location': '红外视图饱和，无结构细节'}],
        'limitations': ['红外视图饱和无法核对目标; next check: 在可用红外帧复查']
    }]
}
ver_val = imp.validate_v02_verification(json.dumps(ver_ok, ensure_ascii=False), 'stop',
                                        ['target'], package['cases'][0]['images'])
check('C2v0.2:核验结果协议通过', ver_val['protocol_valid'], ver_val['issues'])
ledger = imp.update_ledger_after_verification(ledger0, ver_ok, ['target'])
check('C2v0.2:核验后状态更新',
      ledger['field_states']['target'] == 'localized' and
      ledger['field_states']['screening'] == 'ready_for_clause_review')
check('C2v0.2:核验后保留首轮防护项并新增限制',
      'review_protective_function: 防护功能未证实; next check: 现场核查'
      in ledger['required_unresolved_items'] and
      any(x.startswith('review_target: ') for x in ledger['required_unresolved_items']),
      ledger['required_unresolved_items'])
final_ctx = imp.final_context_v02(cid, package['rule_card'], ledger, ver_ok['reviews'])
check('C2v0.2:最终上下文要求复制全部未决项',
      set(final_ctx['required_unresolved_items']) == set(ledger['required_unresolved_items']))
raw_final = handoff(ledger['field_states'], ledger['screening_expected_from_reported_states'],
                    ledger['required_unresolved_items'])
val_final = imp.evaluate_v02_handoff(
    raw_final, 'stop', expected_states=ledger['field_states'],
    required_unresolved_items=ledger['required_unresolved_items'])
check('C2v0.2:最终交接复制台账后通过',
      val_final['structure_valid'] and val_final['trace_consistent'], val_final['hard_issues'])
raw_final_missing = handoff(ledger['field_states'], ledger['screening_expected_from_reported_states'],
                            ledger['required_unresolved_items'][:1])
val_missing = imp.evaluate_v02_handoff(
    raw_final_missing, 'stop', expected_states=ledger['field_states'],
    required_unresolved_items=ledger['required_unresolved_items'])
check('C2v0.2:最终漏掉必需未决项被拒绝',
      not val_missing['trace_consistent'] and
      any('未决台账被遗漏' in x for x in val_missing['hard_issues']), val_missing['hard_issues'])

# 非就绪核验必须带限制项
ver_bad = deepcopy(ver_ok)
ver_bad['reviews'][0].update(state='uncertain', limitations=[])
ver_bad_val = imp.validate_v02_verification(json.dumps(ver_bad, ensure_ascii=False), 'stop',
                                            ['target'], package['cases'][0]['images'])
check('C2v0.2:未就绪核验缺限制项被拒绝',
      not ver_bad_val['protocol_valid'] and
      any('未达筛查状态但未记录限制项' in x for x in ver_bad_val['issues']),
      ver_bad_val['issues'])

# 提示词快照可序列化
snap = imp.prompt_snapshot()
check('提示词快照可序列化', isinstance(json.dumps(snap, ensure_ascii=False), str) and
      'sufficiency_v0_2' in snap and 'c2_v0_2' in snap)

# 预算与版本常量
check('预算:Sufficiency硬上限400', runner.EXPERIMENTS['sufficiency']['max_total_calls'] == 400)
check('预算:C2v0.2每点位3次、总上限240',
      runner.EXPERIMENTS['c2_v02']['max_condition_calls'] == 3 and
      runner.EXPERIMENTS['c2_v02']['max_total_calls'] == 240)
check('版本:两个独立注册ID',
      runner.EXPERIMENTS['sufficiency']['registration_id'] !=
      runner.EXPERIMENTS['c2_v02']['registration_id'])

# 写离线验收结果（按两个版本拆分展示，共用验收总表）
def write_result(path, names):
    subset = [c for c in checks if c['name'] in names]
    path.write_text(json.dumps({
        'version': imp.VERSION,
        'all_passed': all(c['passed'] for c in subset),
        'n_checks': len(subset),
        'new_API_calls': 0,
        'checks': subset,
    }, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


suff_names = {c['name'] for c in checks if 'Sufficiency' in c['name'] or c['name'].startswith('v0.1') or
              c['name'].startswith('原基线') or c['name'].startswith('输入包') or c['name'].startswith('共享观察')}
c2_names = {c['name'] for c in checks if c['name'] not in suff_names}
write_result(OUT_SUFF, suff_names)
write_result(OUT_C2, c2_names)
all_path = ROOT / '论文/改进版两版本离线验收_20261229.json'
all_path.write_text(json.dumps({
    'version': imp.VERSION,
    'all_passed': all(c['passed'] for c in checks),
    'n_checks': len(checks),
    'new_API_calls': 0,
    'checks': checks,
}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print(json.dumps({'all_passed': all(c['passed'] for c in checks), 'n_checks': len(checks),
                  'output': str(all_path)}, ensure_ascii=False))