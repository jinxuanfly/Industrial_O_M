"""机制消融三臂运行器 v0.1（60 点语义主集）。

只运行 C2+Sufficiency、C2+LedgerExit、C2−Gate 三个新臂；
C2 原版与 60 份共享观察来自扩样主实验冻结结果，不重跑、不新增共享观察调用。
本版只做离线 prepare/check 与显式 --run；无自动重试。"""
import argparse
import time
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

import 巡检修正版_v0_3 as core
import 巡检条款协作开发运行 as old
import 巡检机制消融控制_v0_1 as ablate

base = old.base
legacy = core.legacy
ROOT = base.PROJECT
STAGE = ROOT / '实验/Q1候选普查_20261202/机制消融三臂_v0_1_20261229_恢复01'
PREREG = ROOT / '论文/机制消融三臂预登记_v0_1_20261229_恢复01_冻结.json'
PREP = ROOT / '实验/Q1候选普查_20261202/扩展准备_20261221'
SAMPLE_FILE = PREP / '评分主集_60_20261221_冻结.json'
FRAME_DIR = PREP / '扩展参考准备_20261221'
FRAME_FILE = FRAME_DIR / '首帧抽取登记.json'
SOURCE_PACKAGE = old.STAGE / '仅原图与规则.json'
BASELINE_STAGE = ROOT / '实验/Q1候选普查_20261202/扩样主实验_v04_20261222/运行结果_恢复04'
BASELINE_SUMMARY = BASELINE_STAGE / '运行汇总.json'
EXPECTED_RETURNED = 'deepseek-v4-1-flash-261017'
ARMS = [('C2_sufficiency', 'C2+Sufficiency'),
        ('C2_ledger_exit', 'C2+LedgerExit'),
        ('C2_minus_gate', 'C2-Gate')]
ARM_IDS = [a[0] for a in ARMS]
ARM_LABEL = dict(ARMS)
MAX_TOTAL_NEW_CALLS = 900
OWN_CODE = Path(__file__)
HANDOFF_INSTRUCTION = (
    'Return only the final JSON with exact top-level field_states, decision, basis, '
    'task_refs, unresolved_items. Copy actual task states; do not newly judge or fill '
    'missing states. Cite all task IDs. Each unresolved string starts with its task ID '
    'and colon and gives a concrete gap and next check. Prefer concise prose: basis about '
    '600 characters and each gap about 120, but preserve material limitations. Do not echo '
    'input, reproduce reviews or wrap output in a schema. No new observations or unperformed '
    'on-site action. field_states must include exactly the keys shown.')


def save(path, obj):
    with Path(path).open('x', encoding='utf-8') as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write('\n')


def hashes():
    mods = (ablate, core, core.legacy, core.legacy.evidence, core.legacy.evidence.shared, old, base)
    result = {base.rel(Path(m.__file__)): base.sha(Path(m.__file__)) for m in mods}
    result[base.rel(OWN_CODE)] = base.sha(OWN_CODE)
    return result


def build_package():
    frozen = base.read(SAMPLE_FILE)
    if frozen.get('status') != 'frozen' or frozen.get('n') != 60:
        raise ValueError('60点语义主集校验失败')
    entries = frozen.get('entries', [])
    slots = [e['slot'] for e in entries]
    if len(slots) != 60 or len(set(slots)) != 60:
        raise ValueError('60点清单编号重复或数量不符')
    frames = base.read(FRAME_FILE)
    if frames.get('n_cases') != 120:
        raise ValueError('首帧登记不是120点')
    frame_by_slot = {c['slot']: c for c in frames['cases']}
    if any(slot not in frame_by_slot for slot in slots):
        raise ValueError('60点中存在未登记首帧的点位')
    old_package = base.read(SOURCE_PACKAGE)
    cases = []
    for slot in slots:
        row = frame_by_slot[slot]
        images = []
        for iid in ('visible', 'infrared'):
            meta = row['images'][iid]
            rel = base.rel(FRAME_DIR / meta['image'])
            if base.sha(ROOT / rel) != meta['image_sha256']:
                raise ValueError('首帧摘要变化: ' + slot + ' ' + iid)
            images.append({
                'image_id': iid, 'path': rel,
                'size': [meta['width'], meta['height']],
                'sha256': meta['image_sha256'],
                'source_video': meta['source_video'],
                'source_video_sha256': meta['source_video_sha256'],
                'frame_index': meta['frame_index'],
            })
        cases.append({'id': slot, 'images': images, 'records': {}})
    return {
        'version': legacy.evidence.VERSION,
        'development_only': False,
        'rule_card': deepcopy(old_package['rule_card']),
        'frame_policy': old_package['frame_policy'],
        'human_reference_included': False,
        'cases': cases,
    }


def load_shared_observations(package):
    summary = base.read(BASELINE_SUMMARY)
    if not summary.get('script_completed') or summary.get('fatal'):
        raise ValueError('基线扩样运行未完整结束，不能复用共享观察')
    shared = {}
    for case in package['cases']:
        cid = case['id']
        row = summary.get('shared_observations', {}).get(cid)
        if not isinstance(row, dict) or row.get('status') != 'ok':
            raise ValueError('冻结共享观察缺失或失败: ' + cid)
        if row.get('returned_model') != EXPECTED_RETURNED:
            raise ValueError('冻结共享观察返回模型不一致: ' + cid)
        if not row.get('response_file') or not (ROOT / row['response_file']).exists():
            raise ValueError('冻结共享观察原始响应文件不存在: ' + cid)
        shared[cid] = deepcopy(row)
    if len(shared) != 60:
        raise ValueError('冻结共享观察数量不是60')
    return summary, shared


def verify_references(prereg):
    for key in ('sample_file_sha256', 'baseline_summary_sha256', 'source_package_sha256'):
        if prereg.get(key) != base.sha(ROOT / {
            'sample_file_sha256': '实验/Q1候选普查_20261202/扩展准备_20261221/评分主集_60_20261221_冻结.json',
            'baseline_summary_sha256': '实验/Q1候选普查_20261202/扩样主实验_v04_20261222/运行结果_恢复04/运行汇总.json',
            'source_package_sha256': '实验/预实验/巡检条款双图对照准备_v0.1/协作闭环开发_v0.1/仅原图与规则.json',
        }[key]):
            raise ValueError('预登记引用文件摘要变化: ' + key)


def prereg_data():
    prereg = base.read(PREREG)
    if prereg.get('status') != 'frozen' or prereg.get('registration_id') != 'mechanism-ablation-3arms-v0.1-20261229':
        raise ValueError('预登记不是已冻结的机制消融三臂 v0.1')
    verify_references(prereg)
    return prereg


def prepare():
    if STAGE.exists():
        raise FileExistsError('本版运行目录已存在，不覆盖: ' + str(STAGE))
    prereg = prereg_data()
    package = build_package()
    _baseline_summary, shared = load_shared_observations(package)
    STAGE.mkdir(parents=True)
    save(STAGE / '输入包_仅原图与规则.json', package)
    settings = {
        'runner_version': 'mechanism-ablation-runner-v0.1-20261229-recovery01',
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'prereg_path': base.rel(PREREG),
        'prereg_sha256': base.sha(PREREG),
        'scope': 'C2内部机制消融三臂；60点语义主集；复用冻结共享观察；不新增共享观察调用',
        'arms': [{'id': arm_id, 'label': ARM_LABEL[arm_id]} for arm_id in ARM_IDS],
        'order': [(arm_id, ARM_LABEL[arm_id]) for arm_id in ARM_IDS],
        'sample_n': 60,
        'model_requested': base.DEFAULT_MODEL,
        'expected_returned_model': EXPECTED_RETURNED,
        'temperature': 0,
        'thinking': {'type': 'disabled'},
        'max_tokens_each_call': core.POLICY['output_token_limit_each_call'],
        'max_total_new_calls': MAX_TOTAL_NEW_CALLS,
        'shared_observation_calls': 0,
        'reused_shared_observations': 60,
        'condition_call_limits': {arm_id: 6 for arm_id in ARM_IDS},
        'max_planned_batches': 3,
        'max_dispatches': 4,
        'max_returns': 1,
        'input_package_sha256': base.sha(STAGE / '输入包_仅原图与规则.json'),
        'sample_file_sha256': base.sha(SAMPLE_FILE),
        'baseline_summary_sha256': base.sha(BASELINE_SUMMARY),
        'source_package_sha256': base.sha(SOURCE_PACKAGE),
        'code_sha256': hashes(),
        'prices_sha256': base.sha(base.PRICES),
        'human_reference_in_model_input': False,
        'automatic_retries': 0,
        'error_policy': '传输、鉴权或返回模型变化停止整轮；模型正文格式/协议失败停止当前点位当前臂；均不重试',
        'actual_charge': None,
        'semantic_score': None,
    }
    save(STAGE / '事前设置.json', settings)
    print(json.dumps({
        'prepared': True, 'new_API_calls': 0, 'cases': 60,
        'arms': ARM_IDS, 'max_future_calls': MAX_TOTAL_NEW_CALLS,
        'shared_observations_reused': len(shared),
    }, ensure_ascii=False))


def check():
    settings = base.read(STAGE / '事前设置.json')
    for relative, checksum in settings['code_sha256'].items():
        if base.sha(ROOT / relative) != checksum:
            raise ValueError('代码变化，不沿用本版: ' + relative)
    if settings['prereg_sha256'] != base.sha(PREREG):
        raise ValueError('预登记文件变化')
    if settings['input_package_sha256'] != base.sha(STAGE / '输入包_仅原图与规则.json'):
        raise ValueError('输入包变化')
    if settings['prices_sha256'] != base.sha(base.PRICES):
        raise ValueError('费率文件变化')
    if settings['sample_file_sha256'] != base.sha(SAMPLE_FILE):
        raise ValueError('冻结样本变化')
    if settings['baseline_summary_sha256'] != base.sha(BASELINE_SUMMARY):
        raise ValueError('基线共享观察汇总变化')
    if settings['source_package_sha256'] != base.sha(SOURCE_PACKAGE):
        raise ValueError('原图与规则包变化')
    prereg_data()
    if build_package() != base.read(STAGE / '输入包_仅原图与规则.json'):
        raise ValueError('输入包无法从冻结来源重现')
    _summary, shared = load_shared_observations(base.read(STAGE / '输入包_仅原图与规则.json'))
    if len(shared) != settings['reused_shared_observations']:
        raise ValueError('共享观察数量不一致')
    return settings


def common_context_for_arm(common, arm_id):
    ctx = old.common_context(common)
    if arm_id == 'C2_ledger_exit':
        obj = common['parsed']
        pf = obj.get('protective_function')
        if not isinstance(pf, dict) or pf.get('state') not in ('established', 'unverified'):
            raise ValueError('共享观察缺少有效protective_function状态')
        ctx['claim_refs']['protective_function'] = {
            'source_answer_pointer': '/protective_function/state',
            'literal_value': pf['state'],
        }
    return ctx


def coordinator_instruction_append(arm_id):
    if arm_id == 'C2_sufficiency':
        return (' Return exactly a top-level tasks array and batch_plan array. Use exact enum values. '
                'Tasks must cover target, candidate, same_section, evidence_sufficiency and screening exactly once. '
                'Assign target/candidate/same_section to evidence_verifier and evidence_sufficiency/screening to rule_verifier. '
                'Put evidence_sufficiency and screening together in the last batch; do not include evidence_verifier tasks in that batch. '
                'Do not echo input or wrap the result in plan_schema.')
    if arm_id == 'C2_ledger_exit':
        return (' Return exactly a top-level tasks array and batch_plan array. Use exact enum values. '
                'Tasks must cover target, candidate, same_section, protective_function and screening exactly once. '
                'Assign target/candidate/same_section/protective_function to evidence_verifier and screening to rule_verifier. '
                'Put screening alone in the last batch. protective_function is not a screening gate. '
                'Do not echo input or wrap the result in plan_schema.')
    return (' Return exactly a top-level tasks array and batch_plan array. Do not echo input or wrap the result in plan_schema. '
            'Use exact enum values, not strings containing alternative options.')


def review_instruction_append(arm_id):
    base_text = (' Review each assigned common source field against the images. retain keeps its exact state; '
                 'qualify explicitly limits or revises it with a reason. return requires a concrete recheck question; '
                 'hold leaves it unresolved. Reply only with top-level reviews; no wrapper or input echo.')
    if arm_id == 'C2_sufficiency':
        return base_text + (' For evidence_sufficiency, retain is not allowed because there is no prior claim; '
                            'use qualify, hold, or return. Set evidence_sufficiency to sufficient or insufficient with '
                            'an explicit cross-view, coverage, synchronization or other task-level evidence basis. '
                            'screening must equal ready_for_clause_review only when the three object conditions and '
                            'evidence_sufficiency=sufficient both hold.')
    if arm_id == 'C2_ledger_exit':
        return base_text + (' For protective_function, retain keeps the common observation state; qualify may set '
                            'established or unverified with a reason. unverified is not a screening failure; it must '
                            'be carried as unresolved when not established.')
    return base_text


def classify_gate_exception(exc_text):
    return ablate.classify_stop(exc_text, fatal=False)


def run_ablation():
    settings = check()
    folder = STAGE / '运行结果'
    if folder.exists():
        raise FileExistsError('本版运行结果目录已存在，不覆盖: ' + str(folder))
    package = base.read(STAGE / '输入包_仅原图与规则.json')
    baseline_summary, shared = load_shared_observations(package)
    folder.mkdir(parents=True)
    for name in ('事前设置.json', '输入包_仅原图与规则.json'):
        (folder / name).write_bytes((STAGE / name).read_bytes())
    summary = {
        'runner_version': settings['runner_version'],
        'started_utc': datetime.now(timezone.utc).isoformat(),
        'arms': settings['arms'],
        'calls': [],
        'shared_observations': {
            cid: {**deepcopy(row), 'frozen_source': base.rel(BASELINE_SUMMARY), 'new_calls': 0}
            for cid, row in shared.items()
        },
        'runs': [],
        'script_completed': False,
        'fatal': False,
        'semantic_score': None,
        'actual_charge': None,
        'baseline_c2_summary_sha256': base.sha(BASELINE_SUMMARY),
    }
    key = base.get_key()
    rule_card = package['rule_card']
    last_journal = [0.0]

    def journal(force=False):
        now = time.time()
        if not force and now - last_journal[0] < 20:
            return
        (folder / '运行汇总.json').write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        last_journal[0] = now

    journal(force=True)

    def invoke(local, label, context, images, role, phase, dispatch_id=None, budget=None):
        if len(summary['calls']) >= settings['max_total_new_calls']:
            raise ValueError('已达本版合计上限900次新请求，停止且不重置预算')
        payload, metadata = core.prepare_request(
            context, images, role,
            {'model_requested': settings['model_requested'],
             'expected_returned_model': settings['expected_returned_model']},
            source_kinds=['public_original', 'registered_criterion', 'real_model_call'],
            phase=phase, dispatch_id=dispatch_id)
        metadata['system_prompt'] = payload['messages'][0]['content']
        try:
            record = core.safe_invoke(local, label, payload, metadata,
                                      lambda body: base.api_request(base.ENDPOINT, key, body),
                                      settings['expected_returned_model'], budget=budget)
        except core.FatalResponseError as exc:
            record = exc.record
            summary['calls'].append(record)
            journal(force=True)
            raise
        summary['calls'].append({k: v for k, v in record.items() if k not in ('raw', 'parsed')})
        journal()
        print(json.dumps({'call': len(summary['calls']), 'case': context.get('case_id'), 'role': role,
                          'phase': phase, 'category': record['category']}, ensure_ascii=False), flush=True)
        if record['category'] != 'ok':
            raise ValueError('模型正文格式失败，不重试: ' + record['category'])
        return record

    common_by_case = {cid: shared[cid] for cid in shared}

    def run_condition(cid, arm_id, case, common):
        local = folder / '条件运行' / (cid + '_' + arm_id)
        local.mkdir(parents=True)
        budget = core.BranchCallBudget()
        calls, final, validation, stop, fatal = [], None, None, None, False
        extra, pre_handoff_check = {}, None

        def local_invoke(context, images, role, phase, dispatch_id=None):
            if len(calls) >= settings['condition_call_limits'][arm_id]:
                raise ValueError('已达当前臂下单点位调用上限')
            label = str(len(calls) + 1).zfill(2) + '_' + phase
            record = invoke(local, label, context, images, role, phase,
                            dispatch_id=dispatch_id, budget=budget)
            calls.append(record)
            return record

        try:
            if arm_id == 'C2_minus_gate':
                w = core.CorrectedWorkflow(package, cid, 'roles')
            else:
                w = ablate.ArmWorkflow(package, cid, arm_id)
            context = w.planning_context()
            context['common_observation'] = common_context_for_arm(common, arm_id)
            context['instruction'] += coordinator_instruction_append(arm_id)
            initial = local_invoke(context, w.service.cases[cid]['images'],
                                   'review_coordinator', 'initial_review')
            w.set_plan(initial['parsed'], origin='model_coordinator')
            while w.next_batch() and len(w.dispatches) < 4:
                dispatch = w.prepare_dispatch(w.next_batch())
                did = dispatch['dispatch_id']
                dispatch['context']['common_observation'] = common_context_for_arm(common, arm_id)
                dispatch['context']['instruction'] += review_instruction_append(arm_id)
                w.dispatches[did]['context_sha256'] = core.digest_object(dispatch['context'])
                answer = local_invoke(dispatch['context'], dispatch['images'],
                                      w.dispatches[did]['role'], 'verification', dispatch_id=did)
                w.confirm_delivery(did, request_file=answer['request_file'],
                                   response_file=answer['response_file'])
                for review in answer['parsed'].get('reviews', []):
                    if (isinstance(review, dict) and isinstance(review.get('task_id'), str) and
                            review['task_id'] in w.tasks and review.get('action') == 'retain'):
                        field = w.tasks[review['task_id']]['spec']['field']
                        if field not in common_context_for_arm(common, arm_id)['claim_refs']:
                            raise ValueError('retain无共同来源字段: ' + field)
                        if review.get('state') != common_context_for_arm(common, arm_id)['claim_refs'][field]['literal_value']:
                            raise ValueError('retain改变源状态，不代改动作')
                w.accept_reviews(did)
            ledger = w.handoff_ledger()
            if arm_id == 'C2_minus_gate':
                pre_handoff_check = {
                    'check_version': 'removed-by-arm',
                    'arm_id': arm_id,
                    'removed_by_arm': True,
                    'passed': None,
                    'input_states_consistent': None,
                    'semantic_correctness': None,
                    'model_answer_generated': False,
                }
            else:
                check_info = ablate.precheck_for_arm(arm_id, ledger)
                pre_handoff_check = dict(check_info or {}, passed=True)
            handoff_context = {
                'case_id': cid,
                'version': core.VERSION,
                'historical_rule': rule_card,
                'field_states': ledger['field_states'],
                'task_ids': list(w.tasks),
                'unresolved_task_ids': [i['task_id'] for i in ledger['unresolved_items'] if i.get('task_id')],
                'review_records': w.reviews,
                'instruction': HANDOFF_INSTRUCTION,
            }
            final = local_invoke(handoff_context, w.service.cases[cid]['images'],
                                 'handoff_summarizer', 'handoff')
            validation = ablate.evaluate_handoff_arm(arm_id, final['raw'], final['finish_reason'],
                                                     handoff_context, ledger)
            extra.update(events=w.events, reviews=w.reviews, task_ledger=ledger,
                         pre_handoff_check=pre_handoff_check, task_ids=list(w.tasks))
            stop = ('完成调用；结构/轨迹可核对，内容待独立评价'
                    if not validation['hard_issues'] else '交接有硬错误，原话保留')
        except core.FatalResponseError as exc:
            stop = str(exc)
            fatal = True
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            stop = '当前条件停止，不重试: ' + str(exc)
        row = {
            'case_id': cid,
            'condition': arm_id,
            'arm_id': arm_id,
            'arm_label': ARM_LABEL[arm_id],
            'calls_used': len(calls),
            'budget_attempts': dict(budget.attempts),
            'stop_reason': stop,
            'stop_category': ablate.classify_stop(stop, fatal),
            'fatal': fatal,
            'final_raw': final['raw'] if final else None,
            'validation': validation,
            'final_used_for_scoring': bool(final and validation and validation.get('structure_valid')),
            'semantic_score': None,
            'complete_handoff_pass': None,
            **extra,
        }
        save(local / '条件汇总.json', row)
        return row

    completed = set()
    for case in package['cases']:
        cid = case['id']
        common = common_by_case[cid]
        for arm_id, _label in ARMS:
            if (cid, arm_id) in completed:
                continue
            local_condition = folder / '条件运行' / (cid + '_' + arm_id)
            local_row = local_condition / '条件汇总.json'
            if local_row.exists():
                row = base.read(local_row)
                summary['runs'].append(row)
                completed.add((cid, arm_id))
                journal(force=True)
                continue
            if local_condition.exists():
                raise FileExistsError('条件目录已存在但没有条件汇总，不覆盖: ' + str(local_condition))
            row = run_condition(cid, arm_id, case, common)
            summary['runs'].append(row)
            completed.add((cid, arm_id))
            if row['fatal']:
                summary['fatal'] = True
            journal(force=True)
            if row['fatal']:
                print(json.dumps({'stopped': True, 'fatal': True, 'case': cid,
                                  'arm': arm_id, 'calls': len(summary['calls']),
                                  'reason': row['stop_reason']}, ensure_ascii=False), flush=True)
                return
    summary['script_completed'] = True
    journal(force=True)
    print(json.dumps({'completed': True, 'calls': len(summary['calls']),
                      'runs': len(summary['runs']), 'shared_reused': len(summary['shared_observations'])},
                     ensure_ascii=False), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prepare', action='store_true')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--run', action='store_true')
    args = ap.parse_args()
    if args.prepare:
        prepare()
    elif args.check:
        settings = check()
        print(json.dumps({'checked': True, 'new_API_calls': 0,
                          'arms': list(ARM_IDS), 'cases': settings['sample_n']},
                         ensure_ascii=False))
    elif args.run:
        run_ablation()
    else:
        ap.error('请指定 --prepare、--check 或 --run 之一')


if __name__ == '__main__':
    main()