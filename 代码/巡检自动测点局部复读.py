"""已见开发样本：从原图自动定位红十字、裁剪相邻文字，再用原图和局部图取证。"""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone, timedelta
import hashlib
import json
import math
from pathlib import Path
import platform
import sys
import time

import cv2
import numpy as np
from PIL import Image, __version__ as pillow_version

import 巡检视觉自动取证 as base

VERSION = "automatic-marker-crop-dev-v1.1"
PARAMS = {
    "red_min_r": 200, "red_max_g": 100, "red_max_b": 100, "min_r_minus_g": 120,
    "component_min_side": 7, "component_max_side": 64,
    "aspect_ratio": [0.75, 1.34], "fill_fraction": [0.08, 0.55],
    "min_mirror_overlap": 0.9, "mirror_shift_tolerance_pixels": 1,
    "white_min_channel": 190, "white_max_channel_difference": 55,
    "text_search_right_marker_sizes": 10, "text_baseline_tolerance_marker_sizes": 0.2,
    "text_group_gap_marker_sizes": 1.2, "context_half_size_marker_sizes": [7, 5],
    "context_scale": 2, "reading_scale": 6, "resize_method": "NEAREST",
    "multiple_candidates_policy": "UNKNOWN; do not choose by rank or manual coordinates",
}

PROMPT = """You collect visual evidence for traceable inspection review. Do not give a final decision, alarm or repair action.
You receive unchanged original IR and RGB images, plus IR_CONTEXT and IR_READING crops made by a deterministic pixel-based tool. The tool is fallible. The provided red-marker position is a TOOL CANDIDATE, not a human reference or correct answer. Verify whether the marked symbol in the images is actually a red crosshair. A pale center can have a thin red outline. Blue crosshairs and color-scale extrema are different annotations.
Read the temperature printed next to that red crosshair. Use the enlarged IR_READING and surrounding IR_CONTEXT together with original IR. Copy the visible digits exactly; do not infer a digit from temperature plausibility. The nearest adjacent annotation is the target, not a farther repeated scale label. Return null if illegible or if the tool candidate is wrong. Cite source_ref="IR_READING" for the reading: its entire crop already has an exact tool-recorded position in original IR, so do not estimate a new reading box. A model's self-reported certainty does not establish correctness.
Give 2 to 6 concise observations, each tied to one image and its bounding box. Include at least one observation of the marked physical region and at least one RGB observation. A candidate object must concern the RED-CROSS LOCATION, not a nearby object that is merely recognizable. Cite the observation covering the point and any spatial link supporting the candidate. Candidate names remain tentative.
Give 0 to 3 cross-image matches, citing one thermal observation and one RGB observation. Matching a roller elsewhere does not identify the marked object. Similar lamps, repeated rollers, or generic scene layout cannot establish the same physical instance. A crosshair need not appear in RGB, but the physical object and landmarks must support correspondence. State uncertain when the view, detail or instance correspondence is insufficient. Do not project coordinates between IR and RGB. UNKNOWN object must have status="unknown". Bright thermal colors alone do not establish that an object is heated, overheated or faulty.
Return exactly ONE JSON object, no markdown. All observation boxes use the explicit key box_pixels=[left,top,right,bottom], in actual PIXELS of the named input image. Each image label gives its exact width and height. Never normalize to 0..1000. For example, an image of width W and height H has full box [0,0,W,H]. Crop-image boxes use the pixels of that enlarged crop, not the original frame. A saved transform maps them back. Use tight nonzero boxes within that image's width and height. IDs are unique. Keep text short.
Schema:
{"marker_check":{"status":"consistent or uncertain or wrong","reason":"visible basis"},"reading":{"value_celsius":null,"verbatim":"","source_ref":"IR_READING","uncertainty":""},"observations":[{"id":"o1","image_id":"IR_CONTEXT","box_pixels":[0,0,1,1],"fact":"visible shape and position","uncertainty":""}],"candidates":[{"object":"UNKNOWN or tentative marked object","support":["o1"],"status":"tentative or unknown"}],"matches":[{"thermal":"o1","rgb":"o2","status":"supported or uncertain","basis":"distinctive shared landmarks or missing evidence"}],"uncertainties":["specific evidence gap"]}
Replace format examples with actual image evidence. Do not invent a match to fill the schema.
"""


def locate_marker(rgb: np.ndarray):
    """只用颜色与几何；不加载人工坐标、读数、历史模型结果。"""
    a = rgb.astype(np.int16)
    red = ((a[:, :, 0] >= PARAMS["red_min_r"]) & (a[:, :, 1] <= PARAMS["red_max_g"]) &
           (a[:, :, 2] <= PARAMS["red_max_b"]) &
           (a[:, :, 0]-a[:, :, 1] >= PARAMS["min_r_minus_g"])).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(red, connectivity=8)
    considered, candidates = [], []
    for i in range(1, n):
        x, y, w, h, area = map(int, stats[i])
        fill = area/(w*h)
        if not (PARAMS["component_min_side"] <= min(w, h) and max(w, h) <= PARAMS["component_max_side"]
                and PARAMS["aspect_ratio"][0] <= w/h <= PARAMS["aspect_ratio"][1]
                and PARAMS["fill_fraction"][0] <= fill <= PARAMS["fill_fraction"][1]):
            continue
        patch = labels[y:y+h, x:x+w] == i
        scores = []
        for axis in (1, 0):
            reflected = np.flip(patch, axis)
            # 零填充平移，不使用环绕像素。
            vals = []
            for delta in (-1, 0, 1):
                shifted = np.zeros_like(reflected)
                if axis == 1:
                    if delta < 0: shifted[:, :delta] = reflected[:, -delta:]
                    elif delta > 0: shifted[:, delta:] = reflected[:, :-delta]
                    else: shifted[:] = reflected
                else:
                    if delta < 0: shifted[:delta, :] = reflected[-delta:, :]
                    elif delta > 0: shifted[delta:, :] = reflected[:-delta, :]
                    else: shifted[:] = reflected
                vals.append(float(np.logical_and(patch, shifted).sum()/area))
            scores.append(max(vals))
        item = {"box_pixels": [x, y, x+w, y+h], "center_pixels": [x+(w-1)/2, y+(h-1)/2],
                "area": area, "fill_fraction": round(fill, 6), "mirror_overlap_xy": scores}
        considered.append(item)
        if min(scores) >= PARAMS["min_mirror_overlap"]:
            candidates.append(item)
    return {"status": "unique_candidate" if len(candidates) == 1 else "UNKNOWN",
            "selected": candidates[0] if len(candidates) == 1 else None,
            "candidates": candidates, "geometry_candidates": considered, "total_red_components": n-1,
            "interpretation": "几何候选，不是已确认物体或温度"}


def locate_adjacent_text(rgb: np.ndarray, marker: dict):
    a = rgb.astype(np.int16)
    white = ((a.min(2) >= PARAMS["white_min_channel"]) &
             (a.max(2)-a.min(2) <= PARAMS["white_max_channel_difference"])).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
    x0, y0, x1, y1 = marker["box_pixels"]
    cx, cy = marker["center_pixels"]
    unit = max(x1-x0, y1-y0)
    glyphs = []
    for i in range(1, n):
        x, y, w, h, area = map(int, stats[i])
        if (x1 <= x <= cx+PARAMS["text_search_right_marker_sizes"]*unit and cy-unit <= y <= cy+2*unit
                and 2 <= w <= 2*unit and .4*unit <= h <= 2*unit and area >= 6):
            glyphs.append({"box_pixels": [x, y, x+w, y+h], "center_y": y+(h-1)/2})
    glyphs.sort(key=lambda g: g["box_pixels"][0])
    if not glyphs:
        return {"status": "UNKNOWN", "box_pixels": None, "reason": "测点右侧未发现相邻文字行"}
    first = glyphs[0]
    line = [g for g in glyphs if abs(g["center_y"]-first["center_y"]) <=
            max(2, PARAMS["text_baseline_tolerance_marker_sizes"]*unit)]
    group = [line[0]]
    for g in line[1:]:
        if g["box_pixels"][0]-group[-1]["box_pixels"][2] > PARAMS["text_group_gap_marker_sizes"]*unit:
            break
        group.append(g)
    if len(group) < 2:
        return {"status": "UNKNOWN", "box_pixels": None, "reason": "相邻文字连通域不足，不能稳定形成文字行"}
    pad = max(3, round(.15*unit))
    box = [max(0, min(g["box_pixels"][0] for g in group)-pad),
           max(0, min(g["box_pixels"][1] for g in group)-pad),
           min(rgb.shape[1], max(g["box_pixels"][2] for g in group)+pad),
           min(rgb.shape[0], max(g["box_pixels"][3] for g in group)+pad)]
    return {"status": "candidate_text_line", "box_pixels": box, "glyph_components": group,
            "interpretation": "只定位文字区域，不识别或填入任何数字"}


def make_derived(path: Path, parent: dict, box: list[int], scale: int, image_id: str):
    with Image.open(base.record_path(parent["path"])) as im:
        native = im.convert("RGB").crop(tuple(box))
        image = native.resize((native.width*scale, native.height*scale), Image.Resampling.NEAREST)
        image.save(path)
    return {"image_id": image_id, "path": base.rel(path), "sha256": base.sha(path),
            "size": list(image.size), "format": "PNG", "bytes": path.stat().st_size,
            "parent_image_id": "IR", "parent_image_sha256": parent["sha256"],
            "transform": {"crop_box_in_parent_pixels": box, "scale_xy": [scale, scale],
                          "resample": "NEAREST", "formula": "parent_x=x/scale+crop_left; parent_y=y/scale+crop_top"},
            "pixel_policy": "原图局部最近邻放大；无重绘、降噪、锐化或生成式补全"}


def prepare_case(case: dict, folder: Path):
    start = time.perf_counter()
    ir = next(x for x in case["images"] if x["image_id"] == "IR")
    rgb = np.array(Image.open(base.record_path(ir["path"])).convert("RGB"))
    detection = locate_marker(rgb)
    derived = []
    text = None
    if detection["selected"]:
        marker = detection["selected"]
        text = locate_adjacent_text(rgb, marker)
        x0, y0, x1, y1 = marker["box_pixels"]
        cx, cy = marker["center_pixels"]
        unit = max(x1-x0, y1-y0)
        rx, ry = PARAMS["context_half_size_marker_sizes"]
        box = [max(0, math.floor(cx-rx*unit)), max(0, math.floor(cy-ry*unit)),
               min(rgb.shape[1], math.ceil(cx+rx*unit)), min(rgb.shape[0], math.ceil(cy+ry*unit))]
        derived.append(make_derived(folder/f"{case['id']}_IR_CONTEXT.png", ir, box, PARAMS["context_scale"], "IR_CONTEXT"))
        if text["box_pixels"]:
            derived.append(make_derived(folder/f"{case['id']}_IR_READING.png", ir, text["box_pixels"], PARAMS["reading_scale"], "IR_READING"))
    return {"case_id": case["id"], "detector": detection, "text_locator": text,
            "images": case["images"]+derived, "parameters": PARAMS,
            "seconds": round(time.perf_counter()-start, 4), "manual_coordinates_used": False,
            "manual_reading_used": False}


def payload_for(prepared: dict):
    description = {"candidate_marker_in_original_IR_pixels": prepared["detector"]["selected"],
                   "note": "自动工具候选，不是人工答案；请核验。"}
    parts = [{"type": "text", "text": PROMPT},
             {"type": "text", "text": "Tool metadata: "+json.dumps(description, ensure_ascii=False)}]
    for im in prepared["images"]:
        label = {"image_id": im["image_id"], "original_size": im["size"]}
        if im.get("transform"):
            label["transform_to_original_IR"] = im["transform"]
        parts += [{"type": "text", "text": json.dumps(label, ensure_ascii=False)},
                  {"type": "image_url", "image_url": {"url": "data:image/png;base64,"+
                    base64.b64encode(base.record_path(im["path"]).read_bytes()).decode("ascii"), "detail": "high"}}]
    payload = {"model": base.DEFAULT_MODEL, "messages": [{"role": "user", "content": parts}],
               "temperature": 0, "thinking": {"type": "disabled"}, "stream": False,
               "max_tokens": 1800, "response_format": {"type": "json_object"}}
    request = {"model_requested": base.DEFAULT_MODEL, "prompt": PROMPT, "tool_metadata": description,
               "images": prepared["images"], "temperature": 0, "thinking": {"type": "disabled"},
               "max_tokens": 1800, "response_format": {"type": "json_object"},
               "manual_reference_included": False, "previous_model_answer_included": False,
               "serialized_request_sha256": hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()}
    return payload, request


def validate(raw, prepared):
    issues, warnings, regions = [], [], []
    try:
        def reject(value): raise ValueError(value)
        obj = json.loads(raw, parse_constant=reject)
        if not isinstance(obj, dict): raise ValueError("顶层不是对象")
    except (ValueError, TypeError):
        return {"structure_valid": False, "issues": ["回答不是有效JSON对象"], "semantic_review": "pending"}
    images = {x["image_id"]: x for x in prepared["images"]}
    marker = prepared["detector"]["selected"]

    def region(value, image_id, ref):
        if image_id not in images:
            issues.append(ref+":引用不存在的图像"); return None
        im = images[image_id];w, h = im["size"]
        if not (isinstance(value, list) and len(value) == 4 and all(type(x) is int for x in value)
                and 0 <= value[0] < value[2] <= w and 0 <= value[1] < value[3] <= h):
            issues.append(ref+":区域无效"); return None
        pixel = list(value)
        entry = {"ref": ref, "image_id": image_id, "coordinate_system": "image_pixels", "box_pixels": value}
        if image_id != "RGB":
            if im.get("transform"):
                t = im["transform"];left, top, _, _ = t["crop_box_in_parent_pixels"];sx, sy = t["scale_xy"]
                pixel = [pixel[0]/sx+left, pixel[1]/sy+top, pixel[2]/sx+left, pixel[3]/sy+top]
            entry["original_IR_box_pixels"] = [math.floor(pixel[0]), math.floor(pixel[1]), math.ceil(pixel[2]), math.ceil(pixel[3])]
        regions.append(entry)
        return entry

    check = obj.get("marker_check", {})
    if not isinstance(check, dict) or check.get("status") not in ("consistent", "uncertain", "wrong"):
        issues.append("测点核验状态无效")
    reading = obj.get("reading", {})
    if isinstance(reading, dict):
        number = reading.get("value_celsius")
        if number is not None and (type(number) not in (int, float) or not math.isfinite(number)):
            issues.append("读数不是有限数字或null")
        if reading.get("source_ref")!="IR_READING" or "IR_READING" not in images:
            issues.append("读数没有引用既有自动文字区域")
        else:
            w,h=images["IR_READING"]["size"]
            region([0,0,w,h],"IR_READING","reading")
        if check.get("status")!="consistent" and number is not None:
            warnings.append({"type":"reading_with_unconfirmed_marker","action":"测点未确认，数字不能直接采纳"})
        if not isinstance(reading.get("verbatim"), str): issues.append("缺少读数字符原文")
    else: issues.append("缺少reading")
    observations = obj.get("observations", [])
    index = {};mapped = {}
    if not isinstance(observations, list) or not 2 <= len(observations) <= 6:
        issues.append("观察条数无效"); observations = observations if isinstance(observations, list) else []
    for o in observations:
        if not isinstance(o, dict) or not isinstance(o.get("id"), str) or not o["id"] or o["id"] in index:
            issues.append("观察格式或ID无效"); continue
        oid=o["id"];index[oid]=o
        if not isinstance(o.get("fact"), str) or not o["fact"].strip(): issues.append(oid+":缺少观察事实")
        mapped[oid]=region(o.get("box_pixels"),o.get("image_id"),oid)
    if not any(o.get("image_id")=="RGB" for o in index.values()):issues.append("缺少RGB观察")
    candidates = obj.get("candidates", [])
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 3:
        issues.append("候选列表无效"); candidates = candidates if isinstance(candidates,list) else []
    for c in candidates:
        if not isinstance(c,dict) or c.get("status") not in ("tentative","unknown"):
            issues.append("候选格式无效");continue
        support=c.get("support")
        if not isinstance(support,list) or not support or any(not isinstance(s,str) or s not in index for s in support):
            issues.append("候选引用无效");continue
        if str(c.get("object","")).strip().upper()=="UNKNOWN" and c.get("status")!="unknown":issues.append("UNKNOWN候选状态不一致")
        covers=[]
        for oid in support:
            b=(mapped.get(oid) or {}).get("original_IR_box_pixels")
            if b and marker:
                x,y=marker["center_pixels"]
                if b[0]<=x<=b[2] and b[1]<=y<=b[3]:covers.append(oid)
        if c.get("status")=="tentative" and not covers:
            warnings.append({"type":"candidate_support_misses_marked_point","candidate":c.get("object"),
                             "support":support,"action":"退回核验；不能只凭邻近部件确认归属"})
    located_observations=[]
    for oid,reg in mapped.items():
        b=(reg or {}).get("original_IR_box_pixels")
        if b and marker:
            x,y=marker["center_pixels"]
            if b[0]<=x<=b[2] and b[1]<=y<=b[3]:located_observations.append(oid)
    if not located_observations:warnings.append({"type":"no_observation_covers_marked_point","action":"退回核验测点观察位置"})
    matches=obj.get("matches",[])
    if not isinstance(matches,list) or len(matches)>3:
        issues.append("对应列表无效");matches=matches if isinstance(matches,list) else []
    for m in matches:
        if not isinstance(m,dict) or m.get("status") not in ("supported","uncertain"):
            issues.append("对应状态无效");continue
        t,r=m.get("thermal"),m.get("rgb")
        if not isinstance(t,str) or not isinstance(r,str) or index.get(t,{}).get("image_id") not in ("IR","IR_CONTEXT","IR_READING") or index.get(r,{}).get("image_id")!="RGB":
            issues.append("跨图引用无效")
    if not isinstance(obj.get("uncertainties"),list):issues.append("缺少不确定项数组")
    return {"structure_valid":not issues,"issues":issues,"geometric_warnings":warnings,"regions":regions,
            "parsed":obj,"semantic_review":"pending；几何覆盖不证明物体语义或实例对应成立",
            "automatic_final_acceptance":False}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    mode=ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare",action="store_true",help="只定位和生成局部图，不调API")
    mode.add_argument("--run",action="store_true",help="每例至多一次真实取证调用")
    ap.add_argument("--cases",nargs="+",default=["R04","R03","000570"])
    ap.add_argument("--output",help="新运行目录，必须位于原有运行结果目录内")
    ap.add_argument("--prepared",help="读取已有离线准备目录，复用完全相同的定位和局部图")
    args=ap.parse_args()
    cases=base.checked_cases(args.cases,"paired")
    stamp=datetime.now(timezone(timedelta(hours=8))).strftime("%Y%m%d_%H%M%S_%f")
    folder=base.record_path(args.output) if args.output else base.HERE/"运行结果"/("自动局部复读_"+stamp)
    if not folder.resolve().is_relative_to((base.HERE/"运行结果").resolve()):raise ValueError("输出目录超出本轮范围")
    folder.mkdir(parents=True,exist_ok=False)
    (folder/"脚本快照.py").write_bytes(Path(__file__).read_bytes())
    (folder/"共享接口脚本快照.py").write_bytes(Path(base.__file__).read_bytes())
    prices=base.read(base.PRICES)
    run={"version":VERSION,"created_utc":datetime.now(timezone.utc).isoformat(),"development_only":True,
         "stage":"original_pair_plus_automatic_crops","parameters":PARAMS,"prices":prices,
         "libraries":{"python":platform.python_version(),"opencv":cv2.__version__,"numpy":np.__version__,"pillow":pillow_version},
         "script_sha256":base.sha(Path(__file__)),"shared_script_sha256":base.sha(Path(base.__file__)),
         "manifest_sha256":base.sha(base.MANIFEST),"prompt_sha256":hashlib.sha256(PROMPT.encode()).hexdigest(),
         "endpoint":base.ENDPOINT,"max_calls":len(cases) if args.run else 0,"automatic_retries":0,
         "human_reference_used":False,"formal_candidates_untouched":True,"cases":[],"complete":False}
    base.save(folder/"运行汇总.json",run)
    source=base.record_path(args.prepared) if args.prepared else None
    if source:
        if not source.resolve().is_relative_to((base.HERE/"运行结果").resolve()):raise ValueError("准备来源不在本轮目录内")
        previous=base.read(source/"运行汇总.json")
        if previous["parameters"]!=PARAMS or previous["script_sha256"]!=run["script_sha256"]:
            raise ValueError("准备步骤与当前脚本或参数不一致，请重新离线准备")
    key=base.get_key() if args.run else None
    for c in cases:
        local=folder/c["id"];local.mkdir()
        if source:
            prepared=base.read(source/c["id"]/"自动定位与裁剪.json")
            for im in prepared["images"]:
                if base.sha(base.record_path(im["path"]))!=im["sha256"]:raise ValueError("已准备的图像摘要不一致")
            originals={im["image_id"]:im["sha256"] for im in prepared["images"] if im["image_id"] in ("IR","RGB")}
            if originals!={im["image_id"]:im["sha256"] for im in c["images"]}:raise ValueError("准备来源与当前原图不一致")
            prepared["prepared_source"]=base.rel(source/c["id"]/"自动定位与裁剪.json")
        else:prepared=prepare_case(c,local)
        base.save(local/"自动定位与裁剪.json",prepared,exclusive=True)
        status={"case_id":c["id"],"marker_status":prepared["detector"]["status"],
                "marker_box":(prepared["detector"]["selected"] or {}).get("box_pixels"),
                "text_status":(prepared.get("text_locator") or {}).get("status"),
                "image_ids":[x["image_id"] for x in prepared["images"]],"preparation_seconds":prepared["seconds"]}
        if args.run and {"IR_CONTEXT","IR_READING"}.issubset(status["image_ids"]):
            payload,request=payload_for(prepared)
            base.save(folder/f"{c['id']}_请求.json",request,exclusive=True)
            transport=base.api_request(base.ENDPOINT,key,payload)
            base.save(folder/f"{c['id']}_接口原始响应.json",transport,exclusive=True)
            result={"case_id":c["id"],"version":VERSION,"request":request,"transport":transport,
                    "automatic_preparation":base.rel(local/"自动定位与裁剪.json"),"semantic_acceptance":"pending"}
            if transport["transport_ok"]:
                try:
                    response=json.loads(transport["response_text"]);choice=response["choices"][0];raw=choice["message"]["content"]
                    if not isinstance(raw,str):raise ValueError("content不是文本")
                    result.update({"returned_model":response.get("model"),"provider_response_id":response.get("id"),
                                   "system_fingerprint":response.get("system_fingerprint"),"usage":response.get("usage",{}),
                                   "finish_reason":choice.get("finish_reason"),"raw":raw,"validation":validate(raw,prepared),
                                   "cost":base.cost(response.get("usage",{}),prices)})
                    if choice.get("finish_reason")!="stop":
                        result["validation"]["structure_valid"]=False;result["validation"]["issues"].append("回答未正常结束")
                except (ValueError,KeyError,IndexError,TypeError) as e:result["parse_error"]=str(e)
            base.save(folder/f"{c['id']}_自动取证.json",result,exclusive=True)
            base.render_case(result,folder/f"{c['id']}_核验入口.md")
            status.update({"transport_ok":transport["transport_ok"],"seconds":transport["seconds"],"usage":result.get("usage"),
                           "returned_model":result.get("returned_model"),"structure_valid":result.get("validation",{}).get("structure_valid"),
                           "cost":result.get("cost"),"semantic_acceptance":"pending"})
        elif args.run:status["skipped"]="自动定位或相邻文字行失败；保留UNKNOWN，不用人工坐标兜底"
        run["cases"].append(status);base.save(folder/"运行汇总.json",run)
        print(json.dumps({k:v for k,v in status.items() if k!="cost"},ensure_ascii=False))
        if args.run and status.get("transport_ok") is False:break
    run["complete"]=len(run["cases"])==len(cases)
    run["api_calls"]=sum("transport_ok" in x for x in run["cases"])
    run["total_api_seconds"]=round(sum(x.get("seconds",0) for x in run["cases"]),3)
    run["semantic_acceptance"]="pending；不据结构通过认定语义通过"
    base.save(folder/"运行汇总.json",run)
    print("保存位置:",folder)


if __name__=="__main__":
    try:main()
    except Exception as e:
        print(f"停止: {type(e).__name__}: {e}",file=sys.stderr);raise SystemExit(1)
