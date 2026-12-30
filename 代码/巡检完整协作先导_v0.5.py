"""完整协作先导 v0.5：H01/H02 角色分支，同模型多角色，交接前字段一致性检查。

仅用于流程和记录闭环验收，不用于协作效果比较。prepare/check 离线，run 最多 11 次新请求（含 v0.4 已发生的 1 次，合计不超过 12 次），无自动重试。
相对 v0.4 的唯一变更：预期返回模型按平台实际返回名登记为 deepseek-v4-1-flash-261017；v0.4 原件不覆盖。
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import 巡检修正版_v0_3 as core
import 巡检交接前检查_v0_3_1 as precheck
import 巡检条款协作开发运行 as old

base=old.base
ROOT=base.PROJECT
STAGE=ROOT/'实验/预实验/完整协作先导_v0.5_20261220'
ORDER=[('H01','roles'),('H02','roles')]
EXPECTED_RETURNED='deepseek-v4-1-flash-261017'
MAX_NEW_CALLS_THIS_VERSION=11


def save(path,obj):
    with path.open('x',encoding='utf-8') as f:
        json.dump(obj,f,ensure_ascii=False,indent=2); f.write('\n')


def hashes():
    return {base.rel(Path(m.__file__)):base.sha(Path(m.__file__)) for m in (core,core.legacy,core.legacy.evidence,core.legacy.evidence.shared,precheck,base)} | {base.rel(Path(__file__)):base.sha(Path(__file__))}


def source_packet():
    old.check()
    source=base.read(old.STAGE/'运行结果/运行汇总.json')
    packet={'images_and_rule':old.source_check(),'common':{},'source_hashes':{}}
    for cid in ('H01','H02'):
        row=source['common_inputs'][cid]
        path=ROOT/row['response_file']
        raw=base.read(path)
        response=json.loads(raw['response_text'])
        if response['choices'][0]['message']['content']!=row['raw'] or row['finish_reason']!='stop' or old.initial_issues(row['parsed']):
            raise ValueError('共同观察原件不可用，停止而不修正')
        packet['common'][cid]=old.common_context(row)
        packet['source_hashes'][base.rel(path)]=base.sha(path)
    return packet


def prepare():
    if STAGE.exists(): raise FileExistsError('本版已准备，不覆盖')
    packet=source_packet()
    for cid,method in ORDER:
        w=core.CorrectedWorkflow(packet['images_and_rule'],cid,method)
        context=w.planning_context(); context['common_observation']=packet['common'][cid]
        core.prepare_request(context,w.service.cases[cid]['images'],'offline_check',
            {'model_requested':base.DEFAULT_MODEL,'expected_returned_model':EXPECTED_RETURNED},
            source_kinds=['public_original','registered_criterion','real_model_call'],phase='initial_review')
    STAGE.mkdir(parents=True)
    save(STAGE/'输入登记.json',packet)
    save(STAGE/'事前设置.json',{'created_utc':datetime.now(timezone.utc).isoformat(),'version':core.VERSION,
        'pilot_version':'complete-collaboration-pilot-v0.5_20261220',
        'cases':['H01','H02'],'order':ORDER,'scope':'已见开发点位的同模型多角色完整协作流程验收，不是效果实验',
        'business_output':'历史R01材料筛查及可追溯复核交接','common_observation_policy':'原封不动复用v0.1两份真实共同观察，属于登记回放，不计新视觉取证',
        'human_reference_in_input':False,'old_branch_answers_in_input':False,
        'policy':core.POLICY,'max_total_new_calls':MAX_NEW_CALLS_THIS_VERSION,'automatic_retries':0,
        'model_requested':base.DEFAULT_MODEL,'expected_returned_model':EXPECTED_RETURNED,
        'model_version_alignment':'平台实际返回名为所登记字符串；仅对齐 v0.4 中 deepseek-v4.1-flash 与实际返回名的写法差异',
        'previous_version_attempts':1,'previous_version_path':'实验/预实验/完整协作先导_v0.4_20261220',
        'budget_note':'两点合计新请求不超过12次，已含 v0.4 已发生1次；本版最多11次，失败计入尝试次数，不自动重试',
        'pre_handoff_check':precheck.VERSION,
        'input_sha256':base.sha(STAGE/'输入登记.json'),'code_sha256':hashes(),
        'prices_sha256':base.sha(base.PRICES),'historical_cost_estimate':None,
        'estimate_assumed_input_tokens_each_call':12000,'currency':'历史页面金额单位，币种及实际扣费待账单',
        'hard_charge_cap':False,'actual_charge':None,'semantic_scores':None,
        'stopping':'协议、传输、模型变化或非正常结束停止整轮；模型正文/任务格式失败停当前分支；交接前检查不通过停当前分支；均不重试；展示字数仅警告'})
    print('已登记 v0.5 两点角色分支，本版最多11次新请求；准备阶段API调用0次。')


def check():
    p=base.read(STAGE/'事前设置.json')
    if p['code_sha256']!=hashes() or p['input_sha256']!=base.sha(STAGE/'输入登记.json') or p['prices_sha256']!=base.sha(base.PRICES):
        raise ValueError('设置变化，不沿用旧登记')
    if source_packet()!=base.read(STAGE/'输入登记.json'): raise ValueError('来源变化')
    return p


def run():
    profile=check(); packet=base.read(STAGE/'输入登记.json'); folder=STAGE/'运行结果'
    if folder.exists(): raise FileExistsError('已有运行记录，不重复调用')
    key=base.get_key(); folder.mkdir()
    for name in ('事前设置.json','输入登记.json'): (folder/name).write_bytes((STAGE/name).read_bytes())
    for relative in profile['code_sha256']: (folder/Path(relative).name).write_bytes((ROOT/relative).read_bytes())
    summary={'version':core.VERSION,'started_utc':datetime.now(timezone.utc).isoformat(),
             'calls':[],'branches':[],'script_completed':False,'semantic_scores':None,'actual_charge':None}
    def journal():
        (folder/'运行汇总.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    journal()
    for cid,method in profile['order']:
        local=folder/(cid+'_'+method); local.mkdir()
        w=core.CorrectedWorkflow(packet['images_and_rule'],cid,method); budget=core.BranchCallBudget()
        calls=[]; validation=None; final=None; stop=None; fatal=False; pre_handoff_check=None
        def invoke(context,images,role,phase,dispatch_id=None):
            if len(summary['calls'])+len(calls) >= MAX_NEW_CALLS_THIS_VERSION:
                raise ValueError('已达本版合计上限11次新请求，停止且不重置预算')
            label=str(len(calls)+1).zfill(2)+'_'+phase
            payload,metadata=core.prepare_request(context,images,role,profile,
                source_kinds=['public_original','registered_criterion','real_model_call'],phase=phase,dispatch_id=dispatch_id)
            metadata['system_prompt']=payload['messages'][0]['content']
            try:
                record=core.safe_invoke(local,label,payload,metadata,
                    lambda body:base.api_request(base.ENDPOINT,key,body),profile['expected_returned_model'],budget=budget)
            except core.FatalResponseError as exc:
                record=exc.record; record['request_file']=str(local/(label+'_请求.json')); record['response_file']=str(local/(label+'_原始响应.json'))
                calls.append(record); summary['calls'].append(record); journal(); raise
            calls.append(record); summary['calls'].append(record); journal()
            print(json.dumps({'case':cid,'method':method,'phase':phase,'call':len(summary['calls']),'category':record['category']},ensure_ascii=False),flush=True)
            if record['category']!='ok': raise ValueError('模型正文格式失败，不重试')
            return record
        try:
            context=w.planning_context(); context['common_observation']=packet['common'][cid]
            context['instruction']+=' Return exactly a top-level tasks array'+(' and batch_plan array.' if method=='roles' else '.')+' Do not echo input or wrap the result in plan_schema. Use exact enum values, not strings containing alternative options.'
            initial=invoke(context,w.service.cases[cid]['images'],'central_reviewer' if method=='fixed' else 'review_coordinator','initial_review')
            w.set_plan(initial['parsed'],origin='model_initial_review' if method=='fixed' else 'model_coordinator')
            while w.next_batch() and len(w.dispatches)<4:
                d=w.prepare_dispatch(w.next_batch()); did=d['dispatch_id']
                d['context']['common_observation']=packet['common'][cid]
                d['context']['instruction']+=' Review each assigned common source field against the images. retain keeps its exact state; qualify explicitly limits or revises it with a reason. return requires a concrete recheck question; hold leaves it unresolved. Reply only with top-level reviews; no wrapper or input echo.'
                w.dispatches[did]['context_sha256']=core.digest_object(d['context'])
                answer=invoke(d['context'],d['images'],w.dispatches[did]['role'],'verification',did)
                w.confirm_delivery(did,request_file=answer['request_file'],response_file=answer['response_file'])
                for review in answer['parsed'].get('reviews',[]):
                    if isinstance(review,dict) and isinstance(review.get('task_id'),str) and review['task_id'] in w.tasks and review.get('action')=='retain':
                        field=w.tasks[review['task_id']]['spec']['field']
                        if review.get('state')!=packet['common'][cid]['claim_refs'][field]['literal_value']:
                            raise ValueError('retain改变源状态，不代改动作')
                w.accept_reviews(did)
            ledger=w.handoff_ledger()
            try:
                check_info=precheck.require_ready_for_handoff(ledger)
                pre_handoff_check=dict(check_info or {},passed=True)
            except ValueError as exc:
                pre_handoff_check={'check_version':precheck.VERSION,'passed':False,'reason':str(exc)}
                raise
            context={'case_id':cid,'version':core.VERSION,'historical_rule':w.service.rule_card('historical_R01'),
                'field_states':ledger['field_states'],'task_ids':list(w.tasks),
                'unresolved_task_ids':[i['task_id'] for i in ledger['unresolved_items']],
                'review_records':w.reviews,
                'instruction':'Return only the final JSON with exact top-level field_states, decision, basis, task_refs, unresolved_items. Copy actual task states; do not newly judge or fill missing states. Cite all task IDs. Each unresolved string starts with its task ID and colon and gives a concrete gap and next check. Prefer concise prose: basis about 600 characters and each gap about 120, but preserve material limitations. Do not echo input, reproduce reviews or wrap output in a schema. No new observations or unperformed on-site action.'}
            final=invoke(context,w.service.cases[cid]['images'],'central_reviewer' if method=='fixed' else 'handoff_summarizer','handoff')
            validation=core.evaluate_handoff(final['raw'],final['finish_reason'],context)
            stop='完成调用；结构/轨迹可核对，内容待独立评价' if not validation['hard_issues'] else '交接有硬错误，原话保留'
        except core.FatalResponseError as exc:
            stop=str(exc); fatal=True
        except (ValueError,KeyError,TypeError,IndexError) as exc:
            stop='当前分支停止，不重试: '+str(exc)
        row={'case_id':cid,'method':method,'calls_used':len(calls),'budget_attempts':budget.attempts,
             'stop_reason':stop,'fatal':fatal,'events':w.events,'reviews':w.reviews,
             'task_ledger':w.handoff_ledger(),'pre_handoff_check':pre_handoff_check,
             'final_raw':final['raw'] if final else None,
             'validation':validation,'semantic_score':None,'complete_handoff_pass':None}
        save(local/'分支汇总.json',row); summary['branches'].append(row); journal()
        if fatal: return
    summary['script_completed']=True; journal()


def main():
    p=argparse.ArgumentParser(description=__doc__); mode=p.add_mutually_exclusive_group(required=True)
    for name in ('prepare','check','run'): mode.add_argument('--'+name,action='store_true')
    args=p.parse_args()
    if args.prepare: prepare()
    elif args.check: check(); print('修正版来源、代码及输入检查通过；API调用0次')
    else: run()


if __name__=='__main__':main()