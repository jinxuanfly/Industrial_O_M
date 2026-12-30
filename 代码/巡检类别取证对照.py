"""按类别交接真实局部图，复核对象与区段关系。"""

from argparse import ArgumentParser
from hashlib import sha256
import io
import json
from math import ceil, floor
from time import perf_counter

from PIL import Image

from 巡检区域证据核验 import CATEGORIES, RESULTS
from 巡检协作预实验 import load_reviewed_frames
from 巡检图像流程对照 import (
    MODEL, MODEL_SHA256, PILOT, PROJECT, REVISION, ImageSource, load_local_model, open_sources,
    original_regions, parse_reply, prepare_inputs, publish, read_json,
)


from 项目路径 import EXPERIMENT_SOURCES, record_path


OUTPUT = PILOT / "类别取证运行记录.json"
RELATION_OUTPUT = PILOT / "区段三项复核记录.json"
EVIDENCE = PILOT / "类别取证"
MAX_TOKENS = 12
INPUT_SIZE = 768
STAGES = {
    "固定复核": "Use the R01 checklist to answer the question from the images.",
    "角色协作": "Verify the upstream assessment against the images. Correct a claim if the images do not support it.",
}
RELATION_ANSWERS = {
    "SAME": "SAME", "SAME SECTION": "SAME",
    "DIFFERENT": "DIFFERENT", "DIFFERENT SECTIONS": "DIFFERENT",
    "UNKNOWN": "UNKNOWN",
}


def relation_question(boxes: list) -> str:
    return (f"Image 1 is the full photo. Images 2 and 3 are crops from boxes {boxes}. "
            "Classify the relationship between the conveyor and protective structure shown. "
            "Answer SAME if they visibly belong to the same section, DIFFERENT if visibly in different sections, "
            "or UNKNOWN if the relationship cannot be established. Reply with one of these words.")


def parse_relation(raw: str) -> str | None:
    return RELATION_ANSWERS.get(raw.strip().rstrip(".").upper())


def sources_for_run() -> list[ImageSource]:
    manifest = read_json(EXPERIMENT_SOURCES / "巡检采集分组清单.json")
    digest_by_path = {record_path(row["source_image"]).resolve(): row["image_sha256"] for row in manifest["points"]}
    point, = [(image, digest_by_path[image.resolve()])
              for row, image, _ in load_reviewed_frames() if row["point"] == "P01"]
    image, digest = point
    return open_sources(False) + open_sources(True) + [ImageSource("P01", image, digest, image)]


def find_crops(source: ImageSource, frame: Image.Image, previous: dict) -> tuple[dict, dict]:
    packet = original_regions(source)
    if frame.size != packet["image_size"]:
        raise ValueError(f"{source.point} 的原图与标注尺寸不一致")
    evidence = {}
    images = {}
    width, height = frame.size
    for field, (_, labels) in CATEGORIES.items():
        candidates = [row for row in packet["objects"] if row["label"] in labels]
        if not candidates:
            continue
        boxes = {}
        for row in candidates:
            x1, y1, x2, y2 = row["bbox_xyxy_px"]
            box = (max(0, floor(x1)), max(0, floor(y1)), min(width, ceil(x2)), min(height, ceil(y2)))
            if box[0] < box[2] and box[1] < box[3]:
                boxes[row["id"]] = box
        if len(boxes) != len(candidates):
            raise ValueError(f"{source.point} 有无法裁取的正式区域")
        def area(row: dict) -> int:
            x1, y1, x2, y2 = boxes[row["id"]]
            return (x2 - x1) * (y2 - y1)
        selected = min(candidates, key=lambda row: (-area(row), row["source_shape_index"]))
        region = selected["id"]
        box = boxes[region]
        prior = previous.get(region)
        if prior is None:
            path = EVIDENCE / source.point / f"{region}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            frame.crop(box).save(path)
        else:
            path = PILOT / prior["file"]
            if (list(box) != prior["crop_bbox_xyxy_px"]
                    or sha256(path.read_bytes()).hexdigest() != prior["crop_sha256"]):
                raise ValueError(f"{source.point} 的 {region} 局部来源不一致")
        with Image.open(path) as opened:
            crop = opened.convert("RGB")
        if crop.tobytes() != frame.crop(box).tobytes():
            raise ValueError(f"{source.point} 的 {region} 局部与原图对应区域不一致")
        evidence[field] = {**selected, "crop_bbox_xyxy_px": box, "file": path.relative_to(PILOT).as_posix(),
                           "crop_sha256": sha256(path.read_bytes()).hexdigest()}
        images[field] = crop
    return {"source_annotation": packet["source_annotation"], "candidates": evidence}, images


def inspect_views(torch, processor, model, images: list, field: str, question: str, draft: str,
                  stage_order: tuple[str, ...]) -> dict:
    inputs = prepare_inputs(processor, images, "Inspect these images.", size=INPUT_SIZE)
    with torch.inference_mode():
        features = model.get_image_features(
            inputs["pixel_values"], inputs["pixel_attention_mask"], return_dict=True,
        ).pooler_output
    results = {}
    for stage in stage_order:
        prompt = f"{STAGES[stage]}\nPrior model answer: {draft}.\n{question}"
        encoded = prepare_inputs(processor, images, prompt, size=INPUT_SIZE)
        start = perf_counter()
        with torch.inference_mode():
            tokens = model.generate(
                input_ids=encoded["input_ids"], attention_mask=encoded["attention_mask"],
                image_hidden_states=features, max_new_tokens=MAX_TOKENS, do_sample=False,
            )
        generated = tokens[0, encoded["input_ids"].shape[-1]:]
        raw = processor.decode(generated, skip_special_tokens=True).strip()
        parsed = parse_relation(raw) if field == "RELATION" else parse_reply(field, raw)
        results[stage] = {"prompt": prompt, "raw": raw, "parsed": parsed,
                          "seconds": round(perf_counter() - start, 3)}
    return results


def run() -> None:
    if OUTPUT.exists():
        raise FileExistsError(f"已有运行记录：{OUTPUT}")
    prior = read_json(RESULTS)
    if not prior["complete"] or prior["model_sha256"] != MODEL_SHA256:
        raise ValueError("先前的区域来源记录不完整或使用了其他权重")
    previous = {case["point"]: case for case in prior["cases"]}
    torch, processor, model = load_local_model()
    cases = []
    report = {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256, "complete": False,
              "selection": "按类别取裁剪面积最大者，面积相同取原对象序号较小者", "cases": cases}
    index = ["# 类别取证的图像依据", "", "| 点位 | 类别 | 原始区域 | 局部图 |", "| --- | --- | --- | --- |"]
    sources = sources_for_run()
    for number, source in enumerate(sources):
        image_data = source.image.read_bytes()
        if sha256(image_data).hexdigest() != source.image_sha256:
            raise ValueError(f"{source.point} 的原图摘要不一致")
        with Image.open(io.BytesIO(image_data)) as opened:
            frame = opened.convert("RGB")
        from_previous = previous.get(source.point, {})
        packet, crops = find_crops(source, frame, from_previous.get("crops", {}))
        draft = from_previous.get("upstream_draft", {})
        stages = tuple(STAGES) if number % 2 == 0 else tuple(reversed(STAGES))
        checks = {}
        for field, crop in crops.items():
            region = packet["candidates"][field]
            box = region["crop_bbox_xyxy_px"]
            question = (f"Image 1 is the full photo. Image 2 is a crop from box {box} in image 1. "
                        f"Does image 2 clearly show {CATEGORIES[field][0]}? Answer Yes, No, or Unknown.")
            checks[field] = inspect_views(
                torch, processor, model, [frame, crop], field, question, draft.get(field, "none recorded"), stages,
            )
            url = (PILOT / region["file"]).as_posix()
            index.append(f"| {source.point} | {region['label']} | {region['id']} | [打开局部](<{url}>) |")
        if not crops:
            index.append(f"| {source.point} | 缺相关对象标注 |  |  |")
        if len(crops) == len(CATEGORIES):
            boxes = [packet["candidates"][field]["crop_bbox_xyxy_px"] for field in CATEGORIES]
            checks["RELATION"] = inspect_views(
                torch, processor, model, [frame, *crops.values()], "RELATION", relation_question(boxes),
                draft.get("RELATION", "none recorded"), stages,
            )

        methods = {}
        for stage in stages:
            observed = {field: checks[field][stage]["parsed"] if field in checks else None for field in CATEGORIES}
            supporting = {field: packet["candidates"][field]["id"] for field, value in observed.items() if value == "YES"}
            relation = checks["RELATION"][stage]["parsed"] if "RELATION" in checks else None
            fields = {field: "YES" if field in supporting else "UNKNOWN" for field in CATEGORIES}
            if len(supporting) < len(CATEGORIES):
                relation = None
            basis = " / ".join(f"{field} {supporting.get(field, '待确认')}" for field in CATEGORIES)
            methods[stage] = {"fields": fields, "supporting_regions": supporting, "relation": relation or "UNKNOWN",
                              "rule": publish(source.point, source.point, {**fields, "RELATION": relation or "UNKNOWN",
                                                                          "BASIS": basis})}
        cases.append({"point": source.point, "image_sha256": source.image_sha256, **packet,
                      "upstream": {field: draft[field] for field in (*CATEGORIES, "RELATION") if field in draft},
                      "raw_checks": checks, "methods": methods})
        report["complete"] = len(cases) == len(sources)
        pending = OUTPUT.with_suffix(".pending")
        pending.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        pending.replace(OUTPUT)
        print(source.point, {stage: row["rule"]["judgment"] for stage, row in methods.items()}, flush=True)
    (EVIDENCE / "取证索引.md").write_text("\n".join(index) + "\n", encoding="utf-8")


def review_relation_only() -> None:
    if RELATION_OUTPUT.exists():
        raise FileExistsError(f"已有运行记录：{RELATION_OUTPUT}")
    previous = read_json(OUTPUT)
    if not previous["complete"] or previous["model_sha256"] != MODEL_SHA256:
        raise ValueError("原运行记录尚未完成或使用了其他权重")
    sources = {source.point: source for source in sources_for_run()}
    torch, processor, model = load_local_model()
    results = []
    for case in previous["cases"]:
        if "RELATION" not in case["raw_checks"]:
            continue
        point = case["point"]
        source = sources[point]
        original = source.image.read_bytes()
        if sha256(original).hexdigest() != case["image_sha256"]:
            raise ValueError(f"{point} 原图与上一轮不一致")
        with Image.open(io.BytesIO(original)) as opened:
            views = [opened.convert("RGB")]
        boxes = []
        for field in CATEGORIES:
            evidence = case["candidates"][field]
            cropped = (PILOT / evidence["file"]).read_bytes()
            if sha256(cropped).hexdigest() != evidence["crop_sha256"]:
                raise ValueError(f"{point} 局部图与上一轮不一致")
            with Image.open(io.BytesIO(cropped)) as opened:
                views.append(opened.convert("RGB"))
            boxes.append(evidence["crop_bbox_xyxy_px"])
        checks = inspect_views(torch, processor, model, views, "RELATION", relation_question(boxes),
                               case["upstream"].get("RELATION", "none recorded"), tuple(case["methods"]))
        for stage, result in checks.items():
            original_method = case["methods"][stage]
            qualified = len(original_method["supporting_regions"]) == len(CATEGORIES)
            result["retained"] = (result["parsed"] if qualified else None) or "UNKNOWN"
        results.append({"point": point, "image_sha256": case["image_sha256"], "candidates": case["candidates"],
                        "methods": checks})
        print(point, {stage: row["raw"] for stage, row in checks.items()}, flush=True)
    RELATION_OUTPUT.write_text(json.dumps(
        {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256, "cases": results},
        ensure_ascii=False, indent=2,
    ) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--关系复核", dest="relation_only", action="store_true")
    if parser.parse_args().relation_only:
        review_relation_only()
    else:
        run()
