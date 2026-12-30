#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""冻结 gpt-6.1-sol 跨模型复现的 40 点子集（离线，不调用 API）。

选择规则在查看 GPT 输出前固定：取扩样主样本 120 点中已冻结 split=test 的全部 40 点。
只冻结清单，不修改 120 点主样本、v0.3 预登记或任何旧文件。
"""
import csv
import hashlib
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE = Path(r'E:\Industrial O&M\实验\Q1候选普查_20261202')
SRC = BASE / '扩展准备_20261221' / '扩样主样本_120_20261221_冻结.json'
OUT = BASE / '跨模型准备_20261223'
JSON_OUT = OUT / '跨模型复现子集_40_20261223_冻结.json'
CSV_OUT = OUT / '跨模型复现子集_40_20261223_冻结.csv'
RECORD = OUT / '跨模型复现子集_40_20261223_冻结记录.md'


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def main():
    if OUT.exists():
        raise FileExistsError('输出目录已存在，不覆盖: ' + str(OUT))
    OUT.mkdir(parents=True)
    sample = json.loads(SRC.read_text(encoding='utf-8'))
    entries = sample['chosen']
    test = [e for e in entries if e.get('split') == 'test']
    if len(test) != 40:
        raise ValueError(f'预期 test 40 点，实际 {len(test)}')
    slots = [e['slot'] for e in test]
    if sorted(slots) != [f'N{i:03d}' for i in range(1, 41)]:
        raise ValueError('test 40 点不是 N001—N040，需另立分层规则: ' + str(slots[:10]))
    frozen_at = datetime.now(timezone(timedelta(hours=8))).isoformat()
    payload = {
        'status': 'frozen',
        'frozen_at': frozen_at,
        'name': 'gpt61_cross_model_replication_40',
        'dataset': sample.get('dataset', 'InspecSafe-V1'),
        'n': 40,
        'selection_rule': '从扩样主样本120点中取已冻结 split=test 的全部40点（N001—N040）；不按任何模型结果调整，不改变点位或参考。',
        'source_sample': {
            'file': str(SRC),
            'sha256': sha256_file(SRC),
            'frozen_at': sample.get('frozen_at'),
            'n_total': len(entries),
            'split_counts': {'test': len(test), 'train': len(entries) - len(test)},
        },
        'model': {
            'requested': 'gpt-6.1-sol',
            'provider': 'OpenAI via Konjac',
            'endpoint': 'https://www.konjac.ai/v1/chat/completions',
            'coverage': '40个预先指定的同批点位子集；排在deepseek 120点主模型完成之后',
            'shared_observation': '由GPT自己生成共同视觉观察，不得输入deepseek生成的共同观察',
            'temperature': 0,
            'response_format': {'type': 'json_object'},
            'max_tokens_each_call': 1800,
            'note': '参数差异与reasoning_effort按实际运行登记；费用单独报告',
        },
        'conditions': ['C0_single_agent', 'C1_sequential_mas', 'C2_proposed'],
        'budget_calls_max': 400,
        'budget_calls_estimate': 298,
        'boundary': '40点是跨模型机制复现的最小必要子集，不替代120点主实验，不改变main模型的推断样本。',
        'not_for_model_input': True,
        'entries': test,
    }
    JSON_OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    columns = ['slot', 'tail', 'point_key', 'split', 'source_pool', 'device_id', 'capture_date',
               'recording_segment', 'labels_struct', 'labels_guard', 'has_visible', 'has_infrared']
    with CSV_OUT.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        for e in test:
            w.writerow({k: e.get(k, '') for k in columns})
    json_sha = sha256_file(JSON_OUT)
    csv_sha = sha256_file(CSV_OUT)
    record = f'''# gpt-6.1-sol 跨模型复现 40 点子集冻结记录

冻结时间：{frozen_at}。

- 来源：`扩样主样本_120_20261221_冻结.json`（sha256 `{payload['source_sample']['sha256']}`）。
- 规则：取该 120 点中已冻结 `split=test` 的全部 40 点（N001—N040）；在查看任何 GPT 输出前固定，不按模型结果调整。
- 规模：40 点；对应本批三条件，最多 40×3=120 条条件运行；v0.3 预算上限 400 次新请求，估算约 298 次。
- 模型：`gpt-6.1-sol`，由 GPT 自己生成共同视觉观察，不接收 deepseek 共同观察；参数与实际返回模型另行登记。
- 用途：跨模型机制复现的最小必要子集；不替代 120 点主实验，不并入主模型推断。
- 文件摘要：JSON `{json_sha}`；CSV `{csv_sha}`。
- 说明：本冻结只写子集清单，不修改主样本、v0.3 预登记、参考或主实验结果；尚未调用 GPT。
'''
    RECORD.write_text(record, encoding='utf-8')
    print(json.dumps({
        'out': str(OUT), 'n': len(test), 'slots': [test[0]['slot'], test[-1]['slot']],
        'json_sha256': json_sha, 'csv_sha256': csv_sha,
        'device_id': {d: sum(1 for e in test if str(e.get('device_id')) == d) for d in sorted({str(e.get('device_id')) for e in test})},
        'labels_struct': {l: sum(1 for e in test if e.get('labels_struct') == l) for l in sorted({e.get('labels_struct') for e in test})},
        'labels_guard': {l: sum(1 for e in test if e.get('labels_guard') == l) for l in sorted({e.get('labels_guard') for e in test})},
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()