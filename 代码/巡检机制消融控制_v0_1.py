"""机制消融三臂控制模块（草案实现，仅离线校验；不连接 API）。

三臂：
- C2_sufficiency: 增加任务层证据充分性字段 evidence_sufficiency
- C2_ledger_exit: 增加防护功能字段 protective_function，并保留未决出口
- C2_minus_gate: 原 C2 四字段，仅跳过交接前一致性检查

原 `巡检条款协作控制.py`、`巡检修正版_v0_3.py`、`巡检交接前检查_v0_3_1.py`
均不修改；本模块只按臂配置覆盖字段、状态、筛选规则、计划/核验校验与评价。
"""
from __future__ import annotations

from copy import deepcopy
import json

import 巡检条款协作控制 as legacy
import 巡检修正版_v0_3 as core

VERSION = 'mechanism-ablation-control-v0.1'

BASE_FIELDS = ('target', 'candidate', 'same_section', 'screening')
BASE_STATES = {
    'target': ('localized', 'uncertain', 'not_visible'),
    'candidate': ('localized', 'uncertain', 'not_visible'),
    'same_section': ('supported', 'uncertain'),
    'screening': ('ready_for_clause_review', 'insufficient_evidence'),
}

BASE_CRITERIA = deepcopy(legacy.CRITERIA)

EXTRA_CRITERIA = {
    'R01_E': {'field': 'evidence_sufficiency',
              'rule': 'Assess task-level evidence sufficiency for the R01 screening decision. Object localization alone does not establish task-level sufficiency; explicitly identify cross-view, coverage, synchronization or other material gaps. State sufficient only if the available evidence supports a complete screening judgment.'},
    'R01_P': {'field': 'protective_function',
              'rule': 'Assess whether protective function is established. Unverified protective function is not an additional screening prerequisite and must be recorded as unresolved rather than treated as a screening failure.'},
}


def _arm_spec(arm_id):
    if arm_id == 'C2_sufficiency':
        return {
            'id': arm_id,
            'label': 'C2+Sufficiency',
            'fields': ('target', 'candidate', 'same_section', 'evidence_sufficiency', 'screening'),
            'states': {**BASE_STATES, 'evidence_sufficiency': ('sufficient', 'insufficient')},
            'criteria': {**BASE_CRITERIA, 'R01_E': EXTRA_CRITERIA['R01_E']},
            'new_task': 'evidence_sufficiency',
            'new_task_assignee': 'rule_verifier',
            'new_task_has_common_claim': False,
            'use_precheck': True,
        }
    if arm_id == 'C2_ledger_exit':
        return {
            'id': arm_id,
            'label': 'C2+LedgerExit',
            'fields': ('target', 'candidate', 'same_section', 'protective_function', 'screening'),
            'states': {**BASE_STATES, 'protective_function': ('established', 'unverified')},
            'criteria': {**BASE_CRITERIA, 'R01_P': EXTRA_CRITERIA['R01_P']},
            'new_task': 'protective_function',
            'new_task_assignee': 'evidence_verifier',
            'new_task_has_common_claim': True,
            'use_precheck': True,
        }
    if arm_id == 'C2_minus_gate':
        return {
            'id': arm_id,
            'label': 'C2-Gate',
            'fields': BASE_FIELDS,
            'states': deepcopy(BASE_STATES),
            'criteria': deepcopy(BASE_CRITERIA),
            'new_task': None,
            'new_task_assignee': None,
            'new_task_has_common_claim': None,
            'use_precheck': False,
        }
    raise ValueError('未知消融臂: ' + str(arm_id))


ARM_SPECS = {arm_id: _arm_spec(arm_id) for arm_id in ('C2_sufficiency', 'C2_ledger_exit', 'C2_minus_gate')}
ARM_IDS = tuple(ARM_SPECS)


def plan_schema_for_arm(arm_id):
    spec = ARM_SPECS[arm_id]
    last_batch = (['evidence_sufficiency task ID', 'screening task ID']
                  if arm_id == 'C2_sufficiency' else ['screening task ID'])
    return {
        'tasks': [{
            'task_id': 'unique ID',
            'field': '|'.join(spec['fields']),
            'criterion_ids': ['criterion ID matching the field'],
            'question': 'specific review question',
            'assignee': 'evidence_verifier|rule_verifier',
            'image_ids': ['visible', 'infrared'],
        }],
        'batch_plan': [['task IDs sharing an assignee'], last_batch],
    }


def screening_for_arm(arm_id, states):
    """按臂推导筛查结论；只检查声明间的逻辑，不核定像素语义。"""
    if arm_id not in ARM_SPECS:
        raise ValueError('未知消融臂')
    if not isinstance(states, dict):
        return None
    base_fields = ('target', 'candidate', 'same_section')
    if any(states.get(f) is None for f in base_fields):
        return None
    base_ready = (states.get('target') == 'localized' and
                  states.get('candidate') == 'localized' and
                  states.get('same_section') == 'supported')
    if arm_id == 'C2_sufficiency':
        sufficiency = states.get('evidence_sufficiency')
        if sufficiency not in ('sufficient', 'insufficient'):
            return None
        return ('ready_for_clause_review'
                if base_ready and sufficiency == 'sufficient'
                else 'insufficient_evidence')
    # C2_ledger_exit and C2_minus_gate: protective_function is not a screening gate.
    return 'ready_for_clause_review' if base_ready else 'insufficient_evidence'


def _expected_assignee(arm_id, field):
    if field == 'screening':
        return 'rule_verifier'
    if arm_id == 'C2_sufficiency' and field == 'evidence_sufficiency':
        return 'rule_verifier'
    return 'evidence_verifier'


def _task_field_map(tasks):
    return {t['task_id']: t for t in tasks if isinstance(t, dict) and isinstance(t.get('task_id'), str)}


class ArmWorkflow(core.CorrectedWorkflow):
    """按臂配置的 C2 工作流；保留共享合批、一次退回和 3 批上限。"""

    def __init__(self, package, case_id, arm_id):
        if arm_id not in ARM_SPECS:
            raise ValueError('未知消融臂')
        self.arm_id = arm_id
        self.arm = ARM_SPECS[arm_id]
        super().__init__(package, case_id, 'roles')
        self.max_dispatches = 4

    def planning_context(self):
        context = legacy.ClauseWorkflow.planning_context(self)
        context['version'] = VERSION
        context['arm_id'] = self.arm_id
        context['arm_label'] = self.arm['label']
        context['criteria'] = deepcopy(self.arm['criteria'])
        context['plan_schema'] = plan_schema_for_arm(self.arm_id)
        if self.arm_id == 'C2_sufficiency':
            context['instruction'] = (
                'Decompose the R01 screening work into exactly five registered tasks: '
                'target, candidate, same_section, evidence_sufficiency and screening. '
                'Assign target/candidate/same_section to evidence_verifier and '
                'evidence_sufficiency/screening to rule_verifier. '
                'Return batch_plan with 1-3 nonempty batches covering all task IDs exactly once. '
                'The last batch must contain evidence_sufficiency and screening together; '
                'it must not contain any evidence_verifier task. '
                'Do not provide reference answers or invent observations. '
                'Missing fields will remain not assigned.')
        elif self.arm_id == 'C2_ledger_exit':
            context['instruction'] = (
                'Decompose the R01 screening work into exactly five registered tasks: '
                'target, candidate, same_section, protective_function and screening. '
                'Assign target/candidate/same_section/protective_function to evidence_verifier '
                'and screening to rule_verifier. Return batch_plan with 1-3 nonempty batches '
                'covering all task IDs exactly once. The screening task must be alone in the last batch. '
                'protective_function is not a screening gate. '
                'Do not provide reference answers or invent observations.')
        else:
            context['instruction'] = (
                'Perform a useful initial review of the common observation against original images and R01. '
                'Return tasks for all four fields exactly once, with concrete verification questions. '
                'Assign target/candidate/same_section to evidence_verifier and screening to rule_verifier. '
                'Do not replace an uncertain finding with a reference answer. '
                'Also choose batch_plan: one to three nonempty batches covering all task IDs exactly once; '
                'put the screening task alone last. Grouping must reflect the verification questions; '
                'it controls actual dispatch, not just role names.')
        return context

    def validate_plan(self, obj):
        issues = []
        tasks = obj.get('tasks') if isinstance(obj, dict) else None
        spec = self.arm
        if not isinstance(tasks, list) or not tasks or len(tasks) > len(spec['fields']):
            return ['任务单必须包含' + str(len(spec['fields'])) + '项；不得从旧答案猜补任务']
        ids, fields = [], []
        for task in tasks:
            if not isinstance(task, dict):
                issues.append('任务不是对象'); continue
            tid, field = task.get('task_id'), task.get('field')
            if not legacy.text(tid) or '/' in tid or '\\' in tid:
                issues.append('任务ID无效')
            else:
                ids.append(tid)
            if not isinstance(field, str) or field not in spec['fields']:
                issues.append('任务字段无效')
            else:
                fields.append(field)
            criteria = task.get('criterion_ids')
            if (not isinstance(criteria, list) or not criteria or
                    any(not isinstance(c, str) or c not in spec['criteria'] or
                        spec['criteria'][c]['field'] != field for c in criteria)):
                issues.append('任务判据与字段不匹配')
            if task.get('assignee') not in ('evidence_verifier', 'rule_verifier'):
                issues.append('任务执行者无效')
            elif isinstance(field, str) and task.get('assignee') != _expected_assignee(self.arm_id, field):
                issues.append('任务执行类别与字段不匹配')
            if not legacy.text(task.get('question')):
                issues.append('缺少具体核查问题')
            images = task.get('image_ids')
            if (not isinstance(images, list) or not images or
                    any(not isinstance(i, str) or i not in ('visible', 'infrared') for i in images) or
                    len(set(images)) != len(images)):
                issues.append('图像请求无效或重复')
            if set(task) - {'task_id', 'field', 'criterion_ids', 'question', 'assignee', 'image_ids'}:
                issues.append('任务包含未登记字段，禁止隐式加入答案或来源')
        if len(ids) != len(set(ids)) or len(fields) != len(set(fields)):
            issues.append('任务ID或字段重复')
        if set(fields) != set(spec['fields']):
            issues.append('任务字段未完整覆盖本臂要求')
        if issues:
            return issues

        batches = obj.get('batch_plan')
        by_id = {t['task_id']: t for t in tasks if isinstance(t, dict) and isinstance(t.get('task_id'), str)}
        if (not isinstance(batches, list) or not 1 <= len(batches) <= 3 or
                any(not isinstance(b, list) or not b or
                    any(not isinstance(t, str) or t not in by_id for t in b) for b in batches)):
            return ['角色协调必须提交有效分批计划']
        flattened = [tid for batch in batches for tid in batch]
        if set(flattened) != set(by_id) or len(flattened) != len(set(flattened)):
            issues.append('分批计划漏项或重复')
        if any(len({by_id[tid]['assignee'] for tid in batch}) != 1 for batch in batches):
            issues.append('一次分派不能混合执行者')
        screening_ids = [tid for tid, t in by_id.items() if t['field'] == 'screening']
        if len(screening_ids) != 1:
            issues.append('筛查任务必须唯一')
            return issues
        last = batches[-1]
        if self.arm_id == 'C2_sufficiency':
            suff_ids = [tid for tid, t in by_id.items() if t['field'] == 'evidence_sufficiency']
            if len(suff_ids) != 1:
                issues.append('证据充分性任务必须唯一')
            elif set(last) != {screening_ids[0], suff_ids[0]}:
                issues.append('最后一批必须同时包含证据充分性与筛查任务')
            elif any(by_id[tid]['assignee'] != 'rule_verifier' for tid in last):
                issues.append('最后一批只能包含规则核验任务')
            elif any(tid in last for tid, t in by_id.items() if t['assignee'] == 'evidence_verifier'):
                issues.append('最后一批不得混入证据核验任务')
        else:
            if last != screening_ids:
                issues.append('筛查核验须单独位于最后一批')
        return issues

    def prepare_dispatch(self, task_ids):
        dispatch = super().prepare_dispatch(task_ids)
        context = dispatch['context']
        context['criteria'] = deepcopy(self.arm['criteria'])
        context['arm_id'] = self.arm_id
        context['arm_label'] = self.arm['label']
        dispatch['context_sha256'] = core.digest_object(context)
        self.dispatches[dispatch['dispatch_id']]['context_sha256'] = dispatch['context_sha256']
        return dispatch

    def validate_reviews(self, obj, dispatch_id):
        issues = []
        dispatch = self.dispatches[dispatch_id]
        reviews = obj.get('reviews') if isinstance(obj, dict) else None
        if not isinstance(reviews, list) or not reviews:
            return ['缺少reviews任务结果；旧格式不能自动补成新角色回答']
        ids = []
        allowed_images = {im['image_id'] for im in dispatch['images']}
        for item in reviews:
            if not isinstance(item, dict):
                issues.append('核验结果不是对象'); continue
            tid = item.get('task_id')
            if not isinstance(tid, str) or tid not in dispatch['task_ids']:
                issues.append('结果指向未分派任务'); continue
            ids.append(tid)
            action = item.get('action')
            if action not in ('retain', 'qualify', 'return', 'hold'):
                issues.append('处置动作无效')
            if not legacy.text(item.get('basis')):
                issues.append('缺少核验、退回或待确认理由')
            field = self.tasks[tid]['spec']['field']
            state = item.get('state')
            if action in ('retain', 'qualify'):
                if not isinstance(state, str) or state not in self.arm['states'][field]:
                    issues.append('核验状态与任务字段不符')
            elif state is not None:
                issues.append('退回或待确认不能同时写入已接受状态')
            if action == 'retain' and field == 'evidence_sufficiency':
                issues.append('任务层证据充分性没有共同来源，禁止retain')
            if action == 'return' and not legacy.text(item.get('recheck_question')):
                issues.append('退回缺少具体问题')
            if action != 'return' and item.get('recheck_question') is not None:
                issues.append('非退回动作不能隐含新查证')
            citations = item.get('citations')
            if not isinstance(citations, list):
                issues.append('引用必须为列表'); continue
            if action in ('retain', 'qualify') and not citations:
                issues.append('接受或限定主张须附实际原图位置或视野限制')
            for citation in citations:
                if (not isinstance(citation, dict) or not isinstance(citation.get('image_id'), str) or
                        citation['image_id'] not in allowed_images or
                        not legacy.text(citation.get('location'))):
                    issues.append('引用未供图或缺少具体位置')
            if set(item) - set(legacy.REVIEW_SCHEMA):
                issues.append('结果包含未登记字段')
        if set(ids) != set(dispatch['task_ids']) or len(ids) != len(set(ids)):
            issues.append('分派任务未全部回应或重复回应')
        return issues

    def handoff_ledger(self):
        states, unresolved = {}, []
        for tid, task in self.tasks.items():
            field = task['spec']['field']
            review = task['latest_review']
            state = review['state'] if (review and task['status'] == 'completed') else None
            states[field] = state
            if (task['status'] != 'completed' or
                    state in ('uncertain', 'not_visible', 'insufficient_evidence', 'unverified', 'insufficient')):
                unresolved.append({
                    'task_id': tid,
                    'field': field,
                    'task_status': task['status'],
                    'basis': review['basis'] if review else None,
                    'recheck_question': review.get('recheck_question') if review else None,
                })
        for field in self.arm['fields']:
            if field not in states:
                states[field] = None
                unresolved.append({'task_id': None, 'field': field, 'task_status': 'not_assigned',
                                   'basis': None, 'recheck_question': None})
        expected = screening_for_arm(self.arm_id, states)
        return {
            'arm_id': self.arm_id,
            'arm_label': self.arm['label'],
            'derived_by_program': True,
            'is_model_handoff': False,
            'field_states': states,
            'screening_expected_from_reported_states': expected,
            'screening_consistent_with_reported_states': (
                states.get('screening') == expected
                if expected is not None and states.get('screening') is not None else None),
            'unresolved_items': unresolved,
            'semantic_score': None,
            'complete_handoff_pass': None,
            'actual_model_calls_counted_here': False,
            'note': '仅汇总已接收的声明；门槛一致不证明图像判断正确，未完成任务不补答案。',
        }


def precheck_for_arm(arm_id, ledger):
    """交接前检查；抛出的中文消息与原检查保持一致，便于失败分类。"""
    spec = ARM_SPECS[arm_id]
    states = ledger.get('field_states')
    if not isinstance(states, dict) or set(states) != set(spec['fields']):
        raise ValueError('交接前停止：核验字段不完整，不补造结论')
    if any(not isinstance(states[f], str) or states[f] not in spec['states'][f] for f in spec['fields']):
        raise ValueError('交接前停止：任务未完成或状态无效，不发送汇总请求')
    expected = screening_for_arm(arm_id, states)
    if expected is None or states.get('screening') != expected:
        raise ValueError('交接前停止：筛查结论与已声明前提矛盾；保留原话，须另行明确核验，不自动改答案')
    return {
        'check_version': VERSION,
        'arm_id': arm_id,
        'input_states_consistent': True,
        'semantic_correctness': None,
        'model_answer_generated': False,
    }


def evaluate_handoff_arm(arm_id, raw, finish_reason, context, ledger):
    """分层评价交接：structure_valid 只到 Schema/格式层，trace_consistent 看轨迹一致。"""
    spec = ARM_SPECS[arm_id]
    out = {
        'version': VERSION,
        'arm_id': arm_id,
        'transport_complete': finish_reason == 'stop',
        'structure_valid': False,
        'trace_consistent': False,
        'hard_issues': [],
        'presentation_warnings': [],
        'semantic_score': None,
        'complete_handoff_pass': None,
        'raw_answer_modified': False,
    }
    if finish_reason != 'stop':
        out['hard_issues'].append('非正常结束，不修补片段')
        return out
    try:
        obj = core.strict_loads(raw)
    except (ValueError, TypeError):
        out['hard_issues'].append('模型正文不是合法且无重复键的JSON')
        return out
    required = {'field_states', 'decision', 'basis', 'task_refs', 'unresolved_items'}
    if not isinstance(obj, dict) or set(obj) != required:
        out['hard_issues'].append('顶层字段无效')
        return out
    if not isinstance(obj['basis'], str) or not obj['basis'].strip():
        out['hard_issues'].append('缺少依据')
    elif len(obj['basis']) > 600:
        out['presentation_warnings'].append('依据超过建议600字符')
    gaps = obj['unresolved_items']
    if not isinstance(gaps, list) or any(not isinstance(g, str) or not g.strip() for g in gaps):
        out['hard_issues'].append('未决项格式无效')
        gaps = []
    elif len(gaps) > 5 or any(len(g) > 120 for g in gaps):
        out['presentation_warnings'].append('未决项超过建议篇幅')
    refs = obj['task_refs']
    if not isinstance(refs, list) or any(not isinstance(t, str) for t in refs):
        out['hard_issues'].append('任务引用格式无效')
    elif len(refs) != len(set(refs)) or set(refs) != set(context['task_ids']):
        out['hard_issues'].append('任务引用重复、不全或未登记')
    out['structure_valid'] = not out['hard_issues']

    states = context['field_states']
    if obj['field_states'] != states:
        out['hard_issues'].append('状态与实际核验记录不一致')
    expected = screening_for_arm(arm_id, states)
    if expected is None or any(states.get(f) is None for f in spec['fields']):
        out['hard_issues'].append('上游任务未完成，不补造结论')
    if obj['decision'] != expected or states.get('screening') != expected:
        out['hard_issues'].append('筛查门槛与声明不一致')
    covered = set()
    for gap in gaps:
        tid, sep, detail = gap.partition(':')
        if not sep or tid not in context['task_ids'] or not detail.strip():
            out['hard_issues'].append('未决项缺少有效任务和缺口')
        else:
            covered.add(tid)
    if not set(context['unresolved_task_ids']).issubset(covered):
        out['hard_issues'].append('未决任务被遗漏')
    out['trace_consistent'] = not out['hard_issues']
    return out


def classify_stop(stop_reason, fatal=False):
    """把停止原因归入五类；只作描述性分类，不改判原结果。"""
    if fatal:
        return 'transport_or_model'
    s = stop_reason or ''
    if '筛查结论与已声明前提矛盾' in s:
        return 'gate_screening_conflict'
    if '任务未完成或状态无效' in s:
        return 'gate_incomplete_or_invalid'
    if any(k in s for k in ('JSON', '正文格式', '格式失败', '字段', '协议', '动作', '任务判据', '核验状态', '未分派',
                            '重复', '退回', '未登记', '引用', '任务单', '分批', '执行者',
                            '任务ID', '缺少', '无效', '不匹配', '超出', '非法', '未覆盖',
                            'retain', '任务引用', '未决项')):
        return 'protocol_or_action'
    if '已达' in s:
        return 'budget'
    return 'other'