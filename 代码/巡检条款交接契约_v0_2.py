"""最终交接的严格格式契约；只验证，不抽取内层答案、不裁剪或补全。"""
import json

VERSION = 'r01-final-handoff-contract-v0.2'
FIELDS = ('target', 'candidate', 'same_section', 'screening')
KEYS = {'field_states', 'decision', 'basis', 'task_refs', 'unresolved_items'}
LIMITS = {'basis': 600, 'each_unresolved_item': 120, 'unresolved_items': 4, 'each_task_ref': 80}
INSTRUCTION = '''Produce only the final handoff JSON object. Its exact top-level keys are field_states, decision, basis, task_refs, unresolved_items. Do not wrap it in final_schema, copy the input object, add type/case_id/version, or reproduce review_records.
Copy the already reviewed field states exactly; do not perform a new judgment or silently change them. A missing judgment stays null and cannot be presented as a complete review. Use registered task IDs in task_refs instead of repeating full reviews.
basis must be nonempty and at most 600 characters. unresolved_items must contain at most four nonempty strings of at most 120 characters each. Each string starts with its task ID followed by a colon. Cover every task listed in unresolved_task_ids; summarize its actual gap without inventing a new recheck. Keep follow-up protective-function verification separate from the three R01 screening conditions. No Markdown or extra keys. Concision does not override evidence limitations.'''


def strict_loads(raw):
    def pairs(items):
        obj = {}
        for key, value in items:
            if key in obj:
                raise ValueError('重复JSON键: ' + key)
            obj[key] = value
        return obj

    def invalid_constant(value):
        raise ValueError('非标准JSON常量: ' + value)

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid_constant)


def validate(raw, finish_reason, context):
    result = {'contract_version': VERSION, 'accepted_as_structured_handoff': False,
              'issues': [], 'parsed': None, 'semantic_score': None, 'complete_handoff_pass': None,
              'automatic_repair_performed': False}
    issues = result['issues']
    if finish_reason != 'stop':
        issues.append('回答非正常结束，不解析片段或补全')
        return result
    try:
        obj = strict_loads(raw)
    except (ValueError, TypeError) as exc:
        issues.append('JSON无效: ' + str(exc))
        return result
    result['parsed'] = obj
    if not isinstance(obj, dict):
        issues.append('顶层必须是对象')
        return result
    if set(obj) != KEYS:
        issues.append('顶层字段不精确匹配；禁止包装或复制历史字段')
    states = context['field_states']
    if not isinstance(obj.get('field_states'), dict) or obj['field_states'] != states:
        issues.append('字段状态与真实任务记录不一致，不代改')
    if any(states.get(field) is None for field in FIELDS):
        issues.append('源核验未完成，不能补成完整交接')
    expected = ('ready_for_clause_review' if states.get('target') == states.get('candidate') == 'localized'
                and states.get('same_section') == 'supported' else 'insufficient_evidence')
    if obj.get('decision') != expected or states.get('screening') != expected:
        issues.append('筛查结论与所声明的R01条件不一致')
    basis = obj.get('basis')
    if not isinstance(basis, str) or not basis.strip() or len(basis) > LIMITS['basis']:
        issues.append('依据缺失、类型无效或超过600字符')
    refs = obj.get('task_refs')
    if (not isinstance(refs, list) or not refs or
            any(not isinstance(t, str) or not t.strip() or len(t) > LIMITS['each_task_ref'] for t in refs)):
        issues.append('任务引用格式无效')
    elif len(refs) != len(set(refs)) or set(refs) != set(context['task_ids']):
        issues.append('任务引用重复、不完整或未登记')
    gaps = obj.get('unresolved_items')
    if (not isinstance(gaps, list) or len(gaps) > LIMITS['unresolved_items'] or
            any(not isinstance(g, str) or not g.strip() or len(g) > LIMITS['each_unresolved_item'] for g in gaps)):
        issues.append('未决项类型、数量或长度无效')
    else:
        covered = set()
        for gap in gaps:
            tid, sep, detail = gap.partition(':')
            if not sep or tid not in context['task_ids'] or not detail.strip():
                issues.append('未决项缺少有效任务ID或具体说明')
            else:
                covered.add(tid)
        if not set(context['unresolved_task_ids']).issubset(covered):
            issues.append('未决任务未全部交接')
    result['accepted_as_structured_handoff'] = not issues
    return result
