"""R03/C03已见开发点：复用冻结的分层流程，最多12次真实调用，不重试。"""
import argparse
import json
from pathlib import Path
from datetime import datetime, timezone, timedelta
import 巡检分层交接验收 as runner

base = runner.base
STAGE = runner.STAGE / '边界开发验收'
LOCK = STAGE / '开发设置冻结.json'
VERSION = 'layered-boundary-development-v0.1'
PLAN = [('R03', 'fixed'), ('R03', 'roles'), ('C03', 'roles'), ('C03', 'fixed')]


def code_hashes():
    return {**runner.code_hashes(), base.rel(Path(__file__)): base.sha(Path(__file__))}


def check_lock():
    runner.check_lock()
    obj = base.read(LOCK)
    if (obj['code_sha256'] != code_hashes()
            or obj['contract_sha256'] != base.sha(runner.protocol.CONTRACT_PATH)
            or obj['package_sha256'] != base.sha(runner.legacy.evidence.PACKAGE)
            or obj['prices_sha256'] != base.sha(base.PRICES)
            or obj['parent_lock_sha256'] != base.sha(runner.LOCK)
            or obj['branch_plan'] != [list(x) for x in PLAN]):
        raise ValueError('冻结设置或依赖变化，停止；不静默更新')
    return obj


def offline_check():
    runner.check_lock()
    service = runner.legacy.check_sources()
    rows = []
    for cid in ('R03', 'C03'):
        a = runner.LayeredEvidence(cid, 'fixed', STAGE / '本地核查')
        b = runner.LayeredEvidence(cid, 'roles', STAGE / '本地核查')
        if a.model_data() != b.model_data():
            raise ValueError('起始记录或共同主张目录不同')
        ids = [x['image_id'] for x in a.catalog()['images']]
        if len(ids) != 8:
            raise ValueError('原图/裁片目录变化')
        for store in (a, b):
            store.fetch({'image_ids': ids, 'record_ids': [], 'crop': None},
                        'offline_permission_check', '本地同权限核对，不是模型自主查询')
        _, qa = runner.request_payload(a, runner.protocol.FINAL_SCHEMA, [], runner.LIMITS[-1], 'offline_check')
        _, qb = runner.request_payload(b, runner.protocol.FINAL_SCHEMA, [], runner.LIMITS[-1], 'offline_check')
        if qa != qb:
            raise ValueError('同状态同角色下请求不同')
        rows.append({'case_id': cid, 'same_start_and_tools': True,
                     'same_payload_given_same_evidence_and_role': True,
                     'images_per_case': len(ids),
                     'required_claims': [c for c in runner.protocol.claim_catalog(a) if c['required_disposition']]})
    return {'API_calls': 0, 'new_model_answers': 0, 'cases': rows,
            'source_cases': list(service.cases), 'formal_candidates_used': False,
            'human_reference_or_supplement_answers_loaded': False,
            'parent_runtime_unchanged': True, 'same_rule_and_final_schema_as_C01': True}


def freeze():
    check = offline_check()
    base.save(STAGE / '本地接入检查.json', check, exclusive=True)
    prior = base.read(runner.STAGE / '本地核查/真实运行核查.json')
    for record in prior['raw_files']:
        if base.sha(base.record_path(record['path'])) != record['sha256']:
            raise ValueError('前轮原始运行变化')
    base.save(STAGE / '运行前来源核查.json', {
        'checked_utc': datetime.now(timezone.utc).isoformat(), 'API_calls': 0,
        'old_raw_files': prior['raw_files'], 'old_raw_files_unchanged': True,
        'human_reference_or_supplement_answers_loaded': False}, exclusive=True)
    base.save(LOCK, {
        'created_utc': datetime.now(timezone.utc).isoformat(), 'version': VERSION,
        'code_sha256': code_hashes(), 'parent_lock_sha256': base.sha(runner.LOCK),
        'contract_sha256': base.sha(runner.protocol.CONTRACT_PATH),
        'package_sha256': base.sha(runner.legacy.evidence.PACKAGE),
        'prices_sha256': base.sha(base.PRICES), 'branch_plan': [list(x) for x in PLAN],
        'cases': ['R03', 'C03'], 'max_calls': 12, 'max_calls_per_branch': 3,
        'output_limits': list(runner.LIMITS), 'automatic_retries': 0,
        'same_prompts_contract_model_tools_as_C01': True,
        'method_difference': 'fixed预取八张；roles自主选图；共同证据池、工具权限、模型与预算相同',
        'order_policy': 'R03先fixed后roles；C03先roles后fixed；运行前固定，不据结果改序',
        'case_selection': '预先已见的开发点；包含实际历史读数差异和待核验对象观察，不用于无偏性能估计',
        'purpose': '观察源主张处置、数值变化和证据不足的交接路径；不要求某案例必须改对或必须待确认',
        'scope': '旧记录曾见RGB的观察版本回放，不是仅IR初稿或现场自然更正',
        'human_reference_in_model_input': False, 'formal_candidates_used': False,
        'semantic_scoring': 'pending；结构通过不等于语义正确，既有作者回图判断不充当独立评分',
        'acceptance_review': ['原始请求和回答完整', '同证据同权限与预算', '逐字段处置及图像引用可追溯',
                              '实际发生的数值变化和处置原话', '证据缺口是否影响任务，另行回图审查',
                              '未触发的路径如实记未验证，不因本轮结果自动开放主实验'],
        'planning_estimate': {'assumed_input_tokens_per_call': 20000,
                              'maximum_output_tokens_total': 21200,
                              'off_peak_to_peak_page_units': [0.40986, 0.81972],
                              'is_hard_input_or_charge_cap': False,
                              'actual_charge': None,
                              'note': '依据已有截图费率；实际币种、路由和扣费待账单；无自动重试'},
        'main_protocol_frozen': False}, exclusive=True)
    print('已冻结R03/C03四分支，最多12次；API调用0次。')


def run():
    lock = check_lock()
    runner.legacy.check_sources()
    runs = STAGE / '运行结果'
    if runs.exists() and any(runs.iterdir()):
        raise FileExistsError('本冻结设置已有运行记录，不重复调用')
    folder = runs / datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S_%f')
    folder.mkdir(parents=True, exist_ok=False)
    for p in lock['code_sha256']:
        source = base.record_path(p)
        (folder / source.name).write_bytes(source.read_bytes())
    for p, name in [(LOCK, '设置冻结快照.json'), (runner.LOCK, 'C01设置冻结快照.json'),
                    (runner.protocol.CONTRACT_PATH, '字段契约快照.json'),
                    (runner.legacy.evidence.PACKAGE, '共同证据包快照.json')]:
        (folder / name).write_bytes(p.read_bytes())
    state = {'version': VERSION, 'protocol_id': runner.protocol.PROTOCOL_ID,
             'created_utc': datetime.now(timezone.utc).isoformat(), 'development_only': True,
             'lock_sha256': base.sha(LOCK), 'contract_sha256': lock['contract_sha256'],
             'package_sha256': lock['package_sha256'], 'prices': base.read(base.PRICES),
             'model_requested': base.DEFAULT_MODEL, 'endpoint': base.ENDPOINT,
             'max_total_calls': 12, 'same_output_limits': list(runner.LIMITS),
             'automatic_retries': 0, 'human_reference_in_model_input': False,
             'formal_candidates_used': False, 'results': [], 'complete': False}
    key = base.get_key()
    runner.paired.save_run(folder, state)
    for cid, method in lock['branch_plan']:
        local = folder / (cid + '_' + method)
        local.mkdir()
        row = runner.branch(cid, method, local, key, state['prices'])
        state['results'].append(row)
        runner.paired.save_run(folder, state)
        if sum(r['calls_used'] for r in state['results']) > lock['max_calls']:
            raise ValueError('调用计数超出冻结预算')
        print(json.dumps({'case': cid, 'method': method, 'calls': row['calls_used'],
                          'candidate_eligible': (row['program_validation'] or {}).get('candidate_eligible'),
                          'stop': row['stop_reason']}, ensure_ascii=False), flush=True)
        if any(not c['transport_ok'] for c in row['call_summaries']):
            state['stop_reason'] = '接口失败，保留原件并停止，不自动重试'
            runner.paired.save_run(folder, state)
            return
    state['complete'] = True
    state['completion_meaning'] = '冻结四分支已逐一尝试，不代表所有分支成功或语义正确'
    state['semantic_scoring'] = 'pending；不估计独立正确率或协作收益'
    runner.paired.save_run(folder, state)
    print('保存位置:', folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    for name in ('freeze', 'check', 'run'):
        mode.add_argument('--' + name, action='store_true')
    args = parser.parse_args()
    if args.freeze:
        freeze()
    elif args.check:
        check_lock()
        print(json.dumps(offline_check(), ensure_ascii=False))
    else:
        run()


if __name__ == '__main__':
    main()
