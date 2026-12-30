"""接收F05-F08已更新原表；保留首次快照，按人和正文阶段比对，不调用模型。"""
from pathlib import Path
from datetime import datetime, timezone, timedelta
import json
import hashlib
import 巡检独立参考接收核查 as parser

ROOT = Path(__file__).resolve().parent.parent
BASE = ROOT / '实验/正式更正实验候选/F05_F08独立参考准备'
PLAN = ROOT / '论文/主实验准入与排期_20261120.json'


def read(p):
    return json.loads(p.read_text(encoding='utf-8-sig'))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def save(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('x', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2); f.write('\n')


def main():
    first = ROOT / read(PLAN)['reference_intake']['receipt']
    manifest = read(first / '接收清单.json')
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d_%H%M%S_%f')
    out = BASE / '独立参考接收' / ('修订接收_' + stamp)
    out.mkdir(parents=True, exist_ok=False)
    first_forms = []; revised_forms = []; receipt = []
    for entry in manifest['files']:
        if sha(ROOT / entry['snapshot']) != entry['sha256']:
            raise ValueError('首次封存原件变化，停止，不用修订覆盖')
        first_forms.append(parser.parse_form(entry))
        source = ROOT / entry['source']
        data = source.read_bytes(); digest = hashlib.sha256(data).hexdigest()
        stat = source.stat()
        snapshot = out / '提交修订' / source.parent.name / source.name
        snapshot.parent.mkdir(parents=True); snapshot.write_bytes(data)
        if sha(snapshot) != digest or sha(source) != digest:
            raise ValueError('接收期间文件变化，停止')
        updated = {'source': str(source.relative_to(ROOT)), 'snapshot': str(snapshot.relative_to(ROOT)),
                   'sha256': digest, 'bytes': len(data),
                   'source_mtime_utc': datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                   'file_mtime_is_not_revision_time': True,
                   'same_path_first_snapshot': entry['snapshot']}
        receipt.append(updated); revised_forms.append(parser.parse_form(updated))
    old_index = {(f['reviewer_id'], f['declared_phase']): f for f in first_forms}
    new_index = {(f['reviewer_id'], f['declared_phase']): f for f in revised_forms}
    expected = {(p, s) for p in ['L','uu'] for s in [1,2]}
    if set(old_index) != expected or set(new_index) != expected:
        raise ValueError('人员或阶段不齐全，不能按文件夹名称猜测')
    # 使快照的原图相对链接继续可打开，不查看图片内容。
    images = read(first / '接收核查.json')['original_images']
    image_copies = []
    for im in images:
        source = ROOT / im['copy']
        if sha(source) != im['sha256']: raise ValueError('已封存原帧变化')
        dest = out / '提交修订/图片' / source.name
        dest.parent.mkdir(parents=True, exist_ok=True); dest.write_bytes(source.read_bytes())
        image_copies.append({'snapshot': str(dest.relative_to(ROOT)), 'sha256': sha(dest)})
    fields = {1: ['reading_literal','point_description_literal','candidate_certainty_literal','basis_literal','time_literal'],
              2: ['reading_literal','object_literal','same_instance_literal','basis_literal','new_information_literal','time_literal']}
    deltas = []; matching = []; old_lookup = {}; new_lookup = {}
    for key in sorted(expected):
        before, after = old_index[key], new_index[key]
        matching.append({'reviewer_id':key[0],'phase':key[1],'first_source':before['source'],
                         'revision_source':after['source'], 'matched_by':'表内复核者代号与正文阶段，非文件夹名'})
        for b, a in zip(before['rows'], after['rows']):
            if b['case_id'] != a['case_id']: raise ValueError('点位顺序变化')
            k = (*key, a['case_id']); old_lookup[k] = b; new_lookup[k] = a
            for field in fields[key[1]]:
                if b.get(field) != a.get(field):
                    deltas.append({'reviewer_id':key[0],'phase':key[1],'case_id':a['case_id'],
                                   'field':field,'before_literal':b.get(field),'after_literal':a.get(field)})
    agreement = []
    for cid in ['F05','F06','F07','F08']:
        b = {p:old_lookup[(p,2,cid)] for p in ['L','uu']}
        a = {p:new_lookup[(p,2,cid)] for p in ['L','uu']}
        agreement.append({'case_id':cid,
            'first_joint_objects':{p:r['object_literal'] for p,r in b.items()},
            'updated_joint_objects':{p:r['object_literal'] for p,r in a.items()},
            'first_same_instance_literal':{p:r['same_instance_literal'] for p,r in b.items()},
            'updated_same_instance_literal':{p:r['same_instance_literal'] for p,r in a.items()},
            'first_literal_agrees':b['L']['same_instance_literal']==b['uu']['same_instance_literal'],
            'updated_literal_agrees':a['L']['same_instance_literal']==a['uu']['same_instance_literal'],
            'updated_explicit_categories':{p:r['explicit_category'] for p,r in a.items()},
            'reference_truth_or_consensus_automatically_assigned':False})
    provenance = {'recorded_utc':datetime.now(timezone.utc).isoformat(),
        'source':'本轮用户实际消息和异步问题回复',
        'user_revision_message':'F05–F08没有进行补充但是之前收集的结果进行了更新',
        'user_authorship_reply':'两位各自独立更新，未互看、讨论或查看模型判断',
        'user_stage1_RGB_reply':'没有看过RGB',
        'exact_revision_time_self_report':None,
        'interpretation':'按用户说明登记本次分别独立修订与第1阶段修改时未看RGB；未将旧表日期或mtime当本次修改时间。',
        'first_IR_reference_policy':'首次封存的IR表仍是原始阶段判断；本次IR文字与把握变化另存，不倒写或替换原始版本。',
        'independence_evidence':'用户说明与表内自报，不构成外部核实',
        'human_reference_in_model_input':False}
    save(out / '用户修订说明.json', provenance)
    save(out / '修订接收清单.json', {'received_utc':datetime.now(timezone.utc).isoformat(),
        'kind':'对原四表更新的接收，不是补充空表提交，不是新的首次填写',
        'first_receipt':str(first.relative_to(ROOT)), 'files':receipt, 'image_copies':image_copies,
        'live_forms_rewritten_by_assistant':False,'API_calls':0})
    audit = {'created_utc':datetime.now(timezone.utc).isoformat(),'reviewer_ids':['L','uu'],
        'revised_forms':revised_forms, 'first_forms':first_forms, 'matching':matching,
        'delta_cells':deltas,'delta_cell_count':len(deltas),
        'reading_numeric_changes':sum(old_lookup[k]['reading_numeric'] != new_lookup[k]['reading_numeric'] for k in old_lookup),
        'first_folder_body_mismatches':sum(f['folder_phase']!=f['declared_phase'] for f in first_forms),
        'updated_folder_body_mismatches':sum(f['folder_phase']!=f['declared_phase'] for f in revised_forms),
        'joint_text_comparison':agreement,
        'first_literal_same_instance_agreement_count':sum(r['first_literal_agrees'] for r in agreement),
        'updated_literal_same_instance_agreement_count':sum(r['updated_literal_agrees'] for r in agreement),
        'agreement_is_not_accuracy':True,'revision_not_original_blind_reference':True,
        'initial_IR_primary_versions':{p:old_index[(p,1)]['snapshot'] for p in ['L','uu']},
        'final_reference_labels_created':0,'final_reference_frozen':False,'semantic_adjudication_done':False,
        'API_calls':0,'model_results_used':False,'formal_images_visually_reviewed':False,
        'reference_documents_not_for_model_input':True}
    save(out / '修订差异核查.json', audit)
    (out / '接收脚本快照.py').write_bytes(Path(__file__).read_bytes())
    # 首次快照与刚收到的修订再次核对，防止流程自身覆盖真实材料。
    for entry in manifest['files']:
        if sha(ROOT / entry['snapshot']) != entry['sha256']: raise ValueError('首次原件变更')
    for entry in receipt:
        if sha(ROOT / entry['snapshot']) != entry['sha256'] or sha(ROOT / entry['source']) != entry['sha256']:
            raise ValueError('修订接收前后不一致')
    save(out / '归档核查.json', {'API_calls':0,'first_forms_unchanged':4,'revised_forms_snapshot_intact':4,
        'live_forms_unchanged_by_assistant':True,'stage_rows_each_version':16,'reference_labels_created':0,
        'body_stage_matching_used':True,'image_links_preserved_without_visual_review':8,
        'user_provenance_preserved':True,'final_reference_frozen':False})
    print(json.dumps({'revision_directory':str(out.relative_to(ROOT)), 'received_forms':4,
        'delta_cells':len(deltas),'reading_numeric_changes':audit['reading_numeric_changes'],
        'first_literal_agreement':audit['first_literal_same_instance_agreement_count'],
        'updated_literal_agreement':audit['updated_literal_same_instance_agreement_count'],
        'first_folder_body_mismatches':audit['first_folder_body_mismatches'],
        'updated_folder_body_mismatches':audit['updated_folder_body_mismatches'],
        'API_calls':0,'final_reference_frozen':False}, ensure_ascii=False))


if __name__=='__main__': main()
