"""新IR-only初稿接入后的配对开发回放，最多18次，不重试、不调用正式候选。"""
import argparse
import json
from pathlib import Path
from datetime import datetime, timezone, timedelta
import 巡检分阶段证据接入 as evidence

layered = evidence.layered
paired = layered.paired
protocol = layered.protocol
base = evidence.base
invoke = layered.invoke
LIMITS = layered.LIMITS
VERSION = 'staged-paired-development-0.1'
STAGE = evidence.STAGE / '配对开发验收'
LOCK = STAGE / '开发设置冻结.json'
PLAN = [('C01','fixed'),('C01','roles'),('R03','roles'),('R03','fixed'),('C03','fixed'),('C03','roles')]

def branch(cid,method,folder,key,prices):
    store=evidence.StagedBranch(cid,method,folder);calls=[];validation=None;candidate=None;changes=None;stop='完成三阶段'
    try:
        if method=='fixed':
            store.fetch({'image_ids':[i['image_id'] for i in store.catalog()['images']],'record_ids':[],'crop':None},'controller_fixed_checklist','按同一清单预取，不计模型自主QUERY')
            task='Use the fixed checklist: displayed reading, marked object candidate, cross-view correspondence, and each required source claim. Inspect the supplied pixels; query more registered evidence only if needed. '+paired.QUERY_SCHEMA
            role='central_reviewer'
        else:
            task='Review the common old record and updated model claims using the shared field criteria. Select actual images needed to check the reading, point object and correspondence. No current images have yet been supplied. '+paired.QUERY_SCHEMA
            role='review_coordinator'
        first=invoke(store,folder,'01_初审或请求',task,[],LIMITS[0],role,key,prices);calls.append(first);paired.process_action(first,store)
        task='Check actual current evidence against the required claim_catalog entries. Keep candidate, correspondence and dispositions separate. Query further registered evidence only if useful; do not invent a query or a tool result. '+paired.QUERY_SCHEMA
        second=invoke(store,folder,'02_核验或补看',task,[first['parsed']],LIMITS[1],'central_reviewer' if method=='fixed' else 'evidence_verifier',key,prices);calls.append(second);paired.process_action(second,store)
        final=invoke(store,folder,'03_分层交接',protocol.FINAL_SCHEMA,[first['parsed'],second['parsed']],LIMITS[2],'central_reviewer' if method=='fixed' else 'handoff_summarizer',key,prices);calls.append(final)
        if not final['transport']['transport_ok'] or final.get('parse_error') or not isinstance(final.get('parsed'),dict):raise ValueError('最终回答无效')
        validation=protocol.validate_result(final['parsed'],store);changes=protocol.derive_changes(final['parsed'],store)
        if validation['candidate_eligible']:candidate=final['parsed']
        else:stop='分层交接未通过结构、来源或任务完成检查；原话保留'
    except (ValueError,KeyError,TypeError,IndexError) as exc:stop='流程停止并保留失败: '+str(exc)
    row={'case_id':cid,'method':method,'protocol_id':protocol.PROTOCOL_ID,'package_sha256':store.service.package_sha256,
         'calls_used':len(calls),'max_calls':3,'stop_reason':stop,'model_query_batches':store.model_query_batches,'targeted_crops':store.crops,
         'actual_tool_returns':store.events,'actual_local_access_log':store.service.history,
         'call_summaries':[{'role':c['role'],'seconds':c['transport']['seconds'],'transport_ok':c['transport']['transport_ok'],'usage':c.get('usage'),
                            'returned_model':c.get('returned_model'),'cost':c.get('cost')} for c in calls],
         'program_validation':validation,'handoff_candidate':candidate,'program_derived_changes':changes,
         'human_reference_read':False,'semantic_score':None,'complete_handoff_pass':None}
    base.save(folder/'分支轨迹与候选.json',row,exclusive=True);return row


def hashes():
    return {**evidence.ir.hashes(), **layered.code_hashes(),
            base.rel(Path(evidence.__file__)): base.sha(Path(evidence.__file__)),
            base.rel(Path(__file__)): base.sha(Path(__file__))}


def offline_check():
    evidence.ir.check_lock(); layered.check_lock()
    rows=[]
    service=evidence.StagedService()
    if list(service.cases)!=['C01','R03','C03']:raise ValueError('开发点目录变化')
    for cid in service.cases:
        fixed=evidence.StagedBranch(cid,'fixed',STAGE/'本地核查')
        roles=evidence.StagedBranch(cid,'roles',STAGE/'本地核查')
        if fixed.model_data()!=roles.model_data():raise ValueError('共同起点不同')
        scope=fixed.model_data()['historical_source_model_scopes']
        if scope['initial']['input_modalities']!=['IR'] or scope['new_observation']['input_modalities']!=['IR','RGB']:raise ValueError('历史源输入范围错误')
        for store in (fixed,roles):
            ids=[x['image_id'] for x in store.catalog()['images']]
            store.fetch({'image_ids':ids,'record_ids':[],'crop':None},'offline_permission_check','本地检查，不是模型查询')
        _,q1=layered.request_payload(fixed,protocol.FINAL_SCHEMA,[],LIMITS[-1],'offline_check')
        _,q2=layered.request_payload(roles,protocol.FINAL_SCHEMA,[],LIMITS[-1],'offline_check')
        if q1!=q2:raise ValueError('同证据同角色请求不同')
        rows.append({'case_id':cid,'source_scope':scope,'same_start_and_permissions':True,
                     'required_claims':[{'record_id':c['record_id'],'source_field_path':c['source_field_path']} for c in protocol.claim_catalog(fixed) if c['required_disposition']]})
    return {'API_calls':0,'new_model_answers':0,'cases':rows,'formal_candidates_used':False,'human_reference_included':False}


def freeze():
    check=offline_check();evidence.adapter.save(STAGE/'运行前检查.json',check)
    old=base.read(evidence.ir.STAGE/'真实运行核查.json')
    protected=list(old['raw_files'])
    package=base.read(evidence.PACKAGE)
    for case in package['cases']:
        for record in case['records'].values():
            for path_key,hash_key in [('source_file','source_sha256'),('source_request_file','source_request_sha256')]:
                protected.append({'path':record[path_key],'sha256':record[hash_key]})
    for row in protected:
        if base.sha(base.record_path(row['path']))!=row['sha256']:raise ValueError('旧原件变化')
    evidence.adapter.save(STAGE/'旧结果保护.json',{'API_calls':0,'raw_files':protected})
    evidence.adapter.save(LOCK,{'created_utc':datetime.now(timezone.utc).isoformat(),'version':VERSION,
        'code_sha256':hashes(),'package_sha256':base.sha(evidence.PACKAGE),'IR_profile_sha256':base.sha(evidence.ir.LOCK),
        'contract_sha256':base.sha(protocol.CONTRACT_PATH),'prices_sha256':base.sha(base.PRICES),
        'branch_plan':[list(x) for x in PLAN],'max_total_calls':18,'max_calls_per_branch':3,
        'same_output_limits':list(LIMITS),'max_model_query_batches':2,'max_targeted_crops':1,
        'automatic_retries':0,'model_requested':base.DEFAULT_MODEL,'endpoint':base.ENDPOINT,
        'scope':'已见开发点的证据可用性回放，不是自然现场更新，不是主实验',
        'source_time_policy':package['source_time_policy'],'U_new_calls':0,
        'same_prompts_and_rule_as_frozen_layered_branch':True,'branch_code_change':'只把证据类换为StagedBranch，保留三阶段任务与角色文本',
        'human_reference_in_model_input':False,'formal_candidates_used':False,
        'purpose':'真实IR-only初稿面对已存档双图观察后的逐主张处置、取证与交接路径；不要求全正确或协作胜出',
        'planning_estimate':{'assumed_input_tokens_per_call':20000,'maximum_output_tokens_total':31800,
            'historical_page_units_off_peak_to_peak':[0.61479,1.22958],'hard_charge_cap':False,'actual_charge':None}})
    print('已冻结6个分支，最多18次；旧双图观察不重复调用。')


def check_lock():
    obj=base.read(LOCK)
    if (obj['code_sha256']!=hashes() or obj['package_sha256']!=base.sha(evidence.PACKAGE)
        or obj['IR_profile_sha256']!=base.sha(evidence.ir.LOCK) or obj['contract_sha256']!=base.sha(protocol.CONTRACT_PATH)
        or obj['prices_sha256']!=base.sha(base.PRICES) or obj['branch_plan']!=[list(x) for x in PLAN]):raise ValueError('冻结设置变化，停止')
    evidence.ir.check_lock();layered.check_lock();return obj


def run():
    lock=check_lock();offline_check();runs=STAGE/'运行结果'
    if runs.exists() and any(runs.iterdir()):raise FileExistsError('已有本冻结轮次，不重复调用')
    key=base.get_key();folder=runs/datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S_%f');folder.mkdir(parents=True,exist_ok=False)
    for p in lock['code_sha256']:
        path=base.record_path(p);(folder/path.name).write_bytes(path.read_bytes())
    for path,name in [(LOCK,'设置冻结快照.json'),(evidence.PACKAGE,'开发回放证据包快照.json'),(protocol.CONTRACT_PATH,'字段契约快照.json')]:
        (folder/name).write_bytes(path.read_bytes())
    state={'version':VERSION,'created_utc':datetime.now(timezone.utc).isoformat(),'development_only':True,
        'lock_sha256':base.sha(LOCK),'package_sha256':base.sha(evidence.PACKAGE),'prices':base.read(base.PRICES),
        'results':[],'complete':False,'max_total_calls':18,'same_output_limits':list(LIMITS),
        'source_time_policy':lock['source_time_policy'],'automatic_retries':0,'new_U_calls':0,
        'human_reference_in_model_input':False,'formal_candidates_used':False}
    paired.save_run(folder,state)
    for cid,method in lock['branch_plan']:
        local=folder/(cid+'_'+method);local.mkdir();row=branch(cid,method,local,key,state['prices'])
        state['results'].append(row);paired.save_run(folder,state)
        print(json.dumps({'case':cid,'method':method,'calls':row['calls_used'],'eligible':(row['program_validation']or{}).get('candidate_eligible'),'stop':row['stop_reason']},ensure_ascii=False),flush=True)
        if any(not c['transport_ok'] for c in row['call_summaries']):
            state['stop_reason']='接口失败停止，不重试';paired.save_run(folder,state);return
    state['complete']=True;state['semantic_scoring']='pending；结构可用不代表语义通过，不估计协作收益'
    paired.save_run(folder,state);print('保存位置:',folder)


def main():
    parser=argparse.ArgumentParser(description=__doc__);mode=parser.add_mutually_exclusive_group(required=True)
    for name in ('freeze','check','run'):mode.add_argument('--'+name,action='store_true')
    args=parser.parse_args()
    if args.freeze:freeze()
    elif args.check:check_lock();print(json.dumps(offline_check(),ensure_ascii=False))
    else:run()


if __name__=='__main__':main()
