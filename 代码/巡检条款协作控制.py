"""R01任务分派、核验、退回及交接验证。纯控制模块，不连接API。

支持外部运行器接入真实模型消息；本模块不把程序任务或软件测试当作模型结果。
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path

import 巡检条款证据接口 as evidence

VERSION = 'r01-task-controller-development-v0.1'
FIELDS = ('target', 'candidate', 'same_section', 'screening')
STATES = {
    'target': ('localized', 'uncertain', 'not_visible'),
    'candidate': ('localized', 'uncertain', 'not_visible'),
    'same_section': ('supported', 'uncertain'),
    'screening': ('ready_for_clause_review', 'insufficient_evidence'),
}
CRITERIA = {
    'R01_T': {'field': 'target', 'rule': 'Locate a belt OR an idler, with an image location and basis.'},
    'R01_C': {'field': 'candidate', 'rule': 'Locate a visible candidate railing or mesh. Protective function is separate.'},
    'R01_S': {'field': 'same_section', 'rule': 'Assess the same visible equipment section using actual physical landmarks and coverage limitations.'},
    'R01_D': {'field': 'screening', 'rule': 'Ready only if target and candidate are localized and their same-section relation is supported. Unverified protective function is not an extra screening prerequisite.'},
}
PLAN_SCHEMA = {
    'tasks': [{
        'task_id': 'unique ID', 'field': '|'.join(FIELDS),
        'criterion_ids': ['criterion ID matching the field'],
        'question': 'specific review question',
        'assignee': 'evidence_verifier|rule_verifier',
        'image_ids': ['visible', 'infrared'],
    }]
}
REVIEW_SCHEMA = {
    'task_id': 'registered ID', 'action': 'retain|qualify|return|hold',
    'state': 'allowed state of the task field, or null for return/hold',
    'basis': 'evidence basis, material gap or reason for return',
    'citations': [{'image_id': 'registered and delivered image ID', 'location': 'specific visible location or coverage limitation'}],
    'recheck_question': 'nonempty for return, otherwise null',
}
FIXED_QUESTIONS = {
    'target': 'Locate the belt or idler and identify any material localization gap.',
    'candidate': 'Locate the railing or mesh candidate, or state the actual coverage limitation.',
    'same_section': 'Assess the relation between target and candidate within the same visible equipment section.',
    'screening': 'Apply historical R01 screening conditions and distinguish follow-up protective-function verification.',
}


def text(value):
    return isinstance(value, str) and bool(value.strip())


def screening_from_reported_states(states):
    """程序只检查声明的逻辑，不核定像素语义。防护功能不是第四个门槛。"""
    if any(states.get(f) is None for f in FIELDS[:3]):
        return None
    return ('ready_for_clause_review'
            if states['target'] == states['candidate'] == 'localized' and states['same_section'] == 'supported'
            else 'insufficient_evidence')


def original_only_package(package):
    """历史两分支回答不进入下一版任务上下文。"""
    return {**{k: deepcopy(package[k]) for k in ('version', 'development_only', 'rule_card', 'frame_policy')},
            'human_reference_included': False,
            'cases': [{'id': case['id'], 'images': deepcopy(case['images']), 'records': {}}
                      for case in package['cases']]}


class WorkflowError(ValueError):
    pass


class ClauseWorkflow:
    def __init__(self, package, case_id, method, *, max_returns=1, max_dispatches=3):
        if method not in ('fixed', 'roles'):
            raise WorkflowError('未知对照分支')
        if type(max_returns) is not int or max_returns < 0 or type(max_dispatches) is not int or max_dispatches < 1:
            raise WorkflowError('预算无效')
        if package.get('human_reference_included') is not False:
            raise WorkflowError('来源策略不符')
        self.service = evidence.ClauseEvidence(original_only_package(package))
        if case_id not in self.service.cases:
            raise WorkflowError('点位未登记')
        self.case_id, self.method = case_id, method
        self.max_returns, self.max_dispatches = max_returns, max_dispatches
        self.tasks, self.events, self.reviews, self.dispatches = {}, [], [], {}
        self.returns_used = 0

    def planning_context(self):
        return {'version': VERSION, 'case_id': self.case_id,
                'catalog': self.catalog(), 'criteria': deepcopy(CRITERIA),
                'rule': self.service.rule_card('historical_R01'),
                'plan_schema': deepcopy(PLAN_SCHEMA),
                'instruction': 'Decompose the R01 screening work into registered tasks. Assign concrete questions, criteria and permitted images. Do not provide reference answers or invent observations. Missing fields will remain not assigned.'}

    def catalog(self):
        return deepcopy(self.service.catalog(self.case_id))

    def fixed_plan(self):
        if self.method != 'fixed':
            raise WorkflowError('固定清单不冒充模型协调计划')
        return {'tasks': [
            {'task_id': 'check_' + field, 'field': field,
             'criterion_ids': [next(cid for cid, spec in CRITERIA.items() if spec['field'] == field)],
             'question': FIXED_QUESTIONS[field],
             'assignee': 'rule_verifier' if field == 'screening' else 'evidence_verifier',
             'image_ids': ['visible', 'infrared']}
            for field in FIELDS]}

    def validate_plan(self, obj):
        issues = []
        tasks = obj.get('tasks') if isinstance(obj, dict) else None
        if not isinstance(tasks, list) or not tasks or len(tasks) > 4:
            return ['任务单必须包含1至4项；不得从旧答案猜补任务']
        ids, fields = [], []
        for task in tasks:
            if not isinstance(task, dict):
                issues.append('任务不是对象'); continue
            tid, field = task.get('task_id'), task.get('field')
            if not text(tid) or '/' in tid or '\\' in tid:
                issues.append('任务ID无效')
            else:
                ids.append(tid)
            if not isinstance(field, str) or field not in FIELDS:
                issues.append('任务字段无效')
            else:
                fields.append(field)
            criteria = task.get('criterion_ids')
            if (not isinstance(criteria, list) or not criteria or
                    any(not isinstance(c, str) or c not in CRITERIA or CRITERIA[c]['field'] != field for c in criteria)):
                issues.append('任务判据与字段不匹配')
            if task.get('assignee') not in ('evidence_verifier', 'rule_verifier'):
                issues.append('任务执行者无效')
            if not text(task.get('question')):
                issues.append('缺少具体核查问题')
            images = task.get('image_ids')
            if (not isinstance(images, list) or not images or
                    any(not isinstance(i, str) or i not in ('visible', 'infrared') for i in images) or
                    len(set(images)) != len(images)):
                issues.append('图像请求无效或重复')
            if set(task) - {'task_id', 'field', 'criterion_ids', 'question', 'assignee', 'image_ids'}:
                issues.append('任务包含未登记字段，禁止隐式加入答案或来源')
        if len(ids) != len(set(ids)) or len(fields) != len(set(fields)):
            issues.append('任务ID或字段重复')
        return issues

    def set_plan(self, obj, *, origin):
        if self.tasks:
            raise WorkflowError('计划已登记，不静默覆盖')
        if origin != ('program_fixed_checklist' if self.method == 'fixed' else 'model_coordinator'):
            raise WorkflowError('任务来源与分支不符')
        issues = self.validate_plan(obj)
        if issues:
            raise WorkflowError('; '.join(issues))
        self.tasks = {t['task_id']: {'spec': deepcopy(t), 'status': 'pending', 'latest_review': None}
                      for t in obj['tasks']}
        self.events.append({'event': 'plan_registered', 'origin': origin, 'plan': deepcopy(obj)})

    def prepare_dispatch(self, task_ids):
        """实际读取登记图片，准备批次；没有自动声明已发给模型。"""
        if len(self.dispatches) >= self.max_dispatches:
            raise WorkflowError('已达分派批次上限')
        if (not isinstance(task_ids, list) or not task_ids or any(not isinstance(t, str) for t in task_ids)
                or len(task_ids) != len(set(task_ids))):
            raise WorkflowError('分派任务ID无效')
        if any(t not in self.tasks or self.tasks[t]['status'] not in ('pending', 'returned') for t in task_ids):
            raise WorkflowError('任务不存在、已完成或尚未返回')
        specs = [self.tasks[t]['spec'] for t in task_ids]
        # 单次调用承担一个执行者的工作；固定分支都由同一复核者执行。
        role = 'central_reviewer' if self.method == 'fixed' else specs[0]['assignee']
        if self.method == 'roles' and any(t['assignee'] != role for t in specs):
            raise WorkflowError('不同执行者不得混成同一次分派')
        image_ids = sorted({i for task in specs for i in task['image_ids']})
        images = [deepcopy(self.service.image(self.case_id, iid, role, '准备任务:' + ','.join(task_ids))) for iid in image_ids]
        did = 'dispatch_' + str(len(self.dispatches) + 1).zfill(2)
        item = {'dispatch_id': did, 'role': role, 'task_ids': list(task_ids), 'images': images,
                'delivery_confirmed': False}
        self.dispatches[did] = item
        for tid in task_ids:
            self.tasks[tid]['status'] = 'prepared'
        context = {'version': VERSION, 'case_id': self.case_id, 'tasks': deepcopy(specs),
                   'criteria': deepcopy(CRITERIA), 'historical_rule': self.service.rule_card('historical_R01'),
                   'previous_reviews': deepcopy(self.reviews),
                   'image_catalog': [{k: im[k] for k in ('image_id', 'size', 'sha256')} for im in images],
                   'review_schema': deepcopy(REVIEW_SCHEMA),
                   'instruction': 'Return a JSON object with reviews array, one per dispatched task. Source claims are fallible. Report gaps; do not invent a recheck or protective function.'}
        item['context_sha256'] = evidence.shared.stable_hash(context)
        self.events.append({'event': 'dispatch_prepared', 'dispatch_id': did, 'role': role,
                            'task_ids': list(task_ids), 'image_ids': image_ids,
                            'is_model_query': False, 'sent_to_model': False})
        return {'dispatch_id': did, 'context': context, 'images': images}

    def confirm_delivery(self, dispatch_id, *, request_file, response_file):
        """核对未来运行器保存的请求日志与原始响应，不能只提交一串摘要。"""
        dispatch = self.dispatches[dispatch_id]
        if dispatch['delivery_confirmed']:
            raise WorkflowError('同一分派不能重复确认')
        paths = [evidence.shared.safe_source(Path(p)) for p in (request_file, response_file)]
        request, transport = [evidence.base.read(p) for p in paths]
        expected = {'controller_version': VERSION, 'case_id': self.case_id, 'dispatch_id': dispatch_id,
                    'context_sha256': dispatch['context_sha256'],
                    'image_sha256': {im['image_id']: im['sha256'] for im in dispatch['images']}}
        if any(request.get(k) != v for k, v in expected.items()) or request.get('software_contract_fixture'):
            raise WorkflowError('请求不是当前分派或属于软件测试')
        if not transport.get('transport_ok') or transport.get('software_contract_fixture'):
            raise WorkflowError('接口传输失败或属于软件测试')
        response = json.loads(transport['response_text'])
        choice = response['choices'][0]
        if choice.get('finish_reason') != 'stop' or not isinstance(choice['message'].get('content'), str):
            raise WorkflowError('回答未正常结束，不补全')
        dispatch.update(delivery_confirmed=True, source_answer=choice['message']['content'],
                        request_sha256=evidence.base.sha(paths[0]), response_sha256=evidence.base.sha(paths[1]),
                        returned_model=response.get('model'), usage=response.get('usage'))
        self.events.append({'event': 'exchange_files_checked', 'dispatch_id': dispatch_id,
                            'request_sha256': dispatch['request_sha256'], 'response_sha256': dispatch['response_sha256']})

    def validate_reviews(self, obj, dispatch_id):
        issues = []
        dispatch = self.dispatches[dispatch_id]
        reviews = obj.get('reviews') if isinstance(obj, dict) else None
        if not isinstance(reviews, list) or not reviews:
            return ['缺少reviews任务结果；旧格式不能自动补成新角色回答']
        ids = []
        allowed_images = {im['image_id'] for im in dispatch['images']}
        for item in reviews:
            if not isinstance(item, dict):
                issues.append('核验结果不是对象'); continue
            tid = item.get('task_id')
            if not isinstance(tid, str) or tid not in dispatch['task_ids']:
                issues.append('结果指向未分派任务'); continue
            ids.append(tid)
            action = item.get('action')
            if action not in ('retain', 'qualify', 'return', 'hold'):
                issues.append('处置动作无效')
            if not text(item.get('basis')):
                issues.append('缺少核验、退回或待确认理由')
            state = item.get('state')
            if action in ('retain', 'qualify'):
                if not isinstance(state, str) or state not in STATES[self.tasks[tid]['spec']['field']]:
                    issues.append('核验状态与任务字段不符')
            elif state is not None:
                issues.append('退回或待确认不能同时写入已接受状态')
            if action == 'return' and not text(item.get('recheck_question')):
                issues.append('退回缺少具体问题')
            if action != 'return' and item.get('recheck_question') is not None:
                issues.append('非退回动作不能隐含新查证')
            citations = item.get('citations')
            if not isinstance(citations, list):
                issues.append('引用必须为列表'); continue
            if action in ('retain', 'qualify') and not citations:
                issues.append('接受或限定主张须附实际原图位置或视野限制')
            for citation in citations:
                if (not isinstance(citation, dict) or not isinstance(citation.get('image_id'), str) or
                        citation['image_id'] not in allowed_images or
                        not text(citation.get('location'))):
                    issues.append('引用未供图或缺少具体位置')
            if set(item) - set(REVIEW_SCHEMA):
                issues.append('结果包含未登记字段')
        if set(ids) != set(dispatch['task_ids']) or len(ids) != len(set(ids)):
            issues.append('分派任务未全部回应或重复回应')
        return issues

    def accept_reviews(self, dispatch_id):
        dispatch = self.dispatches[dispatch_id]
        if not dispatch['delivery_confirmed']:
            raise WorkflowError('没有真实供图声明，不能接收为模型核验')
        if dispatch.get('processed'):
            raise WorkflowError('回答已处理，不重复计数')
        raw = dispatch['source_answer']
        try:
            obj = json.loads(raw)
        except (ValueError, TypeError) as exc:
            self.events.append({'event': 'review_rejected', 'dispatch_id': dispatch_id, 'raw': raw,
                                'issues': ['原始回答不可解析，不补写']})
            raise WorkflowError('原始回答不可解析，不补写') from exc
        issues = self.validate_reviews(obj, dispatch_id)
        if issues:
            self.events.append({'event': 'review_rejected', 'dispatch_id': dispatch_id, 'raw': raw, 'issues': issues})
            raise WorkflowError('; '.join(issues))
        self._apply_valid_reviews(dispatch_id, obj)

    def _apply_valid_reviews(self, dispatch_id, obj):
        """内部状态迁移；生产入口必须先核对真实响应并完成格式验证。"""
        dispatch = self.dispatches[dispatch_id]
        dispatch['processed'] = True
        for item in obj['reviews']:
            tid, action = item['task_id'], item['action']
            task = self.tasks[tid]
            self.reviews.append({'dispatch_id': dispatch_id, 'role': dispatch['role'], 'review': deepcopy(item)})
            task['latest_review'] = deepcopy(item)
            if action == 'return':
                if self.returns_used >= self.max_returns:
                    task['status'] = 'held'
                    self.events.append({'event': 'return_budget_exhausted', 'task_id': tid,
                                        'requested_action': 'return', 'controller_status': 'held',
                                        'raw_review_unchanged': True})
                else:
                    self.returns_used += 1
                    task['status'] = 'returned'
                    task['spec']['question'] = item['recheck_question']
                    self.events.append({'event': 'return_registered', 'task_id': tid,
                                        'reason': item['basis'], 'question': item['recheck_question'],
                                        'recheck_completed': False})
            else:
                task['status'] = 'held' if action == 'hold' else 'completed'

    def handoff_ledger(self):
        states, unresolved = {}, []
        for tid, task in self.tasks.items():
            field = task['spec']['field']
            review = task['latest_review']
            states[field] = review['state'] if task['status'] == 'completed' else None
            if task['status'] != 'completed' or states[field] in ('uncertain', 'not_visible', 'insufficient_evidence'):
                unresolved.append({'task_id': tid, 'field': field, 'task_status': task['status'],
                                   'basis': review['basis'] if review else None})
        for field in FIELDS:
            if field not in states:
                states[field] = None
                unresolved.append({'task_id': None, 'field': field, 'task_status': 'not_assigned', 'basis': None})
        expected = screening_from_reported_states(states)
        return {'derived_by_program': True, 'is_model_handoff': False, 'field_states': states,
                'screening_expected_from_reported_states': expected,
                'screening_consistent_with_reported_states': states['screening'] == expected if expected is not None and states['screening'] is not None else None,
                'unresolved_items': unresolved, 'semantic_score': None,
                'complete_handoff_pass': None, 'actual_model_calls_counted_here': False,
                'note': '仅汇总已接收的声明；门槛一致不证明图像判断正确，未完成任务不补答案。'}

    def validate_handoff(self, obj):
        """只验交接的轨迹与门槛一致性，不生成或修正模型最终答案。"""
        ledger = self.handoff_ledger()
        issues = []
        if not isinstance(obj, dict):
            return ['交接不是对象']
        if obj.get('field_states') != ledger['field_states']:
            issues.append('最终声明与任务核验状态不一致；须显式重新核验，不能静默改写')
        expected = ledger['screening_expected_from_reported_states']
        if expected is None:
            issues.append('筛查前提尚未完成核验，不能补成完整交接')
        elif obj.get('decision') != expected:
            issues.append('最终状态不符合所声明的R01三个筛查条件')
        if ledger['screening_consistent_with_reported_states'] is not True:
            issues.append('筛查核验缺失或与三个条件不一致')
        if not isinstance(obj.get('unresolved_items'), list):
            issues.append('缺少未决事项列表')
        elif ledger['unresolved_items'] and not obj['unresolved_items']:
            issues.append('不得在交接中省略未决事项')
        if not text(obj.get('basis')):
            issues.append('交接缺少依据')
        return issues
