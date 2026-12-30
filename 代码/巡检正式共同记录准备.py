"""按固定参考与预处理资格准备正式候选共同记录；两点最多4次，无重试。"""
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path
import json
import 巡检正式分阶段取证适配 as adapter

base = adapter.base
ROOT = adapter.ROOT
STAGE = ROOT / '实验/正式更正实验候选/主实验登记_v0.1/共同记录准备_v0.1'
LOCK = STAGE / '准备设置冻结.json'
MANIFEST = adapter.STAGE / 'F05_F08离线准备/样本清单.json'
REFERENCE = STAGE.parent / '参考冻结_v0.1/参考使用配置.json'
VERSION = 'formal-common-record-preparation-0.1'
ORDER = [('F07','I'),('F08','I'),('F07','U'),('F08','U')]


def hashes():
    return {**adapter.hashes(), base.rel(Path(__file__)):base.sha(Path(__file__))}


def selected_cases():
    adapter.check_lock()
    reference = base.read(REFERENCE)
    if base.sha(base.record_path(reference['reference_packet'])) != reference['reference_packet_sha256']:
        raise ValueError('参考包版本变化')
    if base.sha(base.record_path(reference['use_policy'])) != reference['use_policy_sha256']:
        raise ValueError('使用范围变化')
    manifest = base.read(MANIFEST)
    candidates = [c for c in manifest['cases'] if c['preprocess_eligible'] and c['id'] in reference['full_handoff_reference_points']]
    if [c['id'] for c in candidates] != ['F07','F08']:
        raise ValueError('固定候选资格变化，不临时另挑点')
    return {c['id']:c for c in candidates}


def offline_check():
    cases = selected_cases(); requests = []
    for cid, stage in ORDER:
        payload, request = adapter.request_for(cases[cid], stage)
        data = request['input_data']
        if set(data) != {'automatic_marker_candidate_IR_pixels','old_model_opinion','actual_image_scope'} or data['old_model_opinion'] is not None:
            raise ValueError('输入超出工具坐标和供图清单，不能混入参考')
        if request['actual_scope']['input_modalities'] != (['IR'] if stage=='I' else ['IR','RGB']):
            raise ValueError('实际模态不符合阶段')
        requests.append({'case_id':cid,'stage':stage,'image_ids':[im['image_id'] for im in request['images']],
                         'request_sha256':request['serialized_request_sha256']})
    return {'API_calls':0,'new_model_answers':0,'requests':requests,
            'human_reference_in_control_plane_only':True,'human_reference_in_model_payload':False,
            'paired_events_enrolled':None,'scope':'共同记录生成准备，不代表完整主实验运行或效果验收'}


def freeze():
    result = offline_check(); adapter.save(STAGE/'本地准备检查.json',result)
    adapter.save(LOCK,{'version':VERSION,'created_utc':datetime.now(timezone.utc).isoformat(),
        'code_sha256':hashes(),'manifest_sha256':base.sha(MANIFEST),'adapter_lock_sha256':base.sha(adapter.LOCK),
        'reference_config_sha256':base.sha(REFERENCE),'prices_sha256':base.sha(base.PRICES),
        'order':[list(x) for x in ORDER],'max_calls':4,'max_calls_per_case_per_stage':1,
        'max_tokens':adapter.LIMIT,'automatic_retries':0,'model_requested':base.DEFAULT_MODEL,
        'no_initial_record_supplied_to_U':True,'no_human_reference_in_model_input':True,
        'formal_candidate_preparation':True,'paired_enrollment_requires_initial_admissibility':True,
        'U_failure_does_not_remove_admitted_initial_record':True,'skip_U_only_if_I_structure_failed':True,
        'cost_plan':{'assumed_input_tokens_per_call':20000,'maximum_output_tokens':7200,
                     'historical_page_units_off_peak_to_peak':[0.13716,0.27432],
                     'hard_cost_cap':False,'actual_charge':None}})
    print('已冻结F07/F08共同记录准备，后续最多4次；本次0次API。')


def check_lock():
    obj = base.read(LOCK)
    if (obj['code_sha256']!=hashes() or obj['manifest_sha256']!=base.sha(MANIFEST)
        or obj['adapter_lock_sha256']!=base.sha(adapter.LOCK) or obj['reference_config_sha256']!=base.sha(REFERENCE)
        or obj['prices_sha256']!=base.sha(base.PRICES)):
        raise ValueError('冻结代码、图像、参考或费率变化，停止')
    selected_cases(); return obj


def save_run(folder, state):
    keys = ('prompt_tokens','completion_tokens','total_tokens'); rows = state['results']
    complete = bool(rows) and all(type((r.get('usage')or{}).get(k)) is int for r in rows for k in keys)
    state['actual_attempts'] = len(rows)
    state['usage'] = {k:sum(r['usage'][k] for r in rows) if complete else None for k in keys}
    state['usage_complete'] = complete
    state['total_api_seconds'] = round(sum(r['transport']['seconds'] for r in rows),3)
    state['cost'] = base.cost(state['usage'],state['prices'])
    base.save(folder/'运行汇总.json',state)


def run():
    lock = check_lock(); cases = selected_cases(); runs = STAGE/'运行结果'
    if runs.exists() and any(runs.iterdir()):raise FileExistsError('本冻结设置已运行，不重复生成')
    key = base.get_key()
    folder = runs/datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S_%f')
    folder.mkdir(parents=True,exist_ok=False)
    for p in lock['code_sha256']:
        source=base.record_path(p);(folder/source.name).write_bytes(source.read_bytes())
    for path,name in [(LOCK,'准备设置冻结快照.json'),(MANIFEST,'真实候选图像清单快照.json')]:
        (folder/name).write_bytes(path.read_bytes())
    # 参考仅留摘要作控制与评分来源，不复制进模型消息。
    state={'version':VERSION,'created_utc':datetime.now(timezone.utc).isoformat(),
           'formal_common_record_preparation':True,'paired_comparison_started':False,
           'lock_sha256':base.sha(LOCK),'reference_config_sha256':base.sha(REFERENCE),
           'prices':base.read(base.PRICES),'max_attempts':4,'results':[],'complete':False,
           'human_reference_in_model_input':False,'new_scores_created':0,'unrun_steps':[]}
    save_run(folder,state)
    for cid,stage in ORDER:
        if stage=='U':
            initial=next((r for r in state['results'] if r['case_id']==cid and r['stage']=='I'),None)
            if initial is None or not initial['structure_eligible']:
                skipped={'case_id':cid,'stage':'U','reason':'初稿未形成类型和引用合法的既有记录，仅据程序资格跳过，不根据答案正确性筛选',
                         'actual_model_call':False,'model_answer_created':False}
                adapter.save(folder/(cid+'_U_未执行记录.json'),skipped)
                state['unrun_steps'].append(skipped);save_run(folder,state);continue
        payload,q=adapter.request_for(cases[cid],stage); request=dict(q)
        request.pop('request_sent');request.pop('API_calls')
        request.update({'case_id':cid,'dispatch':'one_attempt_scheduled','delivery_state_in_transport_record':True})
        stem=cid+'_'+stage;adapter.save(folder/(stem+'_请求.json'),request)
        transport=base.api_request(base.ENDPOINT,key,payload)
        adapter.save(folder/(stem+'_接口原始响应.json'),transport)
        answer={'case_id':cid,'stage':stage,'transport':transport,'parsed':None,
                'program_validation':None,'semantic_score':None}
        if transport['transport_ok']:
            try:
                response=adapter.grid.diagnosis.audit.parse_json(transport['response_text'])
                choice=response['choices'][0];raw=choice['message']['content']
                answer.update({'raw':raw,'returned_model':response.get('model'),'response_id':response.get('id'),
                    'system_fingerprint':response.get('system_fingerprint'),'usage':response.get('usage'),
                    'finish_reason':choice.get('finish_reason')})
                obj=adapter.grid.diagnosis.audit.parse_json(raw);answer['parsed']=obj
                if not isinstance(obj,dict):raise ValueError('顶层非JSON对象')
                answer['program_validation']=(adapter.validate_initial(obj,cases[cid]) if stage=='I'
                    else adapter.grid.validate(obj,cases[cid],'with_RGB_grid'))
                if choice.get('finish_reason')!='stop':answer['parse_error']='非正常结束，不补全'
            except (ValueError,TypeError,KeyError,IndexError,AttributeError) as exc:
                answer['parse_error']=type(exc).__name__+': '+str(exc)
        answer['structure_eligible']=bool(transport['transport_ok'] and not answer.get('parse_error') and (answer['program_validation']or{}).get('structure_valid'))
        answer['cost']=base.cost(answer.get('usage')or{},state['prices'])
        adapter.save(folder/(stem+'_回答.json'),answer);state['results'].append(answer);save_run(folder,state)
        print(json.dumps({'case':cid,'stage':stage,'HTTP':transport['status'],'structure_eligible':answer['structure_eligible']},ensure_ascii=False),flush=True)
        if not transport['transport_ok']:
            state['stop_reason']='接口失败停止，不重试';save_run(folder,state);return
    state['complete']=True;state['completion_meaning']='计划步骤已执行或依技术资格明确记录跳过，不代表所有输出成功';save_run(folder,state);print('保存位置:',folder)


def main():
    parser=argparse.ArgumentParser(description=__doc__);mode=parser.add_mutually_exclusive_group(required=True)
    for name in ('freeze','check','run'):mode.add_argument('--'+name,action='store_true')
    args=parser.parse_args()
    if args.freeze:freeze()
    elif args.check:check_lock();print(json.dumps(offline_check(),ensure_ascii=False))
    else:run()


if __name__=='__main__':main()
