"""R01既有开发资料的离线证据适配；没有API运行入口，不生成模型回答。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import cv2
from PIL import Image
import 巡检共同视觉证据 as shared

base = shared.base
ROOT = base.PROJECT
SOURCE = ROOT / '实验/预实验/巡检条款双图对照准备_v0.1'
OLD = SOURCE / '配对试行_v0.1'
OUT = SOURCE / '协作接口离线接入_v0.1'
VERSION = 'r01-evidence-offline-adapter-v0.1'


def leaves(value, path=''):
    """保留真实字段路径及字面值，不把自然语言位置猜成坐标。"""
    if isinstance(value, dict):
        for key, child in value.items():
            yield from leaves(child, path + '/' + key.replace('~', '~0').replace('/', '~1'))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from leaves(child, path + '/' + str(index))
    else:
        yield {'source_field_path': path, 'literal_value': value}


def build_package():
    """从固定白名单重建；不扫描目录或读取人工参考、评分和作者诊断。"""
    sources = {}

    def read(path):
        path = shared.safe_source(path)
        obj = base.read(path)
        sources[base.rel(path)] = base.sha(path)
        return obj

    manifest = read(SOURCE / '候选登记.json')
    registration = read(OLD / '事前登记.json')
    if not manifest['development_only']:
        raise ValueError('本适配器只接受既有开发资料')
    cases = []
    for case in manifest['cases']:
        cid = case['case']
        if cid not in ('H01', 'H02'):
            raise ValueError('候选范围变化，需另版接入')
        images = []
        for view in case['views']:
            path = shared.safe_source(SOURCE / view['image'])
            video = shared.safe_source(ROOT / view['source'])
            if base.sha(path) != view['image_sha256'] or base.sha(video) != view['source_sha256']:
                raise ValueError('图像或视频摘要变化')
            if view['frame_index'] != 0:
                raise ValueError('首帧策略变化')
            cap = cv2.VideoCapture(str(video))
            try:
                ok, frame = cap.read()
            finally:
                cap.release()
            if not ok:
                raise ValueError('原视频不能解码')
            encoded_ok, encoded = cv2.imencode('.png', frame)
            if not encoded_ok or encoded.tobytes() != path.read_bytes():
                raise ValueError('原视频首帧不能重现登记PNG')
            with Image.open(path) as picture:
                size = list(picture.size)
            sources[base.rel(path)] = base.sha(path)
            sources[base.rel(video)] = base.sha(video)
            images.append({'image_id': view['mode'], 'path': base.rel(path),
                           'size': size, 'sha256': view['image_sha256'],
                           'source_video': view['source'], 'source_video_sha256': view['source_sha256'],
                           'frame_index': 0})
        if {im['image_id'] for im in images} != {'visible', 'infrared'}:
            raise ValueError('双模态目录不完整')
        records = {}
        # 全部旧输出均保留，不按内容正确性选择。仅用于开发回查，不当作新观察。
        for method in ('fixed', 'roles'):
            previous = None
            for step in (1, 2):
                stem = OLD / f'{cid}_{method}_{step}'
                request_path = stem.with_suffix('.request.json')
                result_path = stem.with_suffix('.result.json')
                transport_path = stem.with_suffix('.response.json')
                request, result, transport = map(read, (request_path, result_path, transport_path))
                if request['rule'] != registration['rule'] or request['images'] != case['views']:
                    raise ValueError('源请求与原登记不符')
                if request['previous_observation'] != previous:
                    raise ValueError('历史两步输入链不符')
                if not transport['transport_ok']:
                    raise ValueError('该版本未支持不完整传输记录的包装；停止而不跳过')
                response = json.loads(transport['response_text'])
                choice = response['choices'][0]
                if result['answer'] != choice['message']['content'] or result['model'] != response.get('model'):
                    raise ValueError('保存答案与接口原始回答不一致')
                previous = result['answer']
                try:
                    parsed = json.loads(previous)
                    valid = isinstance(parsed, dict) and choice.get('finish_reason') == 'stop'
                except ValueError:
                    parsed, valid = None, False
                rid = 'observation_' + str(len(records) + 1).zfill(2)
                records[rid] = {
                    'source_file': base.rel(result_path), 'source_sha256': base.sha(result_path),
                    'source_request_file': base.rel(request_path), 'source_request_sha256': base.sha(request_path),
                    'source_transport_file': base.rel(transport_path), 'source_transport_sha256': base.sha(transport_path),
                    'raw': previous, 'parsed_model_claims': parsed, 'returned_model': response.get('model'),
                    'source_response_id': response.get('id'),
                    'source_image_ids_seen': [v['mode'] for v in request['images']],
                    'source_kind': 'historical_r01_model_output',
                    'availability': 'available_for_review' if valid else 'quarantined_invalid_structure',
                    'program_validation': {'structure_valid': valid, 'issues': [] if valid else ['不可解析或非正常结束']},
                    'granularity': '源位置是文字描述，没有新增精细框或自动确认支持关系'}
        cases.append({'id': cid, 'images': images, 'records': records})
    return {'version': VERSION, 'development_only': True, 'cases': cases,
            'rule_card': {'id': 'historical_R01', 'text': registration['rule'],
                          'source_sha256': base.sha(OLD / '事前登记.json'),
                          'status': '历史研究筛查提示，不是已验证适用的标准原文或合规规则'},
            'frame_policy': manifest['frame_policy'], 'input_source_sha256': sources,
            'human_reference_included': False, 'new_model_answers': 0,
            'use_scope': '已见开发材料的接口回查；旧模型输出不是真值，不作未见或新取证表现'}


class ClauseEvidence(shared.SharedVisualEvidence):
    """复用旧接口的摘要校验、原图访问和区域权限解析，另适配R01主张。"""
    def __init__(self, package):
        if package['version'] != VERSION or package['human_reference_included']:
            raise ValueError('证据包版本或来源范围不符')
        self.package = package
        self.package_sha256 = shared.stable_hash(package)
        self.cases = {c['id']: c for c in package['cases']}
        self.history = []

    def regions(self, cid):
        return {f'{cid}/image/{im["image_id"]}/full': {
            'region_id': f'{cid}/image/{im["image_id"]}/full', 'image_id': im['image_id'],
            'record_id': None, 'box_pixels': [0, 0, *im['size']], 'eligible': True,
            'image_sha256': im['sha256'], 'granularity': 'full_image_only'}
            for im in self.cases[cid]['images']}

    def catalog(self, cid):
        data = super().catalog(cid)
        data['interface_version'] = VERSION
        data['rule_cards'] = [{'id': 'historical_R01'}]
        return data

    def rule_card(self, card_id):
        if card_id != 'historical_R01':
            raise KeyError('未登记的判据')
        return dict(self.package['rule_card'])

    def record(self, cid, record_id, requester, reason):
        record = self.cases[cid]['records'][record_id]
        for name, checksum in [('source_file', 'source_sha256'),
                               ('source_request_file', 'source_request_sha256'),
                               ('source_transport_file', 'source_transport_sha256')]:
            if base.sha(shared.safe_source(ROOT / record[name])) != record[checksum]:
                raise ValueError('源记录摘要变化')
        self.history.append({'action': 'offline_record_read', 'case_id': cid,
                             'record_id': record_id, 'requester': requester, 'reason': reason})
        return {'record_id': record_id, 'source_sha256': record['source_sha256'],
                'availability': record['availability'], 'raw': record['raw'],
                'model_claims': record['parsed_model_claims'],
                'source_image_ids_seen': record['source_image_ids_seen'],
                'claim_catalog': list(leaves(record['parsed_model_claims'])) if record['parsed_model_claims'] is not None else [],
                'trust': '真实历史模型主张；读取及可解析不证明内容正确'}


def offline_check(package):
    a, b = ClauseEvidence(package), ClauseEvidence(package)
    checks, rejections = [], []

    def check(name, condition):
        checks.append({'name': name, 'passed': bool(condition)})
        if not condition:
            raise ValueError(name)

    for cid in a.cases:
        check(cid + ':两接口目录相同', a.catalog(cid) == b.catalog(cid))
        ids = [im['image_id'] for im in a.catalog(cid)['images']]
        first = {iid: a.image(cid, iid, 'offline_A', '离线权限核查，不是模型查询') for iid in ids}
        second = {iid: b.image(cid, iid, 'offline_B', '离线权限核查，不是模型查询') for iid in reversed(ids)}
        check(cid + ':原图同权限同内容', first == second)
        check(cid + ':判据同内容', a.rule_card('historical_R01') == b.rule_card('historical_R01'))
        for rid in a.cases[cid]['records']:
            ra = a.record(cid, rid, 'offline_A', '只读核查')
            rb = b.record(cid, rid, 'offline_B', '只读核查')
            check(cid + '/' + rid + ':源原话及字段路径相同', ra == rb)
        for ref in a.regions(cid):
            # 使用真实登记引用，检查未供图与已供图两种权限，不生成伪造主张。
            check(ref + ':未准备图像不能解析引用', not a.resolve_regions(cid, [ref], [], [])['eligible'])
            check(ref + ':原图准备后引用可解析', a.resolve_regions(cid, [ref], ids, [])['eligible'])
        denied = a.resolve_regions(cid, [next(iter(b.regions('H02' if cid == 'H01' else 'H01')))], ids, [])
        check(cid + ':阻止跨点位引用', not denied['eligible'])
        rejections.append({'case_id': cid, 'unprepared_image_reference_blocked': True, 'cross_case_reference_blocked': True})
    for path, checksum in package['input_source_sha256'].items():
        check('源摘要不变:' + path, base.sha(ROOT / path) == checksum)
    return {'version': VERSION, 'checked_utc': datetime.now(timezone.utc).isoformat(),
            'new_API_calls': 0, 'new_model_answers': 0, 'model_generated_queries': 0,
            'all_passed': all(c['passed'] for c in checks), 'checks': checks,
            'case_count': len(a.cases), 'historical_record_count': sum(len(c['records']) for c in a.cases.values()),
            'full_image_count': sum(len(c['images']) for c in a.cases.values()),
            'local_access_log_A': a.history, 'local_access_log_B': b.history, 'permission_checks': rejections,
            'actually_sent_to_model_image_ids': [], 'semantic_scores': None,
            'graph_query_implemented': False, 'coordinator_implemented': False,
            'return_for_recheck_executed': False, 'semantic_acceptance': 'not_evaluated',
            'scope': '真实文件、权限与来源链的离线接口检查，不是协作实验或新视觉取证'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.parse_args()
    if OUT.exists():
        raise FileExistsError('该版已有离线记录，不覆盖；修改需另存版本')
    package = build_package()
    report = offline_check(package)
    # 所有读取与核查完成后才输出；无人工评分或新模型答案写入。
    OUT.mkdir()
    base.save(OUT / '共同证据包.json', package, exclusive=True)
    report['package_sha256'] = base.sha(OUT / '共同证据包.json')
    report['reused_code_sha256'] = {base.rel(Path(m.__file__)): base.sha(Path(m.__file__)) for m in (shared, base)}
    report['adapter_sha256'] = base.sha(Path(__file__))
    base.save(OUT / '接口核查.json', report, exclusive=True)
    print(json.dumps({k: report[k] for k in ('all_passed', 'case_count', 'historical_record_count',
                                           'full_image_count', 'new_API_calls', 'new_model_answers')}, ensure_ascii=False))


if __name__ == '__main__':
    main()
