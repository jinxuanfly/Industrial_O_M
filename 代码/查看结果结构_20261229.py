import json
from pathlib import Path

paths = {
    'baseline': Path(r'E:\Industrial O&M\实验\Q1候选普查_20261202\扩样主实验_v04_20261222\运行结果_恢复04\运行汇总.json'),
    'v01': Path(r'E:\Industrial O&M\实验\Q1候选普查_20261202\机制消融三臂_v0_1_20261229_恢复01\运行结果\运行汇总.json'),
    'c2v02': Path(r'E:\Industrial O&M\实验\Q1候选普查_20261202\改进版C2_v0_2_网络恢复01_20261229\运行结果\运行汇总.json'),
}
for name, path in paths.items():
    d = json.loads(path.read_text(encoding='utf-8'))
    print(name, 'keys=', list(d.keys()))
    print(name, 'n_runs=', len(d.get('runs', [])), 'n_calls=', len(d.get('calls', [])))
    if d.get('runs'):
        print(name, 'run0 keys=', list(d['runs'][0].keys()))
        r = d['runs'][0]
        print(name, 'run0 cond=', r.get('condition'), r.get('arm_id'), r.get('case_id'))
        print(name, 'run0 vals=', {k: r.get(k) for k in ('final_used_for_scoring', 'strict_clean', 'route', 'stop_category')})
