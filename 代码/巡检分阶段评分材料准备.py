"""对六份真实开发输出隐藏方法标签，准备评分材料；不填评分、不分发。"""
from pathlib import Path
from datetime import datetime, timezone
import json
import secrets
import zipfile
import 巡检分阶段配对开发验收 as experiment

base = experiment.base
adapter = experiment.evidence.adapter
ROOT = adapter.ROOT
STAGE = experiment.STAGE / '匿名评分准备'


def main():
    experiment.check_lock()
    audit = base.read(experiment.STAGE / '真实运行核查.json')
    if len(audit['results']) != 6 or not audit['run_complete']:
        raise ValueError('要求六个分支均已有真实记录；不合成缺失输出')
    if STAGE.exists(): raise FileExistsError('已准备匿名映射，不重新随机挑选')
    packet = STAGE / '评分材料'; packet.mkdir(parents=True)
    service = experiment.evidence.StagedService()
    for cid, case in service.cases.items():
        for im in case['images']:
            source = base.record_path(im['path'])
            if base.sha(source) != im['sha256']: raise ValueError('来源图片变化')
            dest = packet / '图片' / (cid + '_' + im['image_id'] + '.png')
            dest.parent.mkdir(exist_ok=True); dest.write_bytes(source.read_bytes())
        claims = {'case_id': cid, 'not_a_human_reference': True,
                  'source_claims': {rid: record['parsed_model_claims'] for rid, record in case['records'].items()},
                  'source_scopes': {rid: adapter.actual_scope(record['source_images_seen']) for rid, record in case['records'].items()},
                  'registered_regions': service.regions(cid), 'source_time_policy': service.package['source_time_policy']}
        adapter.save(packet / '源主张' / (cid + '.json'), claims)
    rows = list(audit['results']); secrets.SystemRandom().shuffle(rows)
    mapping = []
    for index, row in enumerate(rows, 1):
        anon = 'D' + str(index).zfill(2)
        source = base.read(base.record_path(row['source_answer']))
        if source['parsed'] != row['native_handoff']: raise ValueError('最终原始回答不一致')
        adapter.save(packet / '匿名输出' / (anon + '.json'), {
            'anonymous_output_id': anon, 'case_id': row['case_id'], 'raw_model_answer': source['raw'],
            'parsed_model_answer': source['parsed'], 'actually_supplied_image_ids': row['final_supplied_image_ids'],
            'program_validation': row['program_validation'], 'independent_semantic_score': None})
        mapping.append({'anonymous_output_id': anon, 'case_id': row['case_id'], 'method': row['method'],
                        'source_answer': row['source_answer'], 'source_sha256': base.sha(base.record_path(row['source_answer']))})
    form = ROOT / '实验/正式更正实验候选/主实验登记_v0.1/独立输出评分空表.md'
    (packet / '独立输出评分空表.md').write_bytes(form.read_bytes())
    scoring = ROOT / '论文/自动视觉主实验评分口径_草案.md'
    (packet / '评分口径草案.md').write_bytes(scoring.read_bytes())
    intro = '''# 开发输出匿名评分材料

这是一份待评分材料，不是已评分结果，也不是正式主实验样本。本包含三例已见开发点的六份真实输出，方法标签和运行顺序放在包外的研究者映射中。文风或供图数量仍可能让评分者猜到流程，不能保证完全盲法。

尚未分发，没有已填写评分。请勿在缺少可用独立参考时直接生成通过率。首次原图参考、输出评分和分歧裁决应分开保留。若已经看过模型意见，如实登记暴露，不将事后判断写成此前独立参考。

评分顺序：先保存原图判断或确认已冻结参考；再打开源主张与匿名输出；逐项评分后单独提交；双方提交后再裁决。源主张都是模型意见，不是正确答案。当前开发点已有作者后验审查，不能冒充未见正式测试。

图片目录含原图和确定性裁片；原图与裁片不算独立采集。匿名输出中的actually_supplied_image_ids才是该分支实际看过的视图，不能因评分者能看全部图片就替模型补证据。原始模型回答不删改；人工纠正另存。

本包与F05–F08的补充核对无关，不需要重填首次独立表，也不应把这些模型主张塞入正式参考。未评分字段为null，不能改为0分或通过。
'''
    (packet / '先读说明.md').write_text(intro, encoding='utf-8')
    adapter.save(STAGE / '研究者保管_匿名映射.json', {'created_utc': datetime.now(timezone.utc).isoformat(),
        'mapping': mapping, 'randomization': '仅随机匿名展示顺序，映射已保存；不随机选择或删除回答',
        'included_in_reviewer_zip': False, 'API_calls': 0})
    archive = STAGE / '开发输出匿名评分材料.zip'
    files = sorted(p for p in packet.rglob('*') if p.is_file())
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED) as z:
        for p in files: z.write(p, p.relative_to(packet).as_posix())
    with zipfile.ZipFile(archive) as z:
        if any(z.read(p.relative_to(packet).as_posix()) != p.read_bytes() for p in files):
            raise ValueError('压缩包与实际材料不一致')
        if any('匿名映射' in n for n in z.namelist()): raise ValueError('研究者映射混入评分包')
    adapter.save(STAGE / '准备记录.json', {'created_utc': datetime.now(timezone.utc).isoformat(),
        'actual_source_outputs': 6, 'points': 3, 'files_in_zip': len(files), 'archive_sha256': base.sha(archive),
        'raw_answer_text_preserved': True, 'method_mapping_in_zip': False, 'scores_filled': 0,
        'reference_labels_created': 0, 'reviewer_package_distributed': False, 'API_calls': 0,
        'new_model_answers': 0, 'full_handoff_pass_rate': None})
    print('已准备6份真实输出的匿名材料，未分发、未填评分，0次API。')


if __name__ == '__main__': main()
