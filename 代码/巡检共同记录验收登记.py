"""审计真实共同记录，按预先技术资格登记事件；不按语义答案选样，不调用API。"""
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter
import json
import 巡检正式共同记录准备 as preparation

base = preparation.base
adapter = preparation.adapter
ROOT = adapter.ROOT
STAGE = preparation.STAGE


def save(path, obj):
    adapter.save(path, obj)


def main():
    lock = preparation.check_lock()
    dirs = [p for p in (STAGE / '运行结果').iterdir() if p.is_dir()]
    if len(dirs) != 1: raise ValueError('只接受本冻结唯一运行，不按结果挑轮次')
    folder = dirs[0]; state = base.read(folder / '运行汇总.json')
    cases = preparation.selected_cases()
    ledger = base.read(adapter.LEDGER)
    reference = base.read(preparation.REFERENCE)
    packet = base.read(base.record_path(reference['reference_packet']))
    refs = {c['case_id']: c for c in packet['cases']}
    checks = []; native_rows = []; results = {}
    raw_hashes = {base.rel(p):base.sha(p) for p in folder.rglob('*') if p.is_file()}

    def check(name, passed, detail=None):
        checks.append({'name':name,'passed':bool(passed),'detail':detail})

    check('设置与参考冻结一致', state['lock_sha256'] == base.sha(preparation.LOCK)
          and base.sha(preparation.REFERENCE) == lock['reference_config_sha256'])
    check('保留唯一真实轮次', len(dirs) == 1)
    check('每阶段至多一次', len({(r['case_id'],r['stage']) for r in state['results']}) == len(state['results']) <= 4)
    observed_order = [(r['case_id'],r['stage']) for r in state['results']]
    skipped = [(r['case_id'],r['stage']) for r in state.get('unrun_steps',[])]
    check('实际调用与明确跳过覆盖预定步骤', sorted(observed_order+skipped) == sorted(preparation.ORDER) if state['complete'] else observed_order == preparation.ORDER[:len(observed_order)])
    for row in state['results']:
        cid, stage = row['case_id'], row['stage']; label = cid+'_'+stage
        results[(cid,stage)] = row
        request = base.read(folder/(label+'_请求.json'))
        _, rebuilt = adapter.request_for(cases[cid],stage)
        compared = dict(request)
        for key in ['case_id','dispatch','delivery_state_in_transport_record']: compared.pop(key,None)
        rebuilt = dict(rebuilt); rebuilt.pop('request_sent'); rebuilt.pop('API_calls')
        check(label+'按固定图片和提示可重建请求', compared == rebuilt)
        check(label+'实际模态范围正确', request['actual_scope']['input_modalities'] == (['IR'] if stage=='I' else ['IR','RGB']))
        check(label+'无初稿或人工参考输入', request['human_reference_included'] is False
              and request['previous_model_answer_included'] is False and request['input_data']['old_model_opinion'] is None
              and set(request['input_data']) == {'automatic_marker_candidate_IR_pixels','old_model_opinion','actual_image_scope'})
        answer_file = folder/(label+'_回答.json')
        check(label+'回答汇总与原始HTTP响应一致', base.read(answer_file) == row
              and base.read(folder/(label+'_接口原始响应.json')) == row['transport'])
        if row['transport']['transport_ok']:
            response = adapter.grid.diagnosis.audit.parse_json(row['transport']['response_text'])
            check(label+'原始内容与模型标识用量保留', response['choices'][0]['message']['content'] == row.get('raw')
                  and response.get('usage') == row.get('usage') and response.get('model') == row.get('returned_model'))
        obj = row.get('parsed'); validation = row.get('program_validation')
        if isinstance(obj,dict) and validation is not None:
            check(label+'解析来自真实原话', adapter.grid.diagnosis.audit.parse_json(row['raw']) == obj)
            computed = adapter.validate_initial(obj,cases[cid]) if stage=='I' else adapter.grid.validate(obj,cases[cid],'with_RGB_grid')
            check(label+'程序校验可重复', computed == validation)
        eligible = bool(row['transport']['transport_ok'] and not row.get('parse_error') and (validation or {}).get('structure_valid'))
        check(label+'资格依据结构非答案正确', eligible == row['structure_eligible'])
        check(label+'语义评分为空', row['semantic_score'] is None)
        native_rows.append({'case_id':cid,'stage':stage,'source_answer':base.rel(answer_file),
            'request_file':base.rel(folder/(label+'_请求.json')),'reading':obj.get('reading') if isinstance(obj,dict) else None,
            'IR_candidates':obj.get('candidates') if isinstance(obj,dict) else None,
            'joint_object_hypothesis':obj.get('marked_object_hypothesis') if isinstance(obj,dict) else None,
            'same_instance_model_claim':obj.get('same_instance_status') if isinstance(obj,dict) else None,
            'structure_eligible':eligible,'issues':(validation or {}).get('issues'),'semantic_score':None})
    usage_keys = ['prompt_tokens','completion_tokens','total_tokens']
    known = bool(state['results']) and all(type((r.get('usage')or{}).get(k)) is int for r in state['results'] for k in usage_keys)
    usage = {k:sum(r['usage'][k] for r in state['results']) if known else None for k in usage_keys}
    check('调用计数用量和估计可重算', state['actual_attempts'] == len(state['results']) <= 4
          and state['usage'] == usage and state['cost'] == base.cost(usage,state['prices']))
    check('核查未改写模型原始文件', raw_hashes == {base.rel(p):base.sha(p) for p in folder.rglob('*') if p.is_file()})
    if not all(c['passed'] for c in checks):
        save(STAGE/'验收失败记录.json',{'API_calls':0,'checks':checks,'event_selection_not_completed':True})
        raise ValueError('完整性核查失败，停止事件冻结，不改原始回答')
    # 仅初稿结构、既定预处理和已冻结参考决定入选；不读取U的语义内容作筛选。
    events = []; candidate_rows = []
    for index, candidate in enumerate(ledger['cases'],1):
        cid = candidate['case_id']; i = results.get((cid,'I')); u = results.get((cid,'U'))
        pre = cid in cases
        initial_ok = bool(i and i['structure_eligible'])
        reference_ok = refs[cid]['use_for_full_handoff_review']
        enrolled = bool(pre and initial_ok and reference_ok)
        reason = '入选：固定预处理、限定参考和真实初稿结构均合格' if enrolled else ('固定预处理未通过；候选仍保留' if not pre else '初稿技术资格未满足，原始输出或未运行状态保留')
        candidate_rows.append({'case_id':cid,'source_index':index,'preprocess_and_reference_material_ready':pre,
            'initial_attempted':i is not None,'initial_structure_eligible':i['structure_eligible'] if i else None,
            'paired_event_enrolled':enrolled,'reason':reason,'selection_uses_U_semantic_correctness':False})
        if enrolled:
            sources={}
            for phase,record in [('I',i),('U',u)]:
                if record is None:
                    sources[phase]={'status':'not_run','answer_file':None,'request_file':None,'no_model_answer_fabricated':True}
                else:
                    af=folder/(cid+'_'+phase+'_回答.json');qf=folder/(cid+'_'+phase+'_请求.json')
                    sources[phase]={'status':'available_for_review' if record['structure_eligible'] else 'quarantined_invalid_reference',
                        'answer_file':base.rel(af),'answer_sha256':base.sha(af),'request_file':base.rel(qf),'request_sha256':base.sha(qf),
                        'claim_truth_not_established':True}
            events.append({'event_id':cid+'-E01','case_id':cid,'original_candidate_index':index,
                'source_group':candidate['group'],'device_seen_in_project':candidate['device_seen_in_project'],
                'segment_status':candidate['segment_status'],'common_records':sources,
                'image_pool':adapter.image_set(cases[cid],'U'),
                'marker_tool_candidate':cases[cid]['automatic_marker_candidate'],
                'method_order':['fixed','roles'] if index%2 else ['roles','fixed'],
                'comparison_budget':{'model_calls_per_branch':3,'output_limits':[900,1800,2600],'automatic_retries':0},
                'evaluation_only_reference':{'file':base.rel(preparation.REFERENCE),'sha256':base.sha(preparation.REFERENCE),
                    'never_include_in_model_context':True},
                'source_scope_policy':'I实际只收到IR；U独立收到IR+RGB，不接收I或人工参考。公开录像的受控可用性阶段，不是自然现场更正。',
                'initial_answer_correctness_used_to_select':False,'U_semantic_correctness_used_to_select':False,
                'semantic_scores':None,'paired_model_calls_completed':False})
    audit={'checked_utc':datetime.now(timezone.utc).isoformat(),'API_calls_in_audit':0,
        'actual_attempts':state['actual_attempts'],'run_complete':state['complete'],'run_directory':base.rel(folder),
        'all_integrity_checks_passed':True,'checks':checks,'results':native_rows,'usage':usage,
        'api_seconds':state['total_api_seconds'],'cost':state['cost'],
        'returned_models':dict(Counter(r.get('returned_model') for r in state['results'])),
        'initial_qualifications':{cid:bool(results.get((cid,'I'),{}).get('structure_eligible')) for cid in cases},
        'paired_events_enrolled':len(events),'semantic_scoring_done':False,'full_handoff_pass_rate':None,
        'human_reference_in_model_inputs':False,'raw_files':[{'path':p,'sha256':h} for p,h in raw_hashes.items()]}
    save(STAGE/'真实准备验收.json',audit)
    target = STAGE.parent/'配对事件冻结_v0.1';target.mkdir(exist_ok=False)
    event_file=target/'事件清单.json'
    save(event_file,{'created_utc':datetime.now(timezone.utc).isoformat(),'candidate_count':4,
        'event_count':len(events),'candidate_account':candidate_rows,'events':events,
        'eligibility_frozen_before_paired_outputs':True,'paired_results_seen':False,'evaluation_reference_not_for_model':True,
        'scope':'首轮小规模配对事件，不是足够统计功效的最终论文样本量','API_calls_in_this_registration':0})
    save(target/'冻结清单.json',{'frozen_utc':datetime.now(timezone.utc).isoformat(),
        'event_file':base.rel(event_file),'event_file_sha256':base.sha(event_file),
        'reference_config_sha256':base.sha(preparation.REFERENCE),'preparation_lock_sha256':base.sha(preparation.LOCK),
        'selection_script_sha256':base.sha(Path(__file__)),'selection_rule':'固定预处理+既定参考可用+I结构合法；U失败或语义错误不删除事件',
        'event_count':len(events),'paired_API_calls':0,'future_changes_require_new_version':True})
    (target/'登记脚本快照.py').write_bytes(Path(__file__).read_bytes())
    print(json.dumps({k:v for k,v in audit.items() if k not in ['checks','results','cost','raw_files']},ensure_ascii=False))


if __name__=='__main__':main()
