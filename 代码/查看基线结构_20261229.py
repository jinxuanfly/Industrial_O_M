import json
from collections import Counter, defaultdict
from pathlib import Path
root = Path(r'E:\Industrial O&M')
base = json.loads((root/'实验/Q1候选普查_20261202/扩样主实验_v04_20261222/运行结果_恢复04/运行汇总.json').read_text(encoding='utf-8'))
sample = json.loads((root/'实验/Q1候选普查_20261202/扩展准备_20261221/评分主集_60_20261221_冻结.json').read_text(encoding='utf-8'))
import io
buf = io.StringIO()
def print(*args, **kwargs):
    buf.write(' '.join(str(a) for a in args) + '\n')
print('sample keys', list(sample.keys()))
# locate cases ids
ids = [c.get('id') for c in sample.get('cases', [])]
print('sample n', len(ids), 'first', ids[:5], 'last', ids[-5:])
by = defaultdict(list)
for r in base['runs']:
    by[r['condition']].append(r)
for k, rows in by.items():
    c = Counter(r['case_id'] for r in rows)
    print(k, 'n=', len(rows), 'unique=', len(c), 'dup_max=', max(c.values()), 'final_used=', sum(1 for r in rows if r.get('final_used_for_scoring')), 'first5=', [r['case_id'] for r in rows[:5]])
    # check repeated chunks
    print('  second half first5=', [r['case_id'] for r in rows[60:65]])
    # final_used among rows whose case_id in sample
    sub = [r for r in rows if r['case_id'] in set(ids)]
    print('  sample-match rows=', len(sub), 'final_used=', sum(1 for r in sub if r.get('final_used_for_scoring')))
    print('  sample-match unique=', len({r['case_id'] for r in sub}))
(root/'论文/_基线结构查看.txt').write_text(buf.getvalue(), encoding='utf-8')