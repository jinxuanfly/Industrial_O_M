"""交接契约的软件边界测试；仅使用内存控制夹具，不生成研究回答或评分。"""
from copy import deepcopy
from datetime import datetime, timezone
import json
import unittest

import 巡检条款交接接口诊断_v0_2 as pilot


class ContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.packet = pilot.build_context()
        cls.context = cls.packet['context']

    def fixture(self):
        # 格式夹具，无新增视觉判断；不写为模型结果，也不作为未来模型输入。
        return {'field_states': deepcopy(self.context['field_states']),
                'decision': self.context['field_states']['screening'], 'basis': 'SOFTWARE_CONTRACT_ONLY',
                'task_refs': list(self.context['task_ids']),
                'unresolved_items': [tid + ': SOFTWARE_CONTRACT_ONLY' for tid in self.context['unresolved_task_ids']]}

    def validate(self, obj, context=None):
        return pilot.contract.validate(json.dumps(obj), 'stop', context or self.context)

    def test_control_shape_can_pass_without_semantic_grade(self):
        result = self.validate(self.fixture())
        self.assertTrue(result['accepted_as_structured_handoff'])
        self.assertIsNone(result['semantic_score'])
        self.assertIsNone(result['complete_handoff_pass'])
        self.assertFalse(result['automatic_repair_performed'])

    def test_real_truncated_answer_is_preserved_and_rejected(self):
        path = pilot.SOURCE / '运行结果/H01_fixed/05_最终交接_结果.json'
        checksum = pilot.sha(path)
        native = pilot.read(path)
        result = pilot.contract.validate(native['raw'], native['finish_reason'], self.context)
        self.assertFalse(result['accepted_as_structured_handoff'])
        self.assertIsNone(result['parsed'])
        self.assertEqual(checksum, pilot.sha(path))

    def test_wrapper_and_history_echo_rejected(self):
        self.assertFalse(self.validate({'final_schema': self.fixture()})['accepted_as_structured_handoff'])
        obj = self.fixture(); obj['reviews'] = []
        self.assertFalse(self.validate(obj)['accepted_as_structured_handoff'])

    def test_length_bounds_do_not_trim_text(self):
        obj = self.fixture(); obj['basis'] = 'x' * 601
        result = self.validate(obj)
        self.assertFalse(result['accepted_as_structured_handoff'])
        self.assertEqual(len(result['parsed']['basis']), 601)
        obj = self.fixture(); obj['unresolved_items'][0] = self.context['task_ids'][0] + ': ' + 'x' * 121
        self.assertFalse(self.validate(obj)['accepted_as_structured_handoff'])

    def test_unresolved_tasks_cannot_disappear(self):
        obj = self.fixture(); obj['unresolved_items'] = []
        self.assertFalse(self.validate(obj)['accepted_as_structured_handoff'])

    def test_unresolved_item_needs_task_reference(self):
        obj = self.fixture(); obj['unresolved_items'] = ['SOFTWARE_CONTRACT_ONLY']
        self.assertFalse(self.validate(obj)['accepted_as_structured_handoff'])

    def test_duplicate_or_missing_refs_rejected(self):
        obj = self.fixture(); obj['task_refs'].append(obj['task_refs'][0])
        self.assertFalse(self.validate(obj)['accepted_as_structured_handoff'])
        obj = self.fixture(); obj['task_refs'].pop()
        self.assertFalse(self.validate(obj)['accepted_as_structured_handoff'])

    def test_changed_state_and_decision_rejected(self):
        obj = self.fixture(); obj['field_states']['same_section'] = 'supported'
        self.assertFalse(self.validate(obj)['accepted_as_structured_handoff'])
        obj = self.fixture(); obj['decision'] = 'ready_for_clause_review'
        self.assertFalse(self.validate(obj)['accepted_as_structured_handoff'])

    def test_incomplete_source_cannot_be_filled(self):
        ctx = deepcopy(self.context); ctx['field_states']['target'] = None
        obj = self.fixture(); obj['field_states']['target'] = None
        self.assertFalse(self.validate(obj, ctx)['accepted_as_structured_handoff'])

    def test_duplicate_keys_and_non_json_rejected(self):
        native = json.dumps(self.fixture())
        duplicate = native[:-1] + ',"decision":"insufficient_evidence"}'
        self.assertFalse(pilot.contract.validate(duplicate, 'stop', self.context)['accepted_as_structured_handoff'])
        self.assertFalse(pilot.contract.validate('```json\n' + native + '\n```', 'stop', self.context)['accepted_as_structured_handoff'])
        self.assertFalse(pilot.contract.validate('{"basis":NaN}', 'stop', self.context)['accepted_as_structured_handoff'])

    def test_all_real_reviews_and_image_order_preserved(self):
        packet = self.packet
        final_request = pilot.read(pilot.SOURCE / '运行结果/H01_fixed/05_最终交接_请求.json')
        self.assertEqual(packet['images'], final_request['images'])
        branch = pilot.read(pilot.SOURCE / '运行结果/H01_fixed/分支汇总.json')
        reviews = [review for call in branch['calls'] if call.get('finish_reason') == 'stop'
                   for review in call['parsed']['reviews']]
        self.assertEqual([r['review'] for r in packet['context']['review_records']], reviews)


def main():
    if not pilot.OUT.exists():
        raise FileNotFoundError('先prepare，再运行离线验收')
    output = pilot.OUT / '离线验收.json'
    if output.exists():
        raise FileExistsError('已有验收记录，不覆盖')
    import 巡检条款协作开发运行 as runtime
    def blocked(*args, **kwargs):
        raise RuntimeError('离线测试禁止调用API或读取密钥')
    runtime.base.api_request = blocked
    runtime.base.get_key = blocked
    pilot.check()
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ContractTests))
    if not result.wasSuccessful():
        raise SystemExit('软件测试未通过，不生成通过记录')
    pilot.check()  # 在验收后再次验证全部登记来源摘要。
    pilot.save(output, {'checked_utc': datetime.now(timezone.utc).isoformat(),
                        'software_contract_tests': result.testsRun, 'all_passed': True,
                        'test_names': unittest.defaultTestLoader.getTestCaseNames(ContractTests),
                        'fixture_policy': '仅内存软件结构及逻辑测试；没有新增研究样本、图像判断、模型回答或评分，不保存为业务结果',
                        'real_truncated_answer_rejected_without_repair': True,
                        'full_review_records_preserved': True, 'same_original_image_order': True,
                        'API_and_key_functions_blocked': True, 'new_API_calls': 0,
                        'new_model_answers': 0, 'semantic_score': None,
                        'check_script_sha256': pilot.sha(pilot.ROOT / '代码/巡检条款交接契约离线验收_v0_2.py'),
                        'source_originals_unchanged': True})


if __name__ == '__main__':
    main()
