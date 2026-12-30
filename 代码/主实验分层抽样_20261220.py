import csv, io, json, collections, random
from pathlib import Path
from openpyxl import load_workbook
from datetime import datetime

ROOT = Path(r'E:\Industrial O&M')
BASE = ROOT / '实验/Q1候选普查_20261202'
CAND = BASE / '候选表_228.csv'
MANIFEST = ROOT / '数据/实验来源/巡检采集分组清单.json'
LAB_A = BASE / '标注工作区/A/标注表_50例_A.xlsx'
FIVE = BASE / '主实验运行_v02/五例预跑_20261216/五例预跑选点.json'
OUT = BASE / '主实验主样本_20261220'
SEED = 20261220
CAP = 6
EXPLICIT_EXCLUDE = {'000779'}  # H01 已用于 11 月及 12 月 20 日先导，未在采集清单中标 used_in_development

rows = list(csv.DictReader(io.open(CAND, encoding='utf-8-sig')))
man = json.load(io.open(MANIFEST, encoding='utf-8'))
used = {p['key'].split(':')[-1]: bool(p.get('used_in_development')) for p in man['points']}
wb = load_workbook(LAB_A, data_only=True); ws = wb[wb.sheetnames[0]]
lab = {str(r[3]).strip().zfill(6): str(r[2]).strip() for r in list(ws.iter_rows(values_only=True))[1:] if r[3]}
train = [r for r in rows if r['split'] == 'train']; test = [r for r in rows if r['split'] != 'train']
free = [r for r in train if r['point_key'].rsplit('-', 1)[-1] not in lab]
clean = [r for r in free if not used.get(r['point_key'].rsplit('-', 1)[-1])]
five = json.load(io.open(FIVE, encoding='utf-8'))
five_tails = {c['tail'] for c in five['chosen']}
rem = [r for r in clean if r['point_key'].rsplit('-', 1)[-1] not in five_tails | EXPLICIT_EXCLUDE]

assert len(train) == 188 and len(test) == 40 and len(free) == 138 and len(clean) == 115, (len(train), len(test), len(free), len(clean))
assert len(rem) == 109, len(rem)
e_set = {t for t, v in lab.items() if v.startswith('E')}; s_set = {t for t, v in lab.items() if v.startswith('S')}
test_set = {r['point_key'].rsplit('-', 1)[-1] for r in test}
rem_set = {r['point_key'].rsplit('-', 1)[-1] for r in rem}
assert rem_set.isdisjoint(e_set | s_set | test_set)

by_dev = collections.defaultdict(list)
for r in rem:
    by_dev[r['device_id']].append(r['point_key'].rsplit('-', 1)[-1])
devs = sorted(by_dev)
rng = random.Random(SEED)
chosen = []
for d in devs:
    pts = sorted(by_dev[d]); k = min(CAP, len(pts))
    pick = sorted(rng.sample(pts, k))
    for t in pick:
        row = next(r for r in rem if r['point_key'].rsplit('-', 1)[-1] == t)
        chosen.append({k2: row[k2] for k2 in ('point_key','device_id','capture_date','recording_segment','labels_struct','labels_guard','has_visible','has_infrared','in_manifest_flag' if 'in_manifest_flag' in row else 'manifest_flag','sampled')})
        chosen[-1]['tail'] = t; chosen[-1]['used_in_development'] = False; chosen[-1]['explicit_exclude_checked'] = True
for i, c in enumerate(chosen, 1):
    c['slot'] = 'M%02d' % i
rec = {
    'created_at': datetime.now().isoformat(timespec='seconds'),
    'status': 'candidate_sample_pending_freeze',
    'seed': SEED, 'n': len(chosen), 'device_cap': CAP,
    'rule': 'free 138 经采集清单 used_in_development 排除 23 个、五例预跑 5 个及 H01 点位 000779 后余 109 个；按设备分层，台内按点位号排序后固定种子随机抽取，单台上限 6',
    'pool': {'train': len(train), 'test': len(test), 'free': len(free),
             'free_flagged_used_in_development': 23, 'free_after_flag': len(clean),
             'excluded_five_pilot': sorted(five_tails), 'excluded_explicit': sorted(EXPLICIT_EXCLUDE),
             'pool_after_exclusions': len(rem),
             'pool_devices': {d: len(v) for d, v in sorted(by_dev.items(), key=lambda kv: (-len(kv[1]), kv[0]))},
             'clean_devices_before_extra_exclusions': None},
    'realized': {'devices': dict(collections.Counter(c['device_id'] for c in chosen)),
                 'guard': dict(collections.Counter(c['labels_guard'] for c in chosen)),
                 'struct': dict(collections.Counter(c['labels_struct'] for c in chosen))},
    'overlap_check': {'with_E': sorted(rem_set & e_set), 'with_S': sorted(rem_set & s_set), 'with_test': sorted(rem_set & test_set)},
    'chosen': chosen,
}
OUT.mkdir(parents=True, exist_ok=True)
(OUT / '主样本选点_20.json').write_text(json.dumps(rec, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
with io.open(OUT / '主样本选点_20.csv', 'w', encoding='utf-8-sig', newline='') as f:
    w = csv.DictWriter(f, fieldnames=['slot','tail','point_key','device_id','capture_date','recording_segment','labels_struct','labels_guard','has_visible','has_infrared','manifest_flag','sampled'])
    w.writeheader()
    for c in chosen: w.writerow({k: c.get(k, '') for k in w.fieldnames})
print('n', len(chosen), 'devices', rec['realized']['devices'], 'guard', rec['realized']['guard'], 'struct', rec['realized']['struct'])
for c in chosen: print(c['slot'], c['tail'], c['device_id'], c['labels_guard'], c['labels_struct'], c['capture_date'])