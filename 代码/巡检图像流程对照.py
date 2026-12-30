"""用同一离线视觉模型比较 R01 的固定复核和角色协作。"""

from argparse import ArgumentParser
from dataclasses import dataclass
from hashlib import file_digest, sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
from time import perf_counter

from 巡检协作预实验 import (
    CONVEYOR_LABELS, GUARD_LABELS, annotation_evidence, assess, guard_evidence, load_reviewed_frames,
)


from 项目路径 import DATASET, PILOT, PROJECT, record_path
MODEL = "HuggingFaceTB/SmolVLM-256M-Instruct"
REVISION = "d039ab0d4b9311b617e8ffec1d06c8464364aeb3"
MODEL_SHA256 = "74dea5904032e5ae99a2e0eef5179e6ac0f1dedc3ab0c7c2a5d4d387c843203e"
MODEL_DIR = PILOT / ".model" / MODEL.split("/")[-1]
OUTPUT = PILOT / "图像流程运行记录.json"
REGION_OUTPUT = PILOT / "标注区域流程运行记录.json"
ANSWER_TOKENS = 12
BASIS_TOKENS = 48
FIELDS = ("CONVEYOR", "GUARD", "RELATION")
VISIBILITY = {"YES": True, "NO": False, "UNKNOWN": None}
RELATION = {"SAME": True, "DIFFERENT": False, "UNKNOWN": None}
FORM_VALUES = {"能定位": "YES", "未看到": "NO", "看不清": "UNKNOWN",
               "同一区段": "SAME", "不同区段": "DIFFERENT", "待确认": "UNKNOWN"}

RULE = ("R01 requires a visually located conveyor belt or idler roller, a visually located candidate "
        "protective railing or mesh guard, and a visible connection to the same conveyor section. "
        "Assess the photo only. Keep uncertain evidence unknown.")
QUESTIONS = {
    "CONVEYOR": "Can you locate a conveyor belt or an idler roller in this photo? Answer Yes, No, or Unknown.",
    "GUARD": "Can you locate a candidate protective railing or mesh guard in this photo? Answer Yes, No, or Unknown.",
    "RELATION": "Can you tell that the conveyor part and railing or mesh guard are in the same visible section? "
                "Answer Yes for clearly the same section, No for clearly different sections, or Unknown if "
                "one object is not located or the spatial relation is unclear.",
    "BASIS": "Briefly say where the relevant objects are in the image or what evidence is unclear. Use one sentence.",
}

STAGES = {
    "初稿": "Make an initial assessment using the photo.",
    "固定复核": "This is the routine second pass of the same checklist. Review the draft, inspect the photo "
                "again and give your own final answer to the question.",
    "角色协作": "You are the evidence verification role receiving a draft from an upstream observer. "
                "Check the corresponding claim against the photo. Correct an unsupported claim or mark it unknown. "
                "Give your verified answer to the question.",
}
REGION_NOTE = ("The catalog below contains original dataset annotations. "
               "An unlisted object may still be visible in the full photo. Missing annotation does not mean absent. "
               "An annotation identifies an object, not its relationship to another object.")
REGION_QUESTIONS = {
    **QUESTIONS,
    "BASIS": "Give one sentence about the image positions or missing evidence. "
             "If you rely on catalog boxes, copy their REGION IDs into the sentence.",
    "CITATIONS": "Which catalog REGION IDs support your findings? Copy only the IDs you rely on, "
                 "or answer NONE if you cannot cite a relevant ID.",
}


@dataclass(frozen=True)
class ImageSource:
    point: str
    image: Path
    image_sha256: str
    original: Path


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def parse_reply(field: str, text: str) -> str | None:
    if field in {"BASIS", "CITATIONS"}:
        return text.strip() or None
    match = re.match(r"^[\s*]*\b(yes|no|unknown|uncertain|unclear)\b", text, re.IGNORECASE)
    if not match:
        return None
    answer = match[1].upper()
    if answer in {"UNCERTAIN", "UNCLEAR"}:
        answer = "UNKNOWN"
    if field == "RELATION":
        return {"YES": "SAME", "NO": "DIFFERENT", "UNKNOWN": "UNKNOWN"}[answer]
    return answer


def publish(point: str, frame: str, parsed: dict, *, candidate: bool = False) -> dict:
    required = set(FIELDS) if candidate else {*FIELDS, "BASIS"}
    if not required <= parsed.keys():
        return {"status": "未发布", "reason": "输出缺少必填字段或重复提供字段"}
    states = tuple(VISIBILITY[parsed[field]] for field in FIELDS[:2])
    both = False if False in states else None if None in states else True
    segment = RELATION[parsed["RELATION"]]
    if segment is not None and both is not True:
        return {"status": "未发布", "reason": "区段判断与对象定位相矛盾"}
    evidence = guard_evidence(point, frame, {
        "objects_located": both, "same_segment": segment, "observation": parsed.get("BASIS", ""),
    })
    result, = assess((evidence,))
    if candidate:
        return {"status": "待核验证据", "judgment": result.recommendation,
                "reason": "按模型字段计算的候选状态，图像依据待核验。"}
    return {"status": "已发布", "judgment": result.recommendation, "reason": result.reason}


def open_sources(calibration: bool) -> list[ImageSource]:
    if calibration:
        return [ImageSource(record["point"], image, sha256(image.read_bytes()).hexdigest(), image)
                for record, image, _ in load_reviewed_frames() if record["point"] == "P04"]
    mapping = read_json(PILOT / "来源记录.json")
    return [
        ImageSource(row["id"], PILOT / "图片" / f"{row['id']}.jpg", row["image_sha256"], record_path(row["source_image"]))
        for row in mapping["images"]
    ]


def original_regions(source: ImageSource) -> dict:
    original = source.original.resolve()
    data_root = (DATASET / "data").resolve()
    if not original.is_relative_to(data_root):
        raise ValueError(f"{source.point} 的标注来源超出数据集目录")
    packet = annotation_evidence(source.point, original, original.stem, expected_sha256=source.image_sha256)
    return {
        "source_annotation": original.with_suffix(".json").relative_to(PROJECT).as_posix(),
        "image_size": (packet["image_width_px"], packet["image_height_px"]),
        "objects": [
            {"id": f"REGION_{item['source_shape_index'] + 1:02d}", **item}
            for item in packet["objects"] if item["label"] in CONVEYOR_LABELS | GUARD_LABELS
        ],
    }


def describe_regions(regions: dict) -> str:
    width, height = regions["image_size"]
    lines = []
    for item in regions["objects"]:
        coordinates = [round(100 * value / size) for value, size in zip(
            item["bbox_xyxy_px"], (width, height, width, height), strict=True,
        )]
        lines.append(f"{item['id']}: {item['label']}, box {coordinates}")
    return "\n".join((
        REGION_NOTE, "Boxes are left, top, right, bottom as percentages of image size.",
        *(lines or ["There are no matching category annotations in this image."]),
    ))


def citation_audit(parsed: dict, regions: dict) -> dict:
    by_id = {item["id"]: item["label"] for item in regions["objects"]}
    text = f"{parsed.get('BASIS', '')}\n{parsed.get('CITATIONS', '')}"
    cited = sorted({f"REGION_{int(number):02d}" for number in re.findall(
        r"\bREGION[ _-]?(\d{1,3})\b", text, flags=re.IGNORECASE,
    )})
    valid = {item: by_id[item] for item in cited if item in by_id}
    unsupported_positive = {}
    for field, categories in (("CONVEYOR", CONVEYOR_LABELS), ("GUARD", GUARD_LABELS)):
        if parsed.get(field) == "YES" and not categories.intersection(valid.values()):
            unsupported_positive[field] = (
                "有同类标注但未引用" if categories.intersection(by_id.values()) else "无同类官方标注"
            )
    return {
        "cited_defined_regions": valid,
        "cited_unknown_regions": [item for item in cited if item not in by_id],
        "positive_fields_without_matching_reference": unsupported_positive,
    }


def load_local_model():
    from transformers import AutoModelForImageTextToText, AutoProcessor
    import torch

    weights = MODEL_DIR / "model.safetensors"
    with weights.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != MODEL_SHA256:
            raise ValueError("本地模型权重摘要与固定版本不符")
    torch.set_num_threads(4)
    processor = AutoProcessor.from_pretrained(MODEL_DIR, local_files_only=True, trust_remote_code=False)
    model = AutoModelForImageTextToText.from_pretrained(
        MODEL_DIR, local_files_only=True, trust_remote_code=False, use_safetensors=True, dtype=torch.float32,
    ).eval()
    return torch, processor, model


def prepare_inputs(processor, image, prompt: str, *, size: int = 1024):
    views = image if isinstance(image, list) else [image]
    content = [{"type": "image"} for _ in views] + [{"type": "text", "text": prompt}]
    messages = [{"role": "user", "content": content}]
    template = processor.apply_chat_template(messages, add_generation_prompt=True, tokenize=False)
    images = [views] if isinstance(image, list) else views
    return processor(text=template, images=images, size={"longest_edge": size}, return_tensors="pt")


def execute(calibration: bool, with_regions: bool = False) -> None:
    import io

    from PIL import Image

    output = REGION_OUTPUT if with_regions else OUTPUT
    if calibration:
        output = PILOT / ("P04区域校准记录.json" if with_regions else "P04逐项校准记录.json")
    if output.exists():
        raise FileExistsError(f"已有运行记录：{output}")
    torch, processor, model = load_local_model()

    def infer(image: Image.Image, features, stage: str, catalog: str, draft: dict | None = None) -> dict:
        start = perf_counter()
        prompt = "\n\n".join(part for part in (RULE, catalog, STAGES[stage]) if part)
        raw = {}
        parsed = {}
        usage = {}
        for field, question in questions.items():
            context = ""
            if draft is not None:
                context += f"\nDraft answer for this question: {draft[field]}"
            if field in {"RELATION", "BASIS", "CITATIONS"}:
                context += f"\nFindings for this pass: {json.dumps(parsed)}"
            inputs = prepare_inputs(processor, image, f"{prompt}{context}\n\n{question}")
            with torch.inference_mode():
                tokens = model.generate(
                    input_ids=inputs["input_ids"], attention_mask=inputs["attention_mask"],
                    image_hidden_states=features, max_new_tokens=BASIS_TOKENS if field == "BASIS" else ANSWER_TOKENS,
                    do_sample=False,
                )
            input_tokens = inputs["input_ids"].shape[-1]
            completion = tokens[0, input_tokens:]
            raw[field] = processor.decode(completion, skip_special_tokens=True).strip()
            usage[field] = {"input_tokens": input_tokens, "generated_tokens": len(completion)}
            value = parse_reply(field, raw[field])
            if value is not None:
                parsed[field] = value
        return {"raw": raw, "parsed": parsed, "usage": usage, "seconds": round(perf_counter() - start, 3)}

    questions = REGION_QUESTIONS if with_regions else QUESTIONS
    cases = []
    report = {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256, "device": "CPU",
              "max_new_tokens": {"answers": ANSWER_TOKENS, "basis": BASIS_TOKENS},
              "transformers": version("transformers"), "torch": version("torch"), "rule": RULE,
              "stages": STAGES, "questions": questions, "annotation_catalog": with_regions,
              "complete": False, "cases": cases}
    sources = open_sources(calibration)
    for position, source in enumerate(sources):
        point = source.point
        original = source.image.read_bytes()
        if sha256(original).hexdigest() != source.image_sha256:
            raise ValueError(f"{point} 原图文件与来源记录不符")
        regions = original_regions(source) if with_regions else None
        catalog = describe_regions(regions) if regions is not None else ""
        with Image.open(io.BytesIO(original)) as loaded:
            image = loaded.convert("RGB")
        start = perf_counter()
        visual = prepare_inputs(processor, image, "Inspect this image.")
        with torch.inference_mode():
            features = model.get_image_features(
                visual["pixel_values"], visual["pixel_attention_mask"], return_dict=True,
            ).pooler_output
        visual_seconds = round(perf_counter() - start, 3)
        draft = infer(image, features, "初稿", catalog)
        methods = ("固定复核", "角色协作") if position % 2 == 0 else ("角色协作", "固定复核")
        results = {method: infer(image, features, method, catalog, draft["raw"]) for method in methods}
        for row in results.values():
            row["publication"] = publish(point, point, row["parsed"])
            if regions is not None:
                row["citation_audit"] = citation_audit(row["parsed"], regions)
        case = {"id": point, "image_sha256": source.image_sha256, "visual_seconds": visual_seconds,
                "draft": draft, "methods": results}
        if regions is not None:
            case["original_regions"] = regions
        cases.append(case)
        report["complete"] = len(cases) == len(sources)
        temporary = output.with_suffix(".pending")
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(output)
        print(point, {name: row["publication"]["status"] for name, row in results.items()}, flush=True)


def score(with_regions: bool = False) -> None:
    report = read_json(REGION_OUTPUT if with_regions else OUTPUT)
    if not report["complete"]:
        raise ValueError("流程运行记录尚未完成")
    references = {}
    for line in (PILOT / "复核表.md").read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\| \[(B\d{2})\]", line)
        if match:
            _, conveyor, guard, relation, _ = (cell.strip() for cell in line[1:-1].split("|"))
            references[match[1]] = {key: FORM_VALUES[value]
                                    for key, value in zip(FIELDS, (conveyor, guard, relation), strict=True)}
    if {case["id"] for case in report["cases"]} != references.keys():
        raise ValueError("运行记录与试填表的点位不一致")
    print("六点位人工观察的一致性对照，未发布的最终记录按字段不匹配计入分母。")
    for method in ("固定复核", "角色协作"):
        matches = dict.fromkeys(FIELDS, 0)
        complete = published = corrected = new_errors = 0
        for case in report["cases"]:
            expected = references[case["id"]]
            draft = case["draft"]["parsed"]
            result = case["methods"][method]
            valid = result["publication"]["status"] == "已发布"
            published += valid
            row = result["parsed"] if valid else {}
            complete += all(row.get(key) == expected[key] for key in FIELDS)
            for key in FIELDS:
                matched = row.get(key) == expected[key]
                matches[key] += matched
                if valid and key in draft:
                    corrected += draft[key] != expected[key] and matched
                    new_errors += draft[key] == expected[key] and not matched
        print(method, "发布", published, "三字段全对", complete, "分字段", matches,
              "纠正字段", corrected, "改错字段", new_errors)
        if with_regions:
            audits = []
            for case in report["cases"]:
                result = case["methods"][method]
                audit = citation_audit(result["parsed"], case["original_regions"])
                if audit != result["citation_audit"]:
                    raise ValueError(f"{case['id']} 的引用检查无法从原始回答复算")
                audits.append(audit)
            located = sum(bool(audit["cited_defined_regions"]) for audit in audits)
            invented = sum(bool(audit["cited_unknown_regions"]) for audit in audits)
            unlinked = sum(len(audit["positive_fields_without_matching_reference"]) for audit in audits)
            print(method, "含原标注编号的记录", located, "含清单外编号的记录", invented,
                  "无同类引用的肯定字段", unlinked)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--标注区域", action="store_true", help="提供官方原图的对象区域并记录引用")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--校准", action="store_true", help="使用已看过的 P04 做格式预跑")
    modes.add_argument("--评分", action="store_true", help="按已记录的六条用户反馈评分")
    args = parser.parse_args()
    if args.评分:
        score(args.标注区域)
    else:
        execute(args.校准, args.标注区域)
