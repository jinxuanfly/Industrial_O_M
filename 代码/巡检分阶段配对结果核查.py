"""分阶段配对开发的真实轨迹审计；不打语义分，不调用API。"""
from datetime import datetime, timezone
from collections import Counter
import json
import 巡检分阶段配对开发验收 as experiment

base = experiment.base
ROOT = experiment.evidence.adapter.ROOT
STAGE = experiment.STAGE


def main():
    lock = experiment.check_lock()
    folders = [p for p in (STAGE / '运行结果').iterdir() if p.is_dir()]
    if len(folders) != 1: raise ValueError('只接受本冻结唯一轮次，不按结果选择')
    folder = folders[0]; run = base.read(folder / '运行汇总.json')
    before = {base.rel(p): base.sha(p) for p in folder.rglob('*') if p.is_file()}
    checks = []; rows = []; answers = []; starts = {}

    def check(name, passed, detail=None):
        checks.append({'name': name, 'passed': bool(passed), 'detail': detail})

    actual_order = [[r['case_id'], r['method']] for r in run['results']]
    check('冻结顺序或其失败前缀一致', actual_order == lock['branch_plan'][:len(actual_order)])
    check('快照一致', base.sha(folder / '设置冻结快照.json') == base.sha(experiment.LOCK)
          and base.sha(folder / '开发回放证据包快照.json') == lock['package_sha256']
          and base.sha(folder / '字段契约快照.json') == lock['contract_sha256'])
    old = base.read(STAGE / '旧结果保护.json')
    check('原始IR与U源未修改', all(base.sha(base.record_path(r['path'])) == r['sha256'] for r in old['raw_files']))
    for row in run['results']:
        cid, method = row['case_id'], row['method']; tag = cid + '_' + method
        local = folder / tag
        reqs = sorted(local.glob('*_请求.json')); replies = sorted(local.glob('*_回答.json'))
        check(tag + '实际调用计数匹配', len(reqs) == len(replies) == row['calls_used'] <= 3)
        store = experiment.evidence.StagedBranch(cid, method, STAGE / '本地核查'); calls = []
        for i, (qp, ap) in enumerate(zip(reqs, replies)):
            q, a = base.read(qp), base.read(ap); calls.append(a); answers.append(a)
            store.images = {im['image_id']: im for im in q['images']}
            _, rebuilt = experiment.layered.request_payload(store, q['task'], q['input_data']['own_previous_messages'], q['max_tokens'], q['role'])
            check(base.rel(qp) + '请求可重建', q == rebuilt)
            check(base.rel(qp) + '同提示上限且不含参考', q['rule'] == experiment.protocol.RULE
                  and q['max_tokens'] == lock['same_output_limits'][i] and q['manual_reference_included'] is False)
            check(base.rel(ap) + '原始接口响应保留', a['transport'] == base.read(local / ap.name.replace('_回答.json', '_接口原始响应.json')))
            scope = q['input_data']['historical_source_model_scopes']
            check(base.rel(qp) + '历史实际输入范围区分', scope['initial']['input_modalities'] == ['IR']
                  and scope['new_observation']['input_modalities'] == ['IR', 'RGB'])
            check(base.rel(qp) + '当前供图范围准确', q['input_data']['current_reviewer_scope']['actually_supplied_image_ids'] == [im['image_id'] for im in q['images']])
            if i == 0:
                starts[(cid, method)] = {k: q['input_data'][k] for k in ['initial_model_record','retrieved_records','claim_catalog','historical_source_model_scopes']}
            if a['transport']['transport_ok'] and isinstance(a.get('parsed'), dict):
                original = experiment.paired.audit.parse_json(a['transport']['response_text'])
                check(base.rel(ap) + '解析未改原文', original['choices'][0]['message']['content'] == a['raw']
                      and experiment.paired.audit.parse_json(a['raw']) == a['parsed'])
        queries = [c['parsed'] for c in calls[:2] if isinstance(c.get('parsed'),dict) and c['parsed'].get('action') == 'QUERY']
        returns = [event for event in row['actual_tool_returns'] if event['origin'] == 'model_query']
        check(tag + '查询与真实返回匹配', len(queries) == len(returns) == row['model_query_batches']
              and all(a['question'] == b['question'] and a['request'] == b['request'] for a, b in zip(queries, returns)))
        native = calls[-1].get('parsed') if len(calls) == 3 else None
        if isinstance(native, dict) and row['program_validation'] is not None:
            check(tag + '引用校验可重算', experiment.protocol.validate_result(native,store) == row['program_validation'])
            check(tag + '程序变化可重算', experiment.protocol.derive_changes(native,store) == row['program_derived_changes'])
            check(tag + '缺失旧状态未猜测', all(c['before_value'] is None and c['state_change'] == 'not_comparable'
                  for c in row['program_derived_changes']['comparisons'] if c['target_field'] != '/reading/value_celsius'))
        rows.append({'case_id':cid,'method':method,'calls_used':row['calls_used'],
            'model_query_batches':row['model_query_batches'],'targeted_crops':row['targeted_crops'],
            'actual_tool_returns':row['actual_tool_returns'],'final_supplied_image_ids':list(store.images),
            'native_handoff':native,'program_validation':row['program_validation'],
            'program_derived_changes':row['program_derived_changes'],'source_answer':base.rel(replies[-1]) if len(calls)==3 else None,
            'semantic_score':None,'complete_handoff_pass':None})
    for cid in ('C01','R03','C03'):
        if (cid,'fixed') in starts and (cid,'roles') in starts:
            check(cid+'两流程共同起点相同', starts[(cid,'fixed')] == starts[(cid,'roles')])
    usage = {k:sum((a.get('usage')or{}).get(k,0) for a in answers) for k in ['prompt_tokens','completion_tokens','total_tokens']}
    known_usage = bool(answers) and all(type((a.get('usage')or{}).get(k)) is int for a in answers for k in usage)
    if not known_usage: usage = {k:None for k in usage}
    check('真实调用数与汇总和预算一致', len(answers) == run['actual_api_calls'] <= 18 and usage == run['usage'])
    check('费用估计可重算不伪造账单', base.cost(usage,run['prices']) == run['cost'] and run['cost']['gateway_actual_charge'] is None)
    check('核查不改写真实原件', before == {base.rel(p):base.sha(p) for p in folder.rglob('*') if p.is_file()})
    report={'created_utc':datetime.now(timezone.utc).isoformat(),'API_calls_in_this_audit':0,
        'actual_API_calls':len(answers),'run_complete':run['complete'],'run_directory':base.rel(folder),
        'all_integrity_checks_passed':all(c['passed'] for c in checks),'checks':checks,'results':rows,
        'usage':usage,'total_api_seconds':run['total_api_seconds'],'cost':run['cost'],
        'model_returned_counts':dict(Counter(a.get('returned_model') for a in answers)),
        'native_outputs':sum(isinstance(r['native_handoff'],dict) for r in rows),
        'program_eligible_outputs':sum(bool((r['program_validation']or{}).get('candidate_eligible')) for r in rows),
        'independent_semantic_scoring_done':False,'complete_handoff_pass_rate':None,
        'formal_candidates_used':False,'new_U_calls':0,'human_reference_or_supplement_read':False,
        'raw_files':[{'path':p,'sha256':h} for p,h in before.items()]}
    experiment.evidence.adapter.save(STAGE/'真实运行核查.json',report)
    print(json.dumps({k:v for k,v in report.items() if k not in ['checks','results','raw_files','cost']},ensure_ascii=False))
    if not report['all_integrity_checks_passed']:
        print(json.dumps([c for c in checks if not c['passed']],ensure_ascii=False));raise SystemExit(1)


if __name__=='__main__': main()
