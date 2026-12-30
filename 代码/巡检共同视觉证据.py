"""冻结真实开发记录，给固定复核和角色协作提供相同的只读证据接口。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import json
import math
from pathlib import Path
import sys

import 巡检视觉自动取证 as base
import 巡检自动测点局部复读 as roi
import 巡检对应能力诊断 as diagnostic
import 巡检正向开发验收 as positive

STAGE = base.PROJECT / "实验/预实验/共同视觉证据接入"
PACKAGE = STAGE / "共同证据包_v1.json"
VERSION = "shared-visual-evidence-dev-v2.0"


def stable_hash(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def safe_source(path):
    path=path.resolve()
    if not path.is_relative_to(base.PROJECT.resolve()):raise ValueError("证据源超出项目目录")
    text=path.as_posix()
    if any(s in text for s in ("人工参考","人工评分参考","评分参考冻结","独立复核表","第二位复核者","首轮人工观察")):
        raise ValueError("评分参考不能进入模型证据目录")
    return path


def source_record(path,prepared,kind):
    path=safe_source(path);data=base.read(path);raw=data["raw"];parsed=json.loads(raw)
    images=data["request"]["images"]
    for im in images:
        if base.sha(safe_source(base.record_path(im["path"])))!=im["sha256"]:raise ValueError("模型所见图像摘要改变")
    if kind=="correspondence":
        case={"images":images,"point_candidate":prepared["detector"]["selected"]}
        validation=diagnostic.validate(parsed,case)
    elif kind=="visual_pixels":validation=roi.validate(raw,prepared)
    elif kind=="visual_normalized":validation=base.validate(raw,images)
    else:raise ValueError("未知观察结构")
    originals={im["image_id"]:im["sha256"] for im in images if im["image_id"] in ("IR","RGB")}
    if originals!={im["image_id"]:im["sha256"] for im in prepared["images"] if im["image_id"] in ("IR","RGB")}:
        raise ValueError("同一点位的原图不一致")
    return {"source_file":base.rel(path),"source_sha256":base.sha(path),"source_kind":kind,
            "returned_model":data.get("returned_model"),"source_response_id":data.get("provider_response_id"),
            "source_image_ids_seen":[im["image_id"] for im in images],"source_images_seen":images,
            "raw":raw,"parsed_model_claims":parsed,
            "program_validation":{"structure_valid":validation["structure_valid"],"issues":validation["issues"]},
            "availability":"available_for_review" if validation["structure_valid"] else "quarantined_invalid_reference",
            "trust":"模型主张；未作为人工正确答案或已确认事实"}


def freeze():
    if PACKAGE.exists():raise FileExistsError("共同证据包已冻结；变更请登记新版本，不覆盖")
    pbase=positive.STAGE/"运行结果/02_几何证据与两例正向检查"
    dbase=diagnostic.STAGE/"运行结果/01_固定两例_独立对应诊断"
    shared_base=base.HERE/"运行结果/07_像素坐标协议_三例开发测试"
    specs=[
        ("C01",pbase/"C01/自动定位与裁剪.json",pbase/"C01_自动取证.json","visual_pixels",dbase/"C01_fresh_回答.json","correspondence"),
        ("R03",shared_base/"R03/自动定位与裁剪.json",base.HERE/"运行结果/02_通用坐标约束_三例开发测试/R03_自动取证.json","visual_normalized",shared_base/"R03_自动取证.json","visual_pixels"),
        ("C03",pbase/"C03/自动定位与裁剪.json",pbase/"C03_自动取证.json","visual_pixels",dbase/"C03_fresh_回答.json","correspondence"),
    ]
    cases=[]
    for cid,prep_path,old,old_kind,new,new_kind in specs:
        prep_path=safe_source(prep_path);prepared=base.read(prep_path)
        images=prepared["images"]
        for im in images:
            if base.sha(safe_source(base.record_path(im["path"])))!=im["sha256"]:raise ValueError("原图或自动局部图变化")
        records={"initial":source_record(old,prepared,old_kind),"new_observation":source_record(new,prepared,new_kind)}
        cases.append({"id":cid,"development_only":True,"images":images,
                      "automatic_preparation":{"path":base.rel(prep_path),"sha256":base.sha(prep_path)},
                      "marker_candidate":prepared["detector"]["selected"],"records":records,
                      "scope":"同一既有原图上的模型观察版本回放；不视为新增现场证据或仅红外初稿"})
    obj={"version":VERSION,"created_utc":datetime.now(timezone.utc).isoformat(),"development_only":True,
         "cases":cases,"case_selection":"三条已有开发记录覆盖可评审候选、读数错误回放和无效引用隔离；不用于总体估计",
         "model_input_policy":{"manual_reference_allowed":False,"old_decision_in_visual_collection":False,
                               "program_validation_is_semantic_truth":False,"same_packet_for_both_flows":True},
         "shared_access_policy":{"allowed_images":"目录中登记的真实原图及自动局部图",
                                 "allowed_records":["initial","new_observation"],"arbitrary_filesystem_access":False,
                                 "quarantined_claims_can_support_final_write":False},
         "not_established":["尚未运行新设置的固定复核与角色协作比较","本冻结不代替正式盲评","C01与R03初稿都曾见过RGB，不能倒写成仅红外阶段"]}
    base.save(PACKAGE,obj,exclusive=True)
    print(json.dumps({"package":base.rel(PACKAGE),"sha256":base.sha(PACKAGE),"cases":[c["id"] for c in cases],
                      "quarantined":[c["id"] for c in cases if c["records"]["new_observation"]["availability"]!="available_for_review"],"API_calls":0},ensure_ascii=False))


class SharedVisualEvidence:
    """相同目录和权限；只返回证据与模型主张，不提供独立评分参考。"""
    def __init__(self,package=PACKAGE):
        self.path=package;self.package=base.read(package);self.package_sha256=base.sha(package)
        self.cases={c["id"]:c for c in self.package["cases"]};self.history=[]
        if not self.package["development_only"]:raise ValueError("此接口当前仅为开发版")

    def regions(self,cid):
        """区域取自已冻结的源字段；只转换明确声明的单位，不猜测、裁切或修复越界。"""
        c=self.cases[cid];images={im["image_id"]:im for im in c["images"]};out={}
        for iid,im in images.items():
            key=f"{cid}/image/{iid}/full"
            out[key]={"region_id":key,"image_id":iid,"record_id":None,"box_pixels":[0,0,*im["size"]],
                      "source_coordinate_system":"image_pixels","eligible":True,"image_sha256":im["sha256"]}
        for rid,record in c["records"].items():
            kind=record["source_kind"];raw=record["parsed_model_claims"]
            units="normalized_0_to_1000" if kind=="visual_normalized" else "image_pixels"
            candidates=[]
            if kind=="visual_normalized":
                marker=raw.get("red_cross",{});candidates.extend([("marker",marker.get("image"),marker.get("box")),("reading",marker.get("image"),marker.get("reading_box"))])
                candidates.extend((o["id"],o.get("image"),o.get("box")) for o in raw.get("observations",[]))
            elif kind=="visual_pixels":
                reading=raw.get("reading",{});iid=reading.get("source_ref")
                if iid in images:candidates.append(("reading",iid,[0,0,*images[iid]["size"]]))
                candidates.extend((o["id"],o.get("image_id"),o.get("box_pixels")) for o in raw.get("observations",[]))
            else:
                point=raw.get("IR_point_evidence",{});candidates.append(("point",point.get("image_id"),point.get("box_pixels")))
                for p in raw.get("landmark_pairs",[]):
                    for mode in ("IR","RGB"):
                        r=p.get(mode,{})
                        candidates.append((p["id"]+"_"+mode,r.get("image_id"),r.get("box_pixels")))
                r=raw.get("RGB_object_evidence")
                if isinstance(r,dict):candidates.append(("RGB_object",r.get("image_id"),r.get("box_pixels")))
            for label,iid,source_box in candidates:
                if source_box is None:continue
                key=f"{cid}/{rid}/{label}";valid=(iid in images and isinstance(source_box,list) and len(source_box)==4 and all(type(v)in(int,float) and math.isfinite(v) for v in source_box))
                pixel=None;issue=None
                if valid:
                    w,h=images[iid]["size"]
                    if units=="normalized_0_to_1000":
                        valid=all(0<=v<=1000 for v in source_box)
                        if valid:pixel=[source_box[0]*w/1000,source_box[1]*h/1000,source_box[2]*w/1000,source_box[3]*h/1000]
                    else:pixel=list(source_box)
                    valid=valid and pixel is not None and 0<=pixel[0]<pixel[2]<=w and 0<=pixel[1]<pixel[3]<=h
                if not valid:issue="源区域无效，未猜测单位或截断坐标"
                out[key]={"region_id":key,"image_id":iid,"record_id":rid,"source_field":label,"source_coordinate_system":units,
                          "source_box":source_box,"box_pixels":pixel,"eligible":bool(valid and record["availability"]=="available_for_review"),
                          "issue":issue,"record_availability":record["availability"],"source_sha256":record["source_sha256"],
                          "image_sha256":images[iid]["sha256"] if iid in images else None}
        return out

    def resolve_regions(self,cid,region_ids,seen_image_ids,seen_record_ids):
        table=self.regions(cid);issues=[];resolved=[]
        if not isinstance(region_ids,list) or not region_ids:return {"eligible":False,"issues":["区域引用为空"],"resolved":[]}
        for key in region_ids:
            if not isinstance(key,str) or key not in table:issues.append("区域编号不存在");continue
            r=table[key]
            if not r["eligible"]:issues.append("区域或其源记录已隔离: "+key);continue
            if r["image_id"] not in seen_image_ids:issues.append("原图尚未实际提供: "+key);continue
            if r["record_id"] and r["record_id"] not in seen_record_ids:issues.append("源观察尚未读取: "+key);continue
            resolved.append(r)
        return {"eligible":not issues,"issues":issues,"resolved":resolved,
                "semantic_acceptance":"pending；区域解析不判断物体归属"}

    def catalog(self,cid):
        c=self.cases[cid]
        return {"case_id":cid,"package_sha256":self.package_sha256,"interface_version":VERSION,
                "images":[{"image_id":im["image_id"],"size":im["size"],"sha256":im["sha256"]} for im in c["images"]],
                "records":[{"record_id":key,"availability":record["availability"],"program_issues":record["program_validation"]["issues"]} for key,record in c["records"].items()]}

    def image(self,cid,image_id,requester,reason):
        im=next((x for x in self.cases[cid]["images"] if x["image_id"]==image_id),None)
        if im is None:raise KeyError("未登记的图像")
        if base.sha(safe_source(base.record_path(im["path"])))!=im["sha256"]:raise ValueError("图像变化")
        self.history.append({"action":"local_image_read","requester":requester,"reason":reason,"case_id":cid,"image_id":image_id,"sha256":im["sha256"]})
        return dict(im)

    def record(self,cid,record_id,requester,reason):
        record=self.cases[cid]["records"][record_id]
        if base.sha(safe_source(base.record_path(record["source_file"])))!=record["source_sha256"]:raise ValueError("源模型回答变化")
        self.history.append({"action":"local_record_read","requester":requester,"reason":reason,"case_id":cid,"record_id":record_id,
                             "availability":record["availability"],"sha256":record["source_sha256"]})
        if record["availability"]!="available_for_review":
            return {"record_id":record_id,"availability":record["availability"],"program_issues":record["program_validation"]["issues"],
                    "source_sha256":record["source_sha256"],"final_support_allowed":False,
                    "note":"无效原话保留在源文件及冻结包中，不静默修补为可用证据"}
        units="normalized_0_to_1000" if record["source_kind"]=="visual_normalized" else "image_pixels"
        return {"record_id":record_id,"availability":record["availability"],"source_sha256":record["source_sha256"],
                "source_kind":record["source_kind"],"source_coordinate_system":units,
                "registered_regions":[r for r in self.regions(cid).values() if r["record_id"]==record_id],
                "raw":record["raw"],"model_claims":record["parsed_model_claims"],"source_image_ids_seen":record["source_image_ids_seen"],
                "final_support_allowed":True,"trust":"仅允许进入待核验上下文，不代表事实正确"}

    def check_write_references(self,cid,record_ids):
        issues=[]
        if not isinstance(record_ids,list) or not record_ids or any(not isinstance(rid,str) for rid in record_ids):
            return {"references_eligible":False,"issues":["写入须引用至少一条已登记观察"],"semantic_acceptance":"pending"}
        for rid in record_ids:
            r=self.cases[cid]["records"].get(rid)
            if r is None:issues.append("未登记的观察引用: "+rid)
            elif r["availability"]!="available_for_review":issues.append("隔离观察不得支持最终写入: "+rid)
        return {"references_eligible":not issues,"issues":issues,"semantic_acceptance":"pending；引用有效不代表结论获支持"}


def check():
    first=SharedVisualEvidence();second=SharedVisualEvidence();rows=[]
    for cid in first.cases:
        cat=first.catalog(cid)
        if stable_hash(cat)!=stable_hash(second.catalog(cid)):raise AssertionError("两接口目录不同")
        a={};b={}
        for im in cat["images"]:a[im["image_id"]]=first.image(cid,im["image_id"],"离线接口测试A","读取真实文件，不调用模型")
        for im in reversed(cat["images"]):b[im["image_id"]]=second.image(cid,im["image_id"],"离线接口测试B","换序读取相同文件，不调用模型")
        assert stable_hash(a)==stable_hash(b)
        ra={r["record_id"]:first.record(cid,r["record_id"],"离线接口测试A","读取相同源观察") for r in cat["records"]}
        rb={r["record_id"]:second.record(cid,r["record_id"],"离线接口测试B","读取相同源观察") for r in reversed(cat["records"])}
        assert stable_hash(ra)==stable_hash(rb)
        for rid,value in ra.items():
            guard=first.check_write_references(cid,[rid]);assert guard["references_eligible"]==value["final_support_allowed"]
        rows.append({"case_id":cid,"same_catalog":True,"same_image_payloads":True,"same_model_records":True,
                     "source_records":{rid:rec["availability"] for rid,rec in ra.items()}})
    assert first.cases["C03"]["records"]["new_observation"]["availability"]=="quarantined_invalid_reference"
    stamp=datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S_%f")
    out=STAGE/"运行结果"/stamp;out.mkdir(parents=True,exist_ok=False)
    (out/"共同证据接口快照.py").write_bytes(Path(__file__).read_bytes())
    report={"checked_utc":datetime.now(timezone.utc).isoformat(),"package_sha256":first.package_sha256,
            "scope":"真实文件的本地接口契约自检，不是两条模型流程的实验输出","model_calls":0,"model_generated_queries":0,
            "cases":rows,"local_access_log_A":first.history,"local_access_log_B":second.history,
            "remaining":["新设置的模型配对闭环尚未运行","正式参考未通过本程序读取或冻结","所有开发失败仍保留"]}
    base.save(out/"离线接口核查.json",report,exclusive=True)
    print(json.dumps({"cases":len(rows),"same_access_contract":True,"invalid_C03_write_blocked":True,
                      "model_calls":0,"report":base.rel(out/"离线接口核查.json")},ensure_ascii=False))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    action=parser.add_mutually_exclusive_group(required=True);action.add_argument("--freeze",action="store_true");action.add_argument("--check",action="store_true");action.add_argument("--catalog",action="store_true")
    args=parser.parse_args()
    if args.freeze:freeze()
    elif args.check:check()
    else:
        service=SharedVisualEvidence()
        for cid in service.cases:print(json.dumps(service.catalog(cid),ensure_ascii=False))


if __name__=="__main__":
    try:main()
    except Exception as exc:
        print(f"停止: {type(exc).__name__}: {exc}",file=sys.stderr);raise SystemExit(1)
