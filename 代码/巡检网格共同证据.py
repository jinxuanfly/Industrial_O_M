"""将真实网格视觉输出接到共同证据服务；不改原话、不加入人工答案。"""
import copy
import json
import math
from pathlib import Path
from datetime import datetime, timezone
import 巡检共同视觉证据 as shared
import 巡检网格视图诊断 as grid

base = shared.base
VERSION = 'grid-shared-evidence-dev-v1.0'
STAGE = shared.STAGE/'网格证据接入'
PACKAGE = STAGE/'共同证据包_v1.json'


def valid_mapped_box(box,size):
    """仅用于确定性变换结果，可保留精确小数；源模型框仍用原验证器。"""
    w,h=size
    return (isinstance(box,list) and len(box)==4 and
            all(type(x) in (int,float) and math.isfinite(x) for x in box) and
            0<=box[0]<box[2]<=w and 0<=box[1]<box[3]<=h)


def freeze_package():
    if PACKAGE.exists():
        raise FileExistsError('网格共同证据包已冻结，不覆盖')
    grid.check_lock(); manifest_cases = {c['id']:c for c in grid.checked_cases()}
    runs=[p for p in (grid.STAGE/'运行结果').iterdir() if p.is_dir()]
    if len(runs)!=1:
        raise ValueError('只接受已登记的一轮网格诊断，不按成功挑轮次')
    run=runs[0];summary=base.read(run/'运行汇总.json')
    if not summary['complete'] or summary['actual_api_calls']!=6:
        raise ValueError('网格诊断尚未完整结束')
    old=base.read(shared.PACKAGE);cases=[]
    for old_case in old['cases']:
        cid=old_case['id'];prepared=manifest_cases[cid]
        views=copy.deepcopy(old_case['images'])
        if {i['image_id']:i['sha256'] for i in views}!={i['image_id']:i['sha256'] for i in prepared['base_images']}:
            raise ValueError('旧观察与新观察的基础图像不一致')
        views.extend(copy.deepcopy(prepared['RGB_tiles']))
        answer_file=run/(cid+'_with_RGB_grid_回答.json');request_file=run/(cid+'_with_RGB_grid_请求.json')
        answer=base.read(answer_file);request=base.read(request_file)
        if request['manual_reference_included'] or request['input_data']['old_model_opinion'] is not None:
            raise ValueError('视觉取证不应包含旧结论或人工参考')
        if {i['image_id']:i['sha256'] for i in request['images']}!={i['image_id']:i['sha256'] for i in views}:
            raise ValueError('共同图像目录与实际视觉请求不一致')
        for im in views:
            if base.sha(shared.safe_source(base.record_path(im['path'])))!=im['sha256']:
                raise ValueError('原图或裁片摘要变化')
        parsed=json.loads(answer['raw'])
        if parsed!=answer['parsed']:
            raise ValueError('原始回答与解析副本不同')
        checked=grid.validate(parsed,prepared,'with_RGB_grid')
        if answer.get('finish_reason')!='stop':
            checked['structure_valid']=False;checked['issues'].append('非正常结束')
        if checked!=answer['validation']:
            raise ValueError('网格引用校验不可重现')
        record={'source_file':base.rel(answer_file),'source_sha256':base.sha(answer_file),'source_kind':'correspondence_grid',
                'source_request_file':base.rel(request_file),'source_request_sha256':base.sha(request_file),
                'returned_model':answer.get('returned_model'),'source_response_id':answer.get('response_id'),
                'source_image_ids_seen':[i['image_id'] for i in request['images']],'source_images_seen':request['images'],
                'raw':answer['raw'],'parsed_model_claims':parsed,
                'program_validation':{'structure_valid':checked['structure_valid'],'issues':checked['issues']},
                'availability':'available_for_review' if checked['structure_valid'] else 'quarantined_invalid_reference',
                'trust':'仅可进入待核验上下文；格式、坐标或supported标签都不证明语义正确'}
        c=copy.deepcopy(old_case);c['images']=views;c['records']={'initial':copy.deepcopy(old_case['records']['initial']),'new_observation':record}
        c['scope']='已见开发点的真实观察版本回放；旧记录曾见RGB，不是仅IR初稿或现场新增采集'
        cases.append(c)
    obj={'version':VERSION,'created_utc':datetime.now(timezone.utc).isoformat(),'development_only':True,'cases':cases,
         'sources':{'old_package':base.rel(shared.PACKAGE),'old_package_sha256':base.sha(shared.PACKAGE),
                    'grid_manifest':base.rel(grid.MANIFEST),'grid_manifest_sha256':base.sha(grid.MANIFEST),
                    'grid_run':base.rel(run),'grid_summary_sha256':base.sha(run/'运行汇总.json')},
         'model_input_policy':{'human_reference_allowed':False,'posthoc_author_review_allowed':False,
                               'same_packet_for_both_flows':True,'source_claims_are_fallible':True},
         'case_policy':'保留三例网格条件的原始输出；不按语义正确筛除，不人工修正候选对象',
         'evidence_scope':'裁片只提供原像素视图，不增加独立证据；原始坐标与父图映射并存'}
    base.save(PACKAGE,obj,exclusive=True)
    print(json.dumps({'package':base.rel(PACKAGE),'sha256':base.sha(PACKAGE),'cases':[c['id'] for c in cases],
                      'new_records_available':[c['id'] for c in cases if c['records']['new_observation']['availability']=='available_for_review'],
                      'API_calls':0,'manual_answers_added':False},ensure_ascii=False))


class GridSharedVisualEvidence(shared.SharedVisualEvidence):
    def __init__(self,package=PACKAGE):
        super().__init__(package)
        if self.package['version']!=VERSION:
            raise ValueError('网格共同证据版本错误')

    def regions(self,cid):
        rows=super().regions(cid);images={i['image_id']:i for i in self.cases[cid]['images']}
        for row in rows.values():
            iid=row['image_id'];im=images.get(iid);box=row.get('box_pixels')
            if not im or box is None or not row['eligible']:
                continue
            parent=im.get('parent_image_id',iid);transform=im.get('transform')
            mapped=list(box)
            if transform:
                left,top,_,_=transform['crop_box_in_parent_pixels'];sx,sy=transform['scale_xy']
                mapped=[box[0]/sx+left,box[1]/sy+top,box[2]/sx+left,box[3]/sy+top]
            if parent not in images or not valid_mapped_box(mapped,images[parent]['size']):
                raise ValueError('登记区域无法按已知变换回到原图；不截断修补')
            row.update({'parent_image_id':parent,'box_in_original_pixels':mapped,'original_image_sha256':images[parent]['sha256'],
                        'source_family':self.cases[cid]['id']+'/'+parent,
                        'provenance_note':'同一source_family的原图与裁片不能计为独立采集'})
        return rows

    def catalog(self,cid):
        out=super().catalog(cid);out['interface_version']=VERSION
        table={im['image_id']:im for im in self.cases[cid]['images']}
        for item in out['images']:
            im=table[item['image_id']]
            for key in ('parent_image_id','transform'):
                if key in im:item[key]=im[key]
        return out

    def record(self,cid,record_id,requester,reason):
        record=self.cases[cid]['records'][record_id]
        if record.get('source_request_file') and base.sha(shared.safe_source(base.record_path(record['source_request_file'])))!=record['source_request_sha256']:
            raise ValueError('源视觉请求摘要变化')
        return super().record(cid,record_id,requester,reason)
