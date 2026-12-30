"""固定三例、两种局部视图条件；--freeze/--check不联网，--run最多6次。"""
import argparse
import base64
import copy
import hashlib
import json
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta
import 巡检视觉自动取证 as base
import 巡检对应能力诊断 as diagnosis

ROOT = Path(__file__).resolve().parent.parent
STAGE = ROOT/'实验/预实验/共同视觉证据接入/局部视图诊断'
MANIFEST = STAGE/'准备材料/样本清单.json'
LOCK = STAGE/'诊断设置冻结.json'
VERSION = 'grid-view-development-v1.0'
LIMIT = 1800
PROMPT = diagnosis.PROMPT + """
Additional protocol, identical in both input conditions:
Keep IR_object_status (identifiable, tentative, or unresolved) separate from same_instance_status. Add IR_object_status to the JSON schema. A cross-view gap does not erase an IR-only candidate. An identifiable IR object requires a nonempty marked_object_hypothesis and visible evidence under the point.
Use the physical structure and surrounding arrangement actually needed to distinguish visible candidates. A particular fastener, exact fin count, or sub-pixel center is not a universal prerequisite. Different bounding boxes alone do not establish a factual contradiction. An exact crop is a locating aid, not an independent observation.
If RGB_TL, RGB_TR, RGB_BL, or RGB_BR images are supplied, they are native-pixel 2x2 crops of RGB. A pair's RGB reference or RGB_object_evidence may cite a supplied RGB crop instead of RGB. box_pixels must then be LOCAL pixels of that named crop; its label states the deterministic parent transform. Never cite an absent crop or silently mix crop coordinates with parent coordinates.
The old_model_opinion field is null in both conditions. Derive observations from the supplied image pixels; do not invent an earlier judgment or a human reference. Output concise JSON only.
"""


def checked_cases():
    manifest = base.read(MANIFEST)
    if not manifest['development_only'] or [c['id'] for c in manifest['cases']] != ['C01','R03','C03']:
        raise ValueError('固定开发案例变化')
    if base.sha(ROOT/manifest['source_package']) != manifest['source_package_sha256']:
        raise ValueError('共同包已变化')
    for case in manifest['cases']:
        for im in case['base_images']+case['RGB_tiles']:
            if base.sha(ROOT/im['path']) != im['sha256']:
                raise ValueError('登记图像已变化')
    return manifest['cases']


def image_set(case, condition):
    if condition not in ('original_views','with_RGB_grid'):
        raise ValueError('未登记条件')
    return case['base_images'] + (case['RGB_tiles'] if condition=='with_RGB_grid' else [])


def request_for(case, condition):
    images = image_set(case,condition)
    data = {'automatic_marker_candidate_IR_pixels':case['automatic_marker_candidate'],'old_model_opinion':None}
    parts = [{'type':'text','text':PROMPT},{'type':'text','text':json.dumps(data,ensure_ascii=False)}]
    for im in images:
        label = {k:im[k] for k in ('image_id','size','parent_image_id','transform') if k in im}
        parts.extend([{'type':'text','text':json.dumps(label,ensure_ascii=False)},
                      {'type':'image_url','image_url':{'url':'data:image/png;base64,'+base64.b64encode((ROOT/im['path']).read_bytes()).decode('ascii'),'detail':'high'}}])
    payload = {'model':base.DEFAULT_MODEL,'messages':[{'role':'user','content':parts}], 'temperature':0,
               'thinking':{'type':'disabled'},'stream':False,'max_tokens':LIMIT,'response_format':{'type':'json_object'}}
    log = {'condition':condition,'prompt':PROMPT,'input_data':data,'images':images,'model_requested':base.DEFAULT_MODEL,
           'temperature':0,'thinking':{'type':'disabled'},'max_tokens':LIMIT,'manual_reference_included':False,
           'serialized_request_sha256':hashlib.sha256(json.dumps(payload,ensure_ascii=False).encode()).hexdigest()}
    return payload,log


def validate(obj, case, condition):
    if not isinstance(obj,dict):
        raise ValueError('回答不是对象')
    canonical = copy.deepcopy(obj); images = {im['image_id']:im for im in image_set(case,condition)}
    mappings = []; issues = []
    refs = [p.get('RGB') for p in canonical.get('landmark_pairs',[]) if isinstance(p,dict)] if isinstance(canonical.get('landmark_pairs'),list) else []
    refs.append(canonical.get('RGB_object_evidence'))
    for ref in refs:
        if not isinstance(ref,dict) or not str(ref.get('image_id','')).startswith('RGB_'):
            continue
        iid = ref['image_id']; im = images.get(iid)
        if im is None or not diagnosis.audit.valid_box(ref.get('box_pixels'),im['size']):
            issues.append('未提供的裁片或无效局部框；未尝试修补');continue
        raw = copy.deepcopy(ref); l,t,_,_ = im['transform']['crop_box_in_parent_pixels'];b=ref['box_pixels']
        ref['image_id']='RGB';ref['box_pixels']=[b[0]+l,b[1]+t,b[2]+l,b[3]+t]
        mappings.append({'raw_reference':raw,'canonical_reference':copy.deepcopy(ref),'transform':im['transform']})
    old_case = {'images':case['base_images'],'point_candidate':case['automatic_marker_candidate']}
    checked = diagnosis.validate(canonical,old_case)
    state = obj.get('IR_object_status')
    if state not in ('identifiable','tentative','unresolved'):
        issues.append('IR对象状态缺失或无效')
    if state=='identifiable' and (not isinstance(obj.get('marked_object_hypothesis'),str) or not obj['marked_object_hypothesis'].strip()):
        issues.append('IR可辨认状态没有对象候选')
    checked['issues'].extend(issues);checked['structure_valid'] = not checked['issues']
    checked.update({'coordinate_mappings':mappings,'canonical_parsed_for_geometry':canonical,
                    'note':'只转换已标明裁片且框合法的坐标，不剪裁、不猜单位；不改变原始回答或做语义修正'})
    return checked


def code_hashes():
    modules = (sys.modules[__name__],base,diagnosis,diagnosis.audit,diagnosis.geometry)
    return {base.rel(Path(m.__file__)):base.sha(Path(m.__file__)) for m in modules}


def check_lock():
    lock = base.read(LOCK)
    if lock['code_sha256'] != code_hashes() or lock['manifest_sha256'] != base.sha(MANIFEST) or lock['prices_sha256'] != base.sha(base.PRICES):
        raise ValueError('设置冻结后代码、清单或计价配置变化；不得静默沿用冻结')
    if lock['prompt_sha256'] != hashlib.sha256(PROMPT.encode()).hexdigest():
        raise ValueError('提示变化')
    return lock


def save_run(folder,run):
    usage = {k:sum((c.get('usage') or {}).get(k,0) for c in run['calls']) for k in ('prompt_tokens','completion_tokens','total_tokens')}
    # 没有返回usage的调用不以0填充为完整账。
    complete_usage = all(all(type((c.get('usage') or {}).get(k)) is int for k in usage) for c in run['calls'])
    run.update({'actual_api_calls':len(run['calls']),'usage':usage if complete_usage else {k:None for k in usage},
                'usage_complete':complete_usage,'total_api_seconds':round(sum(c['seconds'] for c in run['calls']),3)})
    run['cost']=base.cost(run['usage'],run['prices']);base.save(folder/'运行汇总.json',run)


def main():
    ap=argparse.ArgumentParser(description=__doc__);group=ap.add_mutually_exclusive_group(required=True)
    for name in ('freeze','check','run'):group.add_argument('--'+name,action='store_true')
    args=ap.parse_args();cases=checked_cases()
    if args.freeze:
        base.save(LOCK,{'created_utc':datetime.now(timezone.utc).isoformat(),'version':VERSION,'manifest_sha256':base.sha(MANIFEST),
                       'code_sha256':code_hashes(),'prompt_sha256':hashlib.sha256(PROMPT.encode()).hexdigest(),'prices_sha256':base.sha(base.PRICES),
                       'max_calls':6,'max_tokens':LIMIT,'automatic_retries':0,'no_old_opinion':True,'human_reference_in_input':False,
                       'cases':['C01','R03','C03'],'scope':'仅视觉工具诊断；不识别多智能体收益、不运行正式候选'},exclusive=True)
        print(json.dumps({'frozen':True,'API_calls':0,'max_future_calls':6},ensure_ascii=False));return
    lock=check_lock()
    if args.check:
        for case in cases:
            for condition in ('original_views','with_RGB_grid'):
                _,req=request_for(case,condition)
                print(json.dumps({'case':case['id'],'condition':condition,'images':len(req['images']),'old_opinion':None,'API_calls':0},ensure_ascii=False))
        return
    stamp=datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S_%f');folder=STAGE/'运行结果'/stamp;folder.mkdir(parents=True,exist_ok=False)
    for p in lock['code_sha256']:
        source=base.record_path(p);(folder/source.name).write_bytes(source.read_bytes())
    run={'version':VERSION,'created_utc':datetime.now(timezone.utc).isoformat(),'development_only':True,'lock_sha256':base.sha(LOCK),
         'manifest_sha256':base.sha(MANIFEST),'prices':base.read(base.PRICES),'max_api_calls':6,'automatic_retries':0,
         'semantic_scoring':'pending；程序通过和模型声称supported都不是独立评分','calls':[],'complete':False}
    key=base.get_key();save_run(folder,run)
    for index,case in enumerate(cases):
        order=('original_views','with_RGB_grid') if index%2==0 else ('with_RGB_grid','original_views')
        for condition in order:
            stem=case['id']+'_'+condition;payload,req=request_for(case,condition)
            base.save(folder/(stem+'_请求.json'),req,exclusive=True)
            transport=base.api_request(base.ENDPOINT,key,payload);base.save(folder/(stem+'_接口原始响应.json'),transport,exclusive=True)
            result={'case_id':case['id'],'condition':condition,'transport':transport,'semantic_acceptance':'pending'}
            if transport['transport_ok']:
                try:
                    response=diagnosis.audit.parse_json(transport['response_text']);choice=response['choices'][0];raw=choice['message']['content']
                    result.update({'returned_model':response.get('model'),'response_id':response.get('id'),'system_fingerprint':response.get('system_fingerprint'),
                                   'usage':response.get('usage'),'raw':raw,'finish_reason':choice.get('finish_reason')})
                    obj=diagnosis.audit.parse_json(raw);result.update({'parsed':obj,'validation':validate(obj,case,condition)})
                    if choice.get('finish_reason')!='stop':result['validation']['structure_valid']=False;result['validation']['issues'].append('非正常结束')
                except (ValueError,KeyError,TypeError,IndexError) as exc:result['parse_error']=str(exc)
            result['cost']=base.cost(result.get('usage') or {},run['prices'])
            base.save(folder/(stem+'_回答.json'),result,exclusive=True)
            row={'case_id':case['id'],'condition':condition,'file':base.rel(folder/(stem+'_回答.json')),'transport_ok':transport['transport_ok'],
                 'seconds':transport['seconds'],'usage':result.get('usage'),'returned_model':result.get('returned_model'),
                 'structure_valid':result.get('validation',{}).get('structure_valid',False),'same_instance_status':(result.get('parsed') or {}).get('same_instance_status') if isinstance(result.get('parsed'),dict) else None}
            run['calls'].append(row);save_run(folder,run);print(json.dumps(row,ensure_ascii=False),flush=True)
            if not transport['transport_ok']:return
    run['complete']=True;save_run(folder,run);print('保存位置:',folder)


if __name__=='__main__':
    main()
