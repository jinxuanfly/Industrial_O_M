"""生成三臂提示词与 Schema 冻结快照（不调用 API）。"""
import hashlib
import json
from pathlib import Path

import 扩样机制消融三臂运行器_20261229 as runner
import 巡检机制消融控制_v0_1 as ablate
import 巡检修正版_v0_3 as core

OUT = runner.ROOT / '论文/机制消融三臂提示词与Schema冻结_20261229.json'


def plan_for(arm_id):
    def task(tid, field, criterion, assignee):
        return {'task_id': tid, 'field': field, 'criterion_ids': [criterion],
                'question': '验证' + field, 'assignee': assignee,
                'image_ids': ['visible', 'infrared']}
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


def sha_text(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def main():
    package = runner.build_package()
    cid = package['cases'][0]['id']
    common = runner.load_shared_observations(package)[1][cid]
    snapshots = {}
    for arm_id in runner.ARM_IDS:
        plan = plan_for(arm_id)
        if arm_id == 'C2_minus_gate':
            w = core.CorrectedWorkflow(package, cid, 'roles')
        else:
            w = ablate.ArmWorkflow(package, cid, arm_id)
        planning = w.planning_context()
        planning_instruction = planning['instruction'] + runner.coordinator_instruction_append(arm_id)
        w.set_plan(plan, origin='model_coordinator')
        dispatch = w.prepare_dispatch(plan['batch_plan'][0])
        review_ctx = dispatch['context']
        review_instruction = review_ctx['instruction'] + runner.review_instruction_append(arm_id)
        review_schema = review_ctx['review_schema']
        snapshots[arm_id] = {
            'label': runner.ARM_LABEL[arm_id],
            'planning_instruction': planning_instruction,
            'plan_schema': planning['plan_schema'],
            'criteria': planning['criteria'],
            'review_instruction': review_instruction,
            'review_schema': review_schema,
            'handoff_instruction': runner.HANDOFF_INSTRUCTION,
            'canonical_plan': plan,
            'hashes': {
                'planning_instruction_sha256': sha_text(planning_instruction),
                'plan_schema_sha256': core.digest_object(planning['plan_schema']),
                'criteria_sha256': core.digest_object(planning['criteria']),
                'review_instruction_sha256': sha_text(review_instruction),
                'review_schema_sha256': core.digest_object(review_schema),
                'handoff_instruction_sha256': sha_text(runner.HANDOFF_INSTRUCTION),
            },
        }
    out = {
        'status': 'frozen',
        'created': '2026-12-29',
        'registration_id': 'mechanism-ablation-3arms-v0.1-20261229',
        'note': '提示词与 Schema 全文快照；common_observation 为逐点位运行时注入，不写入本快照。',
        'arms': snapshots,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'out': str(OUT), 'arms': list(snapshots)}, ensure_ascii=False))


if __name__ == '__main__':
    main()