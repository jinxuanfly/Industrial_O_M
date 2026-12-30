"""C01网格证据接入验收：相同证据、v2原判据和预算，最多6次真实调用。"""
import argparse
import json
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta
import 巡检网格共同证据 as evidence
import 巡检共享证据配对验收 as paired

base = evidence.base
VERSION = 'grid-handoff-development-v1.0'
STAGE = evidence.STAGE
LOCK = STAGE/'C01交接设置冻结.json'
LIMITS = paired.LIMITS


class GridBranchEvidence(paired.BranchEvidence):
    def __init__(self,cid,method,folder):
        self.service=evidence.GridSharedVisualEvidence();self.cid=cid;self.method=method;self.folder=folder
        self.images={};self.records={};self.events=[];self.model_query_batches=0;self.crops=0
        self.initial=self.service.record(cid,'initial','shared_start','两分支共同旧记录，旧记录已见过RGB')
        self.records['initial']=self.initial
        self.records['new_observation']=self.service.record(cid,'new_observation','shared_update','两分支共同接收真实网格视觉观察；其主张仍须核验')

    def region_catalog(self):
        rows=super().region_catalog()
        for row in rows:
            im=self.images.get(row['image_id'])
            if not im or not row['image_id'].endswith('_EXTRA1'):
                continue
            b=row['box_pixels'];t=im['transform'];l,top,_,_=t['crop_box_in_parent_pixels'];sx,sy=t['scale_xy']
            row.update({'parent_image_id':im['parent_image_id'],'box_in_original_pixels':[b[0]/sx+l,b[1]/sy+top,b[2]/sx+l,b[3]/sy+top],
                        'source_family':self.cid+'/'+im['parent_image_id'],'provenance_note':'实际请求得到的同源裁片，不是独立采集'})
        return rows


def branch(cid,method,folder,key,prices):
    store=GridBranchEvidence(cid,method,folder);calls=[];validation=None;handoff=None;stop='完成三阶段'
    try:
        if method=='fixed':
            cat=store.catalog();store.fetch({'image_ids':[i['image_id'] for i in cat['images']],'record_ids':[],'crop':None},'controller_fixed_checklist','按预先清单读取同一可用池；不是模型自主请求')
            first_task='Use the fixed checklist to inspect the supplied evidence. Reading, marked object, cross-view landmarks, source validity. Request further registered evidence only if needed. '+paired.QUERY_SCHEMA
            first_role='central_reviewer'
        else:
            first_task='Inspect the common initial record, the same supplied updated observation, and evidence catalogue. Review the update; select which original images are needed to verify reading, marked object and correspondence. No images are supplied yet. Both records are already supplied; you may inspect any registered image using the same tools as the fixed workflow. '+paired.QUERY_SCHEMA
            first_role='review_coordinator'
        first=paired.invoke(store,folder,'01_初审或请求',first_task,[],LIMITS[0],first_role,key,prices);calls.append(first);paired.process_action(first,store)
        second_task='Review currently retrieved source evidence against the initial model record. State conflicts, defensible links and gaps; request one additional registered view or record if useful. Do not force a request. '+paired.QUERY_SCHEMA
        second=paired.invoke(store,folder,'02_核验或补看',second_task,[first['parsed']],LIMITS[1],'central_reviewer' if method=='fixed' else 'evidence_verifier',key,prices);calls.append(second);paired.process_action(second,store)
        final=paired.invoke(store,folder,'03_候选交接',paired.FINAL_SCHEMA,[first['parsed'],second['parsed']],LIMITS[2],'central_reviewer' if method=='fixed' else 'handoff_summarizer',key,prices);calls.append(final)
        if not final['transport']['transport_ok'] or final.get('parse_error') or not isinstance(final.get('parsed'),dict):
            raise ValueError('最终回答无效')
        validation=paired.validate_handoff(final['parsed'],store)
        if validation['candidate_eligible']:handoff=final['parsed']
        else:stop='交接被程序拦截；原话保留'
    except (ValueError,KeyError,TypeError) as exc:
        stop='流程停止并保留失败: '+str(exc)
    row={'case_id':cid,'method':method,'package_sha256':store.service.package_sha256,'max_calls':3,'calls_used':len(calls),
         'model_query_batches':store.model_query_batches,'targeted_crops':store.crops,'stop_reason':stop,
         'available_image_ids':list(store.images),'available_records':{r:v['availability'] for r,v in store.records.items()},
         'actual_tool_returns':store.events,'actual_local_access_log':store.service.history,
         'call_summaries':[{'role':c['role'],'seconds':c['transport']['seconds'],'transport_ok':c['transport']['transport_ok'],
                            'usage':c.get('usage'),'returned_model':c.get('returned_model'),'cost':c.get('cost')} for c in calls],
         'program_validation':validation,'handoff_candidate':handoff,'human_reference_read':False,
         'semantic_acceptance':'pending；已见开发正向验收，不算主实验评分或协作收益'}
    base.save(folder/'分支轨迹与候选.json',row,exclusive=True);return row


def code_hashes():
    mods=(sys.modules[__name__],evidence,evidence.shared,paired,evidence.grid,base,
          evidence.grid.diagnosis,evidence.grid.diagnosis.audit,evidence.grid.diagnosis.geometry)
    return {base.rel(Path(m.__file__)):base.sha(Path(m.__file__)) for m in mods}


def check_sources():
    service=evidence.GridSharedVisualEvidence()
    if list(service.cases)!=['C01','R03','C03']:
        raise ValueError('共同包三例目录变化')
    for cid,c in service.cases.items():
        for im in c['images']:service.image(cid,im['image_id'],'offline_check','本地来源校验，不调用模型')
        for rid in c['records']:service.record(cid,rid,'offline_check','本地源回答校验，不调用模型')
        service.regions(cid)
    return service


def check_lock():
    lock=base.read(LOCK)
    if lock['code_sha256']!=code_hashes() or lock['package_sha256']!=base.sha(evidence.PACKAGE) or lock['prices_sha256']!=base.sha(base.PRICES):
        raise ValueError('冻结后代码、共同包或费用配置变化；停止，不静默重登记')
    return lock


def offline_check():
    service=check_sources();a=GridBranchEvidence('C01','fixed',STAGE/'本地预检');b=GridBranchEvidence('C01','roles',STAGE/'本地预检')
    if a.model_data()!=b.model_data():raise ValueError('两分支共同输入不一致')
    shared_hash=evidence.shared.stable_hash(a.model_data());catalog=a.catalog()
    request={'image_ids':[im['image_id'] for im in catalog['images']],'record_ids':[],'crop':None}
    for store in (a,b):store.fetch(request,'offline_permission_check','仅核对同工具权限，不算模型QUERY')
    if a.model_data()!=b.model_data():raise ValueError('同样读取后返回不一致')
    region=service.regions('C01')['C01/new_observation/p1_RGB']
    if region['image_id']!='RGB_BL' or region['box_in_original_pixels']!=[420,1020,700,1340]:
        raise ValueError('C01真实源框映射不符，不修补')
    c3=service.record('C03','new_observation','offline_check','核对保留原话，无人工修正')
    raw_source=base.read(base.record_path(service.cases['C03']['records']['new_observation']['source_file']))
    if c3['model_claims']!=raw_source['parsed'] or not c3['final_support_allowed']:
        raise ValueError('C03不得按作者语义判断隔离或改写；结构检查结果应原样保留')
    return {'API_calls':0,'shared_start_hash':shared_hash,'same_inputs_and_rights':True,'images_per_case':8,
            'mapped_C01_RGB_box':region['box_in_original_pixels'],'C03_original_claim_preserved':True,
            'source_record_status_is_semantic_truth':False,'package_sha256':service.package_sha256}


def main():
    ap=argparse.ArgumentParser(description=__doc__);mode=ap.add_mutually_exclusive_group(required=True)
    for name in ('freeze','check','run'):mode.add_argument('--'+name,action='store_true')
    args=ap.parse_args()
    if args.freeze:
        if not evidence.PACKAGE.exists():evidence.freeze_package()
        check=offline_check();base.save(STAGE/'接口预检.json',check,exclusive=True)
        base.save(LOCK,{'created_utc':datetime.now(timezone.utc).isoformat(),'version':VERSION,'package_sha256':base.sha(evidence.PACKAGE),
                       'code_sha256':code_hashes(),'prices_sha256':base.sha(base.PRICES),'execution_cases':['C01'],
                       'case_selection':'网格诊断后有意选择已有正向候选做接入验收，选择发生在本轮结果出现前；不用于性能或收益估计',
                       'method_order':['roles','fixed'],'max_calls':6,'max_calls_per_branch':3,'output_limits':list(LIMITS),
                       'same_v2_rule':True,'same_v2_handoff_validator':True,'automatic_retries':0,'formal_candidates_used':False,
                       'human_reference_in_input':False,'scope':'已有RGB暴露开发记录的观察更新，不是仅IR初稿或现场自然更正'},exclusive=True)
        print('已冻结C01两分支验收，API调用0次，后续最多6次');return
    lock=check_lock();check_sources()
    if args.check:
        print(json.dumps(offline_check(),ensure_ascii=False));return
    runs=STAGE/'运行结果'
    if runs.exists() and any(runs.iterdir()):raise FileExistsError('本冻结设置已有真实运行记录，停止重复调用')
    stamp=datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S_%f');folder=runs/stamp;folder.mkdir(parents=True,exist_ok=False)
    for p in lock['code_sha256']:
        source=base.record_path(p);(folder/source.name).write_bytes(source.read_bytes())
    (folder/'共同证据包快照.json').write_bytes(evidence.PACKAGE.read_bytes());(folder/'设置冻结快照.json').write_bytes(LOCK.read_bytes())
    run={'version':VERSION,'created_utc':datetime.now(timezone.utc).isoformat(),'development_only':True,'package_sha256':base.sha(evidence.PACKAGE),
         'lock_sha256':base.sha(LOCK),'prices':base.read(base.PRICES),'max_total_calls':6,'max_model_calls_per_branch':3,
         'same_output_limits':list(LIMITS),'model_requested':base.DEFAULT_MODEL,'endpoint':base.ENDPOINT,
         'same_update_record_mandatory':True,'reference_protocol':'registered_region_ids_with_parent_mapping',
         'human_reference_in_model_input':False,'formal_candidates_used':False,'automatic_retries':0,
         'case_selection':lock['case_selection'],'results':[],'complete':False}
    key=base.get_key();paired.save_run(folder,run)
    for method in lock['method_order']:
        local=folder/('C01_'+method);local.mkdir();row=branch('C01',method,local,key,run['prices'])
        run['results'].append(row);paired.save_run(folder,run)
        print(json.dumps({'case':'C01','method':method,'calls':row['calls_used'],'queries':row['model_query_batches'],
                                      'eligible':(row['program_validation'] or {}).get('candidate_eligible'),'stop':row['stop_reason']},ensure_ascii=False),flush=True)
        if any(not c['transport_ok'] for c in row['call_summaries']):return
    run['complete']=True;run['semantic_scoring']='pending；单例已见正向开发验收，不估计主实验性能或协作收益'
    paired.save_run(folder,run);print('保存位置:',folder)


if __name__=='__main__':
    main()
