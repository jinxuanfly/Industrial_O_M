"""只检查真实v1运行记录和v2接口；不调用API，不生成实验答案。"""
from pathlib import Path
import hashlib
import json
import sys
from datetime import datetime, timezone
from PIL import Image
import 巡检共同视觉证据 as shared
import 巡检共享证据配对验收 as paired

ROOT = Path(__file__).resolve().parent.parent
STAGE = ROOT / '实验/预实验/共同视觉证据接入/配对开发验收'
RUN = STAGE / '运行结果/01_三例同证据配对'
OUT = STAGE / '本地核查/v2协议核查.json'


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def main():
    if OUT.exists():
        raise FileExistsError('核查输出已存在；保留原件，不覆盖')
    before = {str(p.relative_to(ROOT)): sha(p) for p in RUN.rglob('*') if p.is_file()}
    checks = []

    def check(name, passed, detail=None):
        checks.append({'name': name, 'passed': bool(passed), 'detail': detail})

    run = read(RUN / '运行汇总.json')
    frozen = read(STAGE / '运行前旧材料校验.json')['files']
    changed = [r['path'] for r in frozen if not (ROOT / r['path']).is_file() or sha(ROOT / r['path']) != r['sha256']]
    check('旧正式候选、独立参考及共同证据摘要未改变', not changed, {'files': len(frozen), 'changed': changed})
    service = shared.SharedVisualEvidence()
    check('共同证据包与v1真实运行相同', service.package_sha256 == run['package_sha256'], service.package_sha256)

    calls = []; rows = []
    for result in run['results']:
        folder = RUN / (result['case_id'] + '_' + result['method'])
        requests = sorted(folder.glob('*_请求.json'))
        answers = sorted(folder.glob('*_回答.json'))
        actual_limits = [read(p)['max_tokens'] for p in requests]
        check(folder.name + '实际调用上限相同', len(requests) == len(answers) == result['calls_used'] == 3 and actual_limits == run['same_output_limits'], actual_limits)
        for p in requests:
            request = read(p)
            check(str(p.relative_to(RUN)) + '同包/无参考/同设置', request['package_sha256'] == run['package_sha256'] and request['manual_reference_included'] is False and request['model_requested'] == run['model_requested'] and request['temperature'] == 0)
        parsed_actions = [read(p)['parsed'] for p in answers[:2]]
        query_actions = [a for a in parsed_actions if isinstance(a, dict) and a.get('action') == 'QUERY']
        returned = [e for e in result['actual_tool_returns'] if e['origin'] == 'model_query']
        check(folder.name + '模型QUERY与实际工具返回一致', len(query_actions) == len(returned) == result['model_query_batches'] and all(a['request'] == e['request'] and a['question'] == e['question'] for a, e in zip(query_actions, returned)))
        for answer in answers:
            calls.append(read(answer))
        final = read(answers[-1])['parsed']
        rows.append({'case_id': result['case_id'], 'method': result['method'], 'calls': result['calls_used'],
                     'model_query_batches': len(returned), 'targeted_crops': result['targeted_crops'],
                     'program_candidate_eligible_v1': result['program_validation']['candidate_eligible'],
                     'program_issues_v1': result['program_validation']['issues'],
                     'raw_proposed_reading': final['reading']['value_celsius'],
                     'raw_proposed_attribution': final['attribution']['status'],
                     'raw_proposed_object': final['attribution']['object'],
                     'semantic_score': None, 'source_answer': str(answers[-1].relative_to(ROOT))})
        for event in result['actual_tool_returns']:
            if not event.get('crop'):
                continue
            im = event['crop']; parent = service.image(result['case_id'], im['parent_image_id'], 'offline_audit', '核对真实模型请求产生的裁剪')
            with Image.open(ROOT / parent['path']) as source, Image.open(ROOT / im['path']) as saved:
                box = im['transform']['crop_box_in_parent_pixels']; sx, sy = im['transform']['scale_xy']
                crop = source.convert('RGB').crop(tuple(box)); rebuilt = crop.resize((crop.width*sx, crop.height*sy), Image.Resampling.NEAREST)
                check('实际模型局部补看像素可由原图重建', rebuilt.size == saved.size and rebuilt.tobytes() == saved.convert('RGB').tobytes() and sha(ROOT/im['path']) == im['sha256'], {'case': result['case_id'], 'box': box, 'image': im['path']})

    usage = {key: sum(c['usage'].get(key, 0) for c in calls) for key in ('prompt_tokens', 'completion_tokens', 'total_tokens')}
    check('18次真实回答用量与汇总一致', len(calls) == run['actual_api_calls'] == 18 and usage == run['usage'], usage)
    check('18次返回同一可见模型别名', {c['returned_model'] for c in calls} == {'deepseek-v4.1-flash'}, '别名相同不证明上游底层权重快照固定')
    low = (usage['prompt_tokens']*1.35 + usage['completion_tokens']*4.05)/1e6
    high = (usage['prompt_tokens']*2.7 + usage['completion_tokens']*8.1)/1e6
    check('费用范围由真实usage重算一致', all(abs(a-b)<1e-10 for a,b in zip([low,high], run['cost']['gateway_estimated_off_peak_to_peak'])), [low,high])

    r03 = service.record('R03', 'initial', 'offline_audit', '检查源坐标单位')
    region = service.regions('R03')['R03/initial/marker']
    center = service.cases['R03']['marker_candidate']['center_pixels']; box = region['box_pixels']
    check('R03旧框按原声明单位转为像素并包含自动十字中心', r03['source_coordinate_system'] == 'normalized_0_to_1000' and region['source_box'] == [695,145,715,165] and box[0] <= center[0] <= box[2] and box[1] <= center[1] <= box[3], {'source_box': region['source_box'], 'pixel_box': box, 'automatic_marker_center': center})
    c01 = service.resolve_regions('C01', ['C01/new_observation/point', 'C01/new_observation/p1_RGB'], ['IR_CONTEXT','RGB'], ['new_observation'])
    check('C01区域编号解析到原来源区域，未重写失败输出', c01['eligible'] and c01['resolved'][0]['box_pixels'] == [280,190,330,240])
    invalid = service.regions('C03')['C03/new_observation/p1_RGB']
    rejected = service.resolve_regions('C03', [invalid['region_id']], ['RGB'], ['new_observation'])
    check('C03原越界坐标1560保留并隔离，不截到1440', invalid['source_box'] == [1240,1200,1920,1560] and not invalid['eligible'] and not rejected['eligible'])
    missing = service.resolve_regions('C01', ['C01/new_observation/p1_RGB'], ['IR'], ['new_observation'])
    check('未实际提供RGB时引用仍被拒绝', not missing['eligible'])
    for cid in service.cases:
        a = paired.BranchEvidence(cid, 'fixed', STAGE/'本地核查')
        b = paired.BranchEvidence(cid, 'roles', STAGE/'本地核查')
        check(cid+'v2双方必收同一旧记录及更新记录', a.model_data() == b.model_data() and set(a.records) == {'initial','new_observation'})
        for image in service.cases[cid]['images']:
            service.image(cid, image['image_id'], 'offline_audit', '来源摘要核查，不发送API')

    check('v1全部请求、回答、裁剪及脚本快照未改变', before == {str(p.relative_to(ROOT)):sha(p) for p in RUN.rglob('*') if p.is_file()}, {'files': len(before)})
    report = {'created_utc': datetime.now(timezone.utc).isoformat(), 'kind': '真实既有材料上的离线接口核查，不是模型实验',
              'API_calls_in_this_audit': 0, 'new_model_answers_generated': 0,
              'v1_real_run': str(RUN.relative_to(ROOT)), 'v1_results': rows, 'actual_model_calls_in_v1': len(calls),
              'interface_checked': shared.VERSION, 'runner_checked': paired.VERSION,
              'v2_model_run_completed': False, 'checks': checks, 'all_passed': all(c['passed'] for c in checks),
              'v1_immutable_files': [{'path':p,'sha256':h} for p,h in before.items()],
              'limits': ['候选可引用不等于正确；未进行新独立盲评', '未将v1失败输出套用v2规则改成通过', '未运行F05至F08模型或读取其人工判断', '局部裁剪只来自既有原图，没有新增现场证据']}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({'checks':len(checks), 'passed':sum(c['passed'] for c in checks), 'all_passed':report['all_passed'], 'API_calls':0, 'saved':str(OUT)},ensure_ascii=False))
    if not report['all_passed']:
        print(json.dumps([c for c in checks if not c['passed']],ensure_ascii=False));sys.exit(1)


if __name__ == '__main__':
    main()
