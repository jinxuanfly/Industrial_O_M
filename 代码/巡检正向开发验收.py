"""C01/C03已有材料的正向开发检查，配合R03几何基准；不读取人工参考。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import sys

from PIL import Image
import 巡检视觉自动取证 as base
import 巡检自动测点局部复读 as roi
import 巡检视觉核验与退回 as audit
import 巡检几何证据 as geometry

STAGE = audit.AUDIT_DIR / "几何核查与正向验收"
INPUTS = STAGE / "输入清单.json"
VERSION = "positive-development-v1.0"


def initialize():
    if INPUTS.exists(): return
    path=base.PROJECT/"实验/正式更正实验候选/来源与筛查记录.json"
    original=base.read(path);cases=[]
    for cid in ("C01","C03"):
        row=next(x for x in original["screened_cases"] if x["id"]==cid)
        images=[]
        for mode in ("IR","RGB"):
            s=row["sources"][mode];p=base.record_path(s["image"])
            if base.sha(p)!=s["image_sha256"]:raise ValueError("原图摘要与既有来源不符")
            with Image.open(p) as im:
                size=list(im.size);pixel_sha=hashlib.sha256(im.convert("RGB").tobytes()).hexdigest()
            images.append({"image_id":mode,"path":base.rel(p),"sha256":base.sha(p),"size":size,
                           "format":"PNG","bytes":p.stat().st_size,"decoded_rgb_sha256":pixel_sha,
                           "source_video":{k:s[k] for k in ("video","video_sha256","frame","seconds_in_video")}})
        cases.append({"id":cid,"development_only":True,"images":images})
    base.save(INPUTS,{"version":VERSION,"source_file":base.rel(path),"source_sha256":base.sha(path),
                      "cases":cases,"manual_answer_included":False,"former_candidates_now_development":True},exclusive=True)


def check_inputs():
    initialize();data=base.read(INPUTS)
    if [x["id"] for x in data["cases"]]!=["C01","C03"]:raise ValueError("预定点位发生变化")
    if base.sha(base.record_path(data["source_file"]))!=data["source_sha256"]:raise ValueError("原始来源文件变化")
    for c in data["cases"]:
        for im in c["images"]:
            if base.sha(base.record_path(im["path"]))!=im["sha256"]:raise ValueError("原图变化")
    return data["cases"]


def snapshot(folder):
    for mod,name in ((sys.modules[__name__],"正向检查脚本.py"),(base,"共享接口.py"),(roi,"取证工具.py"),(audit,"核验流程.py"),(geometry,"几何工具.py")):
        (folder/name).write_bytes(Path(mod.__file__).read_bytes())


def collect(case,prepared,folder,key,prices):
    payload,request=roi.payload_for(prepared)
    base.save(folder/f"{case['id']}_请求.json",request,exclusive=True)
    transport=base.api_request(base.ENDPOINT,key,payload)
    base.save(folder/f"{case['id']}_接口原始响应.json",transport,exclusive=True)
    result={"case_id":case["id"],"version":VERSION,"request":request,"transport":transport,
            "automatic_preparation":base.rel(folder/case["id"]/"自动定位与裁剪.json"),"semantic_acceptance":"pending"}
    if transport["transport_ok"]:
        try:
            response=audit.parse_json(transport["response_text"]);choice=response["choices"][0];raw=choice["message"]["content"]
            result.update({"raw":raw,"returned_model":response.get("model"),"provider_response_id":response.get("id"),
                           "system_fingerprint":response.get("system_fingerprint"),"usage":response.get("usage",{}),
                           "finish_reason":choice.get("finish_reason"),"validation":roi.validate(raw,prepared),
                           "cost":base.cost(response.get("usage",{}),prices)})
            if choice.get("finish_reason")!="stop":result["validation"]["structure_valid"]=False;result["validation"]["issues"].append("未正常结束")
        except (ValueError,KeyError,IndexError,TypeError) as exc:result["parse_error"]=str(exc)
    path=folder/f"{case['id']}_自动取证.json";base.save(path,result,exclusive=True)
    base.render_case(result,folder/f"{case['id']}_核验入口.md")
    return path,result


def save_run(folder,run):
    calls=list(run["collection_calls"])
    calls.extend(c for t in run["audit_tasks"] for c in t["calls"])
    usage={k:sum(c["usage"][k] for c in calls) if calls and all(type((c.get("usage")or{}).get(k)) is int for c in calls) else None
           for k in ("prompt_tokens","completion_tokens","total_tokens")}
    run["actual_api_calls"]=len(calls);run["usage"]=usage
    run["total_api_seconds"]=round(sum(c["seconds"] for c in calls),3)
    run["cost"]=base.cost(usage,run["prices"])
    base.save(folder/"运行汇总.json",run)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    mode=ap.add_mutually_exclusive_group(required=True);mode.add_argument("--check",action="store_true");mode.add_argument("--prepare",action="store_true");mode.add_argument("--run",action="store_true")
    ap.add_argument("--prepared",help="复用已保存的自动裁剪准备目录")
    ap.add_argument("--output",help="本阶段内的新运行目录")
    args=ap.parse_args();cases=check_inputs()
    if args.check:
        print(json.dumps({"cases":[c["id"] for c in cases],"manual_reference_loaded":False,"new_api_calls":0},ensure_ascii=False));return
    stamp=datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S_%f")
    folder=base.record_path(args.output) if args.output else STAGE/"运行结果"/stamp
    if not folder.resolve().is_relative_to((STAGE/"运行结果").resolve()):raise ValueError("输出目录越界")
    folder.mkdir(parents=True,exist_ok=False);snapshot(folder)
    prices=base.read(base.PRICES)
    run={"version":VERSION,"created_utc":datetime.now(timezone.utc).isoformat(),"development_only":True,
         "input_manifest_sha256":base.sha(INPUTS),"script_sha256":base.sha(Path(__file__)),"roi_script_sha256":base.sha(Path(roi.__file__)),
         "audit_script_sha256":base.sha(Path(audit.__file__)),"geometry_script_sha256":base.sha(Path(geometry.__file__)),
         "prices":prices,"geometry_contract":True,"positive_inputs_fixed_before_model":True,
         "manual_reference_in_model_input":False,"automatic_retries":0,"max_api_calls":11 if args.run else 0,
         "preparation":[],"collection_calls":[],"audit_tasks":[],"complete":False}
    source=base.record_path(args.prepared) if args.prepared else None
    if source:
        if not source.resolve().is_relative_to((STAGE/"运行结果").resolve()):raise ValueError("准备来源越界")
        meta=base.read(source/"运行汇总.json")
        if meta["input_manifest_sha256"]!=run["input_manifest_sha256"] or meta["roi_script_sha256"]!=run["roi_script_sha256"]:
            raise ValueError("准备来源、图像或裁剪工具发生变化")
    key=base.get_key() if args.run else None
    task_items=[];save_run(folder,run)
    for case in cases:
        local=folder/case["id"];local.mkdir()
        if source:
            prepared=base.read(source/case["id"]/"自动定位与裁剪.json")
            for im in prepared["images"]:
                if base.sha(base.record_path(im["path"]))!=im["sha256"]:raise ValueError("已准备图像变化")
            prepared["prepared_source"]=base.rel(source/case["id"]/"自动定位与裁剪.json")
        else:prepared=roi.prepare_case(case,local)
        base.save(local/"自动定位与裁剪.json",prepared,exclusive=True)
        run["preparation"].append({"case":case["id"],"marker":prepared["detector"]["status"],"text":(prepared.get("text_locator")or{}).get("status"),"seconds":prepared["seconds"]})
        if args.run:
            if not {"IR_CONTEXT","IR_READING"}.issubset({im["image_id"] for im in prepared["images"]}):
                run["preparation"][-1]["skipped"]="自动定位失败，不用人工坐标兜底";continue
            path,result=collect(case,prepared,folder,key,prices)
            run["collection_calls"].append({"case":case["id"],"file":base.rel(path),"seconds":result["transport"]["seconds"],"usage":result.get("usage"),"returned_model":result.get("returned_model"),"cost":result.get("cost"),"transport_ok":result["transport"]["transport_ok"]})
            if result.get("validation",{}).get("structure_valid"):
                task_items.append({"id":case["id"]+"_正向开发","point_id":case["id"],"source":base.rel(path),"source_sha256":base.sha(path),"view_source":base.rel(path),"view_source_sha256":base.sha(path)})
            print(json.dumps({"case":case["id"],"role":"collector","structure_valid":result.get("validation",{}).get("structure_valid"),"raw":result.get("raw")},ensure_ascii=False))
            save_run(folder,run)
            if not result["transport"]["transport_ok"]:return
    if args.run:
        audit.initialize();baseline=next(x for x in base.read(audit.MANIFEST)["tasks"] if x["id"]=="R03_当前观察")
        task_items.insert(0,baseline)
        base.save(folder/"本轮核验清单.json",{"tasks":task_items,"source_versions_frozen":True,"selection_by_output_correctness":False},exclusive=True)
        for item in task_items:
            task=audit.attach_geometry(audit.load_task(item));local=folder/item["id"];local.mkdir()
            base.save(local/"程序几何证据.json",task["tool_geometry"],exclusive=True)
            out=audit.run_one(task,local,key,prices);run["audit_tasks"].append(out);save_run(folder,run)
            print(json.dumps({"task":out["task_id"],"calls":out["api_calls"],"queries":out["tool_queries"],"format_valid":out["format_acceptance"],"handoff":out["handoff_candidate"]},ensure_ascii=False))
            if any(not c["transport_ok"] for c in out["calls"]):return
    run["complete"]=True;run["semantic_acceptance"]="pending；格式与几何检查不等于确认事实";save_run(folder,run)
    print("保存位置:",folder)


if __name__=="__main__":
    try:main()
    except Exception as exc:
        print(f"停止: {type(exc).__name__}: {exc}",file=sys.stderr);raise SystemExit(1)
