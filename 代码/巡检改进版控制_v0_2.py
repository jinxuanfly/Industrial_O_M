"""改进版控制模块 v0.2（仅新增版本，不修改 v0.1 冻结实现）。

包含两个彼此独立的改进实验：
1. C2_sufficiency_v0_2：保持 v0.1 C2+Sufficiency 的字段、判据和检查不变，
   只修复核验分派时把未分派任务判据/说明带入上下文的问题。
2. C2_v0_2：按需核验 + 结构化未决台账（保留 Gate 与 LedgerExit）：
   - 首轮由单一评审直接形成交接字段，并明确列出台账缺口；
   - 仅当 target/candidate/same_section 中至少一项未达到筛查状态时，
     才把对应字段交给 evidence_verifier 核验一次；
   - 核验结果必须显式列出 limitations；更新后的台账进入最终交接；
   - 最终交接必须逐字复制所有 required_unresolved_items，且保留筛查门控。
本模块不连接 API、不自动重试、不修改模型原始回答。
"""
from __future__ import annotations

from copy import deepcopy
import json

import 巡检修正版_v0_3 as core
import 巡检机制消融控制_v0_1 as ablate
import 巡检条款协作控制 as legacy
import 巡检条款协作开发运行 as old

VERSION = 'inspection-improved-versions-control-v0.2-20261229'
SUFF_ARM = 'C2_sufficiency_v0_2'
SUFF_LABEL = 'C2+Sufficiency-v0.2（提示隔离）'
C2V02_ARM = 'C2_v0_2'
C2V02_LABEL = 'C2 v0.2（按需核验+未决台账）'

C2V02_FIELDS = ('target', 'candidate', 'same_section', 'protective_function', 'screening')
TASK_IDS = {
    'target': 'review_target',
    'candidate': 'review_candidate',
    'same_section': 'review_same_section',
    'protective_function': 'review_protective_function',
    'screening': 'review_screening',
}
TASK_REF_TO_FIELD = {v: k for k, v in TASK_IDS.items()}
TASK_REFS = tuple(TASK_IDS[f] for f in C2V02_FIELDS)
C2V02_STATES = {
    'target': ('localized', 'uncertain', 'not_visible'),
    'candidate': ('localized', 'uncertain', 'not_visible'),
    'same_section': ('supported', 'uncertain'),
    'protective_function': ('established', 'unverified'),
    'screening': ('ready_for_clause_review', 'insufficient_evidence'),
}
C2V02_CRITERIA = {
    'R01_T': deepcopy(legacy.CRITERIA['R01_T']),
    'R01_C': deepcopy(legacy.CRITERIA['R01_C']),
    'R01_S': deepcopy(legacy.CRITERIA['R01_S']),
    'R01_P': deepcopy(ablate.EXTRA_CRITERIA['R01_P']),
    'R01_D': deepcopy(legacy.CRITERIA['R01_D']),
}
CRITERION_FOR_FIELD = {spec['field']: cid for cid, spec in C2V02_CRITERIA.items()}
CORE_FIELDS = ('target', 'candidate', 'same_section')
READY_CORE_VALUES = {'target': 'localized', 'candidate': 'localized', 'same_section': 'supported'}
NONREADY_STATES = {
    'target': ('uncertain', 'not_visible'),
    'candidate': ('uncertain', 'not_visible'),
    'same_section': ('uncertain',),
}
QUESTIONS = {
    'target': 'Locate a belt or an idler and identify any material localization gap.',
    'candidate': 'Locate a visible candidate railing or mesh and identify any material coverage gap.',
    'same_section': 'Assess the same visible equipment section using physical landmarks and coverage limitations.',
    'protective_function': 'Assess whether protective function is established; unverified is not a screening failure.',
    'screening': 'Apply the historical R01 gate to target, candidate and same_section only.',
}
HANDOFF_SCHEMA = {
    'field_states': {f: '|'.join(C2V02_STATES[f]) for f in C2V02_FIELDS},
    'decision': 'ready_for_clause_review|insufficient_evidence',
    'basis': 'specific visual and rule basis, including material limitations',
    'task_refs': list(TASK_REFS),
    'unresolved_items': ['<task_id>: <material gap>; next check: <specific next step or none within supplied images>'],
}
REVIEW_SCHEMA_V02 = {
    'reviews': [{
        'task_id': 'one of the assigned task IDs',
        'state': 'permitted state for that task field',
        'basis': 'specific visual basis or gap',
        'citations': [{'image_id': 'visible|infrared', 'location': 'specific location or coverage limitation'}],
        'limitations': ['material gap; next check: specific next step (empty list only if none)'],
    }]
}

C2V02_INITIAL_INSTRUCTION = (
    'Act as the triage reviewer. Inspect both original images and the existing common observation, '
    'then return exactly one final-format handoff JSON object with top-level keys field_states, decision, '
    'basis, task_refs, unresolved_items. field_states must contain exactly target, candidate, same_section, '
    'protective_function and screening with the permitted enum values. Use task IDs exactly: '
    'review_target, review_candidate, review_same_section, review_protective_function, review_screening; '
    'task_refs must list all five IDs. protective_function is not a screening gate: keep it unverified '
    'unless the supplied images actually establish it. screening must equal ready_for_clause_review only '
    'when target=localized, candidate=localized and same_section=supported; otherwise it must equal '
    'insufficient_evidence. Gate mismatch is a hard failure. unresolved_items must be a list of strings; '
    'every string starts with one exact task ID and a colon, followed by a concrete gap and next check. '
    'If protective_function is unverified, include an item starting review_protective_function:. '
    'If target, candidate or same_section is not in its ready state, include an item for that task. '
    'Also record every material coverage, synchronization, occlusion or cross-view limitation in '
    'unresolved_items, even when a field remains localized or supported; do not leave the list empty when '
    'such a limitation exists. If all three core screening states are ready, no further verification is '
    'needed and this handoff is final; otherwise only the non-ready core fields will be rechecked once '
    'before a final handoff. Do not invent observations or claim unperformed checks.'
)

C2V02_VERIFICATION_INSTRUCTION = (
    'Act as evidence_verifier. Review ONLY the assigned task IDs listed in this context and return '
    'exactly one JSON object with a single top-level key reviews. Each review must have exactly task_id, '
    'state, basis, citations and limitations. Use only exact assigned task IDs; do not return any other '
    'task ID or field. state must be a permitted state for that field. basis must state '
    'specific visual support or the material gap. citations must be a nonempty list of {image_id, location} '
    'using only visible or infrared. limitations must be a list of strings; every material coverage, '
    'synchronization, occlusion or uncertainty limitation must be written as a separate string in the form '
    '"<gap>; next check: <specific next step>". If the resulting state is uncertain or not_visible, '
    'limitations must be nonempty. An empty limitations list is allowed only when there is no material '
    'limitation. Do not output actions, retry requests or extra fields.'
)

C2V02_FINAL_INSTRUCTION = (
    'Return only the final handoff JSON with exact top-level keys field_states, decision, basis, task_refs, '
    'unresolved_items. Copy field_states exactly from the supplied ledger; do not newly judge or change a '
    'state. decision and field_states.screening must equal screening_expected. task_refs must list exactly '
    'review_target, review_candidate, review_same_section, review_protective_function, review_screening. '
    'unresolved_items must contain every string in required_unresolved_items verbatim; you may add another '
    'valid gap string but must not omit or paraphrase a required string. Every unresolved string starts with '
    'an exact task ID and colon and gives a concrete gap and next check. Do not echo input or wrap the output.'
)

SUFF_PLANNING_APPEND = (
    ' Return exactly a top-level tasks array and batch_plan array with no wrapper or input echo. '
    'Use exact enum values. Tasks must cover target, candidate, same_section, evidence_sufficiency '
    'and screening exactly once. Assign target/candidate/same_section to evidence_verifier and '
    'evidence_sufficiency/screening to rule_verifier. Put evidence_sufficiency and screening together '
    'in the last batch; do not include evidence_verifier tasks in that batch.'
)


def _fmt_ids(task_ids):
    return ', '.join(task_ids)


def sufficiency_dispatch_instruction(task_ids, fields):
    """只提及本批次任务和字段，避免把未分派任务泄漏进核验上下文。"""
    ids = _fmt_ids(task_ids)
    if set(fields).issubset({'target', 'candidate', 'same_section'}):
        return (
            'Review ONLY the assigned task IDs: ' + ids + '. Their fields are: ' +
            ', '.join(fields) + '. Return exactly one JSON object with a single top-level key reviews. '
            'Each review must have exact task_id, action, state, basis, citations and recheck_question. '
            'task_id must be one of the assigned IDs above and must appear exactly once. '
            'action is retain, qualify, return or hold. For retain or qualify, state must be a permitted '
            'state for that field; retain must keep the exact state shown in common_observation for that '
            'field. For return or hold, state must be null; return requires a concrete recheck_question, '
            'while every non-return action requires recheck_question null. basis is required. citations '
            'must be a nonempty list of {image_id, location} using only delivered images. Do not return '
            'any task ID or field other than those assigned above. Report material gaps '
            'in basis; do not invent observations or unperformed checks.'
        )
    return (
        'Review ONLY the assigned task IDs: ' + ids + '. Their fields are: ' +
        ', '.join(fields) + '. Return exactly one JSON object with a single top-level key reviews. '
        'Each review must have exact task_id, action, state, basis, citations and recheck_question. '
        'task_id must be one of the assigned IDs above and must appear exactly once. '
        'action is retain, qualify, return or hold. evidence_sufficiency has no prior common source, '
        'so retain is forbidden for it; use qualify, hold or return. For retain or qualify, state must '
        'be a permitted state for that field. screening must equal ready_for_clause_review only when '
        'all three object conditions in R01_D are ready and evidence_sufficiency is sufficient; '
        'otherwise screening must be insufficient_evidence. For return or hold, state must be null; '
        'return requires a concrete recheck_question, while every non-return action requires '
        'recheck_question null. basis is required. citations must be a nonempty list of '
        '{image_id, location} using only delivered images. Do not return any task ID or field '
        'other than those assigned above. Report material gaps in basis; do not invent '
        'observations or unperformed checks.'
    )


class SufficiencyIsolatedWorkflow(ablate.ArmWorkflow):
    """v0.1 Sufficiency 工作流的提示隔离版本；判据、状态与检查完全沿用 v0.1。"""

    def __init__(self, package, case_id):
        super().__init__(package, case_id, 'C2_sufficiency')
        self.experiment_arm_id = SUFF_ARM

    def planning_context(self):
        context = super().planning_context()
        context['version'] = VERSION
        context['arm_id'] = SUFF_ARM
        context['arm_label'] = SUFF_LABEL
        context['instruction'] += SUFF_PLANNING_APPEND
        return context

    def prepare_dispatch(self, task_ids):
        dispatch = super().prepare_dispatch(task_ids)
        context = dispatch['context']
        fields = []
        for tid in task_ids:
            field = self.tasks[tid]['spec']['field']
            if field not in fields:
                fields.append(field)
        context['arm_id'] = SUFF_ARM
        context['arm_label'] = SUFF_LABEL
        context['directed_task_ids'] = list(task_ids)
        context['directed_fields'] = list(fields)
        context['criteria'] = {
            cid: deepcopy(spec) for cid, spec in self.arm['criteria'].items()
            if spec['field'] in fields
        }
        context['instruction'] = sufficiency_dispatch_instruction(list(task_ids), fields)
        dispatch['context_sha256'] = core.digest_object(context)
        self.dispatches[dispatch['dispatch_id']]['context_sha256'] = dispatch['context_sha256']
        return dispatch

    def handoff_ledger(self):
        ledger = super().handoff_ledger()
        ledger['arm_id'] = SUFF_ARM
        ledger['arm_label'] = SUFF_LABEL
        return ledger


def common_context_v02(common):
    """在旧共同观察上下文中补入 protective_function 原话引用。"""
    ctx = old.common_context(common)
    obj = common['parsed']
    pf = obj.get('protective_function')
    if not isinstance(pf, dict) or pf.get('state') not in ('established', 'unverified'):
        raise ValueError('共享观察缺少有效protective_function状态')
    ctx['claim_refs']['protective_function'] = {
        'source_answer_pointer': '/protective_function/state',
        'literal_value': pf['state'],
    }
    return ctx


def filter_common_context(common_ctx, fields):
    """只保留指定字段的共同观察内容，防止核验上下文泄露未分派字段。"""
    fields = list(fields)
    return {
        'record_id': common_ctx['record_id'],
        'source_response_sha256': common_ctx['source_response_sha256'],
        'returned_model': common_ctx['returned_model'],
        'model_claims': {f: deepcopy(common_ctx['model_claims'][f])
                         for f in fields if f in common_ctx['model_claims']},
        'claim_refs': {f: deepcopy(common_ctx['claim_refs'][f])
                       for f in fields if f in common_ctx['claim_refs']},
        'trust': common_ctx['trust'],
    }


def task_spec_v02(field):
    if field not in C2V02_FIELDS:
        raise ValueError('未知字段: ' + str(field))
    return {
        'task_id': TASK_IDS[field],
        'field': field,
        'criterion_ids': [CRITERION_FOR_FIELD[field]],
        'question': QUESTIONS[field],
        'assignee': 'rule_verifier' if field == 'screening' else 'evidence_verifier',
        'image_ids': ['visible', 'infrared'],
    }


def screening_v02(states):
    if not isinstance(states, dict):
        return None
    if any(states.get(f) is None for f in CORE_FIELDS):
        return None
    ready = all(states.get(f) == READY_CORE_VALUES[f] for f in CORE_FIELDS)
    return 'ready_for_clause_review' if ready else 'insufficient_evidence'


def needs_verification_fields(states):
    if not isinstance(states, dict):
        raise ValueError('字段状态不是对象')
    return [f for f in CORE_FIELDS if states.get(f) != READY_CORE_VALUES[f]]


def initial_context_v02(case_id, rule_card, common_ctx):
    return {
        'case_id': case_id,
        'version': VERSION,
        'arm_id': C2V02_ARM,
        'arm_label': C2V02_LABEL,
        'historical_rule': rule_card,
        'criteria': deepcopy(C2V02_CRITERIA),
        'common_observation': deepcopy(common_ctx),
        'handoff_schema': deepcopy(HANDOFF_SCHEMA),
        'expected_task_refs': list(TASK_REFS),
        'instruction': C2V02_INITIAL_INSTRUCTION,
    }


def verification_context_v02(case_id, rule_card, common_ctx, fields):
    fields = list(fields)
    if not fields or any(f not in CORE_FIELDS for f in fields):
        raise ValueError('仅非就绪的三个筛查对象字段允许按需核验')
    specs = [task_spec_v02(f) for f in fields]
    task_ids = [t['task_id'] for t in specs]
    return {
        'case_id': case_id,
        'version': VERSION,
        'arm_id': C2V02_ARM,
        'arm_label': C2V02_LABEL,
        'historical_rule': rule_card,
        'tasks': specs,
        'criteria': {cid: deepcopy(spec) for cid, spec in C2V02_CRITERIA.items()
                     if spec['field'] in fields},
        'common_observation': filter_common_context(common_ctx, fields),
        'review_schema': deepcopy(REVIEW_SCHEMA_V02),
        'expected_task_ids': task_ids,
        'instruction': C2V02_VERIFICATION_INSTRUCTION,
    }


def validate_v02_verification(raw, finish_reason, fields, images):
    out = {'protocol_valid': False, 'issues': [], 'parsed': None,
           'semantic_score': None, 'raw_answer_modified': False}
    if finish_reason != 'stop':
        out['issues'].append('核验非正常结束，不修补片段')
        return out
    try:
        obj = core.strict_loads(raw)
    except (ValueError, TypeError):
        out['issues'].append('核验正文不是合法且无重复键的JSON')
        return out
    if not isinstance(obj, dict) or set(obj) != {'reviews'}:
        out['issues'].append('核验顶层字段无效')
        return out
    reviews = obj.get('reviews')
    if not isinstance(reviews, list) or not reviews:
        out['issues'].append('缺少reviews核验结果')
        return out
    expected = {TASK_IDS[f]: f for f in fields}
    allowed_images = {im['image_id'] for im in images}
    seen = []
    required_keys = {'task_id', 'state', 'basis', 'citations', 'limitations'}
    for item in reviews:
        if not isinstance(item, dict):
            out['issues'].append('核验结果不是对象')
            continue
        if set(item) != required_keys:
            out['issues'].append('核验结果字段不符合Schema')
            continue
        tid = item.get('task_id')
        if not isinstance(tid, str) or tid not in expected:
            out['issues'].append('结果指向未分派任务')
            continue
        seen.append(tid)
        field = expected[tid]
        state = item.get('state')
        if not isinstance(state, str) or state not in C2V02_STATES[field]:
            out['issues'].append('核验状态与任务字段不符')
        if not legacy.text(item.get('basis')):
            out['issues'].append('缺少核验理由')
        citations = item.get('citations')
        if not isinstance(citations, list) or not citations:
            out['issues'].append('缺少原图位置或视野限制引用')
        else:
            for citation in citations:
                if (not isinstance(citation, dict) or not isinstance(citation.get('image_id'), str) or
                        citation['image_id'] not in allowed_images or
                        not legacy.text(citation.get('location'))):
                    out['issues'].append('引用未供图或缺少具体位置')
        limitations = item.get('limitations')
        if not isinstance(limitations, list) or any(not isinstance(x, str) or not x.strip() for x in limitations):
            out['issues'].append('limitations格式无效')
        elif isinstance(state, str) and field in NONREADY_STATES and state in NONREADY_STATES[field] and not limitations:
            out['issues'].append('未达筛查状态但未记录限制项')
    if len(seen) != len(set(seen)) or set(seen) != set(expected):
        out['issues'].append('分派任务未全部回应或重复回应')
    out['protocol_valid'] = not out['issues']
    if out['protocol_valid']:
        out['parsed'] = obj
    return out


def evaluate_v02_handoff(raw, finish_reason, *, expected_states=None, required_unresolved_items=None):
    """分层评价：structure_valid 只到Schema；trace_consistent 看状态、门控与未决台账。"""
    out = {
        'version': VERSION,
        'arm_id': C2V02_ARM,
        'transport_complete': finish_reason == 'stop',
        'structure_valid': False,
        'trace_consistent': False,
        'gate_consistent': None,
        'unresolved_task_ids': [],
        'presentation_warnings': [],
        'hard_issues': [],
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
    states = obj['field_states']
    states_ok = True
    if not isinstance(states, dict) or set(states) != set(C2V02_FIELDS):
        out['hard_issues'].append('字段状态集合无效')
        states_ok = False
    else:
        for field in C2V02_FIELDS:
            if not isinstance(states.get(field), str) or states[field] not in C2V02_STATES[field]:
                out['hard_issues'].append('字段状态无效: ' + field)
                states_ok = False
    if obj['decision'] not in C2V02_STATES['screening']:
        out['hard_issues'].append('筛查状态无效')
    if not isinstance(obj['basis'], str) or not obj['basis'].strip():
        out['hard_issues'].append('缺少依据')
    elif len(obj['basis']) > 1200:
        out['presentation_warnings'].append('依据超过建议1200字符')
    gaps = obj['unresolved_items']
    if not isinstance(gaps, list) or any(not isinstance(g, str) or not g.strip() for g in gaps):
        out['hard_issues'].append('未决项格式无效')
        gaps = []
    elif len(gaps) > 8 or any(len(g) > 260 for g in gaps):
        out['presentation_warnings'].append('未决项超过建议篇幅')
    refs = obj['task_refs']
    if (not isinstance(refs, list) or any(not isinstance(t, str) for t in refs) or
            len(refs) != len(set(refs)) or set(refs) != set(TASK_REFS)):
        out['hard_issues'].append('任务引用重复、不全或未登记')
    out['structure_valid'] = not out['hard_issues']

    covered = set()
    for gap in gaps:
        tid, sep, detail = gap.partition(':')
        if not sep or tid not in TASK_REF_TO_FIELD or not detail.strip():
            out['hard_issues'].append('未决项缺少有效任务前缀和缺口说明')
        else:
            covered.add(tid)
    out['unresolved_task_ids'] = sorted(covered)

    if expected_states is not None:
        if not isinstance(expected_states, dict) or obj['field_states'] != expected_states:
            out['hard_issues'].append('状态与实际核验记录不一致')
    states_for_gate = obj['field_states'] if isinstance(obj['field_states'], dict) else {}
    expected = screening_v02(states_for_gate) if states_ok else None
    gate_ok = False
    if expected is None or not states_ok:
        out['hard_issues'].append('上游任务未完成，不补造结论')
    elif obj['decision'] != expected or states_for_gate.get('screening') != expected:
        out['hard_issues'].append('筛查门槛与声明不一致')
    else:
        gate_ok = True
    out['gate_consistent'] = gate_ok

    if states_ok:
        if states_for_gate.get('protective_function') == 'unverified':
            if TASK_IDS['protective_function'] not in covered:
                out['hard_issues'].append('防护功能未证实但未进入未决台账')
        for field in needs_verification_fields(states_for_gate):
            if TASK_IDS[field] not in covered:
                out['hard_issues'].append('未完成或不确定字段未进入未决台账: ' + field)

    if required_unresolved_items is not None:
        gap_list = gaps if isinstance(gaps, list) else []
        missing = [g for g in required_unresolved_items if g not in gap_list]
        if missing:
            out['hard_issues'].append('未决台账被遗漏: ' + '; '.join(missing[:3]))
    out['trace_consistent'] = not out['hard_issues']
    return out


def ledger_from_initial(initial_obj):
    states = deepcopy(initial_obj['field_states'])
    gaps = []
    for gap in initial_obj['unresolved_items']:
        if gap not in gaps:
            gaps.append(gap)
    expected = screening_v02(states)
    return {
        'derived_by_program': True,
        'is_model_handoff': False,
        'field_states': states,
        'screening_expected_from_reported_states': expected,
        'required_unresolved_items': gaps,
        'semantic_score': None,
        'complete_handoff_pass': None,
        'note': '台账来自模型首轮交接原话；程序只汇总，不补造判断。',
    }


def update_ledger_after_verification(initial_ledger, verification_obj, fields):
    states = deepcopy(initial_ledger['field_states'])
    escalated_ids = {TASK_IDS[f] for f in fields}
    required = [g for g in initial_ledger['required_unresolved_items']
                if g.partition(':')[0] not in escalated_ids]
    for review in verification_obj['reviews']:
        tid = review['task_id']
        field = TASK_REF_TO_FIELD[tid]
        states[field] = review['state']
        for limitation in review['limitations']:
            item = tid + ': ' + limitation.strip()
            if item not in required:
                required.append(item)
    expected = screening_v02(states)
    states['screening'] = expected
    # 若首轮已写入的未决项未被重新核验覆盖，继续保留；最终交接必须逐字复制。
    return {
        'derived_by_program': True,
        'is_model_handoff': False,
        'field_states': states,
        'screening_expected_from_reported_states': expected,
        'required_unresolved_items': required,
        'semantic_score': None,
        'complete_handoff_pass': None,
        'note': '程序按核验结果更新状态并合并未决台账；不修改模型原始回答。',
    }


def final_context_v02(case_id, rule_card, ledger, verification_reviews=None):
    return {
        'case_id': case_id,
        'version': VERSION,
        'arm_id': C2V02_ARM,
        'arm_label': C2V02_LABEL,
        'historical_rule': rule_card,
        'field_states': deepcopy(ledger['field_states']),
        'screening_expected': ledger['screening_expected_from_reported_states'],
        'task_ids': list(TASK_REFS),
        'required_unresolved_items': deepcopy(ledger['required_unresolved_items']),
        'verification_reviews': deepcopy(verification_reviews or []),
        'handoff_schema': deepcopy(HANDOFF_SCHEMA),
        'instruction': C2V02_FINAL_INSTRUCTION,
    }


def prompt_snapshot():
    """冻结提示词与Schema快照的可序列化内容。"""
    return {
        'version': VERSION,
        'sufficiency_v0_2': {
            'arm_id': SUFF_ARM,
            'label': SUFF_LABEL,
            'criteria': deepcopy(ablate.ARM_SPECS['C2_sufficiency']['criteria']),
            'fields': list(ablate.ARM_SPECS['C2_sufficiency']['fields']),
            'states': deepcopy(ablate.ARM_SPECS['C2_sufficiency']['states']),
            'planning_append': SUFF_PLANNING_APPEND,
            'dispatch_instruction_evidence_fields': sufficiency_dispatch_instruction(
                ['t_target', 't_candidate', 't_same'], ['target', 'candidate', 'same_section']),
            'dispatch_instruction_rule_fields': sufficiency_dispatch_instruction(
                ['t_suff', 't_screen'], ['evidence_sufficiency', 'screening']),
            'plan_schema': ablate.plan_schema_for_arm('C2_sufficiency'),
            'review_schema': deepcopy(legacy.REVIEW_SCHEMA),
        },
        'c2_v0_2': {
            'arm_id': C2V02_ARM,
            'label': C2V02_LABEL,
            'fields': list(C2V02_FIELDS),
            'states': deepcopy(C2V02_STATES),
            'criteria': deepcopy(C2V02_CRITERIA),
            'task_ids': deepcopy(TASK_IDS),
            'task_refs': list(TASK_REFS),
            'handoff_schema': deepcopy(HANDOFF_SCHEMA),
            'review_schema': deepcopy(REVIEW_SCHEMA_V02),
            'initial_instruction': C2V02_INITIAL_INSTRUCTION,
            'verification_instruction': C2V02_VERIFICATION_INSTRUCTION,
            'final_instruction': C2V02_FINAL_INSTRUCTION,
            'escalation_rule': '仅 target/candidate/same_section 中未达到 localized/localized/supported 的字段进入一次核验；protective_function 不触发核验；screening 不单独核验。',
        },
    }