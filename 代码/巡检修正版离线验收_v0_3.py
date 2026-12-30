"""审计修正的离线回归测试。软件夹具不作为模型实验或论文评分。"""
from copy import deepcopy
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import 巡检修正版_v0_3 as fixed

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '实验/修正登记_v0.3'


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def fixture_transport(*, content='{}', model='SOFTWARE_CONTRACT_ONLY', finish='stop'):
    return {'transport_ok':True, 'software_contract_fixture':True,
            'response_text':json.dumps({'model':model, 'choices':[{'message':{'content':content},'finish_reason':finish}],
                                        'usage':{'prompt_tokens':0,'completion_tokens':0,'total_tokens':0}})}


class CorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.package = read(ROOT / '实验/预实验/巡检条款双图对照准备_v0.1/协作接口离线接入_v0.1/共同证据包.json')

    def test_missing_message_is_fatal(self):
        transport = fixture_transport()
        body = json.loads(transport['response_text']); del body['choices'][0]['message']
        transport['response_text'] = json.dumps(body)
        result = fixed.inspect_transport(transport, 'SOFTWARE_CONTRACT_ONLY')
        self.assertTrue(result['fatal']); self.assertEqual(result['category'],'protocol_error')

    def test_protocol_shapes_are_fatal(self):
        for obj in [[], {}, {'choices':[]}, {'choices':[[]]},
                    {'choices':[{'message':None}]}, {'choices':[{'message':{'content':[]}}]}]:
            with self.subTest(shape=type(obj).__name__):
                self.assertTrue(fixed.inspect_transport({'transport_ok':True,'response_text':json.dumps(obj)},'SOFTWARE_CONTRACT_ONLY')['fatal'])

    def test_normal_response_and_raw_unchanged(self):
        raw=' {"control":"SOFTWARE_CONTRACT_ONLY"} '
        t=fixture_transport(content=raw)
        result=fixed.inspect_transport(t,'SOFTWARE_CONTRACT_ONLY')
        self.assertEqual(result['category'],'ok'); self.assertEqual(result['raw'],raw)
        self.assertIsNone(result['semantic_score'])

    def test_abnormal_finish_preserves_fragment(self):
        raw='{"control":'
        result=fixed.inspect_transport(fixture_transport(content=raw,finish='length'),'SOFTWARE_CONTRACT_ONLY')
        self.assertTrue(result['fatal']); self.assertEqual(result['raw'],raw); self.assertIsNone(result['parsed'])

    def test_model_change_is_fatal(self):
        self.assertTrue(fixed.inspect_transport(fixture_transport(model='OTHER_SOFTWARE_MODEL'),'SOFTWARE_CONTRACT_ONLY')['fatal'])

    def test_body_format_error_is_not_protocol_error(self):
        r=fixed.inspect_transport(fixture_transport(content='not json'),'SOFTWARE_CONTRACT_ONLY')
        self.assertFalse(r['fatal']); self.assertEqual(r['category'],'model_json_error')
        r=fixed.inspect_transport(fixture_transport(content='{"x":1,"x":2}'),'SOFTWARE_CONTRACT_ONLY')
        self.assertEqual(r['category'],'model_json_error')

    def test_missing_usage_stays_unknown(self):
        t=fixture_transport(); body=json.loads(t['response_text']); del body['usage']; t['response_text']=json.dumps(body)
        r=fixed.inspect_transport(t,'SOFTWARE_CONTRACT_ONLY')
        self.assertIsNone(r['usage']); self.assertTrue(r['warnings']); self.assertFalse(r['fatal'])

    def test_invalid_usage_is_fatal(self):
        for value in [-1, True, '0']:
            t=fixture_transport(); body=json.loads(t['response_text']); body['usage']['prompt_tokens']=value; t['response_text']=json.dumps(body)
            self.assertTrue(fixed.inspect_transport(t,'SOFTWARE_CONTRACT_ONLY')['fatal'])

    def test_fatal_call_stops_next_send_and_preserves_files(self):
        temp_root=ROOT/'实验/修正登记_v0.3/软件测试临时'
        temp_root.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='software_only_',dir=temp_root) as name:
            folder=Path(name).resolve()
            self.assertTrue(folder.is_relative_to(temp_root.resolve()))
            sent=[]
            def send(payload):
                sent.append(payload)
                return {'transport_ok':True,'response_text':'{"choices":[{}]}','software_contract_fixture':True}
            with self.assertRaises(fixed.FatalResponseError):
                for label in ('first','must_not_send'):
                    fixed.safe_invoke(folder,label,{'software_control':True},
                                      {'record_kind':'software_contract_test'},send,'SOFTWARE_CONTRACT_ONLY')
            self.assertEqual(len(sent),1)
            self.assertTrue((folder/'first_原始响应.json').exists())
            self.assertFalse((folder/'must_not_send_请求.json').exists())
            # TemporaryDirectory退出前再次核对唯一删除目标在该软件临时目录下。
            self.assertTrue(Path(name).resolve().is_relative_to(temp_root.resolve()))
        temp_root.rmdir()  # 只删除已空的测试目录，不递归移动或删除研究材料。

    def test_classification_blocks_reference_and_fake_inputs(self):
        for kind in ('human_reference','software_contract_test','synthetic_scenario_retired',
                     'retired_model_results','deterministic_workflow_replay','author_posthoc_diagnosis','unknown'):
            with self.assertRaises(ValueError): fixed.require_material_use(kind,'model_input')
        fixed.require_material_use('public_original','model_input')
        fixed.require_material_use('real_model_call','model_input')
        with self.assertRaises(ValueError): fixed.require_material_use('real_model_call','formal_effect')

    def test_request_builder_enforces_material_policy(self):
        config={'model_requested':'SOFTWARE_CONTRACT_ONLY','expected_returned_model':'SOFTWARE_CONTRACT_ONLY'}
        for kind in ('human_reference','software_contract_test','synthetic_scenario_retired'):
            with self.assertRaises(ValueError):
                fixed.prepare_request({'case_id':'SOFTWARE_CONTROL_ONLY'},[],'software_test',config,source_kinds=[kind],phase='verification')
        with self.assertRaises(ValueError):
            fixed.prepare_request({'case_id':'SOFTWARE_CONTROL_ONLY','human_reference_included':True},[],
                                  'software_test',config,source_kinds=['public_original'],phase='verification')

    def test_shared_phase_budget_is_enforced(self):
        budget=fixed.BranchCallBudget()
        budget.take('initial_review')
        with self.assertRaises(ValueError): budget.take('initial_review')
        for _ in range(4): budget.take('verification')
        with self.assertRaises(ValueError): budget.take('verification')
        budget.take('handoff')
        self.assertEqual(sum(budget.attempts.values()),fixed.POLICY['max_model_calls_per_branch'])

    def test_unknown_budget_phase_cannot_consume_a_slot(self):
        budget=fixed.BranchCallBudget()
        with self.assertRaises(ValueError): budget.take('not_registered')
        self.assertEqual(sum(budget.attempts.values()),0)

    def plan(self):
        # 仅软件任务模板，不声称由模型生成；无图像判断。
        w=fixed.legacy.ClauseWorkflow(self.package,'H01','fixed')
        return w.fixed_plan()

    def test_plans_must_cover_all_fields(self):
        w=fixed.CorrectedWorkflow(self.package,'H01','roles')
        plan=self.plan(); plan['tasks'].pop()
        self.assertTrue(w.validate_plan(plan))

    def test_equal_batching_and_recheck_opportunity(self):
        histories=[]
        for method in ('fixed','roles'):
            w=fixed.CorrectedWorkflow(self.package,'H01',method)
            plan=self.plan()
            if method=='roles':
                plan['batch_plan']=[['check_target','check_candidate','check_same_section'],['check_screening']]
            w.set_plan(plan,origin='model_initial_review' if method=='fixed' else 'model_coordinator')
            self.assertEqual(w.max_dispatches,4)
            batch=w.next_batch(); self.assertEqual(len(batch),3)
            first=w.prepare_dispatch(batch); did=first['dispatch_id']
            reviews=[]
            for index,tid in enumerate(batch):
                reviews.append({'task_id':tid,'action':'return' if index==0 else 'qualify',
                                'state':None if index==0 else 'uncertain',
                                'basis':'SOFTWARE_CONTROL_ONLY',
                                'citations':[] if index==0 else [{'image_id':'visible','location':'SOFTWARE_CONTROL_ONLY'}],
                                'recheck_question':'SOFTWARE_CONTROL_ONLY' if index==0 else None})
            # 内部迁移只在软件测试中直调；没有伪造真实交付确认或实验模型轨迹。
            w._apply_valid_reviews(did,{'reviews':reviews})
            again=w.next_batch(); self.assertEqual(again,[batch[0]])
            second=w.prepare_dispatch(again)
            w._apply_valid_reviews(second['dispatch_id'],{'reviews':[{
                'task_id':again[0],'action':'qualify','state':'uncertain','basis':'SOFTWARE_CONTROL_ONLY',
                'citations':[{'image_id':'visible','location':'SOFTWARE_CONTROL_ONLY'}],'recheck_question':None}]})
            last=w.next_batch(); self.assertEqual(last,['check_screening'])
            third=w.prepare_dispatch(last)
            w._apply_valid_reviews(third['dispatch_id'],{'reviews':[{
                'task_id':last[0],'action':'qualify','state':'insufficient_evidence','basis':'SOFTWARE_CONTROL_ONLY',
                'citations':[{'image_id':'visible','location':'SOFTWARE_CONTROL_ONLY'}],'recheck_question':None}]})
            self.assertEqual(w.next_batch(),[])
            histories.append((len(w.dispatches),w.returns_used,list(w.handoff_ledger()['field_states'])))
        self.assertEqual(histories[0],histories[1])

    def test_coordinator_plan_controls_real_dispatch(self):
        w=fixed.CorrectedWorkflow(self.package,'H01','roles')
        plan=self.plan()
        plan['batch_plan']=[['check_target'],['check_candidate','check_same_section'],['check_screening']]
        w.set_plan(plan,origin='model_coordinator')
        self.assertEqual(w.next_batch(),['check_target'])
        self.assertEqual(len(w.prepare_dispatch(w.next_batch())['context']['tasks']),1)

    def test_invalid_role_batch_plan_is_rejected(self):
        w=fixed.CorrectedWorkflow(self.package,'H01','roles')
        plan=self.plan()
        self.assertTrue(w.validate_plan(plan))
        plan['batch_plan']=[['check_screening'],['check_target','check_candidate','check_same_section']]
        self.assertTrue(w.validate_plan(plan))

    def test_malformed_task_types_fail_cleanly(self):
        w=fixed.CorrectedWorkflow(self.package,'H01','roles')
        plan=self.plan(); plan['tasks'][0]['assignee']=[]
        self.assertTrue(w.validate_plan(plan))

    def context_and_fixture(self):
        states={'target':'uncertain','candidate':'uncertain','same_section':'uncertain','screening':'insufficient_evidence'}
        context={'field_states':states,'task_ids':['t','c','s','d'],'unresolved_task_ids':['t']}
        obj={'field_states':deepcopy(states),'decision':'insufficient_evidence',
             'basis':'SOFTWARE_CONTROL_ONLY','task_refs':['t','c','s','d'],
             'unresolved_items':['t: SOFTWARE_CONTROL_ONLY']}
        return context,obj

    def test_presentation_is_separate_from_content(self):
        context,obj=self.context_and_fixture(); obj['basis']='x'*685
        r=fixed.evaluate_handoff(json.dumps(obj),'stop',context)
        self.assertTrue(r['structure_valid']); self.assertTrue(r['trace_consistent']); self.assertTrue(r['presentation_warnings'])
        self.assertIsNone(r['semantic_score']); self.assertIsNone(r['complete_handoff_pass'])

    def test_missing_basis_remains_hard_error(self):
        context,obj=self.context_and_fixture(); obj['basis']=''
        self.assertTrue(fixed.evaluate_handoff(json.dumps(obj),'stop',context)['hard_issues'])

    def test_wrong_state_or_omitted_gap_is_hard_error(self):
        context,obj=self.context_and_fixture(); obj['unresolved_items']=[]
        self.assertFalse(fixed.evaluate_handoff(json.dumps(obj),'stop',context)['trace_consistent'])
        context,obj=self.context_and_fixture(); obj['field_states']['target']='localized'
        self.assertFalse(fixed.evaluate_handoff(json.dumps(obj),'stop',context)['trace_consistent'])


def main():
    if (OUT/'离线回归验收.json').exists(): raise FileExistsError('本版已有记录，不覆盖')
    OUT.mkdir(parents=True,exist_ok=True)
    baseline=read(ROOT/'论文/实验回溯审计_20261126_核查记录.json')['source_sha256']
    verify=lambda:all(fixed.legacy.evidence.base.sha(ROOT/p)==h for p,h in baseline.items())
    if not verify(): raise ValueError('历史源文件变化')
    def deny(*args,**kwargs): raise RuntimeError('只允许软件夹具；禁止实际API或读取密钥')
    with patch.object(fixed.legacy.evidence.base,'api_request',side_effect=deny), patch.object(fixed.legacy.evidence.base,'get_key',side_effect=deny):
        result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CorrectionTests))
    if not result.wasSuccessful(): raise SystemExit('回归失败，不写通过报告')
    if not verify(): raise AssertionError('回归测试修改了历史文件')
    record={'created_utc':datetime.now(timezone.utc).isoformat(),'version':fixed.VERSION,
            'software_tests':result.testsRun,'passed':True,
            'names':unittest.defaultTestLoader.getTestCaseNames(CorrectionTests),
            'real_API_calls':0,'new_research_model_answers':0,'semantic_score':None,
            'fixture_policy':'软件协议及控制夹具，无研究图像标注或模型实验结论；临时文件已在核实的测试目录内清除',
            'protected_source_files_unchanged':len(baseline),
            'code_sha256':{str(Path(m.__file__).relative_to(ROOT)):fixed.legacy.evidence.base.sha(Path(m.__file__)) for m in (fixed,)},
            'check_script_sha256':fixed.legacy.evidence.base.sha(Path(__file__))}
    with (OUT/'离线回归验收.json').open('x',encoding='utf-8') as handle:
        json.dump(record,handle,ensure_ascii=False,indent=2); handle.write('\n')


if __name__=='__main__': main()
