"""核验未发送请求的模态隔离、裁片像素和来源；无API，无新模型回答。"""
from datetime import datetime, timezone
from pathlib import Path
import base64
import hashlib
import json
from PIL import Image
import 巡检正式分阶段取证适配 as adapter

base = adapter.base
ROOT = adapter.ROOT
STAGE = adapter.STAGE


def main():
    adapter.check_lock()
    out = STAGE / '离线接入核查_v2.json'
    if out.exists(): raise FileExistsError('已有核查原件，不覆盖')
    checks = []; scopes = []; coverage = []; compatibility = []
    manifests = {}

    def check(name, passed, detail=None):
        checks.append({'name': name, 'passed': bool(passed), 'detail': detail})

    for name in ('开发离线准备', 'F05_F08离线准备'):
        folder = STAGE / name; manifest = base.read(folder / '样本清单.json'); manifests[name] = manifest
        check(name + '来源与设置摘要一致', base.sha(ROOT / manifest['source_manifest']) == manifest['source_manifest_sha256'] and base.sha(adapter.LOCK) == manifest['lock_sha256'])
        for case in manifest['cases']:
            cid = case['id']; tag = name + '/' + cid
            ims = {im['image_id']: im for im in case['base_images'] + case['RGB_tiles']}
            check(tag + '图像字节摘要一致', all(base.sha(ROOT / im['path']) == im['sha256'] for im in ims.values()))
            with Image.open(ROOT / ims['RGB']['path']) as source:
                rgb = source.convert('RGB'); rebuilt = Image.new('RGB', rgb.size)
                for tile in case['RGB_tiles']:
                    box = tile['transform']['crop_box_in_parent_pixels']
                    with Image.open(ROOT / tile['path']) as saved:
                        check(tag + '/' + tile['image_id'] + '等于原始像素', saved.convert('RGB').tobytes() == rgb.crop(box).tobytes())
                        rebuilt.paste(saved, (box[0], box[1]))
                check(tag + '四裁片重建原图', rebuilt.tobytes() == rgb.tobytes())
            for im in case['base_images']:
                if not im.get('transform'): continue
                t = im['transform']; sx, sy = t['scale_xy']
                with Image.open(ROOT / ims['IR']['path']) as src, Image.open(ROOT / im['path']) as saved:
                    native = src.convert('RGB').crop(t['crop_box_in_parent_pixels'])
                    expected = native.resize((native.width*sx, native.height*sy), Image.Resampling.NEAREST)
                    check(tag + '/' + im['image_id'] + '确定性裁片一致', expected.tobytes() == saved.convert('RGB').tobytes())
            coverage.append({'cohort': manifest['cohort'], 'case_id': cid, 'preprocess_eligible': case['preprocess_eligible'],
                             'marker_candidates': len(case['detector']['candidates']),
                             'reason': None if case['preprocess_eligible'] else '原固定颜色/几何规则未检出唯一合格候选，未人工修正'})
            if not case['preprocess_eligible']:
                check(tag + '失败点没有伪造请求', not list((folder / cid).glob('*未发送请求.json')))
                try: adapter.request_for(case, 'I')
                except ValueError: rejected = True
                else: rejected = False
                check(tag + '失败点阻止请求构建', rejected)
                continue
            logs = {}
            for stage in ('I', 'U'):
                payload, q = adapter.request_for(case, stage)
                logs[stage] = q
                check(tag + '/' + stage + '请求可按原像素重建', q == base.read(folder / cid / (stage + '_未发送请求.json')))
                content = payload['messages'][0]['content']
                supplied = [p for p in content if p['type'] == 'image_url']
                check(tag + '/' + stage + '实际图片数匹配', len(supplied) == len(q['images']))
                for block, image in zip(supplied, q['images']):
                    decoded = base64.b64decode(block['image_url']['url'].split(',', 1)[1], validate=True)
                    check(tag + '/' + stage + '/' + image['image_id'] + '发送字节就是已登记图像', hashlib.sha256(decoded).hexdigest() == image['sha256'])
                texts = [p['text'] for p in content if p['type'] == 'text']
                metadata = json.loads(texts[1]); labels = [json.loads(s) for s in texts[2:]]
                check(tag + '/' + stage + '没有路径标签或人工答案字段', set(metadata) == {'automatic_marker_candidate_IR_pixels', 'old_model_opinion', 'actual_image_scope'}
                      and metadata['old_model_opinion'] is None and all(set(label).issubset({'image_id','size','parent_image_id','transform'}) for label in labels))
                check(tag + '/' + stage + '模态来自实际图片列表', adapter.actual_scope(q['images'])['input_modalities'] == (['IR'] if stage == 'I' else ['IR', 'RGB']))
                check(tag + '/' + stage + '未调用未包含人工参考', q['request_sent'] is False and q['API_calls'] == 0 and not q['human_reference_included'] and not q['previous_model_answer_included'])
            scope = adapter.source_scope_context(logs['I'], logs['U'], [])
            check(tag + '当前复核尚未供图', scope['current_reviewer_scope']['actually_supplied_image_ids'] == [])
            scopes.append({'cohort': manifest['cohort'], 'case_id': cid, **scope})
    # 真实历史多模态请求作为反例，不能重标成仅IR初稿。
    old_package = base.read(adapter.layered.legacy.evidence.PACKAGE)
    new_dev = {c['id']: c for c in manifests['开发离线准备']['cases']}
    for old in old_package['cases']:
        cid = old['id']; request = base.read(ROOT / old['records']['new_observation']['source_request_file'])
        _, new_u = adapter.request_for(new_dev[cid], 'U')
        try: adapter.source_scope_context(request, new_u, [])
        except ValueError: rejected = True
        else: rejected = False
        check(cid + '真实旧RGB请求不能倒写为IR初稿', rejected)
        actual_answer = base.read(ROOT / old['records']['new_observation']['source_file'])
        legacy_result = adapter.grid.validate(actual_answer['parsed'], new_dev[cid], 'with_RGB_grid')
        def comparable(validation):
            # formula只是变换的文字说明；保留并比较实际数值、坐标、区域、判定等全部内容。
            projected = json.loads(json.dumps(validation, ensure_ascii=False))
            for mapping in projected.get('coordinate_mappings', []):
                mapping.get('transform', {}).pop('formula', None)
            return projected
        check(cid + '既有U数值映射与结构一致，formula说明单列', comparable(legacy_result) == comparable(actual_answer['validation']))
        compatibility.append({'case_id': cid, 'actual_old_answer_file': old['records']['new_observation']['source_file'],
                              'legacy_U_structure_valid': legacy_result['structure_valid'],
                              'original_validation': actual_answer['validation'], 'validation_on_prepared_views': legacy_result,
                              'non_numeric_metadata_difference': '新裁片元数据未附formula说明字符串，实际父图框、比例、重采样、坐标映射及像素相同；原始两份校验均留存',
                              'is_new_model_output': False, 'new_IR_model_answer_tested': False})
    report = {'created_utc': datetime.now(timezone.utc).isoformat(), 'version': adapter.VERSION,
              'API_calls': 0, 'new_model_answers': 0, 'checks': checks,
              'all_passed': all(x['passed'] for x in checks), 'coverage': coverage,
              'scope_records': scopes, 'actual_old_U_compatibility': compatibility,
              'IR_only_end_to_end_API_validated': False, 'new_visual_semantic_validation_completed': False,
              'main_paired_adapter_completed': False, 'human_reference_or_supplement_read': False,
              'author_visually_inspected_formal_images': False,
              'limitation': '验证请求和像素，不证明新的仅IR回答质量或正式模型闭环；正式点两例仍预处理失败。'}
    adapter.save(out, report)
    print(json.dumps({k: v for k, v in report.items() if k not in ('checks', 'scope_records', 'actual_old_U_compatibility')}, ensure_ascii=False))
    if not report['all_passed']:
        print(json.dumps([x for x in checks if not x['passed']], ensure_ascii=False)); raise SystemExit(1)


if __name__ == '__main__': main()
