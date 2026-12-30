"""真实新IR初稿+历史独立U观察的开发回放接入；只做本地封装与验证。"""
from pathlib import Path
from datetime import datetime, timezone
import json
import 巡检仅IR开发验收 as ir

adapter = ir.adapter
layered = adapter.layered
protocol = layered.protocol
base = ir.base
STAGE = ir.STAGE / '分阶段证据接入'
PACKAGE = STAGE / '开发回放证据包.json'
VERSION = 'staged-source-evidence-development-0.1'


def source_record(answer_path, request_path, kind, validation):
    answer = base.read(answer_path); request = base.read(request_path)
    parsed = answer.get('parsed')
    if parsed != adapter.grid.diagnosis.audit.parse_json(answer['raw']):
        raise ValueError('源原文与解析副本不同')
    return {'source_file': base.rel(answer_path), 'source_sha256': base.sha(answer_path),
            'source_request_file': base.rel(request_path), 'source_request_sha256': base.sha(request_path),
            'source_kind': kind, 'returned_model': answer.get('returned_model'),
            'source_images_seen': request['images'], 'source_image_ids_seen': [im['image_id'] for im in request['images']],
            'raw': answer['raw'], 'parsed_model_claims': parsed,
            'program_validation': validation,
            'availability': 'available_for_review' if validation['structure_valid'] else 'quarantined_invalid_reference',
            'trust': '原始模型主张，不是独立参考或已确认事实'}


def build_package():
    ir.check_lock()
    audit = base.read(ir.STAGE / '真实运行核查.json')
    if not audit['run_complete'] or audit['actual_attempts'] != 3:
        raise ValueError('新IR三例运行尚未完成')
    manifest = base.read(ir.MANIFEST)
    cases = {c['id']: c for c in manifest['cases']}
    old_package = base.read(layered.legacy.evidence.PACKAGE)
    current = {r['case_id']: r for r in audit['results']}
    rows = []
    for old_case in old_package['cases']:
        cid = old_case['id']; case = cases[cid]
        answer_path = base.record_path(current[cid]['source_answer'])
        request_path = answer_path.with_name(cid + '_请求.json')
        actual = base.read(answer_path)
        validation = adapter.validate_initial(actual['parsed'], case)
        if actual.get('parse_error') or actual.get('finish_reason') != 'stop':
            raise ValueError('本次接入只接受实际完整的新IR初稿，不补全失败响应')
        initial = source_record(answer_path, request_path, 'visual_pixels', validation)
        old_source = old_case['records']['new_observation']
        update_path = base.record_path(old_source['source_file'])
        update_request_path = base.record_path(old_source['source_request_file'])
        old_answer = base.read(update_path)
        update_check = adapter.grid.validate(old_answer['parsed'], case, 'with_RGB_grid')
        update = source_record(update_path, update_request_path, 'correspondence_grid', update_check)
        req_i, req_u = base.read(request_path), base.read(update_request_path)
        scope = adapter.source_scope_context(req_i, req_u, [])
        if req_i['human_reference_included'] or req_i['previous_model_answer_included']:
            raise ValueError('IR源输入带人工或旧判断')
        if req_u['manual_reference_included'] or req_u['input_data']['old_model_opinion'] is not None:
            raise ValueError('U源不是无旧意见的独立取证')
        images = case['base_images'] + case['RGB_tiles']
        if {im['image_id']: im['sha256'] for im in images} != {im['image_id']: im['sha256'] for im in req_u['images']}:
            raise ValueError('历史U与新准备图像不是同一像素池')
        rows.append({'id': cid, 'images': images, 'marker_candidate': case['automatic_marker_candidate'],
                     'records': {'initial': initial, 'new_observation': update},
                     'actual_source_scopes': scope, 'scope': '已见点的控制证据可用范围开发回放'})
    packet = {'version': VERSION, 'created_utc': datetime.now(timezone.utc).isoformat(),
              'development_only': True, 'cases': rows, 'API_calls_in_this_packaging': 0,
              'new_model_answers_in_this_packaging': 0, 'human_reference_included': False,
              'source_time_policy': 'I来自11月21日新调用；U复用11月20日已产生且当时未接收I/人工答案的真实观察。U并非本轮新调用，来源时间不倒写；本包是控制可用性的开发回放，不是自然现场更正。',
              'new_U_prompt_API_validated': False, 'formal_candidates_used': False}
    adapter.save(PACKAGE, packet)


class StagedService(layered.legacy.evidence.GridSharedVisualEvidence):
    def __init__(self, package=PACKAGE):
        self.path = package; self.package = base.read(package); self.package_sha256 = base.sha(package)
        if self.package['version'] != VERSION or not self.package['development_only']:
            raise ValueError('此接入限于已登记开发回放，不开放正式运行')
        self.cases = {c['id']: c for c in self.package['cases']}; self.history = []

    def catalog(self, cid):
        out = super().catalog(cid); out['interface_version'] = VERSION; return out


class StagedBranch(layered.LayeredEvidence):
    def __init__(self, cid, method, folder):
        self.service = StagedService(); self.cid = cid; self.method = method; self.folder = folder
        self.images = {}; self.records = {}; self.events = []; self.model_query_batches = 0; self.crops = 0
        self.initial = self.service.record(cid, 'initial', 'shared_start', '相同的新IR-only初稿，输入由真实请求确定')
        self.records['initial'] = self.initial
        self.records['new_observation'] = self.service.record(cid, 'new_observation', 'shared_update', '相同的历史真实独立U观察，保留实际产生时间')

    def model_data(self):
        data = layered.paired.BranchEvidence.model_data(self)
        data = protocol.model_context(self, data)
        source = self.service.cases[self.cid]['records']
        scopes = adapter.source_scope_context({'images': source['initial']['source_images_seen']},
                                              {'images': source['new_observation']['source_images_seen']}, list(self.images.values()))
        data.update(scopes)
        data['viewing_scope'] = scopes['required_scope_note']
        data['source_time_policy'] = self.service.package['source_time_policy']
        return data


def check():
    packet = base.read(PACKAGE); checks = []
    def verify(name, passed): checks.append({'name': name, 'passed': bool(passed)})
    for cid in [c['id'] for c in packet['cases']]:
        fixed = StagedBranch(cid, 'fixed', STAGE / '本地核查')
        roles = StagedBranch(cid, 'roles', STAGE / '本地核查')
        verify(cid + '共同初稿更新和目录一致', fixed.model_data() == roles.model_data())
        before = fixed.model_data()
        verify(cid + '无供图时不声称已查看', before['current_reviewer_scope']['actually_supplied_image_ids'] == [])
        verify(cid + '初稿真实IR与U真实双图分开', before['historical_source_model_scopes']['initial']['input_modalities'] == ['IR']
               and before['historical_source_model_scopes']['new_observation']['input_modalities'] == ['IR', 'RGB'])
        for store in (fixed, roles):
            store.fetch({'image_ids': [im['image_id'] for im in store.catalog()['images']], 'record_ids': [], 'crop': None},
                        'offline_permission_check', '本地检查，不是智能体QUERY')
            for rid in ('initial', 'new_observation'):
                source = store.service.cases[cid]['records'][rid]
                verify(cid + '/' + store.method + '/' + rid + '源原件未变', base.sha(base.record_path(source['source_file'])) == source['source_sha256'])
            verify(cid + '/' + store.method + '已提供注册区域能解析', store.resolve_regions([cid + '/image/IR/full', cid + '/image/RGB/full'])['eligible'])
        _, q1 = layered.request_payload(fixed, protocol.FINAL_SCHEMA, [], layered.LIMITS[-1], 'offline_scope_check')
        _, q2 = layered.request_payload(roles, protocol.FINAL_SCHEMA, [], layered.LIMITS[-1], 'offline_scope_check')
        verify(cid + '同证据同角色下最终请求相同', q1 == q2)
        verify(cid + '真实源字段进入待处置目录', bool(protocol.claim_catalog(fixed)))
    result = {'created_utc': datetime.now(timezone.utc).isoformat(), 'API_calls': 0,
              'new_model_answers': 0, 'checks': checks, 'all_passed': all(c['passed'] for c in checks),
              'package_sha256': base.sha(PACKAGE), 'scope_integrated_offline': True,
              'new_U_model_call_done': False, 'paired_model_calls_done': False,
              'formal_runtime_enabled': False, 'human_reference_used': False,
              'source_time_policy': packet['source_time_policy']}
    adapter.save(STAGE / '本地接入核查.json', result)
    print(json.dumps({k: v for k, v in result.items() if k != 'checks'}, ensure_ascii=False))
    if not result['all_passed']: raise SystemExit(1)


if __name__ == '__main__':
    build_package()
    check()
