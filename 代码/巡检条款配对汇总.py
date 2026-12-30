"""H01/H02 配对离线汇总，保留原文和缺失评分。"""
import json
from pathlib import Path

from 巡检条款双图配对 import STAGE, ORDER, base


def main():
    out = STAGE/'配对试行_v0.1'
    replies = [base.read(p) for p in sorted(out.glob('*.response.json'))]
    results = [base.read(p) for p in sorted(out.glob('*.result.json'))]
    rows = []
    for cid, method in ORDER:
        path = out/f'{cid}_{method}_2.result.json'
        answer = None
        parsed = None
        if path.exists():
            answer = base.read(path)['answer']
            try:
                parsed = json.loads(answer)
            except (TypeError, ValueError):
                pass
        rows.append({'case':cid, 'method':method, 'answer':answer, 'parsed':parsed,
                     'independent_semantic_score':None})
    tokens = None
    if len(replies) == len(results) and all(type((r.get('usage') or {}).get('total_tokens')) is int for r in results):
        tokens = sum(r['usage']['total_tokens'] for r in results)
    estimates = [r['cost'].get('gateway_estimated_off_peak_to_peak') for r in results]
    report = {'actual_calls':len(replies), 'complete':len(results)==8 and all(r['parsed'] is not None for r in rows),
              'total_tokens':tokens,'api_seconds':round(sum(r['seconds'] for r in replies),3),
              'historical_rate_estimate': [round(sum(x[i] for x in estimates),8) for i in range(2)] if tokens is not None and all(estimates) else None,
              'actual_charge':None,'paired_rows':rows}
    base.save(out/'运行汇总.json',report,exclusive=True)
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':
    main()
