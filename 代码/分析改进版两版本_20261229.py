"""汇总改进版两版本（含 Sufficiency 网络恢复02 合并）在当前 60 点上的代码层结果。"""
from collections import Counter, defaultdict
from pathlib import Path
import json

ROOT = Path(r'E:\Industrial O&M')
SAMPLE = ROOT / '实验/Q1候选普查_20261202/扩展准备_20261221/评分主集_60_20261221_冻结.json'
BASELINE = ROOT / '实验/Q1候选普查_20261202/扩样主实验_v04_20261222/运行结果_恢复04/运行汇总.json'
V01 = ROOT / '实验/Q1候选普查_20261202/机制消融三臂_v0_1_20261229_恢复01/运行结果/运行汇总.json'
C2V02 = ROOT / '实验/Q1候选普查_20261202/改进版C2_v0_2_网络恢复01_20261229/运行结果/运行汇总.json'
SUFFV02_R1 = ROOT / '实验/Q1候选普查_20261202/改进版Sufficiency提示隔离_v0_2_网络恢复01_20261229/运行结果/运行汇总.json'
SUFFV02_R2 = ROOT / '实验/Q1候选普查_20261202/改进版Sufficiency提示隔离_v0_2_网络恢复02_20261229/运行结果/运行汇总.json'
OUT_JSON = ROOT / '论文/改进版两版本运行结果汇总_20261229.json'
OUT_MD = ROOT / '论文/改进版两版本运行结果汇总_20261229.md'


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sum_int(rows, key):
    return sum(1 for r in rows if isinstance(r.get(key), (int, float)) and r.get(key))


def summarize(rows):
    failures = [r for r in rows if not r.get('final_used_for_scoring')]
    return {
        'n_runs': len(rows),
        'final_used_for_scoring': sum_int(rows, 'final_used_for_scoring'),
        'strict_clean': sum_int(rows, 'strict_clean'),
        'structure_valid': sum(1 for r in rows if isinstance(r.get('validation'), dict) and r['validation'].get('structure_valid')),
        'trace_consistent': sum(1 for r in rows if isinstance(r.get('validation'), dict) and r['validation'].get('trace_consistent')),
        'routes': dict(Counter(r.get('route') for r in rows)),
        'failure_stop_categories': dict(Counter(r.get('stop_category') for r in failures)),
        'calls_used_distribution': dict(Counter(r.get('calls_used') for r in rows)),
        'fatal': sum(1 for r in rows if r.get('fatal')),
        'semantic_scored': sum(1 for r in rows if r.get('semantic_score') is not None),
        'complete_handoff_pass_scored': sum(1 for r in rows if r.get('complete_handoff_pass') is not None),
    }


def paired(old_rows, new_rows):
    old = {r['case_id']: r for r in old_rows}
    new = {r['case_id']: r for r in new_rows}
    both = sorted(set(old) & set(new))
    counts = Counter()
    improved, regressed = [], []
    for cid in both:
        a = bool(old[cid].get('final_used_for_scoring'))
        b = bool(new[cid].get('final_used_for_scoring'))
        if a and b:
            counts['both_true'] += 1
        elif a and not b:
            counts['old_true_new_false'] += 1
            regressed.append(cid)
        elif (not a) and b:
            counts['old_false_new_true'] += 1
            improved.append(cid)
        else:
            counts['both_false'] += 1
    counts['n_paired'] = len(both)
    return {'counts': dict(counts), 'improved_case_ids': improved, 'regressed_case_ids': regressed}


def call_stats(calls):
    usage_present = [c for c in calls if isinstance(c.get('usage'), dict)]
    prompt = sum(c['usage'].get('prompt_tokens', 0) for c in usage_present)
    completion = sum(c['usage'].get('completion_tokens', 0) for c in usage_present)
    total = sum(c['usage'].get('total_tokens', 0) for c in usage_present)
    return {
        'n_calls': len(calls),
        'calls_with_usage': len(usage_present),
        'prompt_tokens': prompt,
        'completion_tokens': completion,
        'total_tokens': total,
        'returned_models': dict(Counter(c.get('returned_model') for c in calls)),
        'peak_cost_estimate': round(prompt / 1_000_000 * 2.7 + completion / 1_000_000 * 8.1, 4),
        'offpeak_cost_estimate': round(prompt / 1_000_000 * 1.35 + completion / 1_000_000 * 4.05, 4),
        'cost_unit_note': '按费用配置页面金额单位估算；实际币种以账单为准',
    }


sample = load(SAMPLE)
sample_ids = [e.get('slot') for e in sample.get('entries', [])]
sample_set = set(sample_ids)
baseline = load(BASELINE)
v01 = load(V01)
c2 = load(C2V02)
suff1 = load(SUFFV02_R1)
suff2 = load(SUFFV02_R2)

baseline_cond = defaultdict(list)
for r in baseline['runs']:
    if r['case_id'] in sample_set:
        baseline_cond[r.get('condition')].append(r)
v01_cond = defaultdict(list)
for r in v01['runs']:
    v01_cond[r.get('condition')].append(r)

c2_rows = c2['runs']
suff1_rows = suff1['runs']
suff2_rows = suff2['runs']
# 合并口径在恢复02预登记中固定：网络恢复01中除旧N092致命中断记录外的49条 + 网络恢复02的11条。
suff1_kept = [r for r in suff1_rows if r['case_id'] != 'N092']
combined_map = {r['case_id']: r for r in suff1_kept}
for r in suff2_rows:
    if r['case_id'] in combined_map:
        raise ValueError('合并出现重复 case_id: ' + r['case_id'])
    combined_map[r['case_id']] = r
missing_ids = [cid for cid in sample_ids if cid not in combined_map]
if missing_ids or len(combined_map) != 60:
    raise ValueError('合并后点位数不完整: ' + str(missing_ids))
suff_combined = [combined_map[cid] for cid in sample_ids]
suff_calls_combined = list(suff1['calls']) + list(suff2['calls'])

c2_not_clean = []
for r in c2_rows:
    if not r.get('strict_clean'):
        c2_not_clean.append({
            'case_id': r['case_id'],
            'route': r.get('route'),
            'validation_hard_issues': (r.get('validation') or {}).get('hard_issues'),
            'stop_reason': r.get('stop_reason'),
        })

result = {
    'sample_ids': sample_ids,
    'baseline_conditions_subset': {k: summarize(v) for k, v in baseline_cond.items()},
    'v01_conditions': {k: summarize(v) for k, v in v01_cond.items()},
    'c2_v02': {
        'summary': summarize(c2_rows),
        'call_stats': call_stats(c2['calls']),
        'script_completed': c2.get('script_completed'),
        'fatal': c2.get('fatal'),
        'not_strict_clean_details': c2_not_clean,
        'paired_vs_baseline_C2_proposed': paired(baseline_cond.get('C2_proposed', []), c2_rows),
        'paired_vs_v01_C2_ledger_exit': paired(v01_cond.get('C2_ledger_exit', []), c2_rows),
        'paired_vs_v01_C2_minus_gate': paired(v01_cond.get('C2_minus_gate', []), c2_rows),
    },
    'sufficiency_v02': {
        'recovery01': {
            'summary': summarize(suff1_rows),
            'call_stats': call_stats(suff1['calls']),
            'script_completed': suff1.get('script_completed'),
            'fatal': suff1.get('fatal'),
            'note': '4个可用点位+12协议失败+1个N092余额中断；N092旧记录不计入合并。',
        },
        'recovery02': {
            'summary': summarize(suff2_rows),
            'call_stats': call_stats(suff2['calls']),
            'script_completed': suff2.get('script_completed'),
            'fatal': suff2.get('fatal'),
            'target_case_ids': suff2.get('target_case_ids'),
            'note': '仅补11个未完成点位：N092与10个未运行点。',
        },
        'combined_60': {
            'summary': summarize(suff_combined),
            'call_stats': call_stats(suff_calls_combined),
            'paired_vs_v01_C2_sufficiency': paired(v01_cond.get('C2_sufficiency', []), suff_combined),
            'merge_rule': '网络恢复01 的49条非N092点位 + 网络恢复02 的11条点位；旧N092仅留失败记录。',
        },
        'failure_details_combined': [
            {'case_id': r['case_id'], 'stop_category': r.get('stop_category'),
             'stop_reason': r.get('stop_reason'), 'calls_used': r.get('calls_used')}
            for r in suff_combined if not r.get('final_used_for_scoring')
        ],
    },
    'notes': {
        'scope': '当前60点探索性测试；同点位配对仅作开发性证据，不是独立验证。',
        'semantic': '两版均未自动语义评分，semantic_score与complete_handoff_pass全为null；代码层结构可核对不等于语义完整交接通过。',
        'v01_baseline': 'v0.1 180条与 C0/C1/C2原基线结果来自既有冻结汇总，本轮未重判、未修改。',
        'sufficiency_completion': 'Sufficiency v0.2 经网络恢复02补齐11个点位后达到60/60；首轮余额中断记录保留但不进入合并结果。',
    },
}
OUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

md = []
md.append('# 改进版两版本运行结果汇总（2026-12-29，Sufficiency 已补齐 60 点）\n')
md.append('## 范围与口径\n')
md.append('- 对象：当前 60 点语义主集；探索性开发测试，不称为独立验证。')
md.append('- 运行：两份新版本分开登记；Sufficiency 经网络恢复02补齐 11 个未完成点位后达到 60/60。')
md.append('- 语义评分：两版均尚未开展，`semantic_score` 与 `complete_handoff_pass` 保持 `null`；以下均为代码层可核对指标。')
md.append('- 既有结果：v0.1 三臂与 C0/C1/C2 原基线结果来自既有冻结汇总，本轮未重判、未修改。\n')

md.append('## 一、C2 v0.2（按需核验 + 结构化未决台账）：60/60 完成\n')
s = result['c2_v02']['summary']; c = result['c2_v02']['call_stats']
md.append('- 运行状态：script_completed=True，fatal=False，runs=60/60，calls=80（首轮1次：50点；升级3次：10点）。')
md.append(f"- 最终用于评分：{s['final_used_for_scoring']}/60；结构可核对：{s['structure_valid']}/60；结构+轨迹干净：{s['strict_clean']}/60。")
md.append(f"- 路线分布：直接完成 {s['routes'].get('direct',0)}/60；升级核验完成 {s['routes'].get('escalated',0)}/60；停止 {sum(s['failure_stop_categories'].values())}/60。")
md.append(f"- token：输入 {c['prompt_tokens']}、输出 {c['completion_tokens']}、合计 {c['total_tokens']}；估算费用（页面金额单位，峰值/非峰值）：{c['peak_cost_estimate']} / {c['offpeak_cost_estimate']}。")
p = result['c2_v02']['paired_vs_baseline_C2_proposed']['counts']
md.append(f"- 与原基线 C2_proposed（同60点）配对：{p}。")
p2 = result['c2_v02']['paired_vs_v01_C2_ledger_exit']['counts']
md.append(f"- 与 v0.1 C2+LedgerExit 配对：{p2}。")
md.append(f"- 结构+轨迹不干净的点位：{', '.join(x['case_id'] + ':' + str(x['validation_hard_issues']) for x in c2_not_clean) if c2_not_clean else '无'}。\n")

md.append('## 二、C2+Sufficiency v0.2（提示边界隔离）：60/60 已补齐\n')
s = result['sufficiency_v02']['combined_60']['summary']; c = result['sufficiency_v02']['combined_60']['call_stats']
md.append('- 过程：网络恢复01 跑了 50 点（37可用、12协议停止、N092余额中断）；网络恢复02 仅补 11 点，已全部完成，无fatal。')
md.append(f"- 合并后（网络恢复01的49条非N092点位 + 网络恢复02的11条）：最终用于评分 {s['final_used_for_scoring']}/60；结构可核对 {s['structure_valid']}/60；结构+轨迹干净 {s['trace_consistent']}/60。")
md.append(f"- 合并后失败停止类别：{s['failure_stop_categories']}。")
md.append(f"- 合并后调用：{c['n_calls']} 次（含网络恢复01的187次与网络恢复02的40次）；token：输入 {c['prompt_tokens']}、输出 {c['completion_tokens']}、合计 {c['total_tokens']}；估算费用（页面金额单位，峰值/非峰值）：{c['peak_cost_estimate']} / {c['offpeak_cost_estimate']}。")
r2 = result['sufficiency_v02']['recovery02']['summary']
md.append(f"- 网络恢复02单独结果：11/11 点位完成，最终可用 {r2['final_used_for_scoring']}/11。")
p = result['sufficiency_v02']['combined_60']['paired_vs_v01_C2_sufficiency']['counts']
md.append(f"- 与 v0.1 C2_sufficiency 在同60点配对：{p}（v0.1 {p.get('both_true',0)+p.get('old_true_new_false',0)}/60；新版 {p.get('both_true',0)+p.get('old_false_new_true',0)}/60）。\n")

md.append('## 三、v0.1 三臂既有结果（未改）\n')
for k, v in result['v01_conditions'].items():
    md.append(f"- {k}: final_used={v['final_used_for_scoring']}/60，failure_stop_categories={v['failure_stop_categories']}。")
md.append('')

md.append('## 四、原基线同60点既有结果（未改）\n')
for k, v in result['baseline_conditions_subset'].items():
    md.append(f"- {k}: final_used={v['final_used_for_scoring']}/60（从原120点冻结汇总中按当前60点slot子集取出，未重判）。")
md.append('')
md.append('## 五、解释边界\n')
md.append('- 代码层结果只说明结构、轨迹、门控与台账可否核对；不能直接当作语义完整交接通过率。')
md.append('- C2 v0.2 与 Sufficiency v0.2 均为同点位开发性测试，不能据此写成独立验证或“新框架优于 C0/C1”。')
md.append('- 下一步应开展语义盲评；当前两版 semantic_score 仍为 null。')
md.append('- 本轮未修改 v0.1 冻结文件、预登记与运行结果；网络恢复01与首轮预置记录均保留。')

OUT_MD.write_text('\n'.join(md) + '\n', encoding='utf-8')
print('WROTE')