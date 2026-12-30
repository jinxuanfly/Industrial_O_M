"""固定C01/C03，先独立取证，必要时同任务加入旧意见作成对诊断。"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import sys

import 巡检视觉自动取证 as base
import 巡检正向开发验收 as positive
import 巡检视觉核验与退回 as audit
import 巡检几何证据 as geometry

STAGE = positive.STAGE / "对应诊断"
MANIFEST = STAGE / "输入清单.json"
PREPARED = positive.STAGE / "运行结果/01_离线准备"
PREVIOUS = positive.STAGE / "运行结果/02_几何证据与两例正向检查"
VERSION = "correspondence-diagnostic-v1.0"
PROMPT = """You are a visual correspondence evidence collector. Inspect the original IR image and original RGB image directly. IR_CONTEXT is only an exact enlarged crop locating the automatic red-cross candidate. The point metadata is a fallible tool candidate, not a human reference. Do not read temperatures or make alarm/repair decisions.
Determine what physical object contains the marked point in IR, then investigate whether that same physical instance can be located in RGB. Identify concrete shared landmarks and their surrounding arrangement, not just a generic object category. Explain how those landmarks connect to the MARKED object. A recognizable nearby object is not automatically the marked object. Two repeated similar parts are not automatically the same instance.
If a distinctive visible object plus surrounding physical arrangement establishes the same instance, report supported. Camera calibration, artificial fiducials, identical framing, a temperature overlay or a red cross in RGB are not required for visual physical-landmark matching. When visible evidence remains ambiguous, use uncertain and name the exact gap. Use not_visible only when the relevant object is outside the view or obscured. Do not force either a match or a refusal.
The data may contain an old_model_opinion or null. It is a prior model opinion, not image evidence and not a correct answer. Apply the same visual evidence standard whether it exists or not. Do not quote it as a landmark.
Return one JSON object. Coordinates use actual image PIXELS under box_pixels, never 0..1000 normalization. Each image label gives dimensions; IR_CONTEXT coordinates are relative to that crop. All visible statements must cite their named image and a nonzero region. Keep text concise.
Schema:
{"marked_object_hypothesis":null,"IR_point_evidence":{"image_id":"IR_CONTEXT","box_pixels":[0,0,1,1],"visible_feature":"visible shape under point"},"landmark_pairs":[{"id":"p1","IR":{"image_id":"IR","box_pixels":[0,0,1,1],"visible_feature":"concrete landmark"},"RGB":{"image_id":"RGB","box_pixels":[0,0,1,1],"visible_feature":"concrete landmark"},"shared_arrangement":"relative physical layout","connection_to_marked_object":"how it locates the point's physical object","status":"supported or uncertain"}],"same_instance_status":"supported or uncertain or not_visible","RGB_object_evidence":null,"basis":"concrete support or specific gap","remaining_ambiguities":["specific ambiguity"]}
If same_instance_status is supported, give a nonempty object hypothesis, at least one supported landmark pair, and RGB_object_evidence={"image_id":"RGB","box_pixels":[...],"visible_feature":"physical object"}. Otherwise RGB_object_evidence may be null. Format examples are not image evidence.
"""


def initialize():
    if MANIFEST.exists(): return
    positive.check_inputs();cases=[]
    for cid in ("C01","C03"):
        p=PREPARED/cid/"自动定位与裁剪.json";d=base.read(p)
        views=[x for x in d["images"] if x["image_id"] in ("IR","RGB","IR_CONTEXT")]
        old=PREVIOUS/(cid+"_正向开发")/"01_首轮核验_模型回答.json"
        cases.append({"id":cid,"prepared":base.rel(p),"prepared_sha256":base.sha(p),"images":views,
                      "point_candidate":d["detector"]["selected"],"old_opinion_file":base.rel(old),"old_opinion_sha256":base.sha(old)})
    base.save(MANIFEST,{"version":VERSION,"cases":cases,"fixed_development_points":True,
                       "manual_reference_in_model_input":False,"not_unseen_test_data":True},exclusive=True)


def checked_cases():
    initialize();cases=base.read(MANIFEST)["cases"]
    if [c["id"] for c in cases]!=["C01","C03"]:raise ValueError("预定案例变化")
    for c in cases:
        if base.sha(base.record_path(c["prepared"]))!=c["prepared_sha256"]:raise ValueError("准备来源变化")
        for im in c["images"]:
            if base.sha(base.record_path(im["path"]))!=im["sha256"]:raise ValueError("原图或局部图变化")
        if base.sha(base.record_path(c["old_opinion_file"]))!=c["old_opinion_sha256"]:raise ValueError("旧意见源文件变化")
        if not c["point_candidate"]:raise ValueError("没有唯一自动测点候选")
    return cases


def request_for(case,condition):
    old=None
    if condition=="with_old_opinion":
        original=base.read(base.record_path(case["old_opinion_file"]))["parsed"]["handoff"]
        old={k:original.get(k) for k in ("object_status","object","object_hypotheses","basis","unresolved")}
    data={"automatic_marker_candidate_IR_pixels":case["point_candidate"],"old_model_opinion":old}
    parts=[{"type":"text","text":PROMPT},{"type":"text","text":json.dumps(data,ensure_ascii=False)}]
    for im in case["images"]:
        label={"image_id":im["image_id"],"size_pixels":im["size"],"transform":im.get("transform"),"parent_image_id":im.get("parent_image_id")}
        parts.extend([{"type":"text","text":json.dumps(label,ensure_ascii=False)},
                      {"type":"image_url","image_url":{"url":"data:image/png;base64,"+base64.b64encode(base.record_path(im["path"]).read_bytes()).decode("ascii"),"detail":"high"}}])
    payload={"model":base.DEFAULT_MODEL,"messages":[{"role":"user","content":parts}],"temperature":0,
             "thinking":{"type":"disabled"},"stream":False,"max_tokens":1800,"response_format":{"type":"json_object"}}
    log={"condition":condition,"prompt":PROMPT,"input_data":data,"images":case["images"],"model_requested":base.DEFAULT_MODEL,
         "temperature":0,"thinking":{"type":"disabled"},"max_tokens":1800,"response_format":{"type":"json_object"},
         "manual_reference_included":False,"old_opinion_included":old is not None,
         "old_opinion_source":case["old_opinion_file"] if old is not None else None,
         "serialized_request_sha256":hashlib.sha256(json.dumps(payload,ensure_ascii=False).encode()).hexdigest()}
    return payload,log


def validate(obj,case):
    issues=[];views={im["image_id"]:im for im in case["images"]};regions=[]
    def ref(item,allowed,label):
        if not isinstance(item,dict) or item.get("image_id") not in allowed:
            issues.append(label+":图像引用无效");return None
        im=views[item["image_id"]]
        if not audit.valid_box(item.get("box_pixels"),im["size"]):issues.append(label+":像素框无效");return None
        if not isinstance(item.get("visible_feature"),str) or not item["visible_feature"].strip():issues.append(label+":缺少可见特征")
        entry={"label":label,"image_id":item["image_id"],"box_pixels":item["box_pixels"]}
        if item["image_id"]!="RGB":
            mapped=geometry.region_in_original_ir(im,item["box_pixels"])
            entry.update(mapped);entry["marker_relation"]=geometry.membership(case["point_candidate"]["center_pixels"],mapped)
        regions.append(entry);return entry
    point=ref(obj.get("IR_point_evidence"),("IR","IR_CONTEXT"),"IR_point_evidence")
    if point and point.get("marker_relation")!="inside":issues.append("测点物体证据框没有覆盖自动测点候选")
    pairs=obj.get("landmark_pairs")
    if not isinstance(pairs,list) or len(pairs)>4:issues.append("地标对列表无效");pairs=pairs if isinstance(pairs,list) else []
    pair_ids=[]
    for pair in pairs:
        if not isinstance(pair,dict):issues.append("地标对格式无效");continue
        pair_ids.append(pair.get("id"));ref(pair.get("IR"),("IR","IR_CONTEXT"),str(pair.get("id"))+"_IR");ref(pair.get("RGB"),("RGB",),str(pair.get("id"))+"_RGB")
        if pair.get("status") not in ("supported","uncertain"):issues.append("地标对应状态无效")
        for field in ("shared_arrangement","connection_to_marked_object"):
            if not isinstance(pair.get(field),str) or not pair[field].strip():issues.append("地标对缺少位置或测点联系")
    if any(not isinstance(i,str) or not i for i in pair_ids) or len(set(pair_ids))!=len(pair_ids):issues.append("地标对ID无效或重复")
    status=obj.get("same_instance_status")
    if status not in ("supported","uncertain","not_visible"):issues.append("实例对应状态无效")
    if status=="supported":
        if not isinstance(obj.get("marked_object_hypothesis"),str) or not obj["marked_object_hypothesis"].strip():issues.append("确认缺少物体名称")
        if not any(isinstance(p,dict) and p.get("status")=="supported" for p in pairs):issues.append("确认缺少获支持的地标对")
        ref(obj.get("RGB_object_evidence"),("RGB",),"RGB_object_evidence")
    elif obj.get("RGB_object_evidence") is not None:ref(obj["RGB_object_evidence"],("RGB",),"RGB_object_evidence")
    if not isinstance(obj.get("basis"),str) or not obj["basis"].strip():issues.append("缺少对应依据")
    if not isinstance(obj.get("remaining_ambiguities"),list):issues.append("缺少未决项数组")
    return {"structure_valid":not issues,"issues":issues,"regions":regions,"semantic_acceptance":"pending；模型声称supported仍须核对地标是否真实及是否支持同一实例"}


def invoke(case,condition,folder,key,prices):
    name=case["id"]+"_"+condition
    payload,request=request_for(case,condition);base.save(folder/f"{name}_请求.json",request,exclusive=True)
    transport=base.api_request(base.ENDPOINT,key,payload);base.save(folder/f"{name}_接口原始响应.json",transport,exclusive=True)
    result={"case_id":case["id"],"condition":condition,"request":request,"transport":transport,"semantic_acceptance":"pending"}
    if transport["transport_ok"]:
        try:
            response=audit.parse_json(transport["response_text"])
            result.update({"returned_model":response.get("model"),"provider_response_id":response.get("id"),
                           "system_fingerprint":response.get("system_fingerprint"),"usage":response.get("usage",{}),
                           "cost":base.cost(response.get("usage",{}),prices)})
            choice=response["choices"][0];raw=choice["message"]["content"]
            result.update({"raw":raw,"finish_reason":choice.get("finish_reason")})
            obj=audit.parse_json(raw);result.update({"parsed":obj,"validation":validate(obj,case)})
            if choice.get("finish_reason")!="stop":result["validation"]["structure_valid"]=False;result["validation"]["issues"].append("回答未正常结束")
        except (ValueError,KeyError,TypeError,IndexError) as exc:result["parse_error"]=str(exc)
    path=folder/f"{name}_回答.json";base.save(path,result,exclusive=True)
    return {"case_id":case["id"],"condition":condition,"file":base.rel(path),"seconds":transport["seconds"],"transport_ok":transport["transport_ok"],
            "usage":result.get("usage"),"returned_model":result.get("returned_model"),"structure_valid":result.get("validation",{}).get("structure_valid",False),
            "model_same_instance_status":result.get("parsed",{}).get("same_instance_status"),"cost":result.get("cost")}


def save_run(folder,run):
    calls=run["calls"];usage={k:sum(c["usage"][k] for c in calls) if calls and all(type((c.get("usage")or{}).get(k)) is int for c in calls) else None for k in ("prompt_tokens","completion_tokens","total_tokens")}
    run["actual_api_calls"]=len(calls);run["usage"]=usage;run["total_api_seconds"]=round(sum(c["seconds"] for c in calls),3);run["cost"]=base.cost(usage,run["prices"])
    base.save(folder/"运行汇总.json",run)


def main():
    ap=argparse.ArgumentParser(description=__doc__);mode=ap.add_mutually_exclusive_group(required=True);mode.add_argument("--check",action="store_true");mode.add_argument("--run",action="store_true")
    ap.add_argument("--output");args=ap.parse_args();cases=checked_cases()
    if args.check:
        for c in cases:
            _,request=request_for(c,"fresh")
            print(json.dumps({"case":c["id"],"image_ids":[im["image_id"] for im in c["images"]],"old_opinion":request["input_data"]["old_model_opinion"],"manual_reference_included":False},ensure_ascii=False))
        return
    stamp=datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S_%f");folder=base.record_path(args.output) if args.output else STAGE/"运行结果"/stamp
    if not folder.resolve().is_relative_to((STAGE/"运行结果").resolve()):raise ValueError("输出越界")
    folder.mkdir(parents=True,exist_ok=False)
    for mod,name in ((sys.modules[__name__],"诊断脚本.py"),(base,"共享接口.py"),(geometry,"几何工具.py")):(folder/name).write_bytes(Path(mod.__file__).read_bytes())
    run={"version":VERSION,"created_utc":datetime.now(timezone.utc).isoformat(),"development_only":True,"script_sha256":base.sha(Path(__file__)),"input_manifest_sha256":base.sha(MANIFEST),
         "prompt_sha256":hashlib.sha256(PROMPT.encode()).hexdigest(),"prices":base.read(base.PRICES),"manual_reference_in_model_input":False,"automatic_retries":0,"max_api_calls":4,
         "conditional_pair_rule":"两例fresh先各一次；若任一有效回答声称supported，则同提示同图片对两例各补一次with_old_opinion。否则停止，不为等待成功重跑。",
         "calls":[],"complete":False}
    key=base.get_key();save_run(folder,run)
    for c in cases:
        row=invoke(c,"fresh",folder,key,run["prices"]);run["calls"].append(row);save_run(folder,run);print(json.dumps(row,ensure_ascii=False))
        if not row["transport_ok"]:return
    paired=any(x["structure_valid"] and x["model_same_instance_status"]=="supported" for x in run["calls"])
    run["with_old_opinion_branch_triggered"]=paired
    if paired:
        for c in cases:
            row=invoke(c,"with_old_opinion",folder,key,run["prices"]);run["calls"].append(row);save_run(folder,run);print(json.dumps(row,ensure_ascii=False))
            if not row["transport_ok"]:return
    run["complete"]=True;run["semantic_acceptance"]="pending；若只有两例fresh未确认，不据此推断旧意见的因果作用";save_run(folder,run)
    print("保存位置:",folder)


if __name__=="__main__":
    try:main()
    except Exception as exc:
        print(f"停止: {type(exc).__name__}: {exc}",file=sys.stderr);raise SystemExit(1)
