"""核查已完成的6次真实视图诊断；不调用API，不生成模型答案或语义评分。"""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
from collections import Counter
import 巡检网格视图诊断 as runner

ROOT = Path(__file__).resolve().parent.parent
STAGE = runner.STAGE
OUT = STAGE/'本地核查/真实运行核查.json'


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    if OUT.exists():
        raise FileExistsError('核查原件已存在，不覆盖')
    runner.check_lock(); cases = {c['id']:c for c in runner.checked_cases()}
    folders = [p for p in (STAGE/'运行结果').iterdir() if p.is_dir()]
    if len(folders)!=1:
        raise ValueError('预登记诊断只应有一轮运行，不自动选成功结果')
    folder = folders[0]; run = read(folder/'运行汇总.json'); checks=[]; rows=[]; answers=[]

    def check(name, passed, detail=None):
        checks.append({'name':name,'passed':bool(passed),'detail':detail})

    before = {str(p.relative_to(ROOT)):sha(p) for p in folder.rglob('*') if p.is_file()}
    check('6次上限且无自动重试',run['actual_api_calls']==len(run['calls'])<=6 and run['max_api_calls']==6 and run['automatic_retries']==0)
    check('冻结与清单摘要一致',run['lock_sha256']==sha(runner.LOCK) and run['manifest_sha256']==sha(runner.MANIFEST))
    requests={}
    for call in run['calls']:
        cid=call['case_id'];condition=call['condition'];stem=cid+'_'+condition
        req=read(folder/(stem+'_请求.json'));requests[cid,condition]=req
        answer=read(folder/(stem+'_回答.json'));answers.append(answer)
        transport=read(folder/(stem+'_接口原始响应.json'))
        _, rebuilt = runner.request_for(cases[cid],condition)
        check(stem+'请求可从冻结输入重建',req==rebuilt)
        check(stem+'原始接口响应未改写',answer['transport']==transport)
        check(stem+'没有旧判断或人工参考',req['input_data']['old_model_opinion'] is None and req['manual_reference_included'] is False)
        check(stem+'实际usage与调用账一致',answer.get('usage')==call.get('usage'))
        parsed=answer.get('parsed');validation=answer.get('validation') or {}
        if parsed is not None:
            result=runner.validate(parsed,cases[cid],condition)
            if answer.get('finish_reason')!='stop':
                result['structure_valid']=False;result['issues'].append('非正常结束')
            check(stem+'引用校验可重复',result==validation)
            for mapping in result['coordinate_mappings']:
                raw=mapping['raw_reference']; mapped=mapping['canonical_reference']
                im=next(i for i in req['images'] if i['image_id']==raw['image_id']);l,t,_,_=im['transform']['crop_box_in_parent_pixels'];b=raw['box_pixels']
                check(stem+'裁片坐标确定性映射',mapped['box_pixels']==[b[0]+l,b[1]+t,b[2]+l,b[3]+t] and mapped['image_id']=='RGB')
        rows.append({'case_id':cid,'condition':condition,'source_answer':str((folder/(stem+'_回答.json')).relative_to(ROOT)),
                     'IR_object_status':parsed.get('IR_object_status') if isinstance(parsed,dict) else None,
                     'object_hypothesis':parsed.get('marked_object_hypothesis') if isinstance(parsed,dict) else None,
                     'same_instance_proposed':parsed.get('same_instance_status') if isinstance(parsed,dict) else None,
                     'structure_valid':validation.get('structure_valid',False),'program_issues':validation.get('issues',[]),
                     'regions':validation.get('regions',[]),'coordinate_mappings':validation.get('coordinate_mappings',[]),
                     'semantic_score':None,'usage':answer.get('usage'),'seconds':answer['transport']['seconds']})
    check('三例两条件都保留',set(requests)=={(cid,condition) for cid in cases for condition in ['original_views','with_RGB_grid']})
    for cid in cases:
        a=requests.get((cid,'original_views'));b=requests.get((cid,'with_RGB_grid'))
        if not a or not b:
            continue
        check(cid+'同提示同原视图同参数，区别仅附加四块RGB',a['prompt']==b['prompt'] and a['input_data']==b['input_data'] and
              a['images']==b['images'][:len(a['images'])] and len(b['images'])-len(a['images'])==4 and
              all(a[k]==b[k] for k in ['model_requested','temperature','thinking','max_tokens']))
    usage={k:sum((a.get('usage') or {}).get(k,0) for a in answers) for k in ['prompt_tokens','completion_tokens','total_tokens']}
    check('真实usage可重算',run['usage_complete'] and usage==run['usage'])
    low=(usage['prompt_tokens']*1.35+usage['completion_tokens']*4.05)/1e6
    high=(usage['prompt_tokens']*2.7+usage['completion_tokens']*8.1)/1e6
    check('截图费率估计可重算',all(abs(a-b)<1e-10 for a,b in zip([low,high],run['cost']['gateway_estimated_off_peak_to_peak'])))
    paired=STAGE.parent/'配对开发验收';old_audit=read(paired/'本地核查/v2真实复测核查.json');old_lock=read(paired/'v2运行前冻结.json')
    # 只要求历史运行原件保持不变；独立参考表可由用户正常填写，不能将其更新误判为程序改写。
    old_raw=[r for r in old_lock['old_files'] if '/运行结果/01_三例同证据配对/' in r['path'].replace('\\','/')]+old_audit['v2_raw_files']
    changed=[r['path'] for r in old_raw if sha(ROOT/r['path'])!=r['sha256']]
    check('旧两轮真实运行原件未变',not changed,{'files':len(old_raw),'changed':changed})
    check('本轮原始请求、回答及快照未变',before=={str(p.relative_to(ROOT)):sha(p) for p in folder.rglob('*') if p.is_file()})
    report={'created_utc':datetime.now(timezone.utc).isoformat(),'kind':'真实网格视图诊断的离线完整性核查','API_calls_in_this_audit':0,
            'run_directory':str(folder.relative_to(ROOT)),'run_complete':run['complete'],'actual_API_calls':len(answers),
            'all_integrity_checks_passed':all(c['passed'] for c in checks),'checks':checks,'results':rows,
            'usage':usage,'cached_input_tokens_reported':sum((a.get('usage') or {}).get('prompt_tokens_details',{}).get('cached_tokens',0) for a in answers),
            'total_api_seconds':run['total_api_seconds'],'model_counts':dict(Counter(a.get('returned_model') for a in answers)),
            'cost_estimate_off_peak_to_peak':[low,high],'actual_charge':None,'currency':'页面金额单位；实际币种待账单确认',
            'semantic_scoring_done':False,'accuracy':None,'collaboration_benefit_estimated':False,
            'raw_files':[{'path':p,'sha256':h} for p,h in before.items()]}
    OUT.parent.mkdir(parents=True,exist_ok=True);OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ['checks','results','raw_files']},ensure_ascii=False))
    if not report['all_integrity_checks_passed']:
        print(json.dumps([c for c in checks if not c['passed']],ensure_ascii=False));raise SystemExit(1)


if __name__=='__main__':
    main()
