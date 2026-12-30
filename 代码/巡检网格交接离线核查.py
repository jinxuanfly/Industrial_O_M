"""核查C01真实两分支接入原件；只重建请求和引用，不再调用模型。"""
import hashlib
import json
from pathlib import Path
from collections import Counter
from datetime import datetime, timezone
import 巡检网格证据交接验收 as handoff

ROOT=Path(__file__).resolve().parent.parent
STAGE=handoff.STAGE
OUT=STAGE/'本地核查/真实交接核查.json'


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    if OUT.exists():raise FileExistsError('核查原件已存在，不覆盖')
    lock=handoff.check_lock();folders=[p for p in (STAGE/'运行结果').iterdir() if p.is_dir()]
    if len(folders)!=1:raise ValueError('本冻结设置应只有一轮真实运行')
    folder=folders[0];run=read(folder/'运行汇总.json');checks=[];answers=[];rows=[];starts={}
    before={str(p.relative_to(ROOT)):sha(p) for p in folder.rglob('*') if p.is_file()}

    def check(name,passed,detail=None):
        checks.append({'name':name,'passed':bool(passed),'detail':detail})

    check('仅C01两分支且调用未超6次',[(r['case_id'],r['method']) for r in run['results']]==[('C01','roles'),('C01','fixed')] and run['actual_api_calls']<=6)
    check('共同包与设置快照未改写',sha(folder/'共同证据包快照.json')==lock['package_sha256'] and sha(folder/'设置冻结快照.json')==sha(handoff.LOCK))
    pre=read(STAGE/'运行前核查.json');changed=[x['path'] for x in pre['prior_raw_files'] if sha(ROOT/x['path'])!=x['sha256']]
    check('调用前登记的旧原件未变',not changed,{'files':len(pre['prior_raw_files']),'changed':changed})
    for row in run['results']:
        local=folder/('C01_'+row['method']);requests=sorted(local.glob('*_请求.json'));files=sorted(local.glob('*_回答.json'))
        check(row['method']+'真实调用数匹配',len(requests)==len(files)==row['calls_used']<=3)
        store=handoff.GridBranchEvidence('C01',row['method'],STAGE/'本地核查')
        actual=[]
        for i,(reqfile,answerfile) in enumerate(zip(requests,files)):
            req=read(reqfile);answer=read(answerfile);actual.append(answer);answers.append(answer)
            store.images={im['image_id']:im for im in req['images']}
            _,rebuilt=handoff.paired.request_payload(store,req['task'],req['input_data']['own_previous_messages'],req['max_tokens'],req['role'])
            check(str(reqfile.relative_to(folder))+'请求可完整重建',rebuilt==req)
            check(str(reqfile.relative_to(folder))+'共享原规则和相同输出上限',req['rule']==handoff.paired.RULE and req['max_tokens']==lock['output_limits'][i] and req['manual_reference_included'] is False and req['package_sha256']==lock['package_sha256'])
            rawfile=local/answerfile.name.replace('_回答.json','_接口原始响应.json')
            check(str(answerfile.relative_to(folder))+'接口原文保留',answer['transport']==read(rawfile))
            if i==0:starts[row['method']]={k:req['input_data'][k] for k in ['initial_model_record','retrieved_records']}
        query=[c['parsed'] for c in actual[:2] if isinstance(c.get('parsed'),dict) and c['parsed'].get('action')=='QUERY']
        events=[e for e in row['actual_tool_returns'] if e['origin']=='model_query']
        check(row['method']+'真实QUERY与返回一一对应',len(query)==len(events)==row['model_query_batches'] and all(q['request']==e['request'] and q['question']==e['question'] for q,e in zip(query,events)))
        final=actual[-1].get('parsed') if len(actual)==3 else None
        if isinstance(final,dict) and row.get('program_validation') is not None:
            check(row['method']+'交接引用校验可重复',handoff.paired.validate_handoff(final,store)==row['program_validation'])
        rows.append({'method':row['method'],'calls':row['calls_used'],'model_query_batches':row['model_query_batches'],
                     'targeted_crops':row['targeted_crops'],'actual_tool_returns':row['actual_tool_returns'],
                     'proposed_handoff':final,'program_validation':row['program_validation'],
                     'source_answer':str(files[-1].relative_to(ROOT)) if len(actual)==3 else None,
                     'semantic_score':None,'stop_reason':row['stop_reason']})
    check('两分支共同旧记录与更新完全相同',starts.get('roles') is not None and starts.get('roles')==starts.get('fixed'))
    usage={k:sum((a.get('usage') or {}).get(k,0) for a in answers) for k in ['prompt_tokens','completion_tokens','total_tokens']}
    check('六次usage与汇总一致',len(answers)==run['actual_api_calls'] and usage==run['usage'])
    low=(usage['prompt_tokens']*1.35+usage['completion_tokens']*4.05)/1e6
    high=(usage['prompt_tokens']*2.7+usage['completion_tokens']*8.1)/1e6
    check('截图费率估计可重算',all(abs(a-b)<1e-10 for a,b in zip([low,high],run['cost']['gateway_estimated_off_peak_to_peak'])))
    service=handoff.evidence.GridSharedVisualEvidence();regions=service.regions('C01')
    point=regions['C01/new_observation/point']['box_in_original_pixels'];center=service.cases['C01']['marker_candidate']['center_pixels']
    geometry={'new_point_parent_box':point,'automatic_marker_center':center,'center_inside':point[0]<=center[0]<=point[2] and point[1]<=center[1]<=point[3],
              'interpretation':'几何包含不确认对象类别，但源框差异本身不证明测点错位或缺少独立证据'}
    check('新观察点框包含自动测点中心',geometry['center_inside'],geometry)
    c3=service.cases['C03']['records']['new_observation'];source=read(ROOT/c3['source_file'])
    check('C03可疑描述未改写或按作者答案隔离',c3['parsed_model_claims']==source['parsed'] and c3['availability']=='available_for_review')
    check('本轮全部运行原件未变',before=={str(p.relative_to(ROOT)):sha(p) for p in folder.rglob('*') if p.is_file()})
    report={'created_utc':datetime.now(timezone.utc).isoformat(),'kind':'C01已见正向开发接入验收的离线核查','API_calls_in_this_audit':0,
            'all_integrity_checks_passed':all(c['passed'] for c in checks),'checks':checks,'results':rows,
            'actual_API_calls':len(answers),'run_directory':str(folder.relative_to(ROOT)),'run_complete':run['complete'],
            'usage':usage,'total_api_seconds':run['total_api_seconds'],'returned_model_counts':dict(Counter(a.get('returned_model') for a in answers)),
            'cost_estimate_off_peak_to_peak':[low,high],'actual_charge':None,'currency':'页面金额单位；币种与账单待确认',
            'source_point_geometry':geometry,'semantic_scoring_done':False,'complete_handoff_pass_rate':None,
            'collaboration_benefit_estimated':False,'raw_files':[{'path':p,'sha256':h} for p,h in before.items()]}
    OUT.parent.mkdir(parents=True,exist_ok=True);OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ['checks','results','raw_files']},ensure_ascii=False))
    if not report['all_integrity_checks_passed']:
        print(json.dumps([c for c in checks if not c['passed']],ensure_ascii=False));raise SystemExit(1)


if __name__=='__main__':
    main()
