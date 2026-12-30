"""生成网络恢复01的两份独立预登记与冻结记录（不调用 API）。"""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

import 扩样改进版两版本运行器_v0_2_网络恢复01_20261229 as runner

ROOT = runner.ROOT
base = runner.base
ORIG = {
    'sufficiency': ROOT / '论文/改进版Sufficiency提示隔离预登记_v0_2_20261229_冻结.json',
    'c2_v02': ROOT / '论文/改进版C2_v0_2预登记_v0_2_20261229_冻结.json',
}
RECORD = {
    'sufficiency': ROOT / '论文/改进版Sufficiency提示隔离预登记_v0_2_网络恢复01_20261229_冻结记录.md',
    'c2_v02': ROOT / '论文/改进版C2_v0_2预登记_v0_2_网络恢复01_20261229_冻结记录.md',
}
RUNNER_FILE = Path(runner.__file__)
RUNNER_SHA = base.sha(RUNNER_FILE)


def save_new(path, obj):
    if Path(path).exists():
        raise FileExistsError('已存在，不覆盖: ' + str(path))
    with Path(path).open('x', encoding='utf-8') as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write('\n')


def make_prereg(exp_key):
    old = base.read(ORIG[exp_key])
    new = deepcopy(old)
    exp = runner.EXPERIMENTS[exp_key]
    new['registration_id'] = exp['registration_id']
    new['version'] = 'v0.2-network01'
    new['frozen_at'] = '2026-12-29'
    new['title'] = old['title'] + '（网络恢复01）'
    new['purpose'] = (
        old['purpose'] +
        ' 本轮为网络恢复01：因首轮传输层故障，改用 curl.exe 单请求硬超时120秒；'
        '模型、样本、提示词、Schema、预算、判据与调用上限均未改，不自动重试。'
    )
    new['network_recovery'] = {
        'reason': (
            '首轮 C2 v0.2 在 N029 的 urllib 请求阻塞 3277.175 秒后出现 '
            '“The write operation timed out”，无模型响应；首轮记录保留未改。'
        ),
        'transport_change_only': True,
        'transport_client': 'curl.exe',
        'connect_timeout_seconds': 15,
        'max_time_seconds': 120,
        'subprocess_timeout_seconds': 135,
        'automatic_retries': 0,
        'payload_and_headers_identical': True,
        'original_c2_attempt': {
            'stage': '实验/Q1候选普查_20261202/改进版C2_v0_2_20261229',
            'status': 'fatal transport_error at N029; preserved, not used as result',
            'calls_recorded': 39,
            'runs_recorded': 29,
        },
        'original_sufficiency_stage': {
            'stage': '实验/Q1候选普查_20261202/改进版Sufficiency提示隔离_v0_2_20261229',
            'status': 'prepared only; 0 API calls; preserved as superseded pre-run stage',
        },
        'network_recovery_runner': {
            'file': base.rel(RUNNER_FILE),
            'sha256': RUNNER_SHA,
        },
    }
    if exp_key == 'c2_v02':
        new['scope']['what_changed'] = (
            '相比 v0.1：按需核验 + 结构化未决台账 + 保留Gate（设计本身同首轮 v0.2 预登记；'
            '本轮仅传输层改为 curl.exe 硬超时，无设计改动）。'
        )
    else:
        new['scope']['what_changed'] = (
            '相比 v0.1：仅修复核验分派上下文泄漏（设计本身同首轮 v0.2 预登记；'
            '本轮仅传输层改为 curl.exe 硬超时，无设计改动）。'
        )
    new.setdefault('code', {})['runner'] = {
        'file': base.rel(RUNNER_FILE),
        'sha256': RUNNER_SHA,
    }
    new['code']['transport'] = {
        'file': base.rel(RUNNER_FILE),
        'function': 'curl_api_request',
        'sha256': RUNNER_SHA,
        'note': '密钥经 stdin 配置传入，不写入命令行或日志；单次请求硬超时120秒。',
    }
    return new


created = []
for key in ('sufficiency', 'c2_v02'):
    exp = runner.EXPERIMENTS[key]
    prereg_path = exp['prereg']
    save_new(prereg_path, make_prereg(key))
    created.append(base.rel(prereg_path))
    now = datetime.now(timezone.utc).isoformat()
    text = (
        '# 改进版 ' + key + ' 网络恢复01冻结记录（2026-12-29）\n\n'
        '- 预登记：`' + base.rel(prereg_path) + '`\n'
        '- 预登记 SHA-256：`' + base.sha(prereg_path) + '`\n'
        '- 冻结时间（UTC）：' + now + '\n'
        '- 状态：frozen；保留首轮 v0.2 预登记、预置/失败记录不动。\n'
        '- 传输恢复说明：首轮 C2 v0.2 在 N029 出现 urllib 写超时（3277.175 秒，无模型响应）；'
        '本轮改用 curl.exe，connect-timeout=15s、max-time=120s、无自动重试。'
        '模型、提示词、Schema、样本、判据、预算均未改。\n'
        '- 对照：本轮是当前 60 点上的探索性测试；不称为独立验证或确认性结论。\n'
        '- 运行目录：`' + base.rel(exp['stage']) + '`\n'
        '- 代码：' + base.rel(RUNNER_FILE) + '，SHA-256 `' + RUNNER_SHA + '`。\n'
        '- 下一步：`--prepare` → `--check` → 显式 `--run`；不自动重试。\n'
    )
    with RECORD[key].open('x', encoding='utf-8') as handle:
        handle.write(text)
    created.append(base.rel(RECORD[key]))

print(json.dumps({
    'created': created,
    'runner_sha256': RUNNER_SHA,
    'prereg_sha256': {k: base.sha(runner.EXPERIMENTS[k]['prereg']) for k in ('sufficiency', 'c2_v02')},
}, ensure_ascii=False))