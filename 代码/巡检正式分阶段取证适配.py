"""正式取证离线适配：真实像素、IR初稿/IR+RGB观察分离；本脚本没有联网入口。"""
import argparse
import base64
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image
import 巡检自动测点局部复读 as marker
import 巡检网格视图诊断 as grid
import 巡检分层交接验收 as layered

base = marker.base
ROOT = base.PROJECT
STAGE = ROOT / '实验/正式更正实验候选/主实验登记_v0.1/分阶段取证适配'
LOCK = STAGE / '提示与适配冻结.json'
LEDGER = ROOT / '实验/正式更正实验候选/主实验登记_v0.1/候选登记.json'
VERSION = 'staged-image-input-adapter-0.1.2'
LIMIT = 1800

IR_PROMPT = '''Collect provisional inspection observations from the supplied IR-family images ONLY. No RGB image, earlier model opinion or human answer is supplied. Do not claim to have checked RGB or cross-view correspondence.
IR_CONTEXT and IR_READING, when supplied, are deterministic crops of the same IR frame, not independent acquisitions. The automatic red-cross position is a fallible tool candidate. Check the actual pixels. Blue crosses and color-scale extrema are different annotations. Read the displayed characters beside the red cross; a displayed value is not a newly measured true temperature. Use IR_READING if available, else a delivered IR-family view. Return null for illegible digits. Do not infer digits, material, risk, fault or repair from palette brightness.
Describe the physical shape at the marked point; a recognizable neighboring part is not automatically the target. Tentative candidates and UNKNOWN are both allowed. Every observation uses a nonzero box_pixels in actual pixels of its named image, within its given dimensions. Coordinates in an enlarged crop are LOCAL to that crop. Use one to six concise observations and one to three candidates. A tentative object needs an IR observation covering the automatic candidate center; geometric coverage does not establish object identity. Do not demand a precise object name when only shape is visible.
Return one JSON object with marker_check {status: consistent|uncertain|wrong, reason: string}; reading {value_celsius: number|null, verbatim: string, source_ref: a supplied image_id, uncertainty: string}; observations [{id: unique string, image_id: supplied IR-family ID, box_pixels: [left,top,right,bottom], fact: string, uncertainty: string}]; candidates [{object: tentative name or UNKNOWN, support: [observation IDs], status: tentative|unknown}]; matches: []; uncertainties: [specific gaps]. No fabricated RGB observation, earlier answer or final action. A model certainty label is not a verified fact.'''

# 保留已实测的U模式和验证器；明确旧字段名不是输入模态声明。
U_PROMPT = grid.PROMPT + '''
This is the independent updated-visual-observation stage. No initial record, prior model answer, human description or scoring reference is supplied. IR_object_status is a legacy FIELD NAME for the object under the IR point after considering ALL actually supplied views, including RGB; it must NOT be reported as IR-only performance. Actual source input scope is recorded from the image list, never inferred from that key. Old_model_opinion is null. Do not read temperatures in this stage; final reviewers can inspect the common original reading images themselves.
'''


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    base.save(path, obj, exclusive=True)


def hashes():
    modules = (sys.modules[__name__], marker, grid, grid.diagnosis,
               grid.diagnosis.audit, grid.diagnosis.geometry, base)
    return {base.rel(Path(m.__file__)): base.sha(Path(m.__file__)) for m in modules}


def freeze():
    layered.check_lock()
    config = {'version': VERSION, 'created_utc': datetime.now(timezone.utc).isoformat(),
              'code_sha256': hashes(), 'marker_parameters': marker.PARAMS,
              'IR_prompt': IR_PROMPT, 'U_prompt': U_PROMPT,
              'IR_prompt_sha256': hashlib.sha256(IR_PROMPT.encode()).hexdigest(),
              'U_prompt_sha256': hashlib.sha256(U_PROMPT.encode()).hexdigest(),
              'output_limit_per_stage': LIMIT, 'model_requested': base.DEFAULT_MODEL,
              'temperature': 0, 'thinking': 'disabled', 'automatic_retries': 0,
              'candidate_ledger_sha256': base.sha(LEDGER),
              'prices_sha256': base.sha(base.PRICES),
              'API_calls': 0, 'human_reference_included': False,
              'real_model_validation_completed': False,
              'scope': '仅冻结取证输入适配，不是主实验整体冻结，也未接通正式配对运行'}
    save(LOCK, config)
    print('已冻结取证提示和适配；0次API，无模型答案。')


def check_lock():
    obj = base.read(LOCK)
    if (obj['code_sha256'] != hashes() or obj['candidate_ledger_sha256'] != base.sha(LEDGER)
            or obj['prices_sha256'] != base.sha(base.PRICES)
            or obj['IR_prompt'] != IR_PROMPT or obj['U_prompt'] != U_PROMPT
            or obj['marker_parameters'] != marker.PARAMS):
        raise ValueError('取证提示、代码、定位参数、来源或费率冻结后变化，停止')
    return obj


def original_view(iid, data):
    file = ROOT / data['image']
    if base.sha(file) != data['image_sha256']:
        raise ValueError('真实原帧摘要变化')
    with Image.open(file) as image:
        rgb = image.convert('RGB')
        if list(rgb.size) != data['image_size']:
            raise ValueError('原帧尺寸不一致')
        digest = hashlib.sha256(rgb.tobytes()).hexdigest()
        if digest != data['decoded_RGB_sha256']:
            raise ValueError('解码像素摘要不一致')
    return {'image_id': iid, 'path': base.rel(file), 'size': data['image_size'],
            'sha256': data['image_sha256'], 'decoded_rgb_sha256': digest}


def prepare_one(cid, originals, out):
    out.mkdir(parents=True, exist_ok=False)
    p = marker.prepare_case({'id': cid, 'images': originals}, out)
    # 自动工具只取颜色和几何，不接受读数、物体标签或人工框。
    rgb_view = next(x for x in originals if x['image_id'] == 'RGB')
    tiles = []
    with Image.open(ROOT / rgb_view['path']) as source:
        src = source.convert('RGB'); w, h = src.size
        joined = Image.new('RGB', src.size)
        for suffix, box in [('TL', [0, 0, w//2, h//2]), ('TR', [w//2, 0, w, h//2]),
                            ('BL', [0, h//2, w//2, h]), ('BR', [w//2, h//2, w, h])]:
            tile = src.crop(box); path = out / (cid + '_RGB_' + suffix + '.png'); tile.save(path)
            with Image.open(path) as saved:
                if saved.convert('RGB').tobytes() != tile.tobytes():
                    raise ValueError('裁片像素不同')
                joined.paste(saved, (box[0], box[1]))
            tiles.append({'image_id': 'RGB_' + suffix, 'path': base.rel(path),
                          'size': list(tile.size), 'sha256': base.sha(path), 'parent_image_id': 'RGB',
                          'parent_sha256': rgb_view['sha256'],
                          'transform': {'crop_box_in_parent_pixels': box, 'scale_xy': [1, 1], 'resample': 'none'}})
        if joined.tobytes() != src.tobytes():
            raise ValueError('四裁片不能重建原图')
    return {'id': cid, 'detector': p['detector'], 'text_locator': p['text_locator'],
            'base_images': p['images'], 'RGB_tiles': tiles,
            'automatic_marker_candidate': p['detector']['selected'],
            'preprocess_eligible': p['detector']['status'] == 'unique_candidate',
            'RGB_tiles_reconstruct_original': True, 'API_calls': 0,
            'manual_target_coordinates_used': False, 'manual_reading_used': False}


def image_set(case, stage):
    if stage == 'I':
        return [im for im in case['base_images'] if im['image_id'] != 'RGB']
    if stage == 'U':
        return case['base_images'] + case['RGB_tiles']
    raise ValueError('阶段必须为I或U')


def actual_scope(images):
    parents = [im.get('parent_image_id', im['image_id']) for im in images]
    if any(p not in ('IR', 'RGB') for p in parents):
        raise ValueError('图像未登记来源模态')
    return {'actually_supplied_image_ids': [x['image_id'] for x in images],
            'input_modalities': sorted(set(parents)),
            'scope_is_derived_from_actual_image_list': True,
            'crops_are_not_independent_acquisitions': True}


def request_for(case, stage):
    if not case['preprocess_eligible']:
        raise ValueError('自动测点候选不唯一；保留预处理失败，不构建模型请求')
    images = image_set(case, stage); scope = actual_scope(images)
    expected = ['IR'] if stage == 'I' else ['IR', 'RGB']
    if scope['input_modalities'] != expected:
        raise ValueError('实际输入模态与阶段不符')
    data = {'automatic_marker_candidate_IR_pixels': case['automatic_marker_candidate'],
            'old_model_opinion': None, 'actual_image_scope': scope}
    prompt = IR_PROMPT if stage == 'I' else U_PROMPT
    parts = [{'type': 'text', 'text': prompt}, {'type': 'text', 'text': json.dumps(data, ensure_ascii=False)}]
    for im in images:
        path = ROOT / im['path']
        if base.sha(path) != im['sha256']:
            raise ValueError('供图摘要变化')
        # 路径、源录像名称、设备标签和人工判断只留在本地来源账，不进入payload。
        label = {key: im[key] for key in ('image_id', 'size', 'parent_image_id', 'transform') if key in im}
        parts.extend([{'type': 'text', 'text': json.dumps(label, ensure_ascii=False)},
                      {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + base64.b64encode(path.read_bytes()).decode('ascii'), 'detail': 'high'}}])
    payload = {'model': base.DEFAULT_MODEL, 'messages': [{'role': 'user', 'content': parts}],
               'temperature': 0, 'thinking': {'type': 'disabled'}, 'stream': False,
               'max_tokens': LIMIT, 'response_format': {'type': 'json_object'}}
    log = {'stage': stage, 'prompt': prompt, 'input_data': data, 'images': images,
           'model_requested': base.DEFAULT_MODEL, 'temperature': 0, 'thinking': {'type': 'disabled'},
           'max_tokens': LIMIT, 'actual_scope': scope, 'human_reference_included': False,
           'previous_model_answer_included': False, 'source_path_or_class_label_in_payload': False,
           'serialized_request_sha256': hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest(),
           'request_sent': False, 'API_calls': 0}
    return payload, log


def validate_initial(obj, case):
    """仅验证IR初稿结构和坐标；不能借用要求RGB观察的旧校验器。"""
    issues = []; regions = []; images = {x['image_id']: x for x in image_set(case, 'I')}
    if not isinstance(obj, dict):
        return {'structure_valid': False, 'issues': ['顶层不是对象'], 'semantic_review': 'pending'}
    check = obj.get('marker_check')
    if not isinstance(check, dict) or check.get('status') not in ('consistent', 'uncertain', 'wrong'):
        issues.append('测点核验状态无效')
    reading = obj.get('reading')
    if not isinstance(reading, dict):
        issues.append('读数字段缺失')
    else:
        n = reading.get('value_celsius')
        import math
        if n is not None and (type(n) not in (int, float) or not math.isfinite(n)):
            issues.append('读数不是有限数字或null')
        if not isinstance(reading.get('verbatim'), str) or not isinstance(reading.get('source_ref'), str) or reading['source_ref'] not in images:
            issues.append('读数字符或来源无效')
    observations = obj.get('observations'); index = {}
    if not isinstance(observations, list) or not 1 <= len(observations) <= 6:
        issues.append('观察条数无效'); observations = []
    for obs in observations:
        if not isinstance(obs, dict): issues.append('观察格式无效'); continue
        oid = obs.get('id'); iid = obs.get('image_id'); box = obs.get('box_pixels')
        if not isinstance(oid, str) or not oid or oid in index: issues.append('观察ID无效'); continue
        index[oid] = obs
        if not isinstance(iid, str) or iid not in images or not grid.diagnosis.audit.valid_box(box, images[iid]['size']):
            issues.append('观察引用未提供的IR视图或无效框'); continue
        if not isinstance(obs.get('fact'), str) or not obs['fact'].strip(): issues.append('观察无事实文字')
        im = images[iid]; mapped = list(box)
        if im.get('transform'):
            t = im['transform']; left, top, _, _ = t['crop_box_in_parent_pixels']; sx, sy = t['scale_xy']
            mapped = [box[0]/sx+left, box[1]/sy+top, box[2]/sx+left, box[3]/sy+top]
        regions.append({'ref': oid, 'image_id': iid, 'box_pixels': box, 'original_IR_box_pixels': mapped})
    candidates = obj.get('candidates')
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 3:
        issues.append('候选列表无效'); candidates = []
    center = case['automatic_marker_candidate']['center_pixels']
    for candidate in candidates:
        if not isinstance(candidate, dict) or candidate.get('status') not in ('tentative', 'unknown'):
            issues.append('候选状态无效'); continue
        support = candidate.get('support')
        if not isinstance(candidate.get('object'), str) or not candidate['object'].strip(): issues.append('候选名称缺失')
        if not isinstance(support, list) or not support or any(not isinstance(s, str) or s not in index for s in support):
            issues.append('候选引用无效'); continue
        if str(candidate.get('object')).upper() == 'UNKNOWN' and candidate['status'] != 'unknown': issues.append('UNKNOWN状态不一致')
        if candidate['status'] == 'tentative' and not any(r['ref'] in support and r['original_IR_box_pixels'][0] <= center[0] <= r['original_IR_box_pixels'][2] and r['original_IR_box_pixels'][1] <= center[1] <= r['original_IR_box_pixels'][3] for r in regions):
            issues.append('暂定对象的引用未覆盖自动测点')
    if obj.get('matches') != []: issues.append('仅IR初稿不能声明跨图对应')
    if not isinstance(obj.get('uncertainties'), list): issues.append('缺少未决项列表')
    return {'structure_valid': not issues, 'issues': issues, 'regions': regions,
            'semantic_review': 'pending；不判读数或对象真值，不要求初稿正确', 'parsed': obj}


def source_scope_context(initial_request, updated_request, current_images):
    i = actual_scope(initial_request['images']); u = actual_scope(updated_request['images'])
    if i['input_modalities'] != ['IR'] or u['input_modalities'] != ['IR', 'RGB']:
        raise ValueError('不能把已有RGB输入的记录倒写成仅IR初稿')
    return {'historical_source_model_scopes': {'initial': i, 'new_observation': u},
            'current_reviewer_scope': actual_scope(current_images),
            'required_scope_note': '初稿实际仅IR，新增观察实际IR与RGB；当前查看范围另记，公开记录的分阶段可用性不等于现场自然更正。'}


def prepare(cohort):
    check_lock(); out = STAGE / ('开发离线准备' if cohort == 'development' else 'F05_F08离线准备')
    if out.exists(): raise FileExistsError('已有真实准备材料，不覆盖或重新选框')
    out.mkdir(parents=True)
    if cohort == 'development':
        source = grid.MANIFEST; meta = base.read(source)
        cases = [(c['id'], [x for x in c['base_images'] if x['image_id'] in ('IR', 'RGB')]) for c in meta['cases']]
    else:
        source = LEDGER; meta = base.read(source)
        cases = [(c['case_id'], [original_view(iid, data) for iid, data in c['source_views'].items()]) for c in meta['cases']]
    result = []
    for cid, originals in cases:
        for im in originals:
            if base.sha(ROOT / im['path']) != im['sha256']: raise ValueError('来源图像改变')
        case = prepare_one(cid, originals, out / cid)
        if case['preprocess_eligible']:
            for stage in ('I', 'U'):
                _, log = request_for(case, stage); save(out / cid / (stage + '_未发送请求.json'), log)
        result.append(case)
    save(out / '样本清单.json', {'version': VERSION, 'created_utc': datetime.now(timezone.utc).isoformat(),
         'cohort': cohort, 'source_manifest': base.rel(source), 'source_manifest_sha256': base.sha(source),
         'lock_sha256': base.sha(LOCK), 'cases': result, 'API_calls': 0, 'new_model_answers': 0,
         'human_reference_or_supplement_read': False, 'images_visually_reviewed_by_author': False})
    print(json.dumps({'cohort': cohort, 'cases': len(result), 'unique_marker_candidates': sum(c['preprocess_eligible'] for c in result), 'API_calls': 0, 'new_model_answers': 0, 'path': base.rel(out)}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--freeze', action='store_true')
    mode.add_argument('--prepare-development', action='store_true')
    mode.add_argument('--prepare-formal', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.freeze: freeze()
    elif args.prepare_development: prepare('development')
    elif args.prepare_formal: prepare('formal')
    else: check_lock(); print('冻结一致，0次API；没有运行模型。')


if __name__ == '__main__': main()
