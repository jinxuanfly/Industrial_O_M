"""固定事件的首批正式配对：复用冻结判据与任务，最多12次，无重试，不读取人工答案正文。"""
import argparse
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import 巡检正式共同记录准备 as preparation

adapter = preparation.adapter
base = preparation.base
layered = adapter.layered
protocol = layered.protocol
paired = layered.paired
grid_service = layered.legacy.evidence
ROOT = adapter.ROOT
REGISTRATION = ROOT / '实验/正式更正实验候选/主实验登记_v0.1'
EVENTS = REGISTRATION / '配对事件冻结_v0.1/事件清单.json'
EVENT_LOCK = EVENTS.with_name('冻结清单.json')
STAGE = REGISTRATION / '配对复核_v0.1'
PACKAGE = STAGE / '共同证据包.json'
LOCK = STAGE / '运行设置冻结.json'
VERSION = 'formal-staged-paired-review-0.1'
LIMITS = (900, 1800, 2600)
MAX_CALLS = 12
TASK_FIXED = 'Use the fixed checklist: displayed reading, marked object candidate, cross-view correspondence, and each required source claim. Inspect the supplied pixels; query more registered evidence only if needed. ' + paired.QUERY_SCHEMA
TASK_ROLES = 'Review the common old record and updated model claims using the shared field criteria. Select actual images needed to check the reading, point object and correspondence. No current images have yet been supplied. ' + paired.QUERY_SCHEMA
TASK_SECOND = 'Check actual current evidence against the required claim_catalog entries. Keep candidate, correspondence and dispositions separate. Query further registered evidence only if useful; do not invent a query or a tool result. ' + paired.QUERY_SCHEMA


def check_events():
    preparation.check_lock()
    frozen = base.read(EVENT_LOCK)
    if base.sha(EVENTS) != frozen['event_file_sha256']:
        raise ValueError('事件登记变化，停止')
    if base.sha(preparation.REFERENCE) != frozen['reference_config_sha256']:
        raise ValueError('参考使用范围变化，停止；参考正文不进入模型服务')
    event_list = base.read(EVENTS)
    if not event_list['eligibility_frozen_before_paired_outputs'] or event_list['event_count'] != 2:
        raise ValueError('必须使用已经冻结的两个事件')
    if [e['case_id'] for e in event_list['events']] != ['F07', 'F08']:
        raise ValueError('候选或顺序变化')
    return event_list


def build_package():
    event_list = check_events()
    rows = []
    for event in event_list['events']:
        records = {}
        for stage, rid, kind in [('I', 'initial', 'visual_pixels'), ('U', 'new_observation', 'correspondence_grid')]:
            source = event['common_records'][stage]
            af = base.record_path(source['answer_file']); qf = base.record_path(source['request_file'])
            if base.sha(af) != source['answer_sha256'] or base.sha(qf) != source['request_sha256']:
                raise ValueError('共同记录原件变化')
            answer = base.read(af); request = base.read(qf)
            if answer.get('parsed') != paired.audit.parse_json(answer['raw']):
                raise ValueError('源模型原话与解析不同')
            if request['human_reference_included'] or request['previous_model_answer_included']:
                raise ValueError('源取证带人工或旧判断')
            records[rid] = {
                'source_file': base.rel(af), 'source_sha256': base.sha(af),
                'source_request_file': base.rel(qf), 'source_request_sha256': base.sha(qf),
                'source_kind': kind, 'returned_model': answer.get('returned_model'),
                'source_response_id': answer.get('response_id'), 'source_images_seen': request['images'],
                'source_image_ids_seen': [im['image_id'] for im in request['images']],
                'raw': answer['raw'], 'parsed_model_claims': answer['parsed'],
                'program_validation': answer['program_validation'], 'availability': source['status'],
                'trust': '原始模型主张，尚未核验；不是独立参考，不按语义正确筛选'}
        rows.append({'id': event['case_id'], 'images': event['image_pool'],
                     'marker_candidate': event['marker_tool_candidate'], 'records': records})
    # 白名单重建；事件中的评价参考、命名、分组和作者评述不复制到服务包。
    packet = {'version': VERSION, 'created_utc': datetime.now(timezone.utc).isoformat(),
              'development_only': False, 'cases': rows, 'API_calls_in_packaging': 0,
              'human_reference_included': False,
              'source_time_policy': 'I与U均为本轮准备阶段独立真实调用：I只看IR，U看IR与RGB；这是一组公开录像的受控可用性变化，不是自然现场更正。'}
    base.save(PACKAGE, packet, exclusive=True)


class FormalService(grid_service.GridSharedVisualEvidence):
    def __init__(self, package=PACKAGE):
        self.path = package; self.package = base.read(package); self.package_sha256 = base.sha(package)
        if self.package['version'] != VERSION or self.package['human_reference_included']:
            raise ValueError('错误的正式共同包')
        if any(set(c) != {'id', 'images', 'marker_candidate', 'records'} for c in self.package['cases']):
            raise ValueError('服务包包含非白名单字段')
        self.cases = {c['id']: c for c in self.package['cases']}; self.history = []

    def catalog(self, cid):
        out = super().catalog(cid); out['interface_version'] = VERSION; return out


class FormalBranch(layered.LayeredEvidence):
    def __init__(self, cid, method, folder):
        self.service = FormalService(); self.cid = cid; self.method = method; self.folder = folder
        self.images = {}; self.records = {}; self.events = []; self.model_query_batches = 0; self.crops = 0
        self.initial = self.service.record(cid, 'initial', 'shared_start', '两分支共同的真实IR-only初稿')
        self.records['initial'] = self.initial
        self.records['new_observation'] = self.service.record(cid, 'new_observation', 'shared_update', '共同独立双图观察；保留原始错误及不确定表述')

    def model_data(self):
        data = paired.BranchEvidence.model_data(self)
        data = protocol.model_context(self, data)
        sources = self.service.cases[self.cid]['records']
        scopes = adapter.source_scope_context({'images': sources['initial']['source_images_seen']},
                                              {'images': sources['new_observation']['source_images_seen']}, list(self.images.values()))
        data.update(scopes); data['viewing_scope'] = scopes['required_scope_note']
        data['source_time_policy'] = self.service.package['source_time_policy']
        return data


def branch(cid, method, folder, key, prices):
    store = FormalBranch(cid, method, folder)
    calls = []; validation = None; candidate = None; changes = None; stop = '完成三阶段'
    try:
        if method == 'fixed':
            store.fetch({'image_ids': [im['image_id'] for im in store.catalog()['images']], 'record_ids': [], 'crop': None},
                        'controller_fixed_checklist', '按同一清单预取，不计模型自主QUERY')
        first = layered.invoke(store, folder, '01_初审或请求', TASK_FIXED if method == 'fixed' else TASK_ROLES,
                               [], LIMITS[0], 'central_reviewer' if method == 'fixed' else 'review_coordinator', key, prices)
        calls.append(first); paired.process_action(first, store)
        second = layered.invoke(store, folder, '02_核验或补看', TASK_SECOND, [first['parsed']], LIMITS[1],
                                'central_reviewer' if method == 'fixed' else 'evidence_verifier', key, prices)
        calls.append(second); paired.process_action(second, store)
        final = layered.invoke(store, folder, '03_分层交接', protocol.FINAL_SCHEMA, [first['parsed'], second['parsed']],
                               LIMITS[2], 'central_reviewer' if method == 'fixed' else 'handoff_summarizer', key, prices)
        calls.append(final)
        if not final['transport']['transport_ok'] or final.get('parse_error') or not isinstance(final.get('parsed'), dict):
            raise ValueError('最终回答无效')
        validation = protocol.validate_result(final['parsed'], store)
        changes = protocol.derive_changes(final['parsed'], store)
        if validation['candidate_eligible']: candidate = final['parsed']
        else: stop = '分层交接未通过结构、来源或任务完成检查；原话保留'
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        stop = '流程停止并保留失败: ' + str(exc)
    row = {'case_id': cid, 'event_id': cid + '-E01', 'method': method, 'protocol_id': protocol.PROTOCOL_ID,
           'package_sha256': store.service.package_sha256, 'calls_used': len(calls), 'max_calls': 3,
           'stop_reason': stop, 'model_query_batches': store.model_query_batches, 'targeted_crops': store.crops,
           'actual_tool_returns': store.events, 'actual_local_access_log': store.service.history,
           'call_summaries': [{'role': c['role'], 'seconds': c['transport']['seconds'], 'transport_ok': c['transport']['transport_ok'],
                               'usage': c.get('usage'), 'returned_model': c.get('returned_model'), 'cost': c.get('cost')} for c in calls],
           'program_validation': validation, 'handoff_candidate': candidate, 'program_derived_changes': changes,
           'human_reference_read': False, 'semantic_score': None, 'complete_handoff_pass': None}
    base.save(folder / '分支轨迹与候选.json', row, exclusive=True)
    return row


def hashes():
    modules = (sys.modules[__name__], preparation, adapter, layered, protocol, layered.legacy,
               grid_service, grid_service.shared, paired, adapter.grid, adapter.grid.diagnosis,
               adapter.grid.diagnosis.geometry, paired.audit, base)
    return {base.rel(Path(m.__file__)): base.sha(Path(m.__file__)) for m in modules}


def offline_check():
    event_list = check_events(); checks = []
    def verify(name, condition):
        checks.append({'name': name, 'passed': bool(condition)})
        if not condition: raise ValueError(name)
    packet = base.read(PACKAGE)
    verify('共同包为两事件且无人工参考', [c['id'] for c in packet['cases']] == ['F07', 'F08'] and packet['human_reference_included'] is False)
    for event in event_list['events']:
        cid = event['case_id']
        a = FormalBranch(cid, 'fixed', STAGE / '离线检查')
        b = FormalBranch(cid, 'roles', STAGE / '离线检查')
        verify(cid + '共同起点一致', a.model_data() == b.model_data())
        context = a.model_data()
        verify(cid + '未取图不声称已供图', context['current_reviewer_scope']['actually_supplied_image_ids'] == [])
        verify(cid + 'IR与双图范围按实际请求区分', context['historical_source_model_scopes']['initial']['input_modalities'] == ['IR']
               and context['historical_source_model_scopes']['new_observation']['input_modalities'] == ['IR', 'RGB'])
        verify(cid + '覆盖全部真实候选主张', sum(c['record_id'] == 'initial' and c['declared_layer'] == 'point_candidate'
               for c in protocol.claim_catalog(a)) == len(a.initial['model_claims']['candidates']))
        for store in (a, b):
            for phase, rid in [('I', 'initial'), ('U', 'new_observation')]:
                native = base.read(base.record_path(event['common_records'][phase]['answer_file']))
                verify(cid + store.method + rid + '原话不修正或过滤', store.records[rid]['model_claims'] == native['parsed'])
            store.fetch({'image_ids': [im['image_id'] for im in store.catalog()['images']], 'record_ids': [], 'crop': None},
                        'offline_permission_check', '核对两流程相同图池，不是模型动作')
            verify(cid + store.method + '八视图可读', len(store.images) == 8)
            verify(cid + store.method + '跨图区域权限有效', store.resolve_regions([cid + '/image/IR/full', cid + '/image/RGB/full'])['eligible'])
        verify(cid + '同取证结果相同', a.model_data() == b.model_data())
        payload_a, log_a = layered.request_payload(a, protocol.FINAL_SCHEMA, [], LIMITS[-1], 'offline_permission_check')
        payload_b, log_b = layered.request_payload(b, protocol.FINAL_SCHEMA, [], LIMITS[-1], 'offline_permission_check')
        verify(cid + '同角色同证据实际请求一致', payload_a == payload_b and log_a == log_b)
        text_parts = '\n'.join(p['text'] for m in payload_a['messages'] if isinstance(m['content'], list) for p in m['content'] if p['type'] == 'text')
        verify(cid + '提示无参考路径作者评语或旧范围句', all(word not in text_parts for word in
               ['evaluation_only_reference', '参考包.json', 'reference_packet', '沿墙管组', '冷凝器用途不足', '这些旧记录已见过RGB', '历史观察曾见RGB']))
        verify(cid + '输入元数据不含本地文件路径', '"path"' not in text_parts and 'source_file' not in text_parts)
        verify(cid + '来源区域可回到父图', all(r['box_in_original_pixels'] and r['source_family'] for r in a.region_catalog()))
    return {'API_calls': 0, 'new_model_answers': 0, 'checks': checks, 'all_passed': True,
            'comparison_scope': '两事件的组织流程小规模比较；不是足够统计功效的总体结论',
            'semantic_truth_checked': False, 'human_reference_body_loaded': False}


def freeze():
    if LOCK.exists() or PACKAGE.exists(): raise FileExistsError('已有冻结材料，不覆盖')
    STAGE.mkdir(parents=True, exist_ok=True)
    build_package(); check = offline_check()
    base.save(STAGE / '运行前检查.json', check, exclusive=True)
    event_list = check_events()
    plan = [[e['case_id'], method] for e in event_list['events'] for method in e['method_order']]
    profile = {'created_utc': datetime.now(timezone.utc).isoformat(), 'version': VERSION,
               'code_sha256': hashes(), 'event_file_sha256': base.sha(EVENTS), 'event_lock_sha256': base.sha(EVENT_LOCK),
               'package_sha256': base.sha(PACKAGE), 'preparation_lock_sha256': base.sha(preparation.LOCK),
               'contract_sha256': base.sha(protocol.CONTRACT_PATH), 'prices_sha256': base.sha(base.PRICES),
               'branch_plan': plan, 'max_total_calls': MAX_CALLS, 'max_calls_per_branch': 3,
               'same_output_limits': list(LIMITS), 'max_query_batches': 2, 'max_targeted_crops': 1,
               'automatic_retries': 0, 'model_requested': base.DEFAULT_MODEL, 'endpoint': base.ENDPOINT,
               'temperature': 0, 'thinking': {'type': 'disabled'},
               'rule': protocol.RULE, 'final_schema': protocol.FINAL_SCHEMA,
               'tasks': {'fixed': TASK_FIXED, 'roles': TASK_ROLES, 'second': TASK_SECOND},
               'change_scope': '仅接入已冻结F07/F08真实I/U与实际供图范围；沿用开发三阶段任务、判据、角色与预算；不提供正确对象提示',
               'human_reference_in_model_input': False, 'event_selection_uses_answer_correctness': False,
               'semantic_scoring': '另行独立评分；结构合格不等于语义通过',
               'planning_estimate': {'assumed_input_tokens_per_call': 20000, 'maximum_output_tokens_total': 21200,
                                     'historical_page_units_off_peak_to_peak': [0.40986, 0.81972],
                                     'hard_charge_cap': False, 'actual_charge': None}}
    base.save(LOCK, profile, exclusive=True)
    snapshots = STAGE / '运行代码快照'; snapshots.mkdir()
    for p in profile['code_sha256']:
        source = base.record_path(p); (snapshots / source.name).write_bytes(source.read_bytes())
    print('已固定四分支顺序与原判据、预算；本地检查通过，API调用0次。')


def check_lock():
    profile = base.read(LOCK); check_events()
    actual = {'code_sha256': hashes(), 'event_file_sha256': base.sha(EVENTS), 'event_lock_sha256': base.sha(EVENT_LOCK),
              'package_sha256': base.sha(PACKAGE), 'preparation_lock_sha256': base.sha(preparation.LOCK),
              'contract_sha256': base.sha(protocol.CONTRACT_PATH), 'prices_sha256': base.sha(base.PRICES)}
    if any(profile[k] != value for k, value in actual.items()): raise ValueError('冻结设置变化，停止')
    return profile


def run():
    profile = check_lock(); offline_check(); runs = STAGE / '运行结果'
    if runs.exists() and any(runs.iterdir()): raise FileExistsError('已存在本轮记录；禁止重复调用或重试')
    key = base.get_key()
    folder = runs / datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S_%f')
    folder.mkdir(parents=True, exist_ok=False)
    for p in profile['code_sha256']:
        source = base.record_path(p); (folder / source.name).write_bytes(source.read_bytes())
    for p, name in [(LOCK, '设置冻结快照.json'), (PACKAGE, '共同证据包快照.json'), (protocol.CONTRACT_PATH, '字段契约快照.json')]:
        (folder / name).write_bytes(p.read_bytes())
    state = {'version': VERSION, 'created_utc': datetime.now(timezone.utc).isoformat(),
             'formal_candidates_used': True, 'small_scale_only': True, 'event_count': 2, 'candidate_count': 4,
             'lock_sha256': base.sha(LOCK), 'package_sha256': base.sha(PACKAGE), 'event_file_sha256': base.sha(EVENTS),
             'prices': base.read(base.PRICES), 'max_total_calls': MAX_CALLS, 'same_output_limits': list(LIMITS),
             'automatic_retries': 0, 'human_reference_in_model_input': False,
             'results': [], 'complete': False, 'semantic_scores': None, 'complete_handoff_pass_rate': None}
    paired.save_run(folder, state)
    for cid, method in profile['branch_plan']:
        local = folder / (cid + '_' + method); local.mkdir()
        row = branch(cid, method, local, key, state['prices'])
        state['results'].append(row); paired.save_run(folder, state)
        print(json.dumps({'case': cid, 'method': method, 'calls': row['calls_used'],
                          'eligible': (row['program_validation'] or {}).get('candidate_eligible'), 'stop': row['stop_reason']}, ensure_ascii=False), flush=True)
        if state['actual_api_calls'] > MAX_CALLS: raise ValueError('调用数超过预定上限')
        if any(not c['transport_ok'] for c in row['call_summaries']):
            state['stop_reason'] = '接口失败停止，不重试'; paired.save_run(folder, state); return
    state['complete'] = True
    state['semantic_scoring'] = '待匿名独立评分；不以模型状态、处置动作或程序引用合格宣布纠错成功'
    paired.save_run(folder, state)
    print('保存位置:', folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    for name in ('freeze', 'check', 'run'): mode.add_argument('--' + name, action='store_true')
    args = parser.parse_args()
    if args.freeze: freeze()
    elif args.check: check_lock(); print(json.dumps(offline_check(), ensure_ascii=False))
    else: run()


if __name__ == '__main__': main()
