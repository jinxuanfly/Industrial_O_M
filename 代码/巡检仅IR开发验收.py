"""已见三例的新仅IR初稿验收：每例一次，最多3次，无自动重试。"""
import argparse
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
import 巡检正式分阶段取证适配 as adapter

base = adapter.base
STAGE = adapter.STAGE / '仅IR开发验收'
MANIFEST = adapter.STAGE / '开发离线准备/样本清单.json'
LOCK = STAGE / '开发设置冻结.json'
VERSION = 'IR-only-development-validation-0.1'
CASES = ['C01', 'R03', 'C03']


def hashes():
    return {**adapter.hashes(), base.rel(Path(__file__)): base.sha(Path(__file__))}


def cases():
    adapter.check_lock()
    obj = base.read(MANIFEST)
    if obj['cohort'] != 'development' or [x['id'] for x in obj['cases']] != CASES:
        raise ValueError('仅接受预先登记的三例已见开发点')
    return obj['cases']


def offline_check():
    result = []
    for case in cases():
        _, q = adapter.request_for(case, 'I')
        source = MANIFEST.parent / case['id'] / 'I_未发送请求.json'
        if q != base.read(source) or q['actual_scope']['input_modalities'] != ['IR']:
            raise ValueError('请求与冻结预览不同或含非IR模态')
        result.append({'case_id': case['id'], 'image_ids': [x['image_id'] for x in q['images']],
                       'preview_file': base.rel(source), 'preview_sha256': base.sha(source),
                       'serialized_request_sha256': q['serialized_request_sha256']})
    return {'API_calls': 0, 'new_model_answers': 0, 'requests': result,
            'human_reference_included': False, 'formal_candidates_used': False}


def freeze():
    checked = offline_check()
    adapter.save(STAGE / '运行前检查.json', checked)
    # 保留旧的实际输出来源摘要；不读取参考表。
    previous = base.read(adapter.layered.STAGE / '边界开发验收/本地核查/真实运行核查.json')
    adapter.save(STAGE / '旧结果保护.json', {'API_calls': 0, 'raw_files': previous['raw_files']})
    adapter.save(LOCK, {'created_utc': datetime.now(timezone.utc).isoformat(), 'version': VERSION,
        'code_sha256': hashes(), 'manifest_sha256': base.sha(MANIFEST),
        'adapter_lock_sha256': base.sha(adapter.LOCK), 'prices_sha256': base.sha(base.PRICES),
        'cases': CASES, 'model_requested': base.DEFAULT_MODEL, 'endpoint': base.ENDPOINT, 'max_calls': 3, 'max_calls_per_case': 1,
        'max_tokens': adapter.LIMIT, 'automatic_retries': 0,
        'human_reference_in_input': False, 'formal_candidates_used': False,
        'purpose': '验收新IR-only初稿实际请求、结构与追溯；不是多智能体比较或独立正确率',
        'semantic_scoring': 'pending；作者回图核查与独立评分分开',
        'planning_cost': {'assumed_input_tokens_per_call': 20000, 'maximum_output_tokens': 5400,
                         'historical_page_units_off_peak_to_peak': [0.10287, 0.20574],
                         'hard_charge_cap': False, 'actual_charge': None}})
    print('已冻结三例仅IR初稿验收，最多3次调用。')


def check_lock():
    lock = base.read(LOCK)
    if (lock['code_sha256'] != hashes() or lock['manifest_sha256'] != base.sha(MANIFEST)
            or lock['adapter_lock_sha256'] != base.sha(adapter.LOCK)
            or lock['prices_sha256'] != base.sha(base.PRICES)):
        raise ValueError('冻结依赖变化，停止')
    adapter.check_lock()
    return lock


def save_run(folder, state):
    answers = state['results']
    keys = ['prompt_tokens', 'completion_tokens', 'total_tokens']
    complete_usage = bool(answers) and all(type((a.get('usage') or {}).get(k)) is int for a in answers for k in keys)
    state['actual_attempts'] = len(answers)
    state['usage_complete'] = complete_usage
    state['usage'] = {k: sum(a['usage'][k] for a in answers) if complete_usage else None for k in keys}
    state['total_api_seconds'] = round(sum(a['transport']['seconds'] for a in answers), 3)
    state['cost'] = base.cost(state['usage'], state['prices'])
    base.save(folder / '运行汇总.json', state)


def run():
    lock = check_lock(); source_cases = cases()
    runs = STAGE / '运行结果'
    if runs.exists() and any(runs.iterdir()):
        raise FileExistsError('已有本冻结设置的运行，不重复生成')
    key = base.get_key()
    folder = runs / datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S_%f')
    folder.mkdir(parents=True, exist_ok=False)
    for p in lock['code_sha256']:
        file = base.record_path(p); (folder / file.name).write_bytes(file.read_bytes())
    for p, name in [(LOCK, '设置冻结快照.json'), (adapter.LOCK, '取证适配冻结快照.json'), (MANIFEST, '开发样本清单快照.json')]:
        (folder / name).write_bytes(p.read_bytes())
    state = {'version': VERSION, 'created_utc': datetime.now(timezone.utc).isoformat(),
             'development_only': True, 'cases': CASES, 'max_attempts': 3,
             'lock_sha256': base.sha(LOCK), 'prices': base.read(base.PRICES),
             'results': [], 'complete': False, 'human_reference_in_input': False,
             'formal_candidates_used': False, 'independent_semantic_scores': None}
    save_run(folder, state)
    for case in source_cases:
        payload, q = adapter.request_for(case, 'I')
        request = dict(q)
        request.pop('request_sent'); request.pop('API_calls')
        request.update({'dispatch': 'one_attempt_scheduled', 'delivery_state_in_transport_record': True,
                        'offline_preview_file': base.rel(MANIFEST.parent / case['id'] / 'I_未发送请求.json')})
        adapter.save(folder / (case['id'] + '_请求.json'), request)
        transport = base.api_request(base.ENDPOINT, key, payload)
        adapter.save(folder / (case['id'] + '_接口原始响应.json'), transport)
        answer = {'case_id': case['id'], 'transport': transport, 'parsed': None,
                  'program_validation': None, 'semantic_score': None, 'scope': q['actual_scope']}
        if transport['transport_ok']:
            try:
                response = adapter.grid.diagnosis.audit.parse_json(transport['response_text'])
                choice = response['choices'][0]; raw = choice['message']['content']
                answer.update({'returned_model': response.get('model'), 'response_id': response.get('id'),
                    'system_fingerprint': response.get('system_fingerprint'), 'usage': response.get('usage'),
                    'raw': raw, 'finish_reason': choice.get('finish_reason')})
                obj = adapter.grid.diagnosis.audit.parse_json(raw); answer['parsed'] = obj
                answer['program_validation'] = adapter.validate_initial(obj, case)
                if choice.get('finish_reason') != 'stop':
                    answer['parse_error'] = '非正常结束，原样保留，不补全'
            except (ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
                answer['parse_error'] = type(exc).__name__ + ': ' + str(exc)
        answer['initial_structure_eligible'] = bool(transport['transport_ok'] and not answer.get('parse_error')
                and (answer['program_validation'] or {}).get('structure_valid'))
        answer['cost'] = base.cost(answer.get('usage') or {}, state['prices'])
        adapter.save(folder / (case['id'] + '_回答.json'), answer)
        state['results'].append(answer); save_run(folder, state)
        print(json.dumps({'case': case['id'], 'HTTP': transport['status'],
                          'structure_eligible': answer['initial_structure_eligible'],
                          'parse_error': answer.get('parse_error'), 'seconds': transport['seconds']}, ensure_ascii=False), flush=True)
        if not transport['transport_ok']:
            state['stop_reason'] = '接口失败，保留并停止，不重试'; save_run(folder, state); return
    state['complete'] = True; save_run(folder, state); print('保存位置:', folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__); mode = parser.add_mutually_exclusive_group(required=True)
    for name in ('freeze', 'check', 'run'): mode.add_argument('--' + name, action='store_true')
    args = parser.parse_args()
    if args.freeze: freeze()
    elif args.check: check_lock(); print(json.dumps(offline_check(), ensure_ascii=False))
    else: run()


if __name__ == '__main__': main()
