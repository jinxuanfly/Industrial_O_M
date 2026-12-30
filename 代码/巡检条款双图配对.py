"""H01/H02 双图配对开发试行。每分支两次调用。"""
import base64
import json
from pathlib import Path

import 巡检条款双图试评 as pilot

base = pilot.base
ROOT = base.PROJECT
STAGE = ROOT / '实验/预实验/巡检条款双图对照准备_v0.1'
ORDER = [('H01', 'fixed'), ('H01', 'roles'), ('H02', 'roles'), ('H02', 'fixed')]
TASKS = ['Locate the target belt or idler, candidate structure and same-section evidence. Identify the earliest material gap. Output JSON with evidence and gaps.',
         'Check the previous observations against the supplied original images. Produce the final handoff using the R01 fields. If the target itself is uncertain, address it before the relationship.']


def main():
    manifest = base.read(STAGE/'候选登记.json')
    cases = {c['case']: c for c in manifest['cases']}
    out = STAGE/'配对试行_v0.1'
    key = base.get_key()
    out.mkdir(exist_ok=False)
    base.save(out/'事前登记.json', {'order': ORDER, 'tasks': TASKS, 'rule': pilot.PROMPT,
              'manifest_sha256': base.sha(STAGE/'候选登记.json'), 'max_calls': 8,
              'max_tokens': 1200, 'reference_in_input': False, 'retries': 0,
              'comparison': '同供图同任务顺序与预算，仅变更角色分工提示'}, exclusive=True)
    prices = base.read(base.PRICES)
    for cid, method in ORDER:
        previous = None
        for step, task in enumerate(TASKS):
            role = ('inspection reviewer' if method == 'fixed' else ('evidence collector', 'handoff verifier')[step])
            parts = [{'type':'text','text':pilot.PROMPT+'\n'+task},
                     {'type':'text','text':json.dumps({'previous_observation': previous}, ensure_ascii=False)}]
            for im in cases[cid]['views']:
                path = STAGE/im['image']
                if base.sha(path) != im['image_sha256']:
                    raise ValueError('图像摘要变化')
                parts.extend([{'type':'text','text':'image_id='+im['mode']}, {'type':'image_url','image_url':{
                    'url':'data:image/png;base64,'+base64.b64encode(path.read_bytes()).decode(), 'detail':'high'}}])
            payload = {'model':base.DEFAULT_MODEL,'temperature':0,'max_tokens':1200,'thinking':{'type':'disabled'},
                       'response_format':{'type':'json_object'},'messages':[{'role':'system','content':'Role: '+role},
                       {'role':'user','content':parts}]}
            stem = out/f'{cid}_{method}_{step+1}'
            base.save(stem.with_suffix('.request.json'), {'role':role,'rule':pilot.PROMPT,'task':task,
                      'previous_observation':previous,'images':cases[cid]['views'],'model':base.DEFAULT_MODEL,
                      'temperature':0,'max_tokens':1200}, exclusive=True)
            raw = base.api_request(base.ENDPOINT,key,payload)
            base.save(stem.with_suffix('.response.json'),raw,exclusive=True)
            if not raw['transport_ok']:
                return
            response = json.loads(raw['response_text']); choice = response['choices'][0]
            previous = choice['message']['content']
            base.save(stem.with_suffix('.result.json'), {'answer':previous,'model':response.get('model'),
                      'finish_reason':choice.get('finish_reason'),'usage':response.get('usage'),
                      'cost':base.cost(response.get('usage') or {},prices)},exclusive=True)


if __name__ == '__main__':
    main()
