"""为四份真实正式候选输出准备匿名评分材料，不代填评分、不向外分发。"""
import json
import secrets
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import 巡检正式配对复核 as experiment

base = experiment.base
STAGE = experiment.STAGE / '匿名评分准备'


def main():
    experiment.check_lock()
    audit = base.read(experiment.STAGE / '真实运行核查.json')
    if not audit['run_complete'] or not audit['all_integrity_checks_passed'] or len(audit['results']) != 4:
        raise ValueError('只接受本轮完整、可核对的四个真实分支，不合成缺失输出')
    if STAGE.exists(): raise FileExistsError('已准备映射，不重新随机或覆盖评分')
    packet = STAGE / '评分材料'; packet.mkdir(parents=True)
    service = experiment.FormalService()
    for cid, case in service.cases.items():
        for im in case['images']:
            src = base.record_path(im['path'])
            if base.sha(src) != im['sha256']: raise ValueError('图像原件变化')
            dest = packet / '图片' / (cid + '_' + im['image_id'] + '.png')
            dest.parent.mkdir(exist_ok=True); dest.write_bytes(src.read_bytes())
        base.save(packet / '源主张' / (cid + '.json'), {
            'case_id': cid, 'not_a_human_reference': True,
            'source_claims': {rid: r['parsed_model_claims'] for rid,r in case['records'].items()},
            'source_scopes': {rid: experiment.adapter.actual_scope(r['source_images_seen']) for rid,r in case['records'].items()},
            'registered_regions': service.regions(cid), 'source_time_policy': service.package['source_time_policy']}, exclusive=True)
    # 评分材料允许包含冻结参考，运行时模型服务不读取这些正文。
    reference_dir = experiment.REGISTRATION / '参考冻结_v0.1'
    for name in ['参考包.json','使用口径.json','使用口径.md']:
        dest = packet / '冻结参考' / name; dest.parent.mkdir(exist_ok=True)
        dest.write_bytes((reference_dir / name).read_bytes())
    reference = base.read(reference_dir / '参考包.json')
    quick = ['# 冻结参考范围速查', '', '以下只摘录运行前已冻结的参考范围；不是对本轮输出的评分。首次仅IR判断是当时认识，不能作最终对象真值。', '']
    for case in reference['cases']:
        if case['case_id'] not in service.cases: continue
        scope = case['researcher_scope_decision']
        quick += ['## '+case['case_id'], '', '- 红十字旁显示值：'+str(case['reading_reference']['value_celsius'])+' ℃。',
                  '- 可评价对象范围：'+scope['object_scope']+'。', '- 限定：'+scope['unsupported_finer_claims'],
                  '- 评价规则：'+case['full_review_rule'], '- 模型认识状态没有独立三态真值，不能据名称补造状态标签。', '']
    (packet/'冻结参考'/'参考范围速查.md').write_text('\n'.join(quick),encoding='utf-8')
    rows = list(audit['results']); secrets.SystemRandom().shuffle(rows)
    mapping = []; output_manifest = []; index = ['# 本轮匿名输出清单', '', '共4份真实输出、2个点位。编号只代表匿名展示顺序。各位评分者独立保存自己的表，不互看或讨论后再提交。', '', '| 匿名编号 | 点位 | 阅读输出 | 完整原话 |', '| --- | --- | --- | --- |']
    terms = {'readable':'可读','unreadable':'不可读','not_reviewed':'未评审','identifiable':'模型认为可辨认','tentative':'假设','unresolved':'未解决',
             'supported':'模型认为对应有支持','uncertain':'对应待确认','not_visible':'相关区域不可见',
             'retain':'保留','qualify':'限定','return':'退回','hold':'暂挂'}
    for i, row in enumerate(rows, 1):
        anon = 'S' + str(i).zfill(2)
        answer_file = base.record_path(row['source_answer']) if row['source_answer'] else None
        answer = base.read(answer_file) if answer_file else None
        raw = answer.get('raw') if answer else None
        native = answer.get('parsed') if answer else None
        if native != row['native_handoff']: raise ValueError('最终原话解析与核查不符')
        base.save(packet / '匿名输出' / (anon + '.json'), {
            'anonymous_output_id':anon,'case_id':row['case_id'],'raw_model_answer':raw,'parsed_model_answer':native,
            'actually_supplied_image_ids':row['final_supplied_image_ids'],'program_validation':row['program_validation'],
            'independent_semantic_score':None,'complete_handoff_pass':None},exclusive=True)
        native = native if isinstance(native,dict) else {}
        def quoted(v): return json.dumps(v,ensure_ascii=False)
        text = ['# '+anon+' 点位 '+row['case_id'], '', '以下为模型回答的字段摘录和术语说明，不是人工裁决。完整原话保存在同名JSON中。', '']
        for field,label in [('reading','显示读数'),('point_object','测点对象'),('cross_view','两图对应')]:
            obj = native.get(field,{})
            text += ['## '+label, '', '模型状态：'+terms.get(obj.get('state'),str(obj.get('state')))+'。', '']
            if field == 'reading': text += ['显示值：'+str(obj.get('value_celsius'))+' ℃；逐字记录：'+str(obj.get('verbatim'))+'。', '']
            if field == 'point_object': text += ['候选名称：'+quoted(obj.get('candidate_names'))+'。', '']
            if obj.get('basis'): text += ['原文依据：'+obj['basis'], '']
            text += ['区域引用：'+', '.join(obj.get('region_refs',[]))+'。', '']
        text += ['', '## 对初稿和新增观察的处置', '', '| 来源 | 字段 | 动作 | 原文依据 |', '| --- | --- | --- | --- |']
        for item in native.get('claim_dispositions',[]):
            text.append('| '+str(item.get('record_id'))+' | '+str(item.get('source_field_path'))+' | '+terms.get(item.get('action'),str(item.get('action')))+' | '+str(item.get('basis')).replace('|','\\|').replace('\n',' ')+' |')
        text += ['', '## 模型所报未决项', '', '```json', json.dumps(native.get('unresolved_items'),ensure_ascii=False,indent=2), '```', '',
                 '## 回图核对', '', '实际提供的视图：'+', '.join(row['final_supplied_image_ids'])+'。以下图片与运行时原件一致；原图与裁片属于同一采集来源。', '']
        for iid in row['final_supplied_image_ids']:
            if iid.endswith('_EXTRA1'):
                im = next(e['crop'] for e in row['actual_tool_returns'] if e.get('crop') and e['crop']['image_id'] == iid)
                src = base.record_path(im['path']); dest = packet/'图片'/(anon+'_'+iid+'.png'); dest.write_bytes(src.read_bytes())
                link = '../图片/'+dest.name
            else: link = '../图片/'+row['case_id']+'_'+iid+'.png'
            text.append('- ['+iid+']('+link+')')
        text += ['', '程序引用校验是否可用：'+str(bool((row['program_validation']or{}).get('candidate_eligible')))+'。这不代表语义正确或完整交接通过。', '']
        (packet / '匿名输出' / (anon + '.md')).write_text('\n'.join(text),encoding='utf-8')
        mapping.append({'anonymous_output_id':anon,'case_id':row['case_id'],'method':row['method'],
                        'source_answer':row['source_answer'],'source_sha256':base.sha(answer_file) if answer_file else None})
        output_manifest.append({'anonymous_output_id':anon,'case_id':row['case_id'],'semantic_score':None,'complete_handoff_pass':None})
        index.append('| '+anon+' | '+row['case_id']+' | ['+anon+'.md](匿名输出/'+anon+'.md) | [原话JSON](匿名输出/'+anon+'.json) |')
        template = (experiment.REGISTRATION/'独立输出评分空表.md').read_text(encoding='utf-8')
        template = template.replace('正式输出尚未生成，本表未填写，不是评分结果。','本轮真实输出已生成，本表尚未填写，不是评分结果。')
        template = template.replace('匿名输出编号：____','匿名输出编号：'+anon)
        template = template.replace('冻结参考文件及版本：____','冻结参考文件及版本：冻结参考/参考包.json；使用口径 field-reference-use-0.1')
        template = template.replace('实际查看的输出文件：____','实际查看的输出文件：匿名输出/'+anon+'.json（阅读版为同名.md）')
        for reviewer in ['评分者甲','评分者乙']:
            dest = packet/reviewer/(anon+'_评分表.md'); dest.parent.mkdir(exist_ok=True)
            dest.write_text(template,encoding='utf-8')
    (packet/'输出清单.md').write_text('\n'.join(index)+'\n',encoding='utf-8')
    intro = '''# 首批输出独立评分说明

这次评分评价4份已经生成的自动交接：F07与F08各两份。每位评分者填写4张表即可，不重做首次独立看图表。请先确认并阅读冻结参考的使用范围，再结合原图、源主张和匿名输出逐项判断。双方分别保存后再进行分歧裁决；未评分留空，不以0分替代。

先打开“输出清单.md”，逐个阅读匿名输出。同名JSON保存模型原话，阅读版保留其字段内容，中文只解释字段和动作术语；模型说“supported”“identifiable”不是正确答案。原始初稿与新增观察都在“源主张”中，便于检查每个字段的保留、限定、退回或暂挂是否有据。原图位置及区域映射在源主张JSON和匿名输出的程序引用信息中。

F07冻结参考只支持墙边管组的可见组件范围，F08只支持防护网与风机组件的可见区域；不能把它们当成单根管ID、扇叶、网面精细物温或冷凝器用途真值。首次仅IR表反映当时认识，不是最终物理对象真值。不因模型保守就通过，也不因一个未被参考精确区分的表面称呼就强行判错，应结合其具体陈述、证据和粒度逐项说明。

六项依次为显示读数、对象状态与内容、保留或修订、证据支撑、交接与缺口、无无据附加或误改。六项均通过且程序引用可用，完整交接才通过。任何评分或参考争议未闭合时，不发布最终通过率。每份表记录本人实际参与和此前暴露；方法标签和顺序已从评分材料隐藏，文风和供图数量仍可能泄露流程，不能保证完全盲法。

甲、乙分别只填写自己的目录，不查看对方评分。表中填写评分者真实身份和时间，并保存原始表；后续裁决另存，不覆盖独立判断。现在没有已填评分，没有替模型修正后的答案，也尚未向任何人发送材料。
'''
    (packet/'先读说明.md').write_text(intro,encoding='utf-8')
    base.save(STAGE/'研究者保管_匿名映射.json',{'created_utc':datetime.now(timezone.utc).isoformat(),'mapping':mapping,
              'included_in_reviewer_zip':False,'randomization':'只随机展示顺序，所有4份真实输出保留','API_calls':0},exclusive=True)
    archive = STAGE/'首批输出匿名评分材料.zip'
    files = sorted(p for p in packet.rglob('*') if p.is_file())
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        for p in files: z.write(p,p.relative_to(packet).as_posix())
    with zipfile.ZipFile(archive) as z:
        if any(z.read(p.relative_to(packet).as_posix()) != p.read_bytes() for p in files): raise ValueError('压缩包内容不同')
        if any('匿名映射' in n for n in z.namelist()): raise ValueError('映射混入评分包')
    base.save(STAGE/'准备记录.json',{'created_utc':datetime.now(timezone.utc).isoformat(),'outputs':output_manifest,
              'source_outputs':4,'points':2,'blank_forms':8,'files_in_zip':len(files),'archive_sha256':base.sha(archive),
              'raw_answers_preserved':True,'method_mapping_in_zip':False,'scores_filled':0,'new_reference_labels':0,
              'reviewer_package_distributed':False,'API_calls':0,'complete_handoff_pass_rate':None},exclusive=True)
    print('已保存4份真实输出的匿名材料和甲乙各4张空表；未填评分、未向外分发，API调用0次。')


if __name__ == '__main__': main()
