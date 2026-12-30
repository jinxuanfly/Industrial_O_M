"""核查本批L/uu的F05–F08提交；保留原件，只准备一次补充，不运行模型。"""
import argparse
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import re
import zipfile

ROOT=Path(__file__).resolve().parent.parent


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def save(p,o):
    if p.exists():raise FileExistsError(str(p))
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(o,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def copy_preserving(source,target):
    """部分准备失败后允许核对相同副本继续，不覆盖原件或已填写表。"""
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists():
        if sha(target)!=sha(source):raise ValueError('已有副本内容不同，停止而不覆盖')
    else:
        target.write_bytes(source.read_bytes())


def clean(value):
    return value.strip().strip('_').strip()


def metadata(text,label):
    found=re.search(re.escape(label)+r'：([^\r\n]*?)(?:　|$)',text,re.M)
    return clean(found.group(1)) if found else None


def reading_number(value):
    m=re.fullmatch(r'\s*([+-]?\d+(?:\.\d+)?)\s*(?:℃|°C|° C)?\s*',value)
    return float(m.group(1)) if m else None


def parse_form(entry):
    p=ROOT/entry['snapshot'];text=p.read_text(encoding='utf-8-sig')
    if sha(p)!=entry['sha256']:raise ValueError('提交原件摘要变化')
    phase=re.search(r'第\s*([12])\s*阶段',text.splitlines()[0])
    if not phase:raise ValueError('标题阶段缺失')
    phase=int(phase.group(1));person=metadata(text,'复核者代号')
    if not person or not re.fullmatch(r'[A-Za-z0-9_-]+',person):raise ValueError('复核者代号缺失或不适合匿名目录')
    rows=[]
    for line in text.splitlines():
        if not line.strip().startswith('|'):continue
        cells=[x.strip() for x in line.strip().strip('|').split('|')]
        cid=re.match(r'(F0[5-8])(?:\s|\[|$)',cells[0])
        if not cid:continue
        if len(cells)!=(6 if phase==1 else 7):raise ValueError('表格列数不符')
        row={'case_id':cid.group(1),'raw_cells':cells,'reading_literal':cells[1],'reading_numeric':reading_number(cells[1]),
             'time_literal':cells[-1] or None}
        if phase==1:
            row.update({'point_description_literal':cells[2],'candidate_certainty_literal':cells[3],'basis_literal':cells[4]})
        else:
            row.update({'object_literal':cells[2],'same_instance_literal':cells[3],'basis_literal':cells[4],'new_information_literal':cells[5],
                        'explicit_category':next((s for s in ['目标输送部件','其他对象','待确认'] if s in cells[2]),None),
                        'negative_answer_not_interpreted_as_definite_difference':cells[3]=='否'})
        rows.append(row)
    if [r['case_id'] for r in rows]!=['F05','F06','F07','F08']:raise ValueError('点位缺失、重复或顺序变化')
    exposure=re.search(r'是否事先看过模型输出或他人判断：([^；\r\n]*)',text)
    saved=re.search(r'本人的红外阶段表保存时间：([^；\r\n]*)',text)
    folder_phase=re.search(r'阶段([12])',entry['source'])
    return {'reviewer_id':person,'declared_phase':phase,'folder_phase':int(folder_phase.group(1)) if folder_phase else None,
            'source':entry['source'],'snapshot':entry['snapshot'],'sha256':entry['sha256'],
            'declared_date_literal':metadata(text,'填写日期'),'declared_start_literal':metadata(text,'开始时间'),
            'declared_end_literal':metadata(text,'结束时间'),'declared_IR_saved_literal':clean(saved.group(1)) if saved else None,
            'prior_exposure_literal':clean(exposure.group(1)) if exposure else None,
            'self_report_no_prior_exposure':clean(exposure.group(1)) in ('无','否','没有') if exposure else None,
            'mtime_is_not_filling_time':True,'rows':rows}


def supplement_text(person):
    lines=[f'# {person}：F05至F08补充核对表（待填写）','',
           '本表用于补足已提交独立判断的具体依据，只补充一次。原始IR表和双图表保留，不回改。你已看过双图，本次不作为首次仅IR盲评。',
           '','请独立填写，提交前不看另一位的判断或本批模型输出。本包不含其他人的表、模型结果或正确答案。',
           '','复核者代号：'+person+'　填写日期：____　开始时间：____　结束时间：____',
           '','本次补充前是否看过他人判断或本批模型输出：____；若有，请写明范围：____。',
           '','请重新看原图，补充以下内容：','',
           '- 测点对象始终指IR红十字中心处的对象。无法对应时，可保留IR候选，不把RGB中另一物体直接当成测点归属。',
           '- 写出IR位置、RGB候选位置，以及可核对的物理结构或邻接关系。没有共同参照可以直写没有，并说明缺口。参照不规定数量，也不要求某种螺栓或翅片细节。',
           '- 读数或光标颜色可帮助在IR定位；跨图依据须说明真实物体与位置关系。RGB不需要红十字或热像色彩。',
           '- 最终类别沿既有任务范围：目标输送部件限输送带、托辊及有充分对象资料的驱动部件；其余按实际物体记录，也可写待确认，不硬猜。',
           '- 不必重新抄读数；如复看发现读数有误，在最后一列注明。每例用时可选填写，不能估造。',
           '', '| 点位与原图 | IR测点对象/形状及位置 | RGB候选及位置，或看不到的原因 | 共同物理参照及关系/具体缺项 | 同实例结论及“否”的含义 | 最终类别与对象名称/假设 | 本次是否修正原判断、原因及读数更正（若有） | 实际用时（可选） |',
           '| --- | --- | --- | --- | --- | --- | --- | --- |']
    for cid in ['F05','F06','F07','F08']:
        lines.append(f'| {cid} [IR](图片/{cid}-IR.png) · [RGB](图片/{cid}-RGB.png) | | | | | | | |')
    lines.extend(['','同实例可以写：能确认／证据不足／相关区域未拍到或看不清／能明确排除这个RGB候选。若写“否”，请说明属于哪一种；排除一个候选不等于排除画面中所有候选。',
                  '','不要求两人达成一致。若仍不能判断，请保留待确认及理由；不要为凑一致或猜测作者期待而修改判断。两份补充都提交后才处理剩余分歧，裁决另存。',''])
    return '\n'.join(lines)


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--receipt',required=True);args=ap.parse_args()
    receipt=(ROOT/args.receipt).resolve()
    base=ROOT/'实验/正式更正实验候选/F05_F08独立参考准备'
    if not receipt.is_relative_to((base/'独立参考接收').resolve()):raise ValueError('接收目录越界')
    audit_file=receipt/'接收核查.json'
    if audit_file.exists():raise FileExistsError('本次接收已核查，不覆盖')
    received=read(receipt/'接收清单.json');forms=[parse_form(r) for r in received['files']]
    people=sorted({f['reviewer_id'] for f in forms});by={(f['reviewer_id'],f['declared_phase']):f for f in forms}
    if people!=['L','uu'] or len(by)!=4:raise ValueError('本批核查只适用于已接收的L/uu两位各两阶段原表')
    source=read(base/'来源清单.json');images=[]
    for case in source['cases']:
        for mode,view in case['views'].items():
            p=ROOT/view['image'];expected=view['image_sha256']
            if sha(p)!=expected:raise ValueError('原图摘要变化')
            target=receipt/'提交原件/图片'/p.name;copy_preserving(p,target)
            images.append({'case_id':case['id'],'modality':mode,'source':view['image'],
                                                            'copy':str(target.relative_to(ROOT)),'sha256':expected})
    comparison=[]
    for cid in ['F05','F06','F07','F08']:
        records={}
        for person in people:
            records[person]={str(phase):next(r for r in by[person,phase]['rows'] if r['case_id']==cid) for phase in (1,2)}
        values=[records[p][str(ph)]['reading_numeric'] for p in people for ph in (1,2)]
        yesno=[records[p]['2']['same_instance_literal'] for p in people]
        comparison.append({'case_id':cid,'rows_by_reviewer':records,'reading_numbers_all_agree':None not in values and len(set(values))==1,
                           'same_instance_responses_literal_agree':len(set(yesno))==1,'final_reference_state':None,
                           'semantic_comparison_note':{'F05':'名称与是否支持同实例均不同，需原图位置和参照澄清',
                                                       'F06':'两人均写灯类且均答是；IR把握不同，双图共同参照仍需具体化',
                                                       'F07':'名称及同实例答复不同；需区分称谓差别、位置差别与判断修正',
                                                       'F08':'最终名称不同但可能存在部件关系，二人均答否；需说明否的含义及IR到RGB的依据'}[cid]})
    confirmation_file=receipt/'存放顺序确认.json'
    if not confirmation_file.exists():raise ValueError('缺少实际用户确认记录，不能由脚本预填确认')
    confirmations=read(confirmation_file)
    if not confirmations.get('storage_only_confirmed'):raise ValueError('存放顺序尚未确认，保留原件后待核查')
    packages=[]
    for person in people:
        folder=receipt/'补充核对'/('复核者_'+person);folder.mkdir(parents=True,exist_ok=True)
        text=supplement_text(person);form=folder/'补充核对表.md'
        if form.exists():
            if form.read_text(encoding='utf-8-sig')!=text:raise ValueError('补充表已改动，不覆盖')
        else:form.write_text(text,encoding='utf-8')
        for image in images:
            p=ROOT/image['copy'];dst=folder/'图片'/p.name;copy_preserving(p,dst)
        archive=receipt/('补充核对包_'+person+'.zip')
        if not archive.exists():
            with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED) as z:
                z.write(form,'补充核对表.md')
                for image in images:
                    p=folder/'图片'/Path(image['copy']).name;z.write(p,p.relative_to(folder).as_posix())
        with zipfile.ZipFile(archive) as z:
            if len(z.namelist())!=9:raise ValueError('补充包内容数量不符')
            if z.read('补充核对表.md')!=form.read_bytes():raise ValueError('打包表字节与原文件不同')
            for image in images:
                name='图片/'+Path(image['copy']).name
                if hashlib.sha256(z.read(name)).hexdigest()!=image['sha256']:raise ValueError('包内原图摘要不同')
        packages.append({'reviewer_id':person,'package':str(archive.relative_to(ROOT)),'sha256':sha(archive),
                         'form':str(form.relative_to(ROOT)),'form_sha256':sha(form),'images':8,'completed':False,
                         'other_reviewer_answers_included':False,'model_outputs_included':False,'answer_hints_included':False})
    result={'received_utc':received['received_utc'],'audited_utc':datetime.now(timezone.utc).isoformat(),
            'reviewer_ids':people,'forms_received':4,'case_rows_received':sum(len(f['rows']) for f in forms),
            'forms':forms,'folder_content_mismatches':[{'source':f['source'],'folder_phase':f['folder_phase'],'declared_phase':f['declared_phase']} for f in forms if f['folder_phase']!=f['declared_phase']],
            'user_confirmation_file':'存放顺序确认.json','comparison':comparison,'original_images':images,'supplement_packages':packages,
            'original_submissions_snapshotted':True,'reference_consensus_finalized':False,'final_reference_labels_created':0,
            'agreement_is_not_correctness':True,'no_automated_same_instance_label_from_no':True,
            'API_calls':0,'human_reference_in_model_input':False,'new_formal_model_runs':0,'assistant_image_content_reviewed':False,
            'raw_optional_time_blanks_not_replaced_with_zero':True,'per_case_year_or_category_not_guessed':True,
            'next_step':'两位各自独立补充一次具体物理依据，提交前不互看；随后另存分歧裁决，不回改首次表'}
    for r in received['files']:
        if sha(ROOT/r['snapshot'])!=r['sha256']:raise ValueError('提交原件变化')
    save(audit_file,result)
    lines=['# F05至F08独立参考接收与核查','','四份原始表已接收并按摘要保存，共两位复核者L、uu，16条点位阶段记录。本次不运行模型，不把人工判断加入模型输入。','',
           '## 阶段与身份登记','','乙/uu文件夹中的阶段1、阶段2内容反置。用户确认“只是存放位置反了”；按正文阶段及表内时间编排阅览，原件和原路径文字均保留。L标题中的甲为原资料包编号，实际代号按其自填L记录。','',
           '| 复核者 | 正文阶段 | 自报日期 | 自报开始—结束 | 原件 |','| --- | --- | --- | --- | --- |']
    for person in people:
        for phase in (1,2):
            f=by[person,phase];rel=Path(f['snapshot']).relative_to(receipt.relative_to(ROOT)).as_posix()
            lines.append(f"| {person} | {phase} | {f['declared_date_literal']} | {f['declared_start_literal']}—{f['declared_end_literal']} | [查看原表]({rel}) |")
    lines.extend(['','原表均自报未事先看过模型输出或他人判断。表内填写时间、自报保存时间与接收时间分别保留，不把文件修改时间当作填写或提交时间，也不补填L未写的年份。','',
                  '## 逐点对照（仅研究者核查，不转发给复核者）','','| 点位 | L双图名称/对应答复 | uu双图名称/对应答复 | 核查重点 |','| --- | --- | --- | --- |'])
    for c in comparison:
        left=c['rows_by_reviewer']['L']['2'];right=c['rows_by_reviewer']['uu']['2']
        lines.append(f"| {c['case_id']} | {left['object_literal']} / {left['same_instance_literal']} | {right['object_literal']} / {right['same_instance_literal']} | {c['semantic_comparison_note']} |")
    lines.extend(['','四个点位的数字读数在两人两阶段一致：F05为21.2、F06为21.5、F07为29.2、F08为25.2。这里仅报告一致性，没有据此宣称读数或对象判断正确；原表单位有无按原样保存。',
                  '','主要未决项：双图对象类别未明确按“目标输送部件／其他对象／待确认”填；部分共同参照只写“可见光”“天花板”“读数和光标颜色”或“层次感”；“否”没有区分明确排除、未拍到或无法确认。不能自行润色出不存在的实体参照，也不把不同名称自动当作不同物件。','',
                  '## 下一步只补充一次','','分别发送各自补充包，不转发本对照表或另一人的表。补充包仅有空白补充表和八张匿名原图，没有模型输出、其他人的判断或对象提示。复核者已看过双图，本补充不冒充首次仅IR盲评。',''])
    for item in packages:
        lines.append(f"- [{item['reviewer_id']}的补充包]({Path(item['package']).relative_to(receipt.relative_to(ROOT)).as_posix()})")
    lines.extend(['','请写清IR测点位置、RGB候选位置、真实物理参照、最终类别以及否的含义。允许保留不能确认，不要求两人一致。原始四份表不回改；两份补充都提交后再作分歧复看，裁决另存。',
                  '','当前完成的是原始独立判断的接收封存，最终评分参考尚未形成共识版本。不能将分歧自动写成待确认真值，也不能生成完整交接通过率。F05–F08仍未进行模型运行；不因这些名称或分歧调整本批输入、提示或按模型表现筛样。',''])
    (receipt/'接收核查说明.md').write_text('\n'.join(lines),encoding='utf-8')
    print(json.dumps({'forms':4,'reviewers':people,'rows':16,'folder_phase_mismatches':len(result['folder_content_mismatches']),
                      'numeric_agreement_cases':sum(c['reading_numbers_all_agree'] for c in comparison),'followup_packages':len(packages),
                      'reference_consensus_finalized':False,'API_calls':0,'output':str(receipt)},ensure_ascii=False))


if __name__=='__main__':
    main()
