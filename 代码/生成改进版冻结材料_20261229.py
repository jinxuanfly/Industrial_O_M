"""生成改进版两版本的提示词快照、独立预登记与冻结记录（不调用 API）。"""
from datetime import datetime, timezone
import json
from pathlib import Path

import 巡检改进版控制_v0_2 as imp
import 扩样改进版两版本运行器_v0_2_20261229 as runner

ROOT = runner.ROOT
base = runner.base
PROMPT = runner.PROMPT_SNAPSHOT
OUT_SUFF_ACCEPT = ROOT / '论文/改进版Sufficiency提示隔离离线验收_20261229.json'
OUT_C2_ACCEPT = ROOT / '论文/改进版C2_v0_2离线验收_20261229.json'
SUFF_PREREG = runner.EXPERIMENTS['sufficiency']['prereg']
C2_PREREG = runner.EXPERIMENTS['c2_v02']['prereg']
SUFF_RECORD = ROOT / '论文/改进版Sufficiency提示隔离预登记_v0_2_20261229_冻结记录.md'
C2_RECORD = ROOT / '论文/改进版C2_v0_2预登记_v0_2_20261229_冻结记录.md'


def save_new(path, obj):
    if Path(path).exists():
        raise FileExistsError('冻结材料已存在，不覆盖: ' + str(path))
    with Path(path).open('x', encoding='utf-8') as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write('\n')


if PROMPT.exists():
    raise FileExistsError('提示词快照已存在，不覆盖: ' + str(PROMPT))
prompt_obj = imp.prompt_snapshot()
prompt_obj['frozen_at'] = '2026-12-29'
prompt_obj['note'] = '本快照只记录提示词、Schema、判据与任务映射；common_observation为逐点位运行时注入，不写入本快照。'
save_new(PROMPT, prompt_obj)

sample_sha = base.sha(runner.SAMPLE_FILE)
baseline_sha = base.sha(runner.BASELINE_SUMMARY)
source_sha = base.sha(runner.SOURCE_PACKAGE)
prompt_sha = base.sha(PROMPT)
control_sha = base.sha(ROOT / '代码/巡检改进版控制_v0_2.py')
runner_sha = base.sha(ROOT / '代码/扩样改进版两版本运行器_v0_2_20261229.py')
suff_accept_sha = base.sha(OUT_SUFF_ACCEPT)
c2_accept_sha = base.sha(OUT_C2_ACCEPT)

common_refs = {
    'sample_file_sha256': sample_sha,
    'baseline_summary_sha256': baseline_sha,
    'source_package_sha256': source_sha,
    'prompt_snapshot_sha256': prompt_sha,
}


def sample_block(file_sha):
    return {
        'n': 60,
        'file': '实验/Q1候选普查_20261202/扩展准备_20261221/评分主集_60_20261221_冻结.json',
        'file_sha256': file_sha,
        'note': '沿用既有60点语义主集；本轮只做当前点位上的探索性开发测试，不称为独立验证。',
    }


def shared_block():
    return {
        'file': '实验/Q1候选普查_20261202/扩样主实验_v04_20261222/运行结果_恢复04/运行汇总.json',
        'file_sha256': baseline_sha,
        'n': 60,
        'status_ok': 60,
        'reused': True,
        'new_calls': 0,
        'note': '复用已冻结的60份共享观察；它们是模型原始主张，不是参考答案，不计入新版本单点位调用配额。',
    }


def suff_prereg():
    return {
        'status': 'frozen',
        'registration_id': runner.EXPERIMENTS['sufficiency']['registration_id'],
        'version': 'v0.2',
        'frozen_at': '2026-12-29',
        'title': 'C2+Sufficiency 提示边界隔离版预登记（当前60点探索性测试）',
        'language': 'zh-CN',
        'purpose': (
            '保留 v0.1 页面冻结版本、预登记与运行结果不动；在当前60点语义主集上，'
            '只修复 C2+Sufficiency 的核验分派上下文泄漏，探索性测试协议失败是否下降。'
            '本轮不是独立样本验证，不把结果写成“新框架优于 C0/C1”，也不替代30点语义盲评。'
        ),
        'scope': {
            'new_arm': runner.EXPERIMENTS['sufficiency']['arm_id'],
            'what_changed': (
                '仅改核验分派提示：evidence_verifier 只看到本批 target/candidate/same_section 任务、'
                '3项对应判据和明确 task_id；rule_verifier 只看到本批 evidence_sufficiency/screening '
                '任务、2项对应判据和明确 task_id；不再把未分派字段判据或字段名放入核验提示。'
            ),
            'what_unchanged': [
                '字段仍为 target、candidate、same_section、evidence_sufficiency、screening',
                '判据仍为 R01_T、R01_C、R01_S、R01_E、R01_D',
                '状态、筛查推导规则、retain禁止规则、预检Gate、交接Schema均沿用 v0.1 C2_sufficiency',
                '每点位最多6次调用、最多3批、最多4次分派、最多1次退回、自动重试0',
                '复用60份共享观察，不新增共享观察、C0 或 C1 调用',
            ],
            'comparison_reference': (
                'v0.1 C2+Sufficiency 的当前60点结果（final_used_for_scoring=26/60；'
                '34条停止中33条涉及“结果指向未分派任务”）仅作同点位描述性对照，不重判、不修改。'
            ),
            'new_shared_observation_calls': 0,
            'new_c0_c1_calls': 0,
            'automatic_retries': 0,
        },
        **common_refs,
        'sample': sample_block(sample_sha),
        'source_package': {
            'file': '实验/预实验/巡检条款双图对照准备_v0.1/协作闭环开发_v0.1/仅原图与规则.json',
            'file_sha256': source_sha,
            'note': '仅原图与规则包；不含人工参考、作者诊断、旧模型回答或旧评分。',
        },
        'shared_observations': shared_block(),
        'arm': {
            'id': runner.EXPERIMENTS['sufficiency']['arm_id'],
            'label': runner.EXPERIMENTS['sufficiency']['label'],
            'fields': list(imp.ablate.ARM_SPECS['C2_sufficiency']['fields']),
            'states': dict(imp.ablate.ARM_SPECS['C2_sufficiency']['states']),
            'criteria': list(imp.ablate.ARM_SPECS['C2_sufficiency']['criteria'].keys()),
            'dispatch_rule': (
                'evidence_verifier批次只含 target/candidate/same_section 对应任务与 R01_T/C/S；'
                'rule_verifier批次只含 evidence_sufficiency/screening 对应任务与 R01_E/D。'
            ),
            'expected_observation': (
                '原 v0.1 中“结果指向未分派任务”类协议失败应下降；若未下降或新增其他协议失败，'
                '按实际结果报告，不删点、不重跑、不改判据。'
            ),
        },
        'model_and_budget': {
            'model_requested': base.DEFAULT_MODEL,
            'expected_returned_model': runner.EXPECTED_RETURNED,
            'temperature': 0,
            'thinking': {'type': 'disabled'},
            'max_tokens_each_call': 1800,
            'response_format': {'type': 'json_object'},
            'condition_call_limit': 6,
            'max_planned_batches': 3,
            'max_dispatches': 4,
            'max_returns': 1,
            'automatic_retries': 0,
            'planned_runs': 60,
            'estimated_calls': runner.EXPERIMENTS['sufficiency']['estimated_calls'],
            'hard_total_new_call_cap': runner.EXPERIMENTS['sufficiency']['max_total_calls'],
            'shared_observation_calls': 0,
        },
        'prompts_and_schemas': {
            'file': base.rel(PROMPT),
            'file_sha256': prompt_sha,
        },
        'code': {
            'control_module': {
                'file': '代码/巡检改进版控制_v0_2.py',
                'sha256': control_sha,
            },
            'runner': {
                'file': '代码/扩样改进版两版本运行器_v0_2_20261229.py',
                'sha256': runner_sha,
            },
            'offline_acceptance': {
                'file': base.rel(OUT_SUFF_ACCEPT),
                'sha256': suff_accept_sha,
                'new_api_calls': 0,
            },
        },
        'endpoints': {
            'code_level_main': {
                'n': 60,
                'metrics': [
                    '运行完成数、final_used_for_scoring数',
                    'structure_valid与trace_consistent计数',
                    '按类别统计停止原因（protocol_or_action、gate_screening_conflict、gate_incomplete_or_invalid等）',
                    '未分派任务类失败数',
                    '单点位调用次数、输入/输出tokens、返回模型',
                    '与v0.1 C2+Sufficiency的同点位配对描述',
                ],
            },
            'semantic_auxiliary': {
                'status': 'not_started_in_this_round',
                'note': '代码层结果不自动等于语义完整交接通过；语义评分仍按既有30点盲评方案另行开展。',
            },
        },
        'failure_handling': {
            'transport_auth_model_mismatch': '停止当前实验并保留失败记录，不自动重试。',
            'condition_protocol_or_flow_failure': '停止当前点位当前版本，计入分母，不重跑到成功。',
            'failed_outputs': '原样保留；semantic_score保持null。',
        },
        'immutability': {
            'note': '本预登记冻结后，任何修改另存新版本，不覆盖原文件；v0.1冻结文件与结果不得修改。',
            'protected_files': [
                '代码/扩样机制消融三臂运行器_20261229_恢复01.py',
                '代码/巡检机制消融控制_v0_1.py',
                '论文/机制消融三臂预登记_v0_1_20261229_恢复01_冻结.json',
                '实验/Q1候选普查_20261202/机制消融三臂_v0_1_20261229_恢复01/',
            ],
        },
        'completion_criteria': [
            '60条运行全部尝试并保存，失败与停止原因完整',
            '代码层汇总表、失败分类表、调用与token表完成',
            '未修改v0.1冻结文件、结果与评分记录',
            '未自动重试，未把失败点替换或删点',
            '不将探索性结果写成独立验证或确认性结论',
        ],
    }


def c2_prereg():
    return {
        'status': 'frozen',
        'registration_id': runner.EXPERIMENTS['c2_v02']['registration_id'],
        'version': 'v0.2',
        'frozen_at': '2026-12-29',
        'title': 'C2 v0.2（按需核验+结构化未决台账）预登记（当前60点探索性测试）',
        'language': 'zh-CN',
        'purpose': (
            '保留 v0.1 全部冻结版本与结果不动；在当前60点语义主集上探索性测试 C2 v0.2：'
            '以单评审首轮交接为默认，仅对未达到筛查状态的三个对象字段按需核验一次，'
            '显式记录限制项并让最终交接逐条复制未决台账，同时保留筛查Gate。'
            '本轮是探索性开发测试，不是独立验证，不把结果写成确认性优于 C0/C1。'
        ),
        'scope': {
            'new_arm': runner.EXPERIMENTS['c2_v02']['arm_id'],
            'design': {
                'fields': list(imp.C2V02_FIELDS),
                'task_ids': dict(imp.TASK_IDS),
                'triage': (
                    '首轮单评审直接输出最终格式交接（5字段），basis与unresolved_items必须显式写出'
                    '防护功能未证实（如适用）以及任何覆盖、同步、遮挡或跨视图限制。'
                ),
                'escalation_rule': (
                    '仅当 target/candidate/same_section 中至少一项未达到 localized/localized/supported 时，'
                    '把这些非就绪字段交给 evidence_verifier 核验一次；protective_function 不触发核验，'
                    'screening 不单独核验。'
                ),
                'verification': (
                    '核验输出为 reviews，每项含 task_id、state、basis、citations、limitations；'
                    'state未达筛查状态时 limitations必须非空。核验只覆盖被分派字段。'
                ),
                'handoff': (
                    '若无需核验，首轮交接直接作为最终交接（1次调用）；若升级，则核验后另做一次'
                    '最终交接（最多3次调用），最终输出必须逐字复制required_unresolved_items。'
                ),
                'gate': 'screening仍只由target、candidate、same_section三个条件推导；protective_function不是门槛；门控冲突为硬失败。',
            },
            'why_change': (
                'v0.1 C2 的16条语义第5项失败与核验已写出限制但台账只按状态收集有关；'
                '此外旧C2流程固定多次分派且协议面较宽。本版针对这两点改为按需核验和显式限制台账。'
            ),
            'comparison_reference': (
                'v0.1 三臂与 C0/C1/C2 原冻结结果仅作同点位描述性对照；本轮不重判旧结果，'
                '不因探索性结果修改原验证结论。'
            ),
            'new_shared_observation_calls': 0,
            'new_c0_c1_calls': 0,
            'automatic_retries': 0,
        },
        **common_refs,
        'sample': sample_block(sample_sha),
        'source_package': {
            'file': '实验/预实验/巡检条款双图对照准备_v0.1/协作闭环开发_v0.1/仅原图与规则.json',
            'file_sha256': source_sha,
            'note': '仅原图与规则包；不含人工参考、作者诊断、旧模型回答或旧评分。',
        },
        'shared_observations': shared_block(),
        'arm': {
            'id': runner.EXPERIMENTS['c2_v02']['arm_id'],
            'label': runner.EXPERIMENTS['c2_v02']['label'],
            'fields': list(imp.C2V02_FIELDS),
            'states': dict(imp.C2V02_STATES),
            'criteria': list(imp.C2V02_CRITERIA.keys()),
            'task_ids': dict(imp.TASK_IDS),
            'task_refs': list(imp.TASK_REFS),
            'screening_rule': (
                '仅当target=localized、candidate=localized、same_section=supported时'
                'screening=ready_for_clause_review；否则screening=insufficient_evidence；'
                'protective_function不参与此门控。'
            ),
            'expected_observation': (
                '代码层：检查首轮结构有效率、直接/升级路由、Gate一致性、最终交接是否复制全部必需未决项；'
                '若升级核验改变状态，最终字段必须与更新后台账一致。'
                '语义层：本轮不自动评分，30点盲评另行开展。'
            ),
        },
        'model_and_budget': {
            'model_requested': base.DEFAULT_MODEL,
            'expected_returned_model': runner.EXPECTED_RETURNED,
            'temperature': 0,
            'thinking': {'type': 'disabled'},
            'max_tokens_each_call': 1800,
            'response_format': {'type': 'json_object'},
            'condition_call_limit': 3,
            'max_planned_batches': 1,
            'max_dispatches': 1,
            'max_returns': 0,
            'automatic_retries': 0,
            'planned_runs': 60,
            'estimated_calls': runner.EXPERIMENTS['c2_v02']['estimated_calls'],
            'hard_total_new_call_cap': runner.EXPERIMENTS['c2_v02']['max_total_calls'],
            'shared_observation_calls': 0,
            'planned_structure': '首轮1次；仅非就绪核心字段升级核验1次；升级后最终交接1次；上限3次。',
        },
        'prompts_and_schemas': {
            'file': base.rel(PROMPT),
            'file_sha256': prompt_sha,
        },
        'code': {
            'control_module': {
                'file': '代码/巡检改进版控制_v0_2.py',
                'sha256': control_sha,
            },
            'runner': {
                'file': '代码/扩样改进版两版本运行器_v0_2_20261229.py',
                'sha256': runner_sha,
            },
            'offline_acceptance': {
                'file': base.rel(OUT_C2_ACCEPT),
                'sha256': c2_accept_sha,
                'new_api_calls': 0,
            },
        },
        'endpoints': {
            'code_level_main': {
                'n': 60,
                'metrics': [
                    '完成运行数、final_used_for_scoring数、strict_clean数',
                    '直接完成/升级核验/停止的路线计数',
                    'structure_valid、trace_consistent、gate_consistent计数',
                    '未决台账必需项是否逐字复制、防护功能项是否入账',
                    '停止原因分类与失败环节',
                    '单点位调用次数、输入/输出tokens、返回模型',
                    '与v0.1 C2/LedgerExit及C0/C1同点位描述性对照（仅代码层）',
                ],
            },
            'semantic_auxiliary': {
                'status': 'not_started_in_this_round',
                'note': '代码层结构不等于语义完整交接通过；语义评分另行按盲评方案开展。',
            },
        },
        'failure_handling': {
            'transport_auth_model_mismatch': '停止当前实验并保留失败记录，不自动重试。',
            'condition_protocol_or_flow_failure': '停止当前点位当前版本，计入分母，不重跑到成功。',
            'gate_mismatch': '不自动改正模型状态或筛查结论；原话保留并记为硬失败。',
            'failed_outputs': '原样保留；semantic_score保持null。',
        },
        'immutability': {
            'note': '本预登记冻结后，任何修改另存新版本，不覆盖原文件；v0.1冻结文件与结果不得修改。',
            'protected_files': [
                '代码/扩样机制消融三臂运行器_20261229_恢复01.py',
                '代码/巡检机制消融控制_v0_1.py',
                '论文/机制消融三臂预登记_v0_1_20261229_恢复01_冻结.json',
                '实验/Q1候选普查_20261202/机制消融三臂_v0_1_20261229_恢复01/',
            ],
        },
        'completion_criteria': [
            '60条运行全部尝试并保存，失败与停止原因完整',
            '代码层路线、结构、Gate与未决台账汇总完成',
            '未修改v0.1冻结文件、结果与评分记录',
            '未自动重试，未把失败点替换或删点',
            '不将探索性结果写成独立验证或确认性结论',
        ],
    }


save_new(SUFF_PREREG, suff_prereg())
save_new(C2_PREREG, c2_prereg())

now = datetime.now(timezone.utc).isoformat()
for path, prereg_path, label in (
        (SUFF_RECORD, SUFF_PREREG, 'C2+Sufficiency 提示边界隔离版'),
        (C2_RECORD, C2_PREREG, 'C2 v0.2（按需核验+结构化未决台账）')):
    text = (
        '# ' + label + '冻结记录（2026-12-29）\n\n'
        '- 预登记：`' + base.rel(prereg_path) + '`\n'
        '- 预登记 SHA-256：`' + base.sha(prereg_path) + '`\n'
        '- 冻结时间（UTC）：' + now + '\n'
        '- 状态：frozen；保留 v0.1 冻结版本、预登记与运行结果不动。\n'
        '- 本轮范围：当前 60 点语义主集上的探索性测试；不称为独立验证或确认性结论。\n'
        '- 提示词与 Schema 快照：`' + base.rel(PROMPT) + '`，SHA-256 `' + prompt_sha + '`。\n'
        '- 代码：控制模块 `' + control_sha + '`，运行器 `' + runner_sha + '`。\n'
        '- 下一步：先执行 `--prepare` 与 `--check`，再按预登记显式 `--run`；不自动重试。\n'
    )
    with Path(path).open('x', encoding='utf-8') as handle:
        handle.write(text)

print(json.dumps({
    'created': [base.rel(PROMPT), base.rel(SUFF_PREREG), base.rel(C2_PREREG),
                base.rel(SUFF_RECORD), base.rel(C2_RECORD)],
    'prompt_sha256': prompt_sha,
    'control_sha256': control_sha,
    'runner_sha256': runner_sha,
}, ensure_ascii=False))