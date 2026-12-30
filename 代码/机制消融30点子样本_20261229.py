"""从60点语义主集抽取30点分层辅助子样本（固定规则，不调用API）。"""
import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(r'E:\Industrial O&M')
SOURCE = ROOT / '实验/Q1候选普查_20261202/扩展准备_20261221/评分主集_60_20261221_冻结.json'
OUT = ROOT / '论文/机制消融30点子样本_20261229_冻结.json'
SEED = 20261229
TARGET_N = 30


def stratum_key(entry):
    return f"{entry['device_id']}|{entry['labels_guard']}"


def main():
    data = json.loads(SOURCE.read_text(encoding='utf-8'))
    entries = data['entries']
    if len(entries) != 60:
        raise ValueError('源样本不是60点')
    groups = defaultdict(list)
    for e in entries:
        groups[stratum_key(e)].append(e['slot'])
    keys = sorted(groups)
    sizes = {k: len(groups[k]) for k in keys}
    # 每层先保底1点，剩余按源规模比例用最大余数法分配。
    quotas = {k: 1 for k in keys}
    remaining = TARGET_N - len(keys)
    base = {k: remaining * sizes[k] / len(entries) for k in keys}
    floors = {k: int(base[k]) for k in keys}
    for k in keys:
        quotas[k] += floors[k]
    leftover = remaining - sum(floors.values())
    order = sorted(keys, key=lambda k: (-(base[k] - floors[k]), k))
    for k in order[:leftover]:
        quotas[k] += 1
    if sum(quotas.values()) != TARGET_N:
        raise ValueError('配额合计不是30')
    selected = {}
    for k in keys:
        pool = sorted(groups[k])
        seed_bytes = hashlib.sha256(f'{SEED}|{k}'.encode()).hexdigest()[:16]
        rng = random.Random(int(seed_bytes, 16))
        selected[k] = sorted(rng.sample(pool, quotas[k]))
    all_slots = sorted(s for vals in selected.values() for s in vals)
    if len(all_slots) != TARGET_N or len(set(all_slots)) != TARGET_N:
        raise ValueError('抽中清单数量或重复异常')
    out = {
        'status': 'frozen',
        'created': '2026-12-29',
        'source_file': str(SOURCE.relative_to(ROOT)).replace('\\', '/'),
        'source_sha256': hashlib.sha256(SOURCE.read_bytes()).hexdigest(),
        'seed': SEED,
        'target_n': TARGET_N,
        'rule': '设备×防护标签分层；每非空层至少1点；剩余23点按层规模占60点比例用最大余数法分配，余数并列按层键排序；层内按slot排序后用SHA-256(seed|stratum)前16位十六进制作随机种子，random.Random.sample无放回抽取。',
        'strata': [{
            'stratum': k,
            'device_id': k.split('|')[0],
            'labels_guard': k.split('|')[1],
            'size': sizes[k],
            'quota': quotas[k],
            'selected': selected[k],
        } for k in keys],
        'selected_slots': all_slots,
        'selected_count': len(all_slots),
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'out': str(OUT), 'n': len(all_slots), 'slots': all_slots}, ensure_ascii=False))


if __name__ == '__main__':
    main()