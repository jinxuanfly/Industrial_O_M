"""阶段3主实验盲评接收与统计分析（离线，不调用API；修正01）。

修正01（2026-12-21）
原版在 human_analysis 中把三条件有效输出的通过标记按匿名编号顺序追加零值，
未按同一点位对齐，导致 Cochran Q、精确McNemar与bootstrap区间使用了错位配对。
修正版以 M01—M20 点位顺序构造三条件向量，结构/流程失败在同一点位计0；
原始评分、裁决、运行记录与参考均不改变。

用途
1. 读取并校验甲乙评分表，保留原判，计算逐项一致性与分歧清单。
2. 结合研究者保管匿名映射，把46份结构有效交接映射回20例×三条件；14份结构/流程失败计入分母。
3. 计算程序可核对字段与冻结参考的一致率、配对Cochran Q、精确McNemar与Holm校正、bootstrap置信区间。
4. 生成基线、盲评分析与合并主结果表；--analyze 会同时写 盲评分析结果.* 与 主结果表.*。

用法
  python 阶段3盲评接收与统计分析.py --baseline
  python 阶段3盲评接收与统计分析.py --status
  python 阶段3盲评接收与统计分析.py --analyze --sheet-a <甲已填.md> --sheet-b <乙已填.md> [--adjudication <裁决.md>]

本脚本不修改任何原始响应、参考表或评分表，只在主实验盲评目录下写分析输出。
"""
import argparse
import json
import math
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from scipy.stats import chi2

ROOT = Path(r'E:\Industrial O&M')
BASE = ROOT / '实验/Q1候选普查_20261202'
RUN = BASE / '主实验运行_v03_恢复02_20261220/运行结果'
BLIND = BASE / '主实验盲评_20261220'
KIT = BLIND / '盲评包_20261220'
OUT = BLIND / '分析'
MAPPING = BLIND / '研究者保管_匿名映射.json'
REF = BASE / '主实验主样本_20261220/参考冻结_20261220/参考一致性核查.json'
CONDS = ['C0_single_agent', 'C1_sequential_mas', 'C2_proposed']
COND_SHORT = {'C0_single_agent': 'C0 Single-Role Reviewer', 'C1_sequential_mas': 'C1 Sequential-MAS', 'C2_proposed': 'C2 Proposed Collaboration'}
ITEMS = ['2a', '4', '5', '6']
ITEM_NAMES = {'2a': '对象状态与内容正确', '4': '证据支持充分', '5': '交接或缺项说明充分', '6': '无无据附加或误改'}
SEED = 20261220


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save_outputs(stem, report_md, payload):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / (stem + '.md')).write_text(report_md, encoding='utf-8')
    (OUT / (stem + '.json')).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def wilson(k, n, z=1.959963984540054):
    if n == 0:
        return [None, None]
    p = k / n
    den = 1 + z * z / n
    center = (p + z * z / (2 * n)) / den
    half = z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n) / den
    return [max(0.0, center - half), min(1.0, center + half)]


def cohen_kappa(a, b):
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    n = len(pairs)
    if n == 0:
        return None, 0
    po = sum(1 for x, y in pairs if x == y) / n
    labels = sorted({x for x in a + b if x is not None})
    pe = 0.0
    for lab in labels:
        pa = sum(1 for x, _ in pairs if x == lab) / n
        pb = sum(1 for _, y in pairs if y == lab) / n
        pe += pa * pb
    if abs(1 - pe) < 1e-12:
        return None, n
    return (po - pe) / (1 - pe), n


def cochran_q(matrix):
    rows = [r for r in matrix if all(v is not None for v in r)]
    dropped = len(matrix) - len(rows)
    k = len(matrix[0]) if matrix else 0
    if not rows or k < 2:
        return {'n_complete': len(rows), 'n_dropped': dropped, 'k': k, 'Q': None, 'df': k - 1, 'p': None}
    col = [sum(r[j] for r in rows) for j in range(k)]
    row = [sum(r) for r in rows]
    total = sum(col)
    if total == 0:
        return {'n_complete': len(rows), 'n_dropped': dropped, 'k': k, 'Q': 0.0, 'df': k - 1, 'p': 1.0}
    num = (k - 1) * (k * sum(c * c for c in col) - total * total)
    den = k * sum(r for r in row) - sum(r * r for r in row)
    if den == 0:
        return {'n_complete': len(rows), 'n_dropped': dropped, 'k': k, 'Q': None, 'df': k - 1, 'p': None}
    q = num / den
    return {'n_complete': len(rows), 'n_dropped': dropped, 'k': k, 'Q': q, 'df': k - 1, 'p': float(chi2.sf(q, k - 1))}


def mcnemar_exact(a, b):
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    n = len(pairs)
    b01 = sum(1 for x, y in pairs if x == 1 and y == 0)
    b10 = sum(1 for x, y in pairs if x == 0 and y == 1)
    disc = b01 + b10
    if disc == 0:
        p = 1.0
    else:
        tail = sum(math.comb(disc, k) for k in range(0, min(b01, b10) + 1)) / (2 ** disc)
        p = min(1.0, 2 * tail)
    return {'n_pairs': n, 'b_1_0': b01, 'b_0_1': b10, 'discordant': disc, 'p_exact_two_sided': p}


def holm(pvals):
    items = [(i, p) for i, p in enumerate(pvals) if p is not None]
    items.sort(key=lambda x: x[1])
    m = len(items)
    out = [None] * len(pvals)
    running = 0.0
    for rank, (i, p) in enumerate(items):
        adj = min(1.0, p * (m - rank))
        running = max(running, adj)
        out[i] = running
    return out


def bootstrap_diff(a, b, reps=10000, seed=SEED):
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if not pairs:
        return {'diff_a_minus_b': None, 'ci95': [None, None], 'n': 0}
    n = len(pairs)
    diffs = [x - y for x, y in pairs]
    obs = sum(diffs) / n
    rng = random.Random(seed)
    boots = []
    for _ in range(reps):
        s = sum(diffs[rng.randrange(n)] for _ in range(n))
        boots.append(s / n)
    boots.sort()
    return {'diff_a_minus_b': obs, 'ci95': [boots[int(0.025 * (reps - 1))], boots[int(0.975 * (reps - 1))]], 'n': n}


def paired_tests(vectors):
    names = list(vectors)
    q = cochran_q([[vectors[c][i] for c in names] for i in range(20)])
    pairs = []
    raw_ps = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            res = mcnemar_exact(vectors[names[i]], vectors[names[j]])
            res['pair'] = [names[i], names[j]]
            res['bootstrap_diff'] = bootstrap_diff(vectors[names[i]], vectors[names[j]])
            pairs.append(res)
            raw_ps.append(res['p_exact_two_sided'])
    adj = holm(raw_ps)
    for res, p_adj in zip(pairs, adj):
        res['p_holm'] = p_adj
    return {'cochran_q': q, 'pairwise': pairs}


def program_metrics():
    summary = load_json(RUN / '运行汇总.json')
    ref = load_json(REF)['per_slot']
    mapping = load_json(MAPPING)
    runs_by_key = {(r['case_id'], r['condition']): r for r in summary['runs']}
    cases = sorted(ref)
    out = {}
    vectors = {c: [] for c in CONDS}
    for cond in CONDS:
        rec = {'n': 20, 'struct_valid': 0, 'screening_match': 0, 'target_match': 0, 'candidate_match': 0,
               'same_section_match': 0, 'valid_only': {'n': 0, 'screening_match': 0, 'target_match': 0,
                                                       'candidate_match': 0, 'same_section_match': 0},
               'per_case': {}}
        for cid in cases:
            r = runs_by_key[(cid, cond)]
            ok = bool(r.get('final_used_for_scoring'))
            obj = json.loads(r['final_raw']) if ok else None
            rec['struct_valid'] += int(ok)
            ms = mt = mc = mss = 0
            if ok:
                states = obj['field_states']
                mt = int((states['target'] == 'localized') == (ref[cid]['target'] == '可定位'))
                mc = int((states['candidate'] == 'localized') == (ref[cid]['candidate'] == '可定位'))
                mss = int(states['same_section'] == ref[cid]['same_section'])
                ms = int(obj['decision'] == ref[cid]['screening'])
                rec['valid_only']['n'] += 1
                rec['valid_only']['screening_match'] += ms
                rec['valid_only']['target_match'] += mt
                rec['valid_only']['candidate_match'] += mc
                rec['valid_only']['same_section_match'] += mss
            rec['screening_match'] += ms
            rec['target_match'] += mt
            rec['candidate_match'] += mc
            rec['same_section_match'] += mss
            rec['per_case'][cid] = {'struct_valid': ok, 'screening': ms, 'target': mt, 'candidate': mc, 'same_section': mss}
            vectors[cond].append(ms if ok else 0)
        out[cond] = rec
    return out, vectors


def cost_metrics():
    summary = load_json(RUN / '运行汇总.json')
    agg = defaultdict(lambda: {'calls': 0, 'prompt_tokens': 0, 'completion_tokens': 0, 'seconds': 0.0})
    for call in summary['calls']:
        req = call.get('request_file', '')
        if '共享观察' in req:
            key = 'shared_observation'
        else:
            key = 'unknown'
            for cond in CONDS:
                if cond in req:
                    key = cond
                    break
        usage = call.get('usage') or {}
        agg[key]['calls'] += 1
        agg[key]['prompt_tokens'] += int(usage.get('prompt_tokens') or 0)
        agg[key]['completion_tokens'] += int(usage.get('completion_tokens') or 0)
        resp = call.get('response_file')
        if resp and Path(resp).exists():
            try:
                tr = load_json(resp)
                agg[key]['seconds'] += float(tr.get('seconds') or 0)
            except (ValueError, OSError):
                pass
    return dict(agg)


def baseline_report():
    summary = load_json(RUN / '运行汇总.json')
    prog, screening_vec = program_metrics()
    cost = cost_metrics()
    stats_screening = paired_tests(screening_vec)
    payload = {
        'completed': summary['script_completed'], 'fatal': summary['fatal'],
        'calls': len(summary['calls']), 'runs': len(summary['runs']),
        'shared_ok': sum(1 for v in summary['shared_observations'].values() if v['status'] == 'ok'),
        'tokens_in': sum((c.get('usage') or {}).get('prompt_tokens', 0) for c in summary['calls']),
        'tokens_out': sum((c.get('usage') or {}).get('completion_tokens', 0) for c in summary['calls']),
        'program_metrics': prog, 'cost': cost, 'screening_paired_tests': stats_screening,
    }
    lines = ['# 阶段3主实验恢复02基线统计（评分表回收前）', '',
             f"运行完成={summary['script_completed']}，致命停止={summary['fatal']}，调用={len(summary['calls'])}，"
             f"共享观察有效={payload['shared_ok']}/20，输入={payload['tokens_in']}，输出={payload['tokens_out']}。", '',
             '## 结构有效性与程序核对字段', '',
             '| 条件 | 结构有效 | 筛查一致（20例分母） | 目标一致（20例分母） | 候选一致（20例分母） | 同区段一致（20例分母） | 有效输出内筛查一致 |',
             '| --- | --- | --- | --- | --- | --- | --- |']
    for cond in CONDS:
        p = prog[cond]
        v = p['valid_only']
        lines.append(f"| {COND_SHORT[cond]} | {p['struct_valid']}/20 | {p['screening_match']}/20 | {p['target_match']}/20 | {p['candidate_match']}/20 | {p['same_section_match']}/20 | {v['screening_match']}/{v['n']} |")
    lines += ['', '## 筛查一致性的配对检验（无效按不一致计0）', '']
    q = stats_screening['cochran_q']
    lines.append(f"Cochran Q={q['Q']:.3f}，df={q['df']}，p={q['p']:.4f}，完整配对n={q['n_complete']}。")
    lines += ['', '| 比较 | b10 | b01 | 精确McNemar p | Holm p | 差值bootstrap 95%CI |', '| --- | --- | --- | --- | --- | --- |']
    for pr in stats_screening['pairwise']:
        ci = pr['bootstrap_diff']['ci95']
        lines.append(f"| {COND_SHORT[pr['pair'][0]]} vs {COND_SHORT[pr['pair'][1]]} | {pr['b_1_0']} | {pr['b_0_1']} | {pr['p_exact_two_sided']:.4f} | {pr['p_holm']:.4f} | [{ci[0]:.2f}, {ci[1]:.2f}] |")
    lines += ['', '## 成本与耗时', '', '| 部分 | 调用 | 输入token | 输出token | 传输等待秒 |', '| --- | --- | --- | --- | --- |']
    for key in ['shared_observation'] + CONDS:
        c = cost.get(key)
        if not c:
            continue
        lines.append(f"| {COND_SHORT.get(key, '共享共同观察')} | {c['calls']} | {c['prompt_tokens']} | {c['completion_tokens']} | {c['seconds']:.1f} |")
    lines += ['', '注：实际扣费未知；程序核对字段不替代盲评语义评价。']
    save_outputs('基线统计', '\n'.join(lines) + '\n', payload)
    return payload, '\n'.join(lines)


def norm_verdict(v):
    v = (v or '').strip()
    v = v.replace('**', '').strip()
    if v == '':
        return None
    if v.startswith('不通过') or v.startswith('未通过') or v in ('×', 'x', 'X'):
        return '不通过'
    if v.startswith('通过') or v in ('√', '✓'):
        return '通过'
    if v.startswith('不可评'):
        return '不可评'
    if v.startswith('不在评价范围') or v.startswith('不适用'):
        return '不在评价范围'
    return 'UNRECOGNIZED:' + v


def parse_sheet(path):
    path = Path(path)
    rows = {}
    warnings = []
    for line in path.read_text(encoding='utf-8').splitlines():
        if not re.match(r'^\|\s*S\d{2}\s*\|', line):
            continue
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) < 10:
            warnings.append('列数不足: ' + line[:60])
            continue
        aid = cells[0]
        if aid in rows:
            warnings.append('重复行: ' + aid)
        rows[aid] = {
            'item1': cells[1], '2a': norm_verdict(cells[2]), '2b': cells[3], '3': cells[4],
            '4': norm_verdict(cells[5]), '5': norm_verdict(cells[6]), '6': norm_verdict(cells[7]),
            'overall_reported': norm_verdict(cells[8]), 'basis': cells[9],
        }
    return rows, warnings


def validate_sheet(rows, path):
    warnings = []
    expected = [f'S{i:02d}' for i in range(1, 47)]
    missing = [a for a in expected if a not in rows]
    extra = [a for a in rows if a not in expected]
    if missing:
        warnings.append('缺少行: ' + ','.join(missing))
    if extra:
        warnings.append('多余行: ' + ','.join(extra))
    for aid, r in rows.items():
        if '不可评' not in r['item1']:
            warnings.append(f'{aid} 第1项未填不可评: {r["item1"]}')
        if '不在评价范围' not in r['2b'] and '不适用' not in r['2b']:
            warnings.append(f'{aid} 第2b项未填不在评价范围: {r["2b"]}')
        if '不可评' not in r['3']:
            warnings.append(f'{aid} 第3项未填不可评: {r["3"]}')
        for it in ITEMS:
            v = r[it]
            if v is not None and v not in ('通过', '不通过'):
                warnings.append(f'{aid} 第{it}项应填通过或不通过，当前值: {v}')
        vals = [r[it] for it in ITEMS]
        expected_overall = None
        if any(v == '不通过' for v in vals):
            expected_overall = '不通过'
        elif all(v == '通过' for v in vals):
            expected_overall = '通过'
        r['overall_computed'] = expected_overall
        if r['overall_reported'] is not None and expected_overall is not None and r['overall_reported'] != expected_overall:
            warnings.append(f'{aid} 自填整体判定{ r["overall_reported"]}与四项计算值{expected_overall}不一致')
    return warnings


def parse_adjudication(path):
    out = {}
    if not path:
        return out
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        if not re.match(r'^\|\s*S\d{2}\s*\|', line):
            continue
        cells = [c.strip() for c in line.strip().strip('|').split('|')]
        if len(cells) < 5:
            continue
        aid, item_text, result = cells[0], cells[1], cells[4]
        item = None
        if '2a' in item_text or '对象状态' in item_text:
            item = '2a'
        elif '证据支持' in item_text or item_text.strip() == '4':
            item = '4'
        elif '交接' in item_text or item_text.strip() == '5':
            item = '5'
        elif '无无据' in item_text or item_text.strip() == '6':
            item = '6'
        if item:
            out[(aid, item)] = norm_verdict(result)
    return out


def human_analysis(sheet_a_path, sheet_b_path, adjud_path=None):
    mapping = load_json(MAPPING)
    entries = mapping['entries']
    rows_a, w_a = parse_sheet(sheet_a_path)
    rows_b, w_b = parse_sheet(sheet_b_path)
    w_a = validate_sheet(rows_a, sheet_a_path) + w_a
    w_b = validate_sheet(rows_b, sheet_b_path) + w_b
    adjud = parse_adjudication(adjud_path)
    ids = [e['anonymous_id'] for e in entries]
    agreement = {}
    disagreements = []
    for item in ITEMS:
        a_vals = [rows_a.get(a, {}).get(item) for a in ids]
        b_vals = [rows_b.get(a, {}).get(item) for a in ids]
        kappa, n_both = cohen_kappa(a_vals, b_vals)
        agree = sum(1 for x, y in zip(a_vals, b_vals) if x is not None and y is not None and x == y)
        agreement[item] = {'name': ITEM_NAMES[item], 'n_both_rated': n_both, 'agree': agree,
                           'percent': (agree / n_both if n_both else None), 'kappa': kappa}
        for a, x, y in zip(ids, a_vals, b_vals):
            if x != y or x is None or y is None:
                disagreements.append({'anonymous_id': a, 'item': item, '甲': x, '乙': y,
                                      '甲依据': rows_a.get(a, {}).get('basis'), '乙依据': rows_b.get(a, {}).get('basis')})
    consensus = {}
    unresolved = []
    for a in ids:
        consensus[a] = {}
        for item in ITEMS:
            x = rows_a.get(a, {}).get(item)
            y = rows_b.get(a, {}).get(item)
            if x is not None and x == y and x in ('通过', '不通过'):
                consensus[a][item] = x
            elif (a, item) in adjud and adjud[(a, item)] in ('通过', '不通过'):
                consensus[a][item] = adjud[(a, item)]
            else:
                consensus[a][item] = None
                unresolved.append({'anonymous_id': a, 'item': item, '甲': x, '乙': y})
    adj_used = sum(1 for k, v in adjud.items() if v in ('通过', '不通过'))
    # 每条件20例：14份结构失败计0；46份有效按共识算
    # 修正01：三条件必须按同一点位 M01—M20 排列，不能按匿名编号顺序拼接后再补零。
    valid_ids_by_cond = {c: [e['anonymous_id'] for e in entries if e['condition'] == c] for c in CONDS}
    invalid_by_cond = Counter(e['condition'] for e in mapping['invalid_runs_excluded'])
    invalid_set = {(e['case_id'], e['condition']) for e in mapping['invalid_runs_excluded']}
    entry_by_key = {(e['case_id'], e['condition']): e['anonymous_id'] for e in entries}
    case_ids = sorted({e['case_id'] for e in entries} | {e['case_id'] for e in mapping['invalid_runs_excluded']})
    if len(case_ids) != 20:
        raise ValueError(f'预期20个点位，实际{len(case_ids)}')
    valid_cases_by_cond = {c: [m for m in case_ids if (m, c) not in invalid_set] for c in CONDS}
    for c in CONDS:
        if sorted(entry_by_key[(m, c)] for m in valid_cases_by_cond[c]) != sorted(valid_ids_by_cond[c]):
            raise ValueError(f'{c} 的有效点位与匿名映射不一致')
    human = {}
    item_by_condition = {c: {} for c in CONDS}
    all_resolved = len(unresolved) == 0
    vectors_human = {c: [] for c in CONDS}
    for cond in CONDS:
        valid_cases = valid_cases_by_cond[cond]
        ids_c = [entry_by_key[(m, cond)] for m in valid_cases]
        for item in ITEMS:
            vals = [consensus[a].get(item) for a in ids_c]
            item_by_condition[cond][item] = {
                'n_valid': len(ids_c),
                'pass': sum(1 for v in vals if v == '通过'),
                'fail': sum(1 for v in vals if v == '不通过'),
                'pending': sum(1 for v in vals if v not in ('通过', '不通过')),
                'pass_rate_valid': (sum(1 for v in vals if v == '通过') / len(ids_c) if ids_c else None),
            }
        pass_by_case = {m: all(consensus[entry_by_key[(m, cond)]].get(it) == '通过' for it in ITEMS) for m in valid_cases}
        pass_flags = [pass_by_case[m] for m in valid_cases]
        valid_pass = sum(pass_flags)
        valid_fail = sum(1 for a in ids_c if any(consensus[a].get(it) == '不通过' for it in ITEMS))
        pending = sum(1 for a in ids_c if (not any(consensus[a].get(it) == '不通过' for it in ITEMS)) and any(consensus[a].get(it) is None for it in ITEMS))
        n_invalid = invalid_by_cond.get(cond, 0)
        if len(valid_cases) + n_invalid != 20:
            raise ValueError(f'{cond} 有效数与失败数之和不等于20')
        total_pass = valid_pass if all_resolved else None
        vectors_human[cond] = [int(pass_by_case.get(m, False)) if (m, cond) not in invalid_set else 0 for m in case_ids]
        if len(vectors_human[cond]) != 20 or sum(vectors_human[cond]) != valid_pass:
            raise ValueError(f'{cond} 点位向量构造失败')
        human[cond] = {
            'n_total_points': 20, 'valid_outputs': len(ids_c), 'structural_failures': n_invalid,
            'valid_pass': valid_pass, 'valid_fail': valid_fail, 'valid_pending': pending,
            'pass_count_all20': total_pass,
            'pass_rate_all20': (total_pass / 20 if total_pass is not None else None),
            'wilson95_all20': (wilson(total_pass, 20) if total_pass is not None else None),
        }
    point_matrix = {}
    for m in case_ids:
        point_matrix[m] = {}
        for cond in CONDS:
            a = entry_by_key.get((m, cond))
            is_valid = (m, cond) not in invalid_set
            complete = int(is_valid and a is not None and all(consensus[a].get(it) == '通过' for it in ITEMS))
            point_matrix[m][cond] = {
                'anonymous_id': a,
                'structurally_valid': is_valid,
                'complete_pass': complete,
            }
    rater_by_condition = {}
    for rater, rows in [('甲', rows_a), ('乙', rows_b)]:
        rater_by_condition[rater] = {}
        for cond in CONDS:
            ids_c = valid_ids_by_cond[cond]
            n_pass_valid = sum(1 for a in ids_c if all(rows.get(a, {}).get(it) == '通过' for it in ITEMS))
            rater_by_condition[rater][cond] = {
                'valid_outputs': len(ids_c),
                'valid_pass': n_pass_valid,
                'all20_pass_if_valid_pass': n_pass_valid,
            }
    payload = {
        'agreement': agreement, 'disagreements': disagreements,
        'rater_by_condition': rater_by_condition,
        'unresolved_items': unresolved, 'adjudication_rows_used': adj_used,
        'all_consensus_resolved': all_resolved,
        'warnings_a': w_a, 'warnings_b': w_b,
        'human_complete_pass': human,
        'item_by_condition': item_by_condition,
        'point_ids': case_ids,
        'human_complete_pass_vectors': vectors_human,
        'human_complete_pass_by_point': point_matrix,
        'human_stats': (paired_tests(vectors_human) if all_resolved else None),
        'note': '修正01：三条件完整交接向量均按point_ids（M01至M20）对齐，结构或流程失败在同一点位计0；语义项保持空值。只有全部共识/裁决完成后才输出正式完整交接配对检验。',
    }
    return payload, rows_a, rows_b


def human_report(payload):
    lines = ['# 阶段3主实验盲评分析报告', '', '## 评分者一致性与分歧', '',
             '| 评分项 | 双方已评份数 | 一致份数 | 一致率 | Cohen kappa |', '| --- | --- | --- | --- | --- |']
    for it in ITEMS:
        a = payload['agreement'][it]
        k = 'NA' if a['kappa'] is None else f"{a['kappa']:.3f}"
        pc = 'NA' if a['percent'] is None else f"{a['percent']:.3f}"
        lines.append(f"| {it} {a['name']} | {a['n_both_rated']} | {a['agree']} | {pc} | {k} |")
    lines += ['', f"未解决分歧条目数={len(payload['unresolved_items'])}，裁决表采用条目数={payload['adjudication_rows_used']}。"]
    if payload['disagreements']:
        lines += ['', '### 分歧清单', '', '| 匿名编号 | 评分项 | 甲 | 乙 |', '| --- | --- | --- | --- |']
        for d in payload['disagreements']:
            lines.append(f"| {d['anonymous_id']} | {d['item']} | {d['甲']} | {d['乙']} |")
    lines += ['', '## 评分者条件通过数（有效输出内）', '',
              '| 条件 | 甲通过/有效 | 乙通过/有效 |', '| --- | --- | --- |']
    for cond in CONDS:
        ra = payload['rater_by_condition']['甲'][cond]
        rb = payload['rater_by_condition']['乙'][cond]
        lines.append(f"| {COND_SHORT[cond]} | {ra['valid_pass']}/{ra['valid_outputs']} | {rb['valid_pass']}/{rb['valid_outputs']} |")
    lines += ['', '## 完整交接通过（每条件20例分母，14份结构失败计0）', '',
              '完整交接通过需2a、4、5、6均通过；若存在未解决分歧，则不输出正式通过率。', '',
              '| 条件 | 有效输出 | 结构失败 | 有效中通过 | 有效中不通过 | 待裁决 | 20例通过数 | 通过率 | 95%CI |',
              '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    for cond in CONDS:
        h = payload['human_complete_pass'][cond]
        rate = 'NA' if h['pass_rate_all20'] is None else f"{h['pass_rate_all20']:.3f}"
        ci = 'NA' if h['wilson95_all20'] is None else f"[{h['wilson95_all20'][0]:.3f}, {h['wilson95_all20'][1]:.3f}]"
        pc = 'NA' if h['pass_count_all20'] is None else str(h['pass_count_all20'])
        lines.append(f"| {COND_SHORT[cond]} | {h['valid_outputs']} | {h['structural_failures']} | {h['valid_pass']} | {h['valid_fail']} | {h['valid_pending']} | {pc} | {rate} | {ci} |")
    lines += ['', '## 各评分项通过情况（有效交接内，结构失败不计入语义项分母）', '',
              '| 条件 | 2a 通过/有效 | 4 通过/有效 | 5 通过/有效 | 6 通过/有效 |',
              '| --- | --- | --- | --- | --- |']
    for cond in CONDS:
        vals = []
        for item in ITEMS:
            d = payload['item_by_condition'][cond][item]
            txt = f"{d['pass']}/{d['n_valid']}"
            if d['pending']:
                txt += f"（待裁决{d['pending']}）"
            vals.append(txt)
        lines.append(f"| {COND_SHORT[cond]} | " + ' | '.join(vals) + ' |')
    if payload['human_stats']:
        q = payload['human_stats']['cochran_q']
        lines += ['', '## 完整交接通过率配对检验（M01—M20点位对齐）', '',
                  f"Cochran Q={q['Q']:.3f}，df={q['df']}，p={q['p']:.6f}。"]
        for pr in payload['human_stats']['pairwise']:
            lines.append(f"{COND_SHORT[pr['pair'][0]]} vs {COND_SHORT[pr['pair'][1]]}，McNemar p={pr['p_exact_two_sided']:.6g}，Holm p={pr['p_holm']:.6g}")
    else:
        lines += ['', '存在未解决分歧，正式配对检验待裁决后运行。']
    if payload.get('point_ids') and payload.get('human_complete_pass_vectors'):
        lines += ['', '## 逐点位完整交接通过向量（1=通过，0=未通过；结构或流程失败计0）', '',
                  '| 条件 | ' + ' | '.join(payload['point_ids']) + ' |',
                  '| --- | ' + ' | '.join(['---'] * len(payload['point_ids'])) + ' |']
        for cond in CONDS:
            lines.append('| ' + COND_SHORT[cond] + ' | ' + ' | '.join(str(x) for x in payload['human_complete_pass_vectors'][cond]) + ' |')
    lines += ['', '## 校验提示', '']
    warns = payload['warnings_a'] + payload['warnings_b']
    if warns:
        lines += [f'- {w}' for w in warns[:50]]
        if len(warns) > 50:
            lines.append(f'- 其余 {len(warns) - 50} 条从略，详见JSON。')
    else:
        lines.append('无格式警告。')
    lines += ['', '注：程序核对字段与冻结参考的统计见基线统计；本报告只分析盲评评分。']
    return '\n'.join(lines) + '\n'


def master_report(human_payload):
    prog, screen_vec = program_metrics()
    cost = cost_metrics()
    screen_stats = paired_tests(screen_vec)
    data = {
        'human_complete_pass': human_payload['human_complete_pass'],
        'item_by_condition': human_payload['item_by_condition'],
        'human_stats': human_payload['human_stats'],
        'all_consensus_resolved': human_payload['all_consensus_resolved'],
        'unresolved_items': human_payload['unresolved_items'],
        'program_metrics': prog,
        'screening_paired_tests': screen_stats,
        'cost': cost,
    }
    lines = ['# 阶段3主实验结果表', '',
             f"共识/裁决状态: {'全部解决' if human_payload['all_consensus_resolved'] else '存在待裁决项'}，"
             f"待裁决条目={len(human_payload['unresolved_items'])}。", '',
             '| 条件 | 调用 | 输入token | 输出token | 结构有效 | 完整交接通过（20例分母） | 筛查一致（20例分母） | 目标一致（20例分母） | 候选一致（20例分母） | 同区段一致（20例分母） |',
             '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    for cond in CONDS:
        h = human_payload['human_complete_pass'][cond]
        p = prog[cond]
        c = cost.get(cond, {})
        if h['pass_count_all20'] is None:
            hp = '待裁决'
        else:
            hp = f"{h['pass_count_all20']}/20 ({h['pass_rate_all20']:.1%})"
        lines.append(f"| {COND_SHORT[cond]} | {c.get('calls', 0)} | {c.get('prompt_tokens', 0)} | {c.get('completion_tokens', 0)} | {p['struct_valid']}/20 | {hp} | {p['screening_match']}/20 | {p['target_match']}/20 | {p['candidate_match']}/20 | {p['same_section_match']}/20 |")
    lines += ['', '## 各语义评分项通过数（有效交接内）', '',
              '| 条件 | 2a | 4 | 5 | 6 |', '| --- | --- | --- | --- | --- |']
    for cond in CONDS:
        cells = []
        for item in ITEMS:
            d = human_payload['item_by_condition'][cond][item]
            cells.append(f"{d['pass']}/{d['n_valid']}" + (f"（待裁决{d['pending']}）" if d['pending'] else ''))
        lines.append(f"| {COND_SHORT[cond]} | " + ' | '.join(cells) + ' |')
    if human_payload['human_stats']:
        hs = human_payload['human_stats']
        q = hs['cochran_q']
        lines += ['', '## 完整交接通过率配对检验（M01—M20点位对齐）', '',
                  f"Cochran Q={q['Q']:.3f}，df={q['df']}，p={q['p']:.6f}。"]
        for pr in hs['pairwise']:
            ci = pr['bootstrap_diff']['ci95']
            lines.append(f"{COND_SHORT[pr['pair'][0]]} vs {COND_SHORT[pr['pair'][1]]}: b10={pr['b_1_0']}, b01={pr['b_0_1']}, exact p={pr['p_exact_two_sided']:.6g}, Holm p={pr['p_holm']:.6g}, diff 95%CI=[{ci[0]:.2f}, {ci[1]:.2f}]")
    else:
        lines += ['', '完整交接通过率的配对检验待分歧全部裁决后运行。']
    lines += ['', '注：程序字段一致率按20例分母，无效交接计不一致；语义项只在有效交接内计算。实际扣费未知。']
    md = '\n'.join(lines) + '\n'
    return md, data


def status():
    default_a = BLIND / '回收' / '评分表_甲_已填.md'
    default_b = BLIND / '回收' / '评分表_乙_已填.md'
    for label, p in [('甲', default_a), ('乙', default_b)]:
        if p.exists():
            rows, warns = parse_sheet(p)
            print(f'{label}: {p} 行数={len(rows)} 警告={len(warns)}')
        else:
            print(f'{label}: 未找到默认回收表 {p}')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--baseline', action='store_true')
    mode.add_argument('--status', action='store_true')
    mode.add_argument('--analyze', action='store_true')
    ap.add_argument('--sheet-a', default=str(BLIND / '回收' / '评分表_甲_已填.md'))
    ap.add_argument('--sheet-b', default=str(BLIND / '回收' / '评分表_乙_已填.md'))
    ap.add_argument('--adjudication')
    args = ap.parse_args()
    if args.baseline:
        payload, md = baseline_report()
        print(md)
    elif args.status:
        status()
    else:
        if not Path(args.sheet_a).exists() or not Path(args.sheet_b).exists():
            raise SystemExit('未找到评分表，请将回收文件放到默认回收目录，或用 --sheet-a/--sheet-b 指定路径')
        payload, _, _ = human_analysis(args.sheet_a, args.sheet_b, args.adjudication)
        md = human_report(payload)
        save_outputs('盲评分析结果', md, payload)
        master_md, master_data = master_report(payload)
        save_outputs('主结果表', master_md, master_data)
        print(md)
        print(master_md)


if __name__ == '__main__':
    main()