"""Sufficiency v0.2 网络恢复02：只补网络恢复01未完成的 11 个点位。

保留首轮预登记、网络恢复01的 50 点记录和失败记录不动；本文件复用相同提示词、
Schema、样本、判据、模型与预算，只把运行范围缩到 11 个未完成点位：
N092（余额中断）以及 N093、N094、N095、N096、N097、N104、N106、N114、N118、N119。
传输仍为 curl.exe 单次硬超时 120 秒、无自动重试；余额不足等传输/鉴权错误停止整轮。"""
import argparse
import subprocess
import tempfile
import time
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

import 巡检修正版_v0_3 as core
import 巡检条款协作开发运行 as old
import 巡检机制消融控制_v0_1 as ablate
import 巡检改进版控制_v0_2 as imp
import 扩样机制消融三臂运行器_20261229_恢复01 as v01_runner

base = old.base
ROOT = base.PROJECT
PREP = ROOT / '实验/Q1候选普查_20261202/扩展准备_20261221'
SAMPLE_FILE = PREP / '评分主集_60_20261221_冻结.json'
SOURCE_PACKAGE = old.STAGE / '仅原图与规则.json'
BASELINE_STAGE = ROOT / '实验/Q1候选普查_20261202/扩样主实验_v04_20261222/运行结果_恢复04'
BASELINE_SUMMARY = BASELINE_STAGE / '运行汇总.json'
PROMPT_SNAPSHOT = ROOT / '论文/改进版两版本提示词与Schema冻结_20261229.json'
EXPECTED_RETURNED = 'deepseek-v4-1-flash-261017'
RUNNER_VERSION = 'improved-versions-runner-v0.2-sufficiency-network02-20261229'
OWN_CODE = Path(__file__)
TARGET_CASE_IDS = ['N092', 'N093', 'N094', 'N095', 'N096', 'N097',
                   'N104', 'N106', 'N114', 'N118', 'N119']
RESUME_FROM = '实验/Q1候选普查_20261202/改进版Sufficiency提示隔离_v0_2_网络恢复01_20261229'

EXPERIMENTS = {
    'sufficiency': {
        'arm_id': imp.SUFF_ARM,
        'label': imp.SUFF_LABEL,
        'registration_id': 'improved-sufficiency-isolation-v0.2-network02-20261229',
        'stage': ROOT / '实验/Q1候选普查_20261202/改进版Sufficiency提示隔离_v0_2_网络恢复02_20261229',
        'prereg': ROOT / '论文/改进版Sufficiency提示隔离预登记_v0_2_网络恢复02_20261229_冻结.json',
        'max_condition_calls': 6,
        'max_total_calls': 66,
        'estimated_calls': 44,
    },
}

HANDOFF_INSTRUCTION = v01_runner.HANDOFF_INSTRUCTION


def curl_api_request(url, key, payload=None, timeout=120):
    """单次 curl 传输：密钥经 stdin 配置传入，不落盘、不进命令行；无重试。"""
    start = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix='inspection_curl_') as tmp:
        folder = Path(tmp)
        body = folder / 'payload.json'
        output = folder / 'body.txt'
        headers = folder / 'headers.txt'
        if payload is not None:
            body.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        escaped = key.replace('\\', '\\\\').replace('"', '\\"')
        config = 'header = "Authorization: Bearer ' + escaped + '"\n'
        command = [
            'curl.exe', '--config', '-', '--request', 'POST', '--url', url,
            '--data-binary', '@' + str(body),
            '--header', 'Content-Type: application/json',
            '--dump-header', str(headers), '--output', str(output),
            '--write-out', '%{http_code}', '--connect-timeout', '15',
            '--max-time', str(timeout), '--silent', '--show-error',
        ]
        try:
            result = subprocess.run(command, input=config, text=True, capture_output=True,
                                    timeout=timeout + 15, encoding='utf-8', errors='replace')
        except subprocess.TimeoutExpired:
            return {'status': None, 'seconds': round(time.perf_counter() - start, 3),
                    'response_text': '', 'response_headers': {},
                    'transport_ok': False, 'transport_client': 'curl.exe',
                    'error': 'curl subprocess timeout', 'billing_status': 'unknown; no automatic retry'}
        code = result.stdout.strip()
        status = int(code) if code.isdigit() else None
        text = output.read_text(encoding='utf-8', errors='replace') if output.exists() else ''
        trace = {}
        if headers.exists():
            for line in headers.read_text(encoding='utf-8', errors='replace').splitlines():
                if ':' in line:
                    name, value = line.split(':', 1)
                    if name.strip().lower() in ('x-request-id', 'request-id', 'date'):
                        trace[name.strip().lower()] = value.strip()
        ok = result.returncode == 0 and status is not None and 200 <= status < 300
        record = {'status': status, 'seconds': round(time.perf_counter() - start, 3),
                  'response_text': text, 'response_headers': trace,
                  'transport_ok': ok, 'transport_client': 'curl.exe',
                  'transport_exit_code': result.returncode}
        if not ok:
            record['error'] = (result.stderr or ('HTTP ' + str(status)))[:500]
            record['billing_status'] = 'unknown; no automatic retry'
        return record


def save(path, obj):
    with Path(path).open('x', encoding='utf-8') as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write('\n')


def hashes():
    mods = (imp, ablate, core, core.legacy, core.legacy.evidence, core.legacy.evidence.shared,
            old, base, v01_runner)
    result = {base.rel(Path(m.__file__)): base.sha(Path(m.__file__)) for m in mods}
    result[base.rel(OWN_CODE)] = base.sha(OWN_CODE)
    return result


def experiment(exp_key):
    if exp_key not in EXPERIMENTS:
        raise ValueError('未知实验: ' + str(exp_key))
    return EXPERIMENTS[exp_key]


def verify_references(prereg, exp_key):
    pairs = {
        'sample_file_sha256': SAMPLE_FILE,
        'baseline_summary_sha256': BASELINE_SUMMARY,
        'source_package_sha256': SOURCE_PACKAGE,
        'prompt_snapshot_sha256': PROMPT_SNAPSHOT,
    }
    for key, path in pairs.items():
        if prereg.get(key) != base.sha(path):
            raise ValueError('预登记引用文件摘要变化: ' + key)


def prereg_data(exp_key):
    exp = experiment(exp_key)
    prereg = base.read(exp['prereg'])
    if prereg.get('status') != 'frozen' or prereg.get('registration_id') != exp['registration_id']:
        raise ValueError('预登记不是已冻结的目标版本: ' + exp['registration_id'])
    verify_references(prereg, exp_key)
    return prereg


def build_package():
    return v01_runner.build_package()


def load_shared_observations(package):
    return v01_runner.load_shared_observations(package)


def prepare(exp_key):
    exp = experiment(exp_key)
    if exp['stage'].exists():
        raise FileExistsError('本版运行目录已存在，不覆盖: ' + str(exp['stage']))
    prereg = prereg_data(exp_key)
    package = build_package()
    _baseline_summary, shared = load_shared_observations(package)
    exp['stage'].mkdir(parents=True)
    save(exp['stage'] / '输入包_仅原图与规则.json', package)
    settings = {
        'runner_version': RUNNER_VERSION,
        'experiment_id': exp_key,
        'created_utc': datetime.now(timezone.utc).isoformat(),
        'prereg_path': base.rel(exp['prereg']),
        'prereg_sha256': base.sha(exp['prereg']),
        'scope': 'Sufficiency v0.2 网络恢复02：仅补网络恢复01未完成的11个点位（N092及10个未运行点）；保留既有50点记录与首轮预登记不动；复用60份冻结共享观察；不新增共享观察、C0或C1调用',
        'resume_from_stage': RESUME_FROM,
        'target_case_ids': TARGET_CASE_IDS,
        'n_target_cases': len(TARGET_CASE_IDS),
        'arms': [{'id': exp['arm_id'], 'label': exp['label']}],
        'order': [[exp['arm_id'], exp['label']]],
        'sample_n': 60,
        'model_requested': base.DEFAULT_MODEL,
        'expected_returned_model': EXPECTED_RETURNED,
        'temperature': 0,
        'thinking': {'type': 'disabled'},
        'max_tokens_each_call': core.POLICY['output_token_limit_each_call'],
        'max_total_new_calls': exp['max_total_calls'],
        'shared_observation_calls': 0,
        'reused_shared_observations': 60,
        'condition_call_limits': {exp['arm_id']: exp['max_condition_calls']},
        'input_package_sha256': base.sha(exp['stage'] / '输入包_仅原图与规则.json'),
        'sample_file_sha256': base.sha(SAMPLE_FILE),
        'baseline_summary_sha256': base.sha(BASELINE_SUMMARY),
        'source_package_sha256': base.sha(SOURCE_PACKAGE),
        'prompt_snapshot_sha256': base.sha(PROMPT_SNAPSHOT),
        'code_sha256': hashes(),
        'prices_sha256': base.sha(base.PRICES),
        'human_reference_in_model_input': False,
        'automatic_retries': 0,
        'error_policy': '传输、鉴权或返回模型变化停止当前实验；模型正文格式/协议失败停止当前点位当前版本；均不重试',
        'actual_charge': None,
        'semantic_score': None,
    }
    save(exp['stage'] / '事前设置.json', settings)
    print(json.dumps({
        'prepared': True, 'experiment': exp_key, 'new_API_calls': 0, 'cases': len(TARGET_CASE_IDS),
        'arm': exp['arm_id'], 'max_future_calls': exp['max_total_calls'],
        'shared_observations_reused': len(shared),
    }, ensure_ascii=False))


def check(exp_key):
    exp = experiment(exp_key)
    settings = base.read(exp['stage'] / '事前设置.json')
    for relative, checksum in settings['code_sha256'].items():
        if base.sha(ROOT / relative) != checksum:
            raise ValueError('代码变化，不沿用本版: ' + relative)
    if settings['prereg_sha256'] != base.sha(exp['prereg']):
        raise ValueError('预登记文件变化')
    if settings['input_package_sha256'] != base.sha(exp['stage'] / '输入包_仅原图与规则.json'):
        raise ValueError('输入包变化')
    if settings['prices_sha256'] != base.sha(base.PRICES):
        raise ValueError('费率文件变化')
    if settings['sample_file_sha256'] != base.sha(SAMPLE_FILE):
        raise ValueError('冻结样本变化')
    if settings['baseline_summary_sha256'] != base.sha(BASELINE_SUMMARY):
        raise ValueError('基线共享观察汇总变化')
    if settings['source_package_sha256'] != base.sha(SOURCE_PACKAGE):
        raise ValueError('原图与规则包变化')
    if settings['prompt_snapshot_sha256'] != base.sha(PROMPT_SNAPSHOT):
        raise ValueError('提示词与Schema快照变化')
    prereg_data(exp_key)
    if build_package() != base.read(exp['stage'] / '输入包_仅原图与规则.json'):
        raise ValueError('输入包无法从冻结来源重现')
    _summary, shared = load_shared_observations(base.read(exp['stage'] / '输入包_仅原图与规则.json'))
    if len(shared) != settings['reused_shared_observations']:
        raise ValueError('共享观察数量不一致')
    return settings


def run_experiment(exp_key):
    exp = experiment(exp_key)
    settings = check(exp_key)
    folder = exp['stage'] / '运行结果'
    if folder.exists():
        raise FileExistsError('本版运行结果目录已存在，不覆盖: ' + str(folder))
    package = base.read(exp['stage'] / '输入包_仅原图与规则.json')
    baseline_summary, shared = load_shared_observations(package)
    target_ids = settings.get('target_case_ids')
    if target_ids != TARGET_CASE_IDS:
        raise ValueError('目标点位清单与预登记常数不一致')
    by_case_id = {c['id']: c for c in package['cases']}
    missing = [cid for cid in target_ids if cid not in by_case_id]
    if missing:
        raise ValueError('目标点位不在冻结样本中: ' + str(missing))
    package['cases'] = [by_case_id[cid] for cid in target_ids]
    folder.mkdir(parents=True)
    for name in ('事前设置.json', '输入包_仅原图与规则.json'):
        (folder / name).write_bytes((exp['stage'] / name).read_bytes())
    summary = {
        'runner_version': settings['runner_version'],
        'experiment_id': exp_key,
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
        'target_case_ids': list(TARGET_CASE_IDS),
        'resume_from_stage': RESUME_FROM,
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
            raise ValueError('已达本版合计调用上限%d次新请求，停止且不重置预算' % settings['max_total_new_calls'])
        payload, metadata = core.prepare_request(
            context, images, role,
            {'model_requested': settings['model_requested'],
             'expected_returned_model': settings['expected_returned_model']},
            source_kinds=['public_original', 'registered_criterion', 'real_model_call'],
            phase=phase, dispatch_id=dispatch_id)
        metadata['system_prompt'] = payload['messages'][0]['content']
        try:
            record = core.safe_invoke(local, label, payload, metadata,
                                      lambda body: curl_api_request(base.ENDPOINT, key, body, timeout=120),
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

    def run_sufficiency(cid, case, common, local, budget, calls, settings, local_invoke):
        extra, final, validation, stop, fatal = {}, None, None, None, False
        pre_handoff_check = None
        try:
            common_ctx = v01_runner.common_context_for_arm(common, 'C2_sufficiency')
            w = imp.SufficiencyIsolatedWorkflow(package, cid)
            context = w.planning_context()
            context['common_observation'] = deepcopy(common_ctx)
            initial = local_invoke(context, w.service.cases[cid]['images'],
                                   'review_coordinator', 'initial_review')
            w.set_plan(initial['parsed'], origin='model_coordinator')
            while w.next_batch() and len(w.dispatches) < 4:
                dispatch = w.prepare_dispatch(w.next_batch())
                did = dispatch['dispatch_id']
                dispatch['context']['common_observation'] = deepcopy(common_ctx)
                dispatch['context_sha256'] = core.digest_object(dispatch['context'])
                w.dispatches[did]['context_sha256'] = dispatch['context_sha256']
                answer = local_invoke(dispatch['context'], dispatch['images'],
                                      w.dispatches[did]['role'], 'verification', dispatch_id=did)
                w.confirm_delivery(did, request_file=answer['request_file'],
                                   response_file=answer['response_file'])
                for review in answer['parsed'].get('reviews', []):
                    if (isinstance(review, dict) and isinstance(review.get('task_id'), str) and
                            review['task_id'] in w.tasks and review.get('action') == 'retain'):
                        field = w.tasks[review['task_id']]['spec']['field']
                        if field not in common_ctx['claim_refs']:
                            raise ValueError('retain无共同来源字段: ' + field)
                        if review.get('state') != common_ctx['claim_refs'][field]['literal_value']:
                            raise ValueError('retain改变源状态，不代改动作')
                w.accept_reviews(did)
            ledger = w.handoff_ledger()
            check_info = ablate.precheck_for_arm('C2_sufficiency', ledger)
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
            validation = ablate.evaluate_handoff_arm('C2_sufficiency', final['raw'],
                                                     final['finish_reason'], handoff_context, ledger)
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
            'condition': imp.SUFF_ARM,
            'arm_id': imp.SUFF_ARM,
            'arm_label': imp.SUFF_LABEL,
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
        return row

    def run_c2_v02(cid, case, common, local, budget, calls, settings, local_invoke):
        extra, final, validation, stop, fatal = {}, None, None, None, False
        route = None
        initial, verify_ans = None, None
        try:
            common_ctx = imp.common_context_v02(common)
            initial_ctx = imp.initial_context_v02(cid, rule_card, common_ctx)
            initial = local_invoke(initial_ctx, case['images'],
                                   'selective_triage_reviewer', 'initial_review')
            initial_val = imp.evaluate_v02_handoff(initial['raw'], initial['finish_reason'])
            extra['initial_raw'] = initial['raw']
            extra['initial_validation'] = initial_val
            validation = initial_val
            if not initial_val['structure_valid']:
                route = 'stopped_initial'
                stop = '当前条件停止，不重试: ' + '; '.join(initial_val['hard_issues'])
            elif not initial_val['gate_consistent']:
                route = 'stopped_gate'
                raise ValueError('交接前停止：筛查结论与已声明前提矛盾；保留原话，须另行明确核验，不自动改答案')
            else:
                initial_obj = core.strict_loads(initial['raw'])
                fields_to_verify = imp.needs_verification_fields(initial_obj['field_states'])
                extra['initial_field_states'] = deepcopy(initial_obj['field_states'])
                extra['escalated_fields'] = list(fields_to_verify)
                if not fields_to_verify:
                    route = 'direct'
                    final = initial
                    validation = initial_val
                    ledger = imp.ledger_from_initial(initial_obj)
                    extra['task_ledger'] = ledger
                    stop = ('完成调用；结构/轨迹可核对，内容待独立评价'
                            if not validation['hard_issues'] else '交接有硬错误，原话保留')
                else:
                    verify_ctx = imp.verification_context_v02(cid, rule_card, common_ctx, fields_to_verify)
                    verify_ans = local_invoke(verify_ctx, case['images'], 'evidence_verifier', 'verification')
                    extra['verification_raw'] = verify_ans['raw']
                    verify_val = imp.validate_v02_verification(
                        verify_ans['raw'], verify_ans['finish_reason'], fields_to_verify, case['images'])
                    extra['verification_validation'] = verify_val
                    if not verify_val['protocol_valid']:
                        route = 'stopped_verification'
                        final = None
                        validation = None
                        stop = '当前条件停止，不重试: 核验结果协议失败: ' + '; '.join(verify_val['issues'])
                    else:
                        verify_obj = verify_val['parsed']
                        extra['verification_reviews'] = deepcopy(verify_obj['reviews'])
                        ledger = imp.update_ledger_after_verification(
                            imp.ledger_from_initial(initial_obj), verify_obj, fields_to_verify)
                        extra['task_ledger'] = ledger
                        final_ctx = imp.final_context_v02(
                            cid, rule_card, ledger, verification_reviews=verify_obj['reviews'])
                        final = local_invoke(final_ctx, case['images'], 'handoff_summarizer', 'handoff')
                        validation = imp.evaluate_v02_handoff(
                            final['raw'], final['finish_reason'],
                            expected_states=ledger['field_states'],
                            required_unresolved_items=ledger['required_unresolved_items'])
                        route = 'escalated'
                        stop = ('完成调用；结构/轨迹可核对，内容待独立评价'
                                if not validation['hard_issues'] else '交接有硬错误，原话保留')
        except core.FatalResponseError as exc:
            stop = str(exc)
            fatal = True
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            stop = '当前条件停止，不重试: ' + str(exc)
        row = {
            'case_id': cid,
            'condition': imp.C2V02_ARM,
            'arm_id': imp.C2V02_ARM,
            'arm_label': imp.C2V02_LABEL,
            'route': route,
            'calls_used': len(calls),
            'budget_attempts': dict(budget.attempts),
            'stop_reason': stop,
            'stop_category': ablate.classify_stop(stop, fatal),
            'fatal': fatal,
            'initial_raw': initial['raw'] if initial else None,
            'verification_raw': verify_ans['raw'] if verify_ans else None,
            'final_raw': final['raw'] if final else None,
            'validation': validation,
            'final_used_for_scoring': bool(final and validation and validation.get('structure_valid')),
            'strict_clean': bool(final and validation and validation.get('structure_valid')
                                 and validation.get('trace_consistent')),
            'semantic_score': None,
            'complete_handoff_pass': None,
            **extra,
        }
        return row

    shared_dict = {cid: shared[cid] for cid in shared}
    for case in package['cases']:
        cid = case['id']
        common = shared_dict[cid]
        arm_id = exp['arm_id']
        local = folder / '条件运行' / (cid + '_' + arm_id)
        local.mkdir(parents=True)
        budget = core.BranchCallBudget()
        calls = []

        def local_invoke(context, images, role, phase, dispatch_id=None):
            if len(calls) >= settings['condition_call_limits'][arm_id]:
                raise ValueError('已达当前版本下单点位调用上限')
            label = str(len(calls) + 1).zfill(2) + '_' + phase
            record = invoke(local, label, context, images, role, phase,
                            dispatch_id=dispatch_id, budget=budget)
            calls.append(record)
            return record

        if exp_key == 'sufficiency':
            row = run_sufficiency(cid, case, common, local, budget, calls, settings, local_invoke)
        else:
            row = run_c2_v02(cid, case, common, local, budget, calls, settings, local_invoke)
        save(local / '条件汇总.json', row)
        summary['runs'].append(row)
        if row.get('fatal'):
            summary['fatal'] = True
        journal(force=True)
        if row.get('fatal'):
            print(json.dumps({'stopped': True, 'fatal': True, 'case': cid,
                              'arm': arm_id, 'calls': len(summary['calls']),
                              'reason': row['stop_reason']}, ensure_ascii=False), flush=True)
            return
    summary['script_completed'] = True
    journal(force=True)
    print(json.dumps({'completed': True, 'experiment': exp_key, 'calls': len(summary['calls']),
                      'runs': len(summary['runs']), 'shared_reused': len(summary['shared_observations'])},
                     ensure_ascii=False), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--experiment', choices=sorted(EXPERIMENTS), required=True)
    ap.add_argument('--prepare', action='store_true')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--run', action='store_true')
    args = ap.parse_args()
    if args.prepare:
        prepare(args.experiment)
    elif args.check:
        settings = check(args.experiment)
        print(json.dumps({'checked': True, 'experiment': args.experiment, 'new_API_calls': 0,
                          'arm': settings['arms'][0]['id'], 'cases': settings['sample_n']},
                         ensure_ascii=False))
    elif args.run:
        run_experiment(args.experiment)
    else:
        ap.error('请指定 --prepare、--check 或 --run 之一')


if __name__ == '__main__':
    main()