"""真实配对轨迹及来源审计，不调用API、不改原回答、不代填语义评分。"""
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageChops
import 巡检正式配对复核 as experiment

base = experiment.base
STAGE = experiment.STAGE


def main():
    profile = experiment.check_lock()
    folders = [p for p in (STAGE / '运行结果').iterdir() if p.is_dir()]
    if len(folders) != 1: raise ValueError('只接受本冻结唯一轮次')
    folder = folders[0]; run = base.read(folder / '运行汇总.json')
    raw_hashes = {base.rel(p): base.sha(p) for p in folder.rglob('*') if p.is_file()}
    checks = []; rows = []; all_answers = []; starts = {}
    def check(name, condition, detail=None): checks.append({'name': name, 'passed': bool(condition), 'detail': detail})
    check('运行顺序为冻结顺序或失败前缀', [[r['case_id'], r['method']] for r in run['results']] == profile['branch_plan'][:len(run['results'])])
    check('设置共同包和契约快照未变', base.sha(folder / '设置冻结快照.json') == base.sha(experiment.LOCK)
          and base.sha(folder / '共同证据包快照.json') == base.sha(experiment.PACKAGE)
          and base.sha(folder / '字段契约快照.json') == profile['contract_sha256'])
    protected = base.read(STAGE / '运行前原件保护.json')['files']
    check('源记录参考及事件原件未改写', all(base.sha(base.record_path(p)) == h for p, h in protected.items()))
    for row in run['results']:
        cid, method = row['case_id'], row['method']; tag = cid + '_' + method; local = folder / tag
        store = experiment.FormalBranch(cid, method, STAGE / '核查暂存')
        returns = list(row['actual_tool_returns']); next_event = 0
        def replay_event(event):
            # 只核对并重建已记录的实际工具返回；不生成模型动作或新实验结果。
            request = event['request']; actual_images = []
            for iid in request['image_ids']:
                if iid.endswith('_EXTRA1'): im = store.images[iid]
                else: im = store.service.image(cid, iid, method, event['question'])
                store.images[iid] = im; actual_images.append(iid)
            for rid in request['record_ids']:
                store.records[rid] = store.service.record(cid, rid, method, event['question'])
            crop = request.get('crop'); extra = event.get('crop')
            if crop is not None:
                parent = store.service.image(cid, crop['image_id'], method, crop['question'])
                box = crop['box_pixels']; w, h = parent['size']
                check(tag + '指定裁片真实有效', experiment.paired.audit.valid_box(box, parent['size'])
                      and (box[2]-box[0])*(box[3]-box[1]) <= .6*w*h and store.crops < 1)
                path = base.record_path(extra['path'])
                check(tag + '裁片原件与父图变换一致', base.sha(path) == extra['sha256']
                      and extra['parent_image_id'] == crop['image_id'] and extra['transform']['crop_box_in_parent_pixels'] == box)
                with Image.open(base.record_path(parent['path'])) as im:
                    native = im.convert('RGB').crop(tuple(box)); scale = max(1, min(4, 1024//max(native.size)))
                    expected = native.resize((native.width*scale, native.height*scale), Image.Resampling.NEAREST)
                    with Image.open(path) as delivered:
                        check(tag + '裁片像素逐项可重算', expected.size == delivered.size
                              and ImageChops.difference(expected, delivered.convert('RGB')).getbbox() is None)
                store.images[extra['image_id']] = extra; store.crops += 1; actual_images.append(extra['image_id'])
            check(tag + '工具返回内容对应真实请求', actual_images == event['returned_image_ids']
                  and request['record_ids'] == event['returned_record_ids'])
            store.events.append(event)
            if event['origin'] == 'model_query': store.model_query_batches += 1
        if method == 'fixed':
            check(tag + '固定清单预取留痕', bool(returns) and returns[0]['origin'] == 'controller_fixed_checklist')
            if returns and returns[0]['origin'] == 'controller_fixed_checklist': replay_event(returns[0]); next_event = 1
        requests = sorted(local.glob('*_请求.json')); answers = sorted(local.glob('*_回答.json'))
        check(tag + '每次调用原件齐全且不超过预算', len(requests) == len(answers) == row['calls_used'] <= 3)
        calls = []; native = None
        for i, (qp, ap) in enumerate(zip(requests, answers)):
            q = base.read(qp); a = base.read(ap); calls.append(a); all_answers.append(a)
            previous = [c.get('parsed') for c in calls[:-1]]
            _, rebuilt = experiment.layered.request_payload(store, q['task'], previous, experiment.LIMITS[i], q['role'])
            check(base.rel(qp) + '请求按实际工具轨迹可重建', rebuilt == q)
            check(base.rel(qp) + '任务角色判据预算与冻结一致', q['rule'] == profile['rule']
                  and q['task'] == ([profile['tasks']['fixed' if method == 'fixed' else 'roles'], profile['tasks']['second'], profile['final_schema']][i])
                  and q['role'] == (['central_reviewer']*3 if method == 'fixed' else ['review_coordinator','evidence_verifier','handoff_summarizer'])[i]
                  and q['manual_reference_included'] is False and q['max_tokens'] == experiment.LIMITS[i])
            check(base.rel(ap) + '实际HTTP响应一致', a['transport'] == base.read(ap.with_name(ap.name.replace('_回答.json','_接口原始响应.json'))))
            if a['transport']['transport_ok']:
                response = experiment.paired.audit.parse_json(a['transport']['response_text'])
                check(base.rel(ap) + '原话用量模型标识未改写', response['choices'][0]['message']['content'] == a.get('raw')
                      and response.get('usage') == a.get('usage') and response.get('model') == a.get('returned_model'))
                if a.get('parsed') is not None:
                    check(base.rel(ap) + '解析来自原话', experiment.paired.audit.parse_json(a['raw']) == a['parsed'])
            scope = q['input_data']['historical_source_model_scopes']
            check(base.rel(qp) + '真实历史与当前供图范围准确', scope['initial']['input_modalities'] == ['IR']
                  and scope['new_observation']['input_modalities'] == ['IR','RGB']
                  and q['input_data']['current_reviewer_scope']['actually_supplied_image_ids'] == [im['image_id'] for im in q['images']])
            if i == 0:
                starts[(cid,method)] = {k:q['input_data'][k] for k in ['initial_model_record','retrieved_records','claim_catalog','historical_source_model_scopes']}
                check(tag + '首阶段供图符合流程', len(q['images']) == (8 if method == 'fixed' else 0))
            if i < 2 and isinstance(a.get('parsed'),dict) and a['parsed'].get('action') == 'QUERY':
                if next_event < len(returns) and returns[next_event]['origin'] == 'model_query':
                    event = returns[next_event]; next_event += 1
                    check(tag + str(i) + '模型查询对应实际返回', event['question'] == a['parsed']['question'] and event['request'] == a['parsed']['request'])
                    replay_event(event)
                else:
                    check(tag + str(i) + '未成功查询如实停止且无虚假返回', i == len(answers)-1 and len(answers) < 3 and row['stop_reason'].startswith('流程停止'))
            if i == 2: native = a.get('parsed')
        check(tag + '所有工具返回有对应请求', next_event == len(returns))
        check(tag + '查询和裁片预算未超', row['model_query_batches'] <= 2 and row['targeted_crops'] <= 1)
        if isinstance(native,dict) and row['program_validation'] is not None:
            check(tag + '结构引用及变化检查可重算', experiment.protocol.validate_result(native,store) == row['program_validation']
                  and experiment.protocol.derive_changes(native,store) == row['program_derived_changes'])
        final_file = base.rel(answers[-1]) if len(answers) == 3 else None
        rows.append({'case_id':cid,'event_id':row['event_id'],'method':method,'calls_used':row['calls_used'],
            'model_query_batches':row['model_query_batches'],'targeted_crops':row['targeted_crops'],
            'stop_reason':row['stop_reason'],'actual_tool_returns':row['actual_tool_returns'],
            'final_supplied_image_ids':list(store.images),'native_handoff':native,
            'program_validation':row['program_validation'],'program_derived_changes':row['program_derived_changes'],
            'source_answer':final_file,'semantic_score':None,'complete_handoff_pass':None})
    for cid in ['F07','F08']:
        if (cid,'fixed') in starts and (cid,'roles') in starts:
            check(cid + '两流程初稿更新及待处置目录相同', starts[(cid,'fixed')] == starts[(cid,'roles')])
    usage = {k:sum(a['usage'][k] for a in all_answers) if all_answers and all(type((a.get('usage')or{}).get(k)) is int for a in all_answers) else None
             for k in ['prompt_tokens','completion_tokens','total_tokens']}
    check('用量调用耗时费用估计可重算', len(all_answers) == run['actual_api_calls'] <= 12 and usage == run['usage']
          and round(sum(a['transport']['seconds'] for a in all_answers),3) == run['total_api_seconds']
          and base.cost(usage,run['prices']) == run['cost'] and run['cost']['gateway_actual_charge'] is None)
    check('核查不改写真实原件', raw_hashes == {base.rel(p):base.sha(p) for p in folder.rglob('*') if p.is_file()})
    result = {'created_utc':datetime.now(timezone.utc).isoformat(),'API_calls_in_audit':0,
              'actual_API_calls':len(all_answers),'run_complete':run['complete'],'run_directory':base.rel(folder),
              'all_integrity_checks_passed':all(c['passed'] for c in checks),'checks':checks,'results':rows,
              'usage':usage,'total_api_seconds':run['total_api_seconds'],'cost':run['cost'],
              'returned_models':dict(Counter(a.get('returned_model') for a in all_answers)),
              'native_outputs':sum(isinstance(r['native_handoff'],dict) for r in rows),
              'program_eligible_outputs':sum(bool((r['program_validation']or{}).get('candidate_eligible')) for r in rows),
              'candidate_count':4,'paired_event_count':2,'independent_semantic_scoring_done':False,
              'complete_handoff_pass_rate':None,'human_reference_in_model_input':False,
              'raw_files':[{'path':p,'sha256':h} for p,h in raw_hashes.items()]}
    base.save(STAGE/'真实运行核查.json',result,exclusive=True)
    print(json.dumps({k:v for k,v in result.items() if k not in ['checks','results','cost','raw_files']},ensure_ascii=False))
    if not result['all_integrity_checks_passed']:
        print(json.dumps([c for c in checks if not c['passed']],ensure_ascii=False));raise SystemExit(1)


if __name__ == '__main__': main()
