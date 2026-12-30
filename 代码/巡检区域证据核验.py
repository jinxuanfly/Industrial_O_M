"""选择真实标注区域，并用局部图像复核对象判断。"""

from argparse import ArgumentParser
from hashlib import sha256
import io
import json
from math import ceil, floor
from string import ascii_uppercase
from time import perf_counter

from PIL import Image

from 巡检图像流程对照 import (
    MODEL, MODEL_SHA256, PILOT, REGION_OUTPUT, REVISION, load_local_model,
    open_sources, original_regions, parse_reply, prepare_inputs, publish, read_json,
)
from 巡检协作预实验 import CONVEYOR_LABELS, GUARD_LABELS


EVIDENCE_DIR = PILOT / "区域证据"
RESULTS = PILOT / "局部证据核验结果.json"
DIRECT_RESULTS = PILOT / "局部直读排查.json"
STAGES = {
    "固定复核": "Follow the inspection checklist and reassess the image.",
    "角色协作": "As the verification role, independently challenge the upstream claim using the image provided.",
}
CATEGORIES = {
    "CONVEYOR": ("a conveyor belt or an idler roller", CONVEYOR_LABELS),
    "GUARD": ("a protective railing or mesh guard", GUARD_LABELS),
}
LETTERS = ascii_uppercase[:-1]
NONE = "Z"


def save_report(report: dict) -> None:
    pending = RESULTS.with_suffix(".pending")
    pending.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pending.replace(RESULTS)


def build_catalog(sources, previous: dict) -> list[tuple]:
    catalog = []
    index = [
        "# 巡检局部证据",
        "",
        "局部图由原图和官方标注框直接裁取。编号可追溯至对应的原始对象标注记录。",
        "",
        "| 点位 | 区域 | 官方对象类别 | 原图局部 |",
        "| --- | --- | --- | --- |",
    ]
    for source in sources:
        image_data = source.image.read_bytes()
        if sha256(image_data).hexdigest() != source.image_sha256:
            raise ValueError(f"{source.point} 的原图摘要与清单不一致")
        regions = original_regions(source)
        recorded = previous[source.point]
        if source.image_sha256 != recorded["image_sha256"] or json.loads(json.dumps(regions)) != recorded["original_regions"]:
            raise ValueError(f"{source.point} 的来源或标注与上一轮运行不一致")
        with Image.open(io.BytesIO(image_data)) as opened:
            frame = opened.convert("RGB")
        width, height = frame.size
        if (width, height) != regions["image_size"]:
            raise ValueError(f"{source.point} 的标注尺寸和照片尺寸不一致")
        crops = {}
        for region in regions["objects"]:
            x1, y1, x2, y2 = region["bbox_xyxy_px"]
            box = (max(0, floor(x1)), max(0, floor(y1)), min(width, ceil(x2)), min(height, ceil(y2)))
            if box[0] >= box[2] or box[1] >= box[3]:
                raise ValueError(f"{source.point} 的 {region['id']} 无法裁取")
            crop_path = EVIDENCE_DIR / source.point / f"{region['id']}.png"
            crop_path.parent.mkdir(parents=True, exist_ok=True)
            frame.crop(box).save(crop_path)
            crops[region["id"]] = {
                **region, "crop_bbox_xyxy_px": box, "file": crop_path.relative_to(PILOT).as_posix(),
                "crop_sha256": sha256(crop_path.read_bytes()).hexdigest(),
            }
            index.append(f"| {source.point} | {region['id']} | {region['label']} | "
                         f"[查看局部](<{crop_path.as_posix()}>) |")
        if not crops:
            index.append(f"| {source.point} |  | 暂无相关官方标注 |  |")
        catalog.append((source, frame, regions, crops))
    (EVIDENCE_DIR / "局部图索引.md").write_text("\n".join(index) + "\n", encoding="utf-8")
    return catalog


class VisualChoices:
    def __init__(self):
        self.torch, self.processor, self.model = load_local_model()

    def features(self, image: Image.Image, size: int):
        visual = prepare_inputs(self.processor, image, "Inspect this image.", size=size)
        with self.torch.inference_mode():
            return self.model.get_image_features(
                visual["pixel_values"], visual["pixel_attention_mask"], return_dict=True,
            ).pooler_output

    def choose(self, image: Image.Image, features, size: int, prompt: str, options: tuple[str, ...]) -> dict:
        token_ids = [self.processor.tokenizer.encode(option, add_special_tokens=False) for option in options]
        if any(len(ids) != 1 for ids in token_ids) or len({ids[0] for ids in token_ids}) != len(options):
            raise ValueError("候选答案须对应各不相同的单个模型词元")
        inputs = prepare_inputs(self.processor, image, prompt, size=size)
        with self.torch.inference_mode():
            scores = self.model(
                input_ids=inputs["input_ids"], attention_mask=inputs["attention_mask"],
                image_hidden_states=features, use_cache=False, logits_to_keep=1,
            ).logits[0, -1, [ids[0] for ids in token_ids]].tolist()
        return {
            "answer": options[max(range(len(options)), key=scores.__getitem__)],
            "option_scores": dict(zip(options, scores, strict=True)),
            "prompt": prompt,
        }


def review_frame(model: VisualChoices, frame: Image.Image, features, crops: dict, draft: dict,
                 stage: str, point: str, crop_cache: dict) -> dict:
    start = perf_counter()
    judgments = {}
    references = []
    for field, (category, labels) in CATEGORIES.items():
        available = [region for region in crops.values() if region["label"] in labels]
        if not available:
            judgments[field] = {"status": "无同类标注局部", "candidate": None}
            continue
        options = dict(zip(LETTERS, available))
        if len(options) != len(available):
            raise ValueError("区域候选数量超出单字母可选范围")
        menu = "\n".join(
            f"{key}: {region['id']} {region['label']} box {region['crop_bbox_xyxy_px']}"
            for key, region in options.items()
        )
        prompt = (f"{STAGES[stage]} The upstream finding for {category} is {draft.get(field, 'UNKNOWN')}. "
                  f"Choose one crop that can help verify {category} in the photo. "
                  f"Answer only its letter, or Z if none can help.\n{menu}\nZ: no suitable crop.")
        choice = model.choose(frame, features, 1024, prompt, (*options, NONE))
        region = options.get(choice["answer"])
        if region is None:
            judgments[field] = {"status": "未选依据", "candidate": None, "selection": choice}
            continue
        region_id = region["id"]
        if region_id not in crop_cache:
            with Image.open(PILOT / region["file"]) as opened:
                crop = opened.convert("RGB")
            crop_cache[region_id] = crop, model.features(crop, 512)
        crop, crop_features = crop_cache[region_id]
        prompt = (f"{STAGES[stage]} Does this crop clearly show {category}? Answer only a letter.\n"
                  "A: clearly visible.\nB: not visible in this crop.\nZ: unclear in this crop.")
        check = model.choose(crop, crop_features, 512, prompt, ("A", "B", NONE))
        status = {"A": "模型判为可定位", "B": "所选局部未见对象", NONE: "局部还看不清"}[check["answer"]]
        judgments[field] = {"status": status, "candidate": region_id, "selection": choice, "crop_check": check}
        if check["answer"] == "A":
            references.append(region_id)

    relation = "UNKNOWN"
    relation_review = None
    if len(references) == len(CATEGORIES):
        boxes = [crops[region]["crop_bbox_xyxy_px"] for region in references]
        prompt = (f"{STAGES[stage]} Recheck the entire image. Referring to the conveyor and guard boxes "
                  f"{boxes}, can you locate both in the same visible conveyor section? Answer only a letter.\n"
                  "A: visibly the same section.\nB: visibly different sections.\nZ: visually unclear.")
        relation_review = model.choose(frame, features, 1024, prompt, ("A", "B", NONE))
        relation = {"A": "SAME", "B": "DIFFERENT", NONE: "UNKNOWN"}[relation_review["answer"]]
    parsed = {field: "YES" if result["status"] == "模型判为可定位" else "UNKNOWN"
              for field, result in judgments.items()}
    reasons = [f"{field} {result['status']}" for field, result in judgments.items()]
    result = publish(point, point, {**parsed, "RELATION": relation, "BASIS": " / ".join(reasons)})
    return {
        "fields": parsed, "region_ids": references, "object_reviews": judgments, "relation": relation,
        "relation_review": relation_review, "rule": result, "seconds": round(perf_counter() - start, 3),
    }


def main() -> None:
    if RESULTS.exists():
        raise FileExistsError(f"已有运行记录：{RESULTS}")
    rounds = [read_json(REGION_OUTPUT), read_json(PILOT / "P04区域校准记录.json")]
    if any(not run["complete"] or run["model_sha256"] != MODEL_SHA256 for run in rounds):
        raise ValueError("上一轮运行尚未完成或模型权重与当前版本不一致")
    previous = {case["id"]: case for run in rounds for case in run["cases"]}
    catalog = build_catalog(open_sources(False) + open_sources(True), previous)
    print("原图局部索引已生成", flush=True)
    model = VisualChoices()
    cases = []
    report = {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256, "device": "CPU",
              "complete": False, "cases": cases}
    for order, (source, frame, regions, crops) in enumerate(catalog):
        features = model.features(frame, 1024)
        crop_cache = {}
        stage_order = tuple(STAGES) if order % 2 == 0 else tuple(reversed(STAGES))
        draft = previous[source.point]["draft"]["parsed"]
        methods = {
            stage: review_frame(model, frame, features, crops, draft, stage, source.point, crop_cache)
            for stage in stage_order
        }
        cases.append({
            "point": source.point, "image_sha256": source.image_sha256,
            "annotation": regions["source_annotation"], "crops": crops, "upstream_draft": draft, "methods": methods,
        })
        report["complete"] = len(cases) == len(catalog)
        save_report(report)
        print(source.point, {key: value["rule"]["judgment"] for key, value in methods.items()}, flush=True)


def check_directly() -> None:
    if DIRECT_RESULTS.exists():
        raise FileExistsError(f"已有运行记录：{DIRECT_RESULTS}")
    report = read_json(RESULTS)
    if not report["complete"]:
        raise ValueError("局部证据核验还未完成")
    by_point = {case["point"]: case for case in report["cases"]}
    checks = (
        ("B04", by_point["B04"]["methods"]["固定复核"]["object_reviews"]["CONVEYOR"]["candidate"], "CONVEYOR"),
        ("B03", "REGION_01", "CONVEYOR"),
        ("B03", "REGION_01", "GUARD"),
        ("P04", "REGION_01", "CONVEYOR"),
        ("P04", "REGION_03", "GUARD"),
    )
    model = VisualChoices()
    features_by_crop = {}
    results = []
    for point, region_id, field in checks:
        region = by_point[point]["crops"][region_id]
        image_path = PILOT / region["file"]
        if region["crop_sha256"] != sha256(image_path.read_bytes()).hexdigest():
            raise ValueError(f"{point} 的 {region_id} 局部摘要不一致")
        if image_path not in features_by_crop:
            with Image.open(image_path) as opened:
                image = opened.convert("RGB")
            features_by_crop[image_path] = image, model.features(image, 512)
        image, features = features_by_crop[image_path]
        category, _ = CATEGORIES[field]
        prompt = f"Does this crop clearly show {category}? Answer Yes, No, or Unknown."
        inputs = prepare_inputs(model.processor, image, prompt, size=512)
        with model.torch.inference_mode():
            tokens = model.model.generate(
                input_ids=inputs["input_ids"], attention_mask=inputs["attention_mask"],
                image_hidden_states=features, max_new_tokens=12, do_sample=False,
            )
        raw = model.processor.decode(tokens[0, inputs["input_ids"].shape[-1]:], skip_special_tokens=True).strip()
        result = parse_reply(field, raw)
        results.append({"point": point, "region": region_id, "field": field, "crop_sha256": region["crop_sha256"],
                        "prompt": prompt, "raw": raw, "parsed": result})
        print(point, region_id, field, raw, flush=True)
    DIRECT_RESULTS.write_text(json.dumps(
        {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256, "checks": results},
        ensure_ascii=False, indent=2,
    ) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--直读排查", action="store_true", help="直接检查五个来自真实局部图的对象问题")
    if parser.parse_args().直读排查:
        check_directly()
    else:
        main()
