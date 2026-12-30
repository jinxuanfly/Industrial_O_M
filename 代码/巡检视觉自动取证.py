"""小规模原图取证。只读输入清单中的图片，不读取人工参考或历史模型答案。"""
from __future__ import annotations

import argparse
import ast
import base64
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image
from 项目路径 import PROJECT, record_path

HERE = PROJECT / "实验/预实验/视觉自动取证验收"
MANIFEST = HERE / "输入清单.json"
PRICES = HERE / "费用配置.json"
DEFAULT_MODEL = "deepseek-v4-flash"
ENDPOINT = "https://www.konjac.ai/v1/chat/completions"
SCRIPT_VERSION = "visual-evidence-dev-v1.1"

PROMPT = """You are a visual evidence collector for an inspection review, not the final decision maker.
Inspect only the attached original images. IR is a thermal camera screenshot; RGB is a separate visible-light camera view. They can have different fields of view. Do not project pixel coordinates between them. Never assume two similar lamps or rollers are the same instance.
Locate the RED cross in IR by looking at the image yourself, not a blue cross, hottest area or color scale. A colored crosshair may have a pale center or thin colored outline; report uncertainty about its color separately from its visible location. Read only the number immediately beside that cross if legible. If not, return null and explain. A hot-looking region does not prove a fault.
Describe 2 to 6 short, concrete visual observations, covering each supplied image, concentrating on the marked region and useful nearby landmarks. Every observation needs its own image region. Separate visible shape from inferred object name. Candidate object names are tentative hypotheses about the MARKED object, not unrelated objects elsewhere in the scene. Describe at most 3 cross-image landmark matches, each citing one IR observation and one RGB observation. A match is supported only if spatial arrangement and distinctive features justify the same physical instance. A generic corridor layout or similar-looking repeated parts is insufficient. Otherwise mark uncertain or leave matches empty and describe missing evidence. Do not invent RGB evidence when only IR is supplied. Do not give a final attribution, temperature alarm, repair or management action.
Output ONE valid JSON object, with no markdown. All boxes are [left,top,right,bottom] integers normalized to 0..1000 in that image, origin top left. The entire image is ALWAYS [0,0,1000,1000], regardless of resolution. NEVER output original pixel coordinates or any coordinate exceeding 1000. Use a tight, nonzero-size box around the cited visible feature; null only when it cannot be located. Coordinates are estimates, not calibrated measurements. Observation IDs must be unique within this response. Keep text short; Chinese or English is allowed.
Schema (bracketed alternatives denote allowed values, not literal output):
{"red_cross":{"image":"IR","box":null,"reading_celsius":null,"reading_box":null,"uncertainty":""},"observations":[{"id":"o1","image":"IR","box":[0,0,1,1],"fact":"visible shape / location","uncertainty":""}],"candidates":[{"object":"UNKNOWN or tentative object name","support":["o1"],"status":"tentative or unknown"}],"matches":[{"ir":"o1","rgb":"o2","relation":"supported or uncertain","reason":"shared feature and spatial arrangement, or missing evidence"}],"uncertainties":["unresolved evidence gap"]}
The tiny example box above is a format example only. Replace every example value with what is actually visible. Do not manufacture certainty to complete the schema.
"""


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def rel(path: Path) -> str:
    return path.resolve().relative_to(PROJECT.resolve()).as_posix()


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path: Path, obj, *, exclusive=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x" if exclusive else "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def image_record(path: Path, modality: str, source: dict) -> dict:
    with Image.open(path) as im:
        size = list(im.size)
        pixels = hashlib.sha256(im.convert("RGB").tobytes()).hexdigest()
        fmt = im.format
    if pixels != source["decoded_rgb_sha256"]:
        raise ValueError(f"原图像素与既有来源记录不一致: {path.name}")
    return {"image_id": modality, "path": rel(path), "sha256": sha(path),
            "decoded_rgb_sha256": pixels, "size": size, "format": fmt,
            "bytes": path.stat().st_size, "source_video": source}


def prepare():
    if MANIFEST.exists():
        return
    origin = PROJECT / "实验/预实验/测点归属独立盲评/来源清单.json"
    src = read(origin)
    cases = []
    for cid in ("R04", "R03"):
        item = next(x for x in src["cases"] if x["id"] == cid)
        imgs = [image_record(origin.parent / f"{cid}-{m}.png", m, item["sources"][m])
                for m in ("IR", "RGB")]
        cases.append({"id": cid, "development_only": True, "images": imgs})
    extra = PROJECT / "实验/预实验/闭环复核验收/补充开发案例/000570/证据清单.json"
    # 仅在准备清单时取来源字段；text、correspondence_note、draft_run 等不复制。
    item = read(extra)["cases"][0]
    imgs = [image_record(record_path(x["image"]), x["id"].rsplit("-", 1)[1], x["source_video"])
            for x in item["observations"]]
    cases.append({"id": "000570", "development_only": True, "images": imgs})
    save(MANIFEST, {"version": SCRIPT_VERSION, "scope": "仅既有开发样本；不作正式效应估计",
                    "model_input_allowlist": ["original_image_bytes", "image_id", "image_size", "PROMPT"],
                    "cases": cases}, exclusive=True)


def checked_cases(ids: list[str], stage: str):
    data = read(MANIFEST)
    selected = []
    if len(ids) != len(set(ids)) or len(ids) > 3:
        raise ValueError("本轮最多3个不同开发样本")
    for cid in ids:
        item = next((x for x in data["cases"] if x["id"] == cid), None)
        if item is None or not item.get("development_only"):
            raise ValueError(f"本脚本只允许清单内的已见开发样本: {cid}")
        imgs = []
        for im in item["images"]:
            if stage == "ir" and im["image_id"] != "IR":
                continue
            path = record_path(im["path"])
            if sha(path) != im["sha256"]:
                raise ValueError(f"原图文件校验失败: {path.name}")
            imgs.append(im)
        if {x['image_id'] for x in imgs} != ({"IR"} if stage == "ir" else {"IR", "RGB"}):
            raise ValueError("缺少原图或有重复模态")
        selected.append({"id": cid, "images": imgs})
    return selected


def get_key():
    key = os.environ.get("KONJAC_API_KEY", "").strip()
    if not key:
        # 兼容现有本地配置，不执行旧实验，也不打印或另存密钥。
        tree = ast.parse((PROJECT / "代码/巡检Konjac复核.py").read_text(encoding="utf-8-sig"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "API_KEY" for t in node.targets):
                if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                    key = node.value.value.strip()
    if not key:
        raise ValueError("请在本机设置 KONJAC_API_KEY；脚本不会保存密钥")
    return key


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def cleaned(s: str, key: str) -> str:
    s = s.replace(key, "[REDACTED]") if key else s
    return re.sub(r"(?i)bearer\s+[A-Za-z0-9._-]+", "Bearer [REDACTED]", s)


def api_request(url, key, payload=None, timeout=60):
    headers = {"Authorization": "Bearer " + key}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    start = time.perf_counter()
    try:
        with build_opener(NoRedirect).open(Request(url, data=body, headers=headers), timeout=timeout) as r:
            text = cleaned(r.read().decode("utf-8", "replace"), key)
            trace = {k: r.headers[k] for k in ("x-request-id", "request-id", "date") if r.headers.get(k)}
            return {"status": r.status, "seconds": round(time.perf_counter()-start, 3),
                    "response_text": text, "response_headers": trace, "transport_ok": True}
    except HTTPError as e:
        return {"status": e.code, "seconds": round(time.perf_counter()-start, 3),
                "response_text": cleaned(e.read().decode("utf-8", "replace"), key), "transport_ok": False}
    except (URLError, TimeoutError, OSError) as e:
        return {"status": None, "seconds": round(time.perf_counter()-start, 3),
                "error": cleaned(str(e), key), "transport_ok": False,
                "billing_status": "unknown; no automatic retry"}


def request_for(images: list[dict], model: str, max_tokens: int):
    parts = [{"type": "text", "text": PROMPT}]
    safe = []
    for im in images:
        label = f"Image {im['image_id']}. For this image use normalized boxes 0..1000; the whole image is [0,0,1000,1000]."
        parts.append({"type": "text", "text": label})
        mime = {"PNG": "image/png", "JPEG": "image/jpeg"}[im["format"]]
        encoded = base64.b64encode(record_path(im["path"]).read_bytes()).decode("ascii")
        parts.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}", "detail": "high"}})
        safe.append({**im, "text_label": label, "detail": "high"})
    payload = {"model": model, "messages": [{"role": "user", "content": parts}],
               "temperature": 0, "thinking": {"type": "disabled"}, "stream": False,
               "max_tokens": max_tokens, "response_format": {"type": "json_object"}}
    log = {"model_requested": model, "temperature": 0, "thinking": {"type": "disabled"},
           "stream": False, "max_tokens": max_tokens, "response_format": {"type": "json_object"},
           "prompt": PROMPT, "images": safe, "serialized_request_sha256":
           hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest(),
           "image_transfer": "unchanged original PNG/JPEG bytes; base64; no local crop/resize",
           "manual_reference_included": False}
    return payload, log


def validate(raw: str, images: list[dict]):
    """结构核验不等于事实核验。坐标换算只用于人工回到原图定位。"""
    issues, regions = [], []
    try:
        def reject_constant(value):
            raise ValueError(f"JSON中不允许{value}")
        obj = json.loads(raw, parse_constant=reject_constant)
    except (ValueError, TypeError):
        return {"structure_valid": False, "issues": ["回答不是单个有效JSON对象"], "semantic_review": "pending"}
    if not isinstance(obj, dict):
        return {"structure_valid": False, "issues": ["顶层必须是对象"], "semantic_review": "pending"}
    dims = {x["image_id"]: x["size"] for x in images}

    def box(value, image, tag, nullable=False):
        if image not in dims:
            issues.append(f"{tag}:引用了未输入的图像 {image}"); return
        if value is None and nullable:
            return
        valid = isinstance(value, list) and len(value) == 4 and all(type(x) is int and 0 <= x <= 1000 for x in value)
        if not valid or not (value[0] < value[2] and value[1] < value[3]):
            issues.append(f"{tag}:无效区域"); return
        w, h = dims[image]
        regions.append({"ref": tag, "image": image, "box_1000": value,
                        "box_pixels": [math.floor(value[0]*w/1000), math.floor(value[1]*h/1000),
                                       math.ceil(value[2]*w/1000), math.ceil(value[3]*h/1000)]})

    marker = obj.get("red_cross")
    if isinstance(marker, dict):
        box(marker.get("box"), marker.get("image"), "red_cross", True)
        box(marker.get("reading_box"), marker.get("image"), "reading", True)
        number = marker.get("reading_celsius")
        if number is not None and (type(number) not in (int, float) or not math.isfinite(number)):
            issues.append("读数须为有限数值或null")
        if number is not None and marker.get("reading_box") is None:
            issues.append("非空读数缺少原图引用位置")
    else:
        issues.append("缺少red_cross对象")
    obs = obj.get("observations")
    index = {}
    if not isinstance(obs, list) or not 2 <= len(obs) <= 6:
        issues.append("需要2至6条观察"); obs = obs if isinstance(obs, list) else []
    for o in obs:
        if not isinstance(o, dict):
            issues.append("观察项须为对象"); continue
        oid = o.get("id")
        if not isinstance(oid, str) or not oid or oid in index:
            issues.append("观察ID为空或重复"); continue
        index[oid] = o
        if not isinstance(o.get("fact"), str) or not o["fact"].strip():
            issues.append(f"{oid}:观察文本为空")
        box(o.get("box"), o.get("image"), oid)
    if set(dims) != {x.get("image") for x in index.values()}:
        issues.append("未覆盖全部输入图像")
    candidates = obj.get("candidates")
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 3:
        issues.append("需要1至3个候选项"); candidates = candidates if isinstance(candidates, list) else []
    for c in candidates:
        if not isinstance(c, dict) or c.get("status") not in ("tentative", "unknown"):
            issues.append("候选状态无效"); continue
        if not isinstance(c.get("object"), str) or not c["object"].strip():
            issues.append("候选名称为空")
        if not isinstance(c.get("support"), list) or not c["support"] or any(x not in index for x in c["support"]):
            issues.append("候选引用为空或不存在")
    matches = obj.get("matches")
    if not isinstance(matches, list) or len(matches) > 3:
        issues.append("matches须为最多3项的数组"); matches = matches if isinstance(matches, list) else []
    for m in matches:
        if not isinstance(m, dict) or m.get("relation") not in ("supported", "uncertain"):
            issues.append("对应状态无效"); continue
        if index.get(m.get("ir"), {}).get("image") != "IR" or index.get(m.get("rgb"), {}).get("image") != "RGB":
            issues.append("跨图对应缺少有效的两图观察引用")
    if not isinstance(obj.get("uncertainties"), list) or not all(isinstance(x, str) for x in obj["uncertainties"]):
        issues.append("uncertainties须为文本数组")
    return {"structure_valid": not issues, "issues": issues, "regions": regions,
            "semantic_review": "pending;格式及引用存在性通过不代表事实正确", "parsed": obj}


def cost(usage: dict, prices: dict):
    n_in, n_out = usage.get("prompt_tokens"), usage.get("completion_tokens")
    result = {"gateway_actual_charge": None, "gateway_charge_status": "未取得账单，不能把null计为0",
              "price_source": prices}
    if type(n_in) is int and type(n_out) is int:
        p = prices["official_reference_only"]
        result["official_reference_usd_range"] = [round((n_in*p["input_uncached_per_million_off_peak"]+n_out*p["output_per_million_off_peak"])/1e6, 8), round((n_in*p["input_uncached_per_million_peak"]+n_out*p["output_per_million_peak"])/1e6, 8)]
        g = prices.get("gateway_rates")
        if g:
            result["gateway_estimated_charge"] = {"currency": g["currency"], "amount":
                round((n_in*g["input_per_million"]+n_out*g["output_per_million"])/1e6, 8)}
            result["gateway_estimated_off_peak_to_peak"] = [
                round((n_in*g["input_off_peak_per_million"]+n_out*g["output_off_peak_per_million"])/1e6, 8),
                result["gateway_estimated_charge"]["amount"]]
    return result


def render_case(result: dict, path: Path):
    lines = [f"# {result['case_id']} 自动取证待核验", "", "此页为模型输出，不能替代独立人工参考。坐标仅为模型估计。", ""]
    for im in result["request"]["images"]:
        lines += [f"- [{im['image_id']} 原图](<{record_path(im['path']).as_posix()}>)，尺寸 {im['size']}。"]
    lines += ["", "```json", json.dumps(result.get("validation", {}), ensure_ascii=False, indent=2), "```", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def summarize():
    """追加式保存费用复算；不修改历史调用内的当时价格和回答。"""
    prices = read(PRICES)
    rows = []
    for p in sorted((HERE / "运行结果").glob("*/*_自动取证.json")):
        d = read(p)
        rows.append({"file": rel(p), "case_id": d["case_id"],
                     "returned_model": d.get("returned_model"), "seconds": d["transport"]["seconds"],
                     "status": d["transport"]["status"], "usage": d.get("usage"),
                     "structure_valid": d.get("validation", {}).get("structure_valid"),
                     "repriced_estimate": cost(d.get("usage", {}), prices)})
    totals = {k: sum(x["usage"][k] for x in rows)
              if rows and all(type((x.get("usage") or {}).get(k)) is int for x in rows) else None
              for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
    data = {"created_utc": datetime.now(timezone.utc).isoformat(), "raw_results_modified": False,
            "price_config_snapshot": prices, "calls": rows, "n_calls": len(rows), "usage": totals,
            "total_seconds": round(sum(x["seconds"] for x in rows), 3), "repriced_total_estimate": cost(totals, prices),
            "semantic_acceptance": "见人工核查记录；格式通过不代表取证通过"}
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    save(HERE / "费用汇总" / f"费用复算_{stamp}.json", data, exclusive=True)
    lines = ["# 小规模验收与费用汇总", "", "真实API调用记录，费用按当前截图费率重新估算。原始运行记录未覆盖。", "",
             "| 轮次／案例 | 返回模型 | 输入／输出token | 耗时秒 | 格式有效 | 闲时至高峰估算 |",
             "| --- | --- | --- | --- | --- | --- |"]
    for x in rows:
        u = x.get("usage") or {}
        g = x["repriced_estimate"].get("gateway_estimated_off_peak_to_peak")
        lines.append(f"| {Path(x['file']).parent.name} / {x['case_id']} | {x['returned_model']} | {u.get('prompt_tokens','未知')} / {u.get('completion_tokens','未知')} | {x['seconds']} | {x['structure_valid']} | {g or '未知'} |")
    lines += ["", f"合计 {len(rows)} 次调用；输入 {totals['prompt_tokens']}，输出 {totals['completion_tokens']} token；接口耗时合计 {data['total_seconds']} 秒。",
              "", "```json", json.dumps(data["repriced_total_estimate"], ensure_ascii=False, indent=2), "```", "",
              "金额单位按用户截图，页面同时出现¥图标和$标记，账单币种尚待确认。估算使用API报告的总输入、输出token，未计缓存优惠；图片是否额外计费、实际分组和扣费以账户账单为准。不是已核实的账单费用。", "",
              "[人工核查记录](./人工核查记录.md)说明当前未通过验收的原因。这些已见开发样本不能估计正式准确率或协作优势。", ""]
    (HERE / "验收与费用汇总.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({"n_calls": len(rows), "usage": totals,
                      "gateway_estimate_range": data["repriced_total_estimate"].get("gateway_estimated_off_peak_to_peak")}, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    action = ap.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true", help="离线核验，不调API")
    action.add_argument("--models", action="store_true", help="只读获取当前令牌可用模型")
    action.add_argument("--run", action="store_true", help="最多3例真实API调用，不自动重试")
    action.add_argument("--summarize", action="store_true", help="离线汇总真实结果与当前费率估算，不调用API")
    ap.add_argument("--cases", nargs="+", default=["R04"])
    ap.add_argument("--stage", choices=["paired", "ir"], default="paired")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-tokens", type=int, default=1800)
    ap.add_argument("--output", help="新建运行目录；已有目录不覆盖")
    args = ap.parse_args()
    if not 256 <= args.max_tokens <= 2400:
        raise ValueError("开发验收输出上限限定为256至2400 tokens")
    prepare()
    if args.summarize:
        summarize(); return
    cases = checked_cases(args.cases, args.stage)
    if args.check:
        for c in cases:
            payload, log = request_for(c["images"], args.model, args.max_tokens)
            print(json.dumps({"case": c["id"], "images": len(c["images"]), "request_bytes":
                len(json.dumps(payload, ensure_ascii=False).encode("utf-8")), "manual_reference_included": False}, ensure_ascii=False))
        return
    key = get_key()
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder = record_path(args.output) if args.output else HERE / "运行结果" / stamp
    if not folder.resolve().is_relative_to((HERE / "运行结果").resolve()):
        raise ValueError("本轮输出必须位于视觉自动取证验收/运行结果内")
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "脚本快照.py").write_bytes(Path(__file__).read_bytes())
    if args.models:
        response = api_request(ENDPOINT.rsplit("/chat/completions", 1)[0]+"/models", key)
        save(folder / "模型清单接口原始响应.json", response)
        data = json.loads(response.get("response_text", "{}"))
        print(json.dumps({"status": response["status"], "models": [x.get("id") for x in data.get("data", [])],
                          "saved": rel(folder)}, ensure_ascii=False)); return
    run = {"schema_version": SCRIPT_VERSION, "created_utc": datetime.now(timezone.utc).isoformat(),
           "development_only": True, "stage": args.stage, "endpoint": ENDPOINT,
           "script_sha256": sha(Path(__file__)), "input_manifest": rel(MANIFEST), "input_manifest_sha256": sha(MANIFEST),
           "price_config_sha256": sha(PRICES), "manifest_preparation_version": read(MANIFEST)["version"],
           "prompt_sha256": hashlib.sha256(PROMPT.encode()).hexdigest(), "max_calls": len(cases),
           "automatic_retries": 0, "formal_candidates_untouched": True, "cases": [], "complete": False}
    prices = read(PRICES)  # 每轮使用同一份费用快照，运行中修改配置不会改变本轮估算。
    run["price_config_snapshot"] = prices
    save(folder / "运行汇总.json", run)
    for case in cases:
        payload, request_log = request_for(case["images"], args.model, args.max_tokens)
        # 先落盘输入，随后即使超时也不盲目重试或编造回答。
        save(folder / f"{case['id']}_请求.json", request_log, exclusive=True)
        response = api_request(ENDPOINT, key, payload)
        save(folder / f"{case['id']}_接口原始响应.json", response, exclusive=True)
        result = {"case_id": case["id"], "request": request_log, "transport": response,
                  "semantic_acceptance": "pending"}
        if response["transport_ok"]:
            try:
                obj = json.loads(response["response_text"])
                choice = obj["choices"][0]
                message = choice["message"]
                raw = message.get("content")
                if not isinstance(raw, str):
                    raise ValueError("接口content不是文本")
                result.update({"returned_model": obj.get("model"), "provider_response_id": obj.get("id"),
                               "system_fingerprint": obj.get("system_fingerprint"),
                               "model_snapshot_status": "仅记录服务方声明；不据别名推定底层版本",
                               "usage": obj.get("usage", {}), "finish_reason": choice.get("finish_reason"),
                               "raw": raw, "validation": validate(raw, case["images"]), "cost": cost(obj.get("usage", {}), prices)})
                if choice.get("finish_reason") != "stop":
                    result["validation"]["structure_valid"] = False
                    result["validation"]["issues"].append("模型回答未正常结束，禁止静默截断/补全")
            except (ValueError, KeyError, IndexError, TypeError) as e:
                result["parse_error"] = str(e)
        save(folder / f"{case['id']}_自动取证.json", result, exclusive=True)
        render_case(result, folder / f"{case['id']}_核验入口.md")
        run["cases"].append({"case_id": case["id"], "file": rel(folder / f"{case['id']}_自动取证.json"),
                             "transport_ok": response["transport_ok"], "status": response["status"],
                             "seconds": response["seconds"], "usage": result.get("usage"),
                             "structure_valid": result.get("validation", {}).get("structure_valid"),
                             "returned_model": result.get("returned_model"), "cost": result.get("cost"),
                             "semantic_acceptance": "pending"})
        save(folder / "运行汇总.json", run)
        print(json.dumps(run["cases"][-1], ensure_ascii=False))
        if not response["transport_ok"]:
            break
    run["complete"] = len(run["cases"]) == len(cases) and all(x["transport_ok"] for x in run["cases"])
    run["total_seconds"] = round(sum(x["seconds"] for x in run["cases"]), 3)
    run["total_usage"] = {k: sum(x["usage"][k] for x in run["cases"])
                          if all(type((x.get("usage") or {}).get(k)) is int for x in run["cases"]) else None
                          for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
    run["semantic_acceptance"] = "pending;不得据HTTP成功或JSON有效判为验收通过"
    save(folder / "运行汇总.json", run)
    print("保存位置:", folder)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"停止: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
