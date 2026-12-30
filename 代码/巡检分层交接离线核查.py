"""核对分层协议真实输出及程序派生结果；不调用API，不作独立语义评分。"""
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter
import hashlib
import json
import 巡检分层交接验收 as runner

ROOT=Path(__file__).resolve().parent.parent
STAGE=runner.STAGE
OUT=STAGE/'本地核查/真实运行核查.json'


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    if OUT.exists():raise FileExistsError('核查原件已存在，不覆盖')
    lock=runner.check_lock();dirs=[p for p in (STAGE/'运行结果').iterdir() if p.is_dir()]
    if len(dirs)!=1:raise ValueError('只接受这一轮冻结运行，不按结果选轮次')
    folder=dirs[0];run=read(folder/'运行汇总.json');checks=[];answers=[];rows=[];starts={}
    before={str(p.relative_to(ROOT)):sha(p) for p in folder.rglob('*') if p.is_file()}

    def check(name,passed,detail=None):
        checks.append({'name':name,'passed':bool(passed),'detail':detail})

    check('按冻结顺序运行C01两分支',[(r['case_id'],r['method']) for r in run['results']]==[('C01','roles'),('C01','fixed')])
    check('包、契约与设置快照一致',sha(folder/'共同证据包快照.json')==lock['package_sha256'] and sha(folder/'字段契约快照.json')==lock['contract_sha256'] and sha(folder/'设置冻结快照.json')==sha(runner.LOCK))
    pre=read(STAGE/'运行前来源核查.json');changed=[x['path'] for x in pre['old_raw_files'] if sha(ROOT/x['path'])!=x['sha256']]
    check('前轮原始运行文件未变',not changed,{'files':len(pre['old_raw_files']),'changed':changed})
    for row in run['results']:
        local=folder/('C01_'+row['method']);reqfiles=sorted(local.glob('*_请求.json'));answerfiles=sorted(local.glob('*_回答.json'))
        check(row['method']+'实际调用数与预算匹配',len(reqfiles)==len(answerfiles)==row['calls_used']<=3)
        store=runner.LayeredEvidence('C01',row['method'],STAGE/'本地核查');actual=[]
        for i,(qfile,afile) in enumerate(zip(reqfiles,answerfiles)):
            q=read(qfile);answer=read(afile);actual.append(answer);answers.append(answer)
            store.images={im['image_id']:im for im in q['images']}
            _,rebuilt=runner.request_payload(store,q['task'],q['input_data']['own_previous_messages'],q['max_tokens'],q['role'])
            check(str(qfile.relative_to(folder))+'请求可重建',rebuilt==q)
            check(str(qfile.relative_to(folder))+'同契约同上限且无人工参考',q['protocol_id']==runner.protocol.PROTOCOL_ID and q['rule']==runner.protocol.RULE and q['max_tokens']==lock['output_limits'][i] and q['manual_reference_included'] is False)
            check(str(afile.relative_to(folder))+'保留原始接口响应',answer['transport']==read(local/afile.name.replace('_回答.json','_接口原始响应.json')))
            scope=q['input_data']['current_reviewer_scope']
            check(str(qfile.relative_to(folder))+'当前供图范围真实',scope['actually_supplied_image_ids']==[im['image_id'] for im in q['images']])
            if i==0:starts[row['method']]={k:q['input_data'][k] for k in ['initial_model_record','retrieved_records','claim_catalog','historical_source_model_scopes']}
        actions=[x['parsed'] for x in actual[:2] if isinstance(x.get('parsed'),dict) and x['parsed'].get('action')=='QUERY']
        returns=[e for e in row['actual_tool_returns'] if e['origin']=='model_query']
        check(row['method']+'自主查询与工具返回对应',len(actions)==len(returns)==row['model_query_batches'] and all(a['request']==b['request'] and a['question']==b['question'] for a,b in zip(actions,returns)))
        native=actual[-1].get('parsed') if len(actual)==3 else None
        if isinstance(native,dict) and row['program_validation'] is not None:
            check(row['method']+'分层校验结果可重复',runner.protocol.validate_result(native,store)==row['program_validation'])
            check(row['method']+'状态变化由程序重算一致',runner.protocol.derive_changes(native,store)==row['program_derived_changes'])
            changes=row['program_derived_changes']['comparisons']
            check(row['method']+'旧对象/对应缺失状态没有补造',all(c['state_change']=='not_comparable' and c['before_value'] is None for c in changes if c['target_field']!='/reading/value_celsius'))
        rows.append({'method':row['method'],'calls':row['calls_used'],'model_query_batches':row['model_query_batches'],'targeted_crops':row['targeted_crops'],
                     'actual_tool_returns':row['actual_tool_returns'],'final_supplied_image_ids':list(store.images),
                     'proposed_handoff':native,'program_validation':row['program_validation'],'program_derived_changes':row['program_derived_changes'],
                     'source_answer':str(answerfiles[-1].relative_to(ROOT)) if len(actual)==3 else None,'semantic_score':None,'complete_handoff_pass':None})
    check('两分支起点、源主张目录及历史范围相同',starts.get('roles') is not None and starts.get('roles')==starts.get('fixed'))
    usage={k:sum((x.get('usage') or {}).get(k,0) for x in answers) for k in ['prompt_tokens','completion_tokens','total_tokens']}
    check('实际六次调用及usage与汇总一致',len(answers)==run['actual_api_calls']==6 and usage==run['usage'])
    low=(usage['prompt_tokens']*1.35+usage['completion_tokens']*4.05)/1e6;high=(usage['prompt_tokens']*2.7+usage['completion_tokens']*8.1)/1e6
    check('已有截图费率估计可重算',all(abs(a-b)<1e-10 for a,b in zip([low,high],run['cost']['gateway_estimated_off_peak_to_peak'])))
    check('原始运行文件未改写',before=={str(p.relative_to(ROOT)):sha(p) for p in folder.rglob('*') if p.is_file()})
    report={'created_utc':datetime.now(timezone.utc).isoformat(),'kind':'新分层协议真实运行的离线完整性核查','API_calls_in_this_audit':0,
            'run_directory':str(folder.relative_to(ROOT)),'all_integrity_checks_passed':all(c['passed'] for c in checks),'checks':checks,
            'actual_API_calls':len(answers),'run_complete':run['complete'],'results':rows,'usage':usage,'total_api_seconds':run['total_api_seconds'],
            'returned_model_counts':dict(Counter(x.get('returned_model') for x in answers)),'cost_estimate_off_peak_to_peak':[low,high],
            'actual_charge':None,'currency':'页面金额单位；实际币种与扣费待账单','new_native_protocol_outputs':sum(isinstance(x['proposed_handoff'],dict) and x['proposed_handoff'].get('protocol_id')==runner.protocol.PROTOCOL_ID for x in rows),
            'semantic_scoring_done':False,'complete_handoff_pass_rate':None,'collaboration_benefit_estimated':False,
            'human_reference_or_supplement_answers_loaded':False,'formal_candidates_used':False,
            'raw_files':[{'path':p,'sha256':h} for p,h in before.items()]}
    OUT.parent.mkdir(parents=True,exist_ok=True);OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ['checks','results','raw_files']},ensure_ascii=False))
    if not report['all_integrity_checks_passed']:
        print(json.dumps([c for c in checks if not c['passed']],ensure_ascii=False));raise SystemExit(1)


if __name__=='__main__':
    main()
