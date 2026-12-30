"""R01真实案例交接试评，每点一次。"""
import base64
import json
from pathlib import Path
import 巡检视觉自动取证 as base

ROOT = base.PROJECT
OUT = ROOT / '实验/预实验/巡检条款交接试评'
PROMPT = '''You are preparing an inspection handoff for the next reviewer. Apply historical project screening card R01, inspired by GB 14784-2013 sections 1 and 4.1.3. This is a visual evidence sufficiency check. Locate the belt or idler and any candidate protective structure, identify its visible type and decide whether both can be linked to the same visible section. A nearby object does not establish correspondence. Return ready_for_clause_review only with both visible locations and a supported same-section relation, otherwise insufficient_evidence. Never infer absence from inability to locate. Give a concise actionable next check, preserving unknown equipment applicability and any missing site information. Do not determine compliance. Return JSON with decision, evidence (array of image regions described in plain language with observations), section_relation, critical_gap (null if none for screening), and next_check. Use only the supplied image. No human reference is supplied.'''


def main():
    source = ROOT / '实验/预实验/巡检新点位盲评/图片'
    key = base.get_key()
    OUT.mkdir(exist_ok=False)
    requests = []
    for cid in ('Q08', 'Q03'):
        path = source / (cid + '.jpg')
        payload = {'model': base.DEFAULT_MODEL, 'temperature': 0, 'max_tokens': 900,
                   'thinking': {'type': 'disabled'}, 'response_format': {'type': 'json_object'},
                   'messages': [{'role': 'user', 'content': [{'type': 'text', 'text': PROMPT},
                   {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + base64.b64encode(path.read_bytes()).decode(), 'detail': 'high'}}]}]}
        requests.append((cid, payload, {'case_id': cid, 'source': base.rel(path), 'sha256': base.sha(path), 'prompt': PROMPT,
                                      'model': base.DEFAULT_MODEL, 'temperature': 0, 'max_tokens': 900, 'thinking': 'disabled'}))
    base.save(OUT / '事前登记.json', {'requests': [log for _, _, log in requests], 'max_calls': 2, 'automatic_retries': 0,
              'selection': '既有R01判据下分别选两个已见开发点，验证输出是否可复核', 'stage': '开发试评',
              'human_reference_in_input': False}, exclusive=True)
    prices = base.read(base.PRICES)
    for cid, payload, _ in requests:
        raw = base.api_request(base.ENDPOINT, key, payload)
        base.save(OUT / (cid + '_原始响应.json'), raw, exclusive=True)
        if not raw['transport_ok']:
            break
        obj = json.loads(raw['response_text'])
        choice = obj['choices'][0]
        base.save(OUT / (cid + '_结果.json'), {'model': obj.get('model'), 'finish_reason': choice.get('finish_reason'),
                  'answer': choice['message']['content'], 'usage': obj.get('usage'), 'cost': base.cost(obj.get('usage') or {}, prices)}, exclusive=True)


if __name__ == '__main__':
    main()
