"""R01控制模块离线验收。软件控制夹具与真实历史回答探测分开，API调用0次。

软件夹具仅测试状态迁移和异常输入，不是合成研究样本、模型回答、人工参考或实验结论。
"""
from copy import deepcopy
from datetime import datetime, timezone
import itertools
import json
from pathlib import Path
import unittest

import 巡检条款协作控制 as control

base = control.evidence.base
PACKAGE = control.evidence.OUT / '共同证据包.json'
AUDIT = control.evidence.OUT / '接口核查.json'
OUT = control.evidence.SOURCE / '协作控制离线接入_v0.1'


class ControllerChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.package = base.read(PACKAGE)

    def workflow(self, method='fixed', **kwargs):
        return control.ClauseWorkflow(self.package, 'H01', method, **kwargs)

    def planned(self, **kwargs):
        workflow = self.workflow(**kwargs)
        workflow.set_plan(workflow.fixed_plan(), origin='program_fixed_checklist')
        return workflow

    def test_historical_answers_do_not_enter_context(self):
        workflow = self.workflow()
        context = workflow.planning_context()
        self.assertEqual(context['catalog']['records'], [])
        self.assertTrue(all(not case['records'] for case in workflow.service.cases.values()))
        blob = json.dumps(context, ensure_ascii=False)
        self.assertNotIn('评分', blob)
        self.assertNotIn('observation_01', blob)
        self.assertNotIn('path', context['catalog'])

    def test_fixed_and_roles_have_same_catalog(self):
        self.assertEqual(self.workflow().catalog(), self.workflow('roles').catalog())

    def test_plan_rejects_field_criterion_mismatch(self):
        workflow = self.workflow()
        plan = workflow.fixed_plan()
        plan['tasks'][0]['criterion_ids'] = ['R01_D']
        self.assertTrue(workflow.validate_plan(plan))
        with self.assertRaises(control.WorkflowError):
            workflow.set_plan(plan, origin='program_fixed_checklist')
        self.assertEqual(workflow.tasks, {})

    def test_roles_dispatches_cannot_mix_assignees(self):
        # 使用固定问题模板测试调度约束，不声称这些任务由协调模型生成。
        plan = self.workflow().fixed_plan()
        workflow = self.workflow('roles')
        self.assertFalse(workflow.validate_plan(plan))
        workflow.tasks = {t['task_id']: {'spec': t, 'status': 'pending', 'latest_review': None}
                          for t in plan['tasks']}
        with self.assertRaises(control.WorkflowError):
            workflow.prepare_dispatch(['check_target', 'check_screening'])

    def test_unconfirmed_preparation_cannot_be_model_review(self):
        workflow = self.planned()
        dispatch = workflow.prepare_dispatch(['check_target'])
        with self.assertRaises(control.WorkflowError):
            workflow.accept_reviews(dispatch['dispatch_id'])
        self.assertEqual(workflow.reviews, [])
        self.assertFalse(workflow.dispatches[dispatch['dispatch_id']]['delivery_confirmed'])

    def test_old_real_exchange_cannot_confirm_new_dispatch(self):
        workflow = self.planned()
        dispatch = workflow.prepare_dispatch(['check_target'])
        source = self.package['cases'][0]['records']['observation_01']
        with self.assertRaises(control.WorkflowError):
            workflow.confirm_delivery(dispatch['dispatch_id'], request_file=base.PROJECT / source['source_request_file'],
                                      response_file=base.PROJECT / source['source_transport_file'])
        self.assertFalse(workflow.dispatches[dispatch['dispatch_id']]['delivery_confirmed'])

    def test_return_count_and_unfinished_handoff(self):
        workflow = self.planned(max_returns=1)
        # 仅为软件控制指令，没有图像判断、温度或模型来源。直接测内部迁移。
        fixture = {'reviews': [{'task_id': 'check_target', 'action': 'return', 'state': None,
                               'basis': 'SOFTWARE_CONTROL_ONLY', 'citations': [],
                               'recheck_question': 'SOFTWARE_CONTROL_ONLY'}]}
        raw_fixture = deepcopy(fixture)
        first = workflow.prepare_dispatch(['check_target'])
        self.assertFalse(workflow.validate_reviews(fixture, first['dispatch_id']))
        workflow._apply_valid_reviews(first['dispatch_id'], fixture)
        self.assertEqual(workflow.tasks['check_target']['status'], 'returned')
        second = workflow.prepare_dispatch(['check_target'])
        workflow._apply_valid_reviews(second['dispatch_id'], fixture)
        self.assertEqual(workflow.tasks['check_target']['status'], 'held')
        self.assertEqual(workflow.returns_used, 1)
        self.assertEqual(fixture, raw_fixture)
        ledger = workflow.handoff_ledger()
        self.assertIsNone(ledger['field_states']['target'])
        self.assertIsNone(ledger['screening_expected_from_reported_states'])
        self.assertIsNone(ledger['semantic_score'])
        self.assertTrue(workflow.validate_handoff({'field_states': ledger['field_states'],
                                                  'decision': 'insufficient_evidence',
                                                  'basis': 'SOFTWARE_CONTROL_ONLY', 'unresolved_items': []}))

    def test_dispatch_budget_blocks_unbounded_loop(self):
        workflow = self.planned(max_dispatches=1)
        workflow.prepare_dispatch(['check_target'])
        with self.assertRaises(control.WorkflowError):
            workflow.prepare_dispatch(['check_candidate'])

    def test_screening_truth_table_and_followup_function(self):
        # 真值表是程序逻辑测试，不是图像标签或研究观测。
        for target, candidate, section in itertools.product((True, False), repeat=3):
            states = {'target': 'localized' if target else 'uncertain',
                      'candidate': 'localized' if candidate else 'not_visible',
                      'same_section': 'supported' if section else 'uncertain',
                      'protective_function': 'unverified'}
            expected = 'ready_for_clause_review' if target and candidate and section else 'insufficient_evidence'
            self.assertEqual(control.screening_from_reported_states(states), expected)
        self.assertIsNone(control.screening_from_reported_states({}))

    def test_citation_type_and_unregistered_image_rejected(self):
        workflow = self.planned()
        dispatch = workflow.prepare_dispatch(['check_target'])
        fixture = {'reviews': [{'task_id': 'check_target', 'action': 'qualify', 'state': 'uncertain',
                               'basis': 'SOFTWARE_CONTROL_ONLY', 'citations': [{'image_id': [], 'location': 'SOFTWARE_CONTROL_ONLY'}],
                               'recheck_question': None}]}
        self.assertTrue(workflow.validate_reviews(fixture, dispatch['dispatch_id']))
        fixture['reviews'][0]['citations'][0]['image_id'] = 'NOT_REGISTERED'
        self.assertTrue(workflow.validate_reviews(fixture, dispatch['dispatch_id']))


def main():
    if OUT.exists():
        raise FileExistsError('已有本版离线记录，不覆盖')
    # 在此次验收进程中直接阻断模型入口；不读取密钥。
    def deny_network(*args, **kwargs):
        raise RuntimeError('此轮为离线验收，禁止模型调用或读取密钥')
    base.api_request = deny_network
    base.get_key = deny_network
    package = base.read(PACKAGE)
    prior = base.read(AUDIT)
    if base.sha(PACKAGE) != prior['package_sha256']:
        raise ValueError('既有包摘要变化')
    for path, checksum in package['input_source_sha256'].items():
        if base.sha(base.PROJECT / path) != checksum:
            raise ValueError('源文件变化：' + path)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ControllerChecks))
    if not result.wasSuccessful():
        raise SystemExit('软件契约测试失败，停止；不生成通过报告')
    probes = []
    for case in package['cases']:
        workflow = control.ClauseWorkflow(package, case['id'], 'fixed')
        workflow.set_plan(workflow.fixed_plan(), origin='program_fixed_checklist')
        dispatch = workflow.prepare_dispatch(['check_target'])
        for rid, record in case['records'].items():
            issues = workflow.validate_reviews(record['parsed_model_claims'], dispatch['dispatch_id'])
            if not issues:
                raise AssertionError('旧输出被错误接纳为新角色结果')
            probes.append({'case_id': case['id'], 'historical_record_id': rid,
                           'source_sha256': record['source_sha256'], 'new_schema_compatible': False,
                           'issues': issues, 'model_answer_rewritten': False})
    for path, checksum in package['input_source_sha256'].items():
        if base.sha(base.PROJECT / path) != checksum:
            raise ValueError('验收期间原件变化')
    OUT.mkdir()
    base.save(OUT / '控制协议.json', {
        'version': control.VERSION, 'status': '开发协议，尚未模型端验收，不替代历史冻结方案',
        'criteria': control.CRITERIA, 'plan_schema': control.PLAN_SCHEMA, 'review_schema': control.REVIEW_SCHEMA,
        'max_returns_per_branch': 1, 'max_dispatch_batches': 3,
        'budget_note': '仅软件控制上限；尚未冻结协调和最终交接调用、tokens或付费运行预算',
        'semantic_scoring_changed': False, 'source_rule_sha256': package['rule_card']['source_sha256'],
        'historical_source_answers_loaded_into_model_context': False}, exclusive=True)
    base.save(OUT / '历史格式兼容核查.json', {'scope': '真实旧输出只做格式探测，不重放成新执行轨迹',
              'records': probes, 'new_model_answers': 0, 'new_API_calls': 0}, exclusive=True)
    audit = {'version': control.VERSION, 'checked_utc': datetime.now(timezone.utc).isoformat(),
             'software_contract_tests': {'run': result.testsRun, 'passed': True,
                  'names': unittest.defaultTestLoader.getTestCaseNames(ControllerChecks),
                  'fixture_policy': '仅内存中的软件控制指令及逻辑状态，不是研究数据、模型回答或评分；不保存为业务执行轨迹'},
             'real_historical_format_probes': len(probes), 'source_files_hash_verified': len(package['input_source_sha256']),
             'new_API_calls': 0, 'new_model_answers': 0, 'new_model_review_traces': 0,
             'semantic_scores': None, 'complete_handoff_pass_rate': None,
             'original_reference_files_read': False, 'API_and_key_functions_blocked': True,
             'input_package_sha256': base.sha(PACKAGE),
             'code_sha256': {base.rel(Path(m.__file__)): base.sha(Path(m.__file__)) for m in (control, control.evidence, control.evidence.shared)},
             'check_script_sha256': base.sha(Path(__file__)),
             'remaining': ['实际协调模型的任务单', '实际视觉核验及退回结果', '最终交接模型接入',
                           '同预算对照运行器及事前预算', '独立语义评分']}
    base.save(OUT / '离线验收.json', audit, exclusive=True)
    print(json.dumps({'software_tests_passed': result.testsRun, 'real_legacy_probes': len(probes),
                      'new_API_calls': 0, 'new_model_answers': 0}, ensure_ascii=False))


if __name__ == '__main__':
    main()
