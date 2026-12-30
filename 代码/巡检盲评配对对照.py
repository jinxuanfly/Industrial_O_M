"""在已冻结的新点位上运行固定检查表与按缺项派工的 R01 对照。"""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import io
import json
from pathlib import Path
import re
from time import perf_counter

from 巡检图像流程对照 import (
    CONVEYOR_LABELS, FIELDS, FORM_VALUES, GUARD_LABELS, MODEL, MODEL_SHA256, PROJECT, REVISION,
    ImageSource, describe_regions, load_local_model, original_regions, prepare_inputs, publish, read_json,
)


from 项目路径 import POINT_REVIEW, record_path


BATCH = POINT_REVIEW
MANIFEST = BATCH / "冻结清单.json"
FORM = BATCH / "复核表.md"
REFERENCE = BATCH / "人工观察冻结.json"
OUTPUT = BATCH / "配对运行记录.json"
SIZE = 768
TOKEN_LIMIT = 36
METHODS = ("固定复核", "角色协作")
QUESTIONS = {
    "CONVEYOR": "Can a conveyor belt or idler roller be clearly located? Answer YES, NO if not seen, "
                "or UNKNOWN if unclear.",
    "GUARD": "Can a railing or mesh guard be clearly located? Answer YES, NO if not seen, or UNKNOWN if unclear.",
    "RELATION": "Do the visible conveyor part and guard belong to the same visible section? "
                "Answer SAME, DIFFERENT, or UNKNOWN if the relationship is unclear.",
}
LABELS = {"CONVEYOR": CONVEYOR_LABELS, "GUARD": GUARD_LABELS}


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, data: dict) -> None:
    temporary = path.with_suffix(".pending")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def scoped_values(fields: dict) -> dict:
    return fields if all(fields[field] == "YES" for field in LABELS) else {**fields, "RELATION": "UNKNOWN"}


def freeze_reference() -> None:
    if REFERENCE.exists():
        raise FileExistsError(f"已有人工观察冻结记录：{REFERENCE}")
    manifest = read_json(MANIFEST)
    images = {row["id"]: row for row in manifest["images"]}
    records = []
    for line_number, line in enumerate(FORM.read_text(encoding="utf-8").splitlines(), 1):
        marker = re.match(r"^\| \[(Q\d{2})\]", line)
        if not marker:
            continue
        point = marker[1]
        _, conveyor, guard, relation, observation = (part.strip() for part in line[1:-1].split("|"))
        if not all((conveyor, guard, relation, observation)):
            raise ValueError(f"{point} 的人工观察尚未完整")
        source = images[point]
        if digest(BATCH / "图片" / f"{point}.jpg") != source["image_sha256"]:
            raise ValueError(f"{point} 的照片与冻结清单不符")
        fields = {field: FORM_VALUES[value] for field, value in zip(FIELDS, (conveyor, guard, relation), strict=True)}
        scoped = scoped_values(fields)
        result = publish(point, source["frame"], {**scoped, "BASIS": observation})
        if result["status"] != "已发布":
            raise ValueError(f"{point} 的人工观察无法按 R01 核对")
        records.append({
            "id": point, "frame": source["frame"], "image_sha256": source["image_sha256"],
            "observation_fields": fields, "r01_fields": scoped, "judgment": result["judgment"],
            "observation": observation, "source": f"复核表.md:{line_number}",
        })
    if [row["id"] for row in records] != list(images) or len(records) != 13:
        raise ValueError("人工复核表的点位与冻结清单不同")
    write_json(REFERENCE, {"form_sha256": digest(FORM), "manifest_sha256": digest(MANIFEST), "records": records})
    print(dict(Counter(row["judgment"] for row in records)), flush=True)


def parse_answer(field: str, raw: str, catalog: dict) -> dict:
    options = "SAME|DIFFERENT|UNKNOWN" if field == "RELATION" else "YES|NO|UNKNOWN"
    match = re.match(rf"^\s*(?:ANSWER\s*:\s*)?({options})\b", raw, flags=re.IGNORECASE)
    value = match[1].upper() if match else "UNKNOWN"
    reason = raw[match.end():].lstrip(" \t\r\n.,:;–-") if match else ""
    references = sorted({f"REGION_{int(number):02d}" for number in re.findall(
        r"\bREGION[ _-]?(\d{1,3})\b", reason, flags=re.IGNORECASE,
    )})
    by_id = {item["id"]: item["label"] for item in catalog["objects"]}
    return {"value": value, "parseable": match is not None, "reason": reason, "cited_regions": references,
            "invalid_regions": [identifier for identifier in references if identifier not in by_id],
            "covered": any(by_id.get(identifier) in LABELS.get(field, ()) for identifier in references)}


def should_request(field: str, item: dict, catalog: dict) -> list[str]:
    reasons = []
    if not item["parseable"] or item["value"] == "UNKNOWN":
        reasons.append("未给出确定的观察值")
    if not item["reason"] or item["invalid_regions"]:
        reasons.append("缺少可核对的理由或存在无效区域编号")
    if item["value"] == "YES" and not item["covered"]:
        reasons.append("肯定值缺少类别相符的区域引用")
    if item["value"] == "NO" and any(a["label"] in LABELS[field] for a in catalog["objects"]):
        reasons.append("未见对象与现有对象标注线索需复查")
    return reasons


def summarize(point: str, frame: str, fields: dict) -> dict:
    values = scoped_values({field: fields[field]["value"] if field in fields else "UNKNOWN" for field in FIELDS})
    return {"fields": fields, "r01_fields": values, **publish(point, frame, values, candidate=True)}


def execute() -> None:
    from PIL import Image

    if OUTPUT.exists():
        raise FileExistsError(f"已有配对运行记录：{OUTPUT}")
    if not REFERENCE.exists():
        raise FileNotFoundError("请先冻结人工观察")
    reference = read_json(REFERENCE)
    if reference["form_sha256"] != digest(FORM) or reference["manifest_sha256"] != digest(MANIFEST):
        raise ValueError("人工观察或图片清单在冻结后发生变化")
    # 输入模型的内容只来自图像、对象标注、R01 问题和本轮生成的共同草稿。
    torch, processor, model = load_local_model()
    cases = []
    manifest = read_json(MANIFEST)
    report = {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256,
              "reference_sha256": digest(REFERENCE), "manifest_sha256": digest(MANIFEST),
              "complete": False, "size": SIZE, "max_tokens_per_call": TOKEN_LIMIT, "cases": cases}
    for number, row in enumerate(manifest["images"]):
        point, frame = row["id"], row["frame"]
        source = ImageSource(point, BATCH / "图片" / f"{point}.jpg", row["image_sha256"], record_path(row["source_image"]))
        image_data = source.image.read_bytes()
        if sha256(image_data).hexdigest() != source.image_sha256:
            raise ValueError(f"{point} 的匿名图与原图摘要不符")
        with Image.open(io.BytesIO(image_data)) as opened:
            image = opened.convert("RGB")
        catalog = original_regions(source)
        shown = describe_regions(catalog)
        inputs = prepare_inputs(processor, image, "Inspect this image.", size=SIZE)
        with torch.inference_mode():
            features = model.get_image_features(
                inputs["pixel_values"], inputs["pixel_attention_mask"], return_dict=True,
            ).pooler_output
        if int((inputs["input_ids"] == model.config.image_token_id).sum()) != features.numel() // features.shape[-1]:
            raise RuntimeError(f"{point} 的原图占位与特征数量不符")

        def ask(field: str, stage: str, context: str = "") -> dict:
            prompt = (f"Inspect the actual photo for research rule R01. {shown}\n{stage}\n{context}\n"
                      f"{QUESTIONS[field]} Begin with the answer. Then briefly name the location or what is unclear. "
                      "If using a marked box in the catalog, give its REGION ID. Do not infer a relation from a box.")
            batch = prepare_inputs(processor, image, prompt, size=SIZE)
            start = perf_counter()
            with torch.inference_mode():
                output = model.generate(
                    input_ids=batch["input_ids"], attention_mask=batch["attention_mask"],
                    image_hidden_states=features, max_new_tokens=TOKEN_LIMIT, do_sample=False,
                )
            tokens = output[0, batch["input_ids"].shape[-1]:]
            raw = processor.decode(tokens, skip_special_tokens=True).strip()
            return {**parse_answer(field, raw, catalog), "raw": raw, "prompt": prompt,
                    "seconds": round(perf_counter() - start, 3), "tokens": len(tokens)}

        draft = {field: ask(field, "Make an initial observation.") for field in LABELS}
        if all(draft[field]["value"] == "YES" for field in LABELS):
            draft["RELATION"] = ask("RELATION", "Make an initial observation.", "Both objects were reported as located.")
        context = "Common draft: " + ", ".join(f"{field}={item['value']}" for field, item in draft.items())
        methods = {}
        order = METHODS if number % 2 == 0 else tuple(reversed(METHODS))
        for method in order:
            final = dict(draft)
            events = []
            stage = ("Follow the fixed review checklist." if method == METHODS[0]
                     else "As the verifier, inspect the specific field requested by the upstream observer.")
            for field in LABELS:
                reasons = ["按固定检查表复核"] if method == METHODS[0] else should_request(field, draft[field], catalog)
                if reasons:
                    final[field] = ask(field, stage, context)
                    events.append({"field": field, "trigger": reasons})
            if all(final[field]["value"] == "YES" for field in LABELS):
                final["RELATION"] = ask("RELATION", stage, context + ". Both objects currently reported as located.")
                events.append({"field": "RELATION", "trigger": ["复核后两类对象均可定位，检查区段"]})
            else:
                final.pop("RELATION", None)
            calls = [final[event["field"]] for event in events]
            methods[method] = {
                **summarize(point, frame, final), "events": events, "calls": len(calls),
                "generation_seconds": round(sum(item["seconds"] for item in calls), 3),
                "generated_tokens": sum(item["tokens"] for item in calls),
            }
        cases.append({"point": point, "frame": frame, "image_sha256": source.image_sha256, "catalog": catalog,
                      "draft": summarize(point, frame, draft), "methods": methods})
        report["complete"] = len(cases) == len(manifest["images"])
        write_json(OUTPUT, report)
        print(point, {name: (item["judgment"], item["status"], item["calls"]) for name, item in methods.items()},
              flush=True)


def score() -> dict:
    reference = read_json(REFERENCE)
    run = read_json(OUTPUT)
    if (not run["complete"] or run["reference_sha256"] != digest(REFERENCE)
            or reference["form_sha256"] != digest(FORM) or run["manifest_sha256"] != digest(MANIFEST)):
        raise ValueError("配对记录和冻结样本或观察无法核对")
    if [row["id"] for row in reference["records"]] != [case["point"] for case in run["cases"]]:
        raise ValueError("两份记录的点位顺序不一致")
    totals = {label: Counter() for label in ("共同草稿", *METHODS)}
    paired = Counter()
    rows = []
    for observed, case in zip(reference["records"], run["cases"], strict=True):
        if observed["image_sha256"] != case["image_sha256"] or observed["frame"] != case["frame"]:
            raise ValueError(f"{case['point']} 的图像来源与观察不匹配")
        target = observed["r01_fields"]
        fields = FIELDS if all(target[field] == "YES" for field in LABELS) else FIELDS[:2]
        initial = case["draft"]["r01_fields"]
        correct = {}
        for method, result in (("共同草稿", case["draft"]), *case["methods"].items()):
            counter = totals[method]
            values = result["r01_fields"]
            correct[method] = result["judgment"] == observed["judgment"]
            counter["R01一致"] += correct[method]
            counter[f"{observed['judgment']}一致"] += correct[method]
            counter["字段一致"] += sum(values[field] == target[field] for field in fields)
            counter["对象一致"] += sum(values[field] == target[field] for field in LABELS)
            if "RELATION" in fields:
                counter["区段一致"] += values["RELATION"] == target["RELATION"]
            if method != "共同草稿":
                counter["修订正确"] += sum(initial[field] != target[field] == values[field] for field in fields)
                counter["由对改错"] += sum(initial[field] == target[field] != values[field] for field in fields)
                counter["复核调用"] += result["calls"]
                counter["复核生成词元"] += result["generated_tokens"]
        paired[tuple(correct[method] for method in METHODS)] += 1
        rows.append({"point": case["point"], "reference_judgment": observed["judgment"], "agreement": correct})
    return {"points": len(rows), "observed_r01": dict(Counter(row["judgment"] for row in reference["records"])),
            "totals": totals, "paired_r01": {str(k): v for k, v in paired.items()}, "rows": rows}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--冻结人工观察", dest="freeze", action="store_true")
    modes.add_argument("--评分", dest="grade", action="store_true")
    args = parser.parse_args()
    if args.freeze:
        freeze_reference()
    elif args.grade:
        print(json.dumps(score(), ensure_ascii=False, indent=2))
    else:
        execute()
