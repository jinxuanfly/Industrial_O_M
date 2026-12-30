"""生成 Sufficiency v0.2 网络恢复02 的独立预登记与冻结记录（不调用 API）。"""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

import 扩样改进版Sufficiency网络恢复02_20261229 as runner

ROOT = runner.ROOT
base = runner.base
SOURCE_PREREG = ROOT / '论文/改进版Sufficiency提示隔离预登记_v0_2_网络恢复01_20261229_冻结.json'
NEW_PREREG = runner.EXPERIMENTS['sufficiency']['prereg']
NEW_RECORD = ROOT / '论文/改进版Sufficiency提示隔离预登记_v0_2_网络恢复02_20261229_冻结记录.md'
RUNNER_FILE = Path(runner.__file__)


def main():
    if NEW_PREREG.exists() or NEW_RECORD.exists():
        raise FileExistsError('网络恢复02冻结材料已存在，不覆盖')
    old = base.read(SOURCE_PREREG)
    new = deepcopy(old)
    new['registration_id'] = runner.EXPERIMENTS['sufficiency']['registration_id']
    new['version'] = 'v0.2-network02'
    new['frozen_at'] = '2026-12-29'
    new['title'] = 'C2+Sufficiency 提示边界隔离版预登记（网络恢复02，仅补11个未完成点位）'
    new['purpose'] = (
        '在已充值的账户上补完 Sufficiency v0.2 网络恢复01 未完成的 11 个点位：'
        'N092（余额中断）以及 N093、N094、N095、N096、N097、N104、N106、N114、N118、N119。'
        '保留首轮预登记、网络恢复01 的 50 点记录和失败记录不动；相同提示词、Schema、样本、判据、模型与预算，'
        '不自动重试；本轮补完后与网络恢复01 的既有结果合并作当前 60 点探索性描述。'
    )
    new['scope']['what_changed'] = (
        '设计同 v0.2 首轮预登记；网络恢复02只把运行范围缩小为 11 个未完成点位，'
        '不改提示词、Schema、判据、状态、Gate、预算规则或传输层。'
    )
    new['scope']['resume_scope'] = {
        'reason': '网络恢复01在 N092 第3次调用收到 HTTP 403 账户余额不足，按无重试规则停止；用户已充值。',
        'target_case_ids': list(runner.TARGET_CASE_IDS),
        'n_target_cases': len(runner.TARGET_CASE_IDS),
        'resume_from_stage': runner.RESUME_FROM,
        'preserved_prior_runs': (
            '网络恢复01 的 49 条非致命点位（37条可用+12条协议停止）保留为既有结果，不重复调用；'
            '仅补 N092（原余额中断，旧记录保留但不计入合并结果）与10个未运行点位。'
        ),
        'excluded_from_rerun': '网络恢复01 中 12 条模型协议/动作失败点位已正常产生模型结果，不重跑、不删点。',
        'network02_scope': '仅运行上述11个点位；每个点位最多6次调用，合计硬上限66次新请求。',
    }
    new['model_and_budget']['planned_runs'] = len(runner.TARGET_CASE_IDS)
    new['model_and_budget']['estimated_calls'] = runner.EXPERIMENTS['sufficiency']['estimated_calls']
    new['model_and_budget']['hard_total_new_call_cap'] = runner.EXPERIMENTS['sufficiency']['max_total_calls']
    new['model_and_budget']['target_case_ids'] = list(runner.TARGET_CASE_IDS)
    new['endpoints']['code_level_main'] = {
        'n': len(runner.TARGET_CASE_IDS),
        'metrics': [
            '11个目标点位的完成数、final_used_for_scoring数、结构/轨迹一致数',
            '12条既有协议失败仍计入整体60点分母，不重跑',
            'Stop categories、各点位调用次数、tokens、返回模型',
            '与网络恢复01的49条非致命点位合并为当前60点描述性汇总',
        ],
        'combined_note': (
            '合并规则在运行前写死：网络恢复01 的49条非致命点位 + 网络恢复02 的11条点位；'
            'N092旧余额中断记录只作失败留痕，不进入合并60点结果。'
        ),
    }
    new['network_recovery_02'] = {
        'parent_registration_id': old.get('registration_id'),
        'parent_stage_note': '保留网络恢复01的50点/187调用记录、冻结预登记与原始响应；不覆盖。',
        'transport_change_only': False,
        'design_change': '无；仅运行范围缩为11个未完成点位。',
        'transport_client': 'curl.exe',
        'connect_timeout_seconds': 15,
        'max_time_seconds': 120,
        'automatic_retries': 0,
        'runner_file': base.rel(RUNNER_FILE),
        'runner_sha256': base.sha(RUNNER_FILE),
    }
    new.setdefault('code', {})['runner'] = {
        'file': base.rel(RUNNER_FILE),
        'sha256': base.sha(RUNNER_FILE),
    }
    new['code']['transport'] = {
        'file': base.rel(RUNNER_FILE),
        'function': 'curl_api_request',
        'sha256': base.sha(RUNNER_FILE),
        'note': '密钥经 stdin 配置传入；单次请求硬超时120秒；无自动重试。',
    }
    new['completion_criteria'] = [
        '11个目标点位全部尝试并保存；无自动重试、无删点、无覆盖旧记录',
        '代码层汇总包含11点结果及与网络恢复01合并后的完整60点描述性汇总',
        '未修改首轮或网络恢复01的冻结文件、预登记与运行结果',
        '不将探索性结果写成独立验证或确认性结论',
    ]
    with NEW_PREREG.open('x', encoding='utf-8') as handle:
        json.dump(new, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
    now = datetime.now(timezone.utc).isoformat()
    text = (
        '# Sufficiency v0.2 网络恢复02冻结记录（2026-12-29）\n\n'
        '- 预登记：`' + base.rel(NEW_PREREG) + '`\n'
        '- 预登记 SHA-256：`' + base.sha(NEW_PREREG) + '`\n'
        '- 冻结时间（UTC）：' + now + '\n'
        '- 目标：仅补 11 个未完成点位：' + '、'.join(runner.TARGET_CASE_IDS) + '。\n'
        '- 保留：首轮预登记/预置目录、网络恢复01 的 50 点记录与失败记录均不改。\n'
        '- 合并口径：网络恢复01 的49条非致命点位 + 网络恢复02 的11条点位；N092 旧余额中断记录不进入合并结果。\n'
        '- 传输：curl.exe，connect-timeout=15s、max-time=120s，无自动重试。\n'
        '- 代码：`' + base.rel(RUNNER_FILE) + '`，SHA-256 `' + base.sha(RUNNER_FILE) + '`。\n'
        '- 下一步：`--prepare` → `--check` → 显式 `--run`。\n'
    )
    with NEW_RECORD.open('x', encoding='utf-8') as handle:
        handle.write(text)
    print(json.dumps({'created': [base.rel(NEW_PREREG), base.rel(NEW_RECORD)],
                      'runner_sha256': base.sha(RUNNER_FILE),
                      'prereg_sha256': base.sha(NEW_PREREG)}, ensure_ascii=False))


if __name__ == '__main__':
    main()