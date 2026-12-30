"""用已见的开发样本分开检查红外读数与跨图归属。"""

from argparse import ArgumentParser
from hashlib import file_digest
from pathlib import Path
from time import perf_counter

from PIL import Image

from 巡检测点归属配对 import extract
from 巡检图像流程对照 import (
    MODEL, MODEL_SHA256, REVISION, load_local_model, prepare_inputs, read_json,
)
from 巡检盲评配对对照 import write_json
from 项目路径 import EXPERIMENTS, PROJECT, record_path


BATCH = EXPERIMENTS / "预实验" / "视觉能力诊断"
MATCHING_BATCH = EXPERIMENTS / "预实验" / "跨图局部匹配"
READING_PROMPT = (
    "Read the temperature printed immediately next to the red cross in this thermal image. "
    "Ignore the color scale and any blue cross. Output only the number, or unknown."
)
MATCHING_PROMPT = (
    "Image 1 is thermal and image 2 is visible light. Locate the red cross in image 1. "
    "Decide whether the same specific object can be located in image 2. "
    "Report the object and one concrete visual landmark shared across the two images. "
    "If you cannot locate the same object, say unknown and describe what is missing."
)
SIZE = 1024
CROP_SCALE = 4


def prepare_case(case):
    images = {}
    for view in ("IR", "RGB"):
        reference = case["frames"][view]
        image, actual = extract(record_path(reference["video"]), reference["frame"])
        for field in ("video_sha256", "frame", "image_size", "decoded_rgb_sha256"):
            if actual[field] != reference[field]:
                raise ValueError(f"{case['id']} {view} 与原始记录不一致：{field}")
        images[view] = image

    ir, rgb = images["IR"], images["RGB"]
    x, y = case["cross_xy"]
    left, top, right, bottom = case["reading_crop_xyxy"]
    if not (0 <= left <= x < right <= ir.width and 0 <= top <= y < bottom <= ir.height):
        raise ValueError(f"{case['id']} 的读数裁框或十字坐标超出范围")
    crop = ir.crop((left, top, right, bottom))
    crop = crop.resize((crop.width * CROP_SCALE, crop.height * CROP_SCALE), Image.Resampling.LANCZOS)
    attribution = (
        "Image 1 is thermal and image 2 is visible light. The point of interest is "
        f"{x / ir.width:.0%} from the left and {y / ir.height:.0%} from the top in image 1. "
        "Identify the object under the point using a feature visible in both images. "
        "If the match is unclear, say unknown and name the missing evidence. "
        "Report the object and one concrete visual feature or missing view."
    )
    return [
        ("整帧读数", ir, READING_PROMPT, 24),
        ("局部读数", crop, READING_PROMPT, 24),
        ("双图归属", [ir, rgb], attribution, 80),
    ]


def prepare_matching_case(case):
    frames, crops = [], []
    for mode in ("IR", "RGB"):
        view = case["views"][mode]
        images = []
        for kind in ("frame", "crop"):
            path = record_path(view[f"{kind}_image"])
            with path.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != view[f"{kind}_sha256"]:
                    raise ValueError(f"{case['id']} {mode} {kind} 的图像摘要不符")
            with Image.open(path) as image:
                images.append(image.convert("RGB"))
        frame, crop = images
        left, top, right, bottom = view["crop_xyxy"]
        if not (0 <= left < right <= frame.width and 0 <= top < bottom <= frame.height):
            raise ValueError(f"{case['id']} {mode} 裁框超出原图")
        expected = frame.crop(view["crop_xyxy"])
        if expected.size != crop.size or expected.tobytes() != crop.tobytes():
            raise ValueError(f"{case['id']} {mode} 局部图与原像素不符")
        frames.append(frame)
        crops.append(crop)
    return [
        ("整帧匹配", frames, MATCHING_PROMPT, 80),
        ("局部匹配", crops, MATCHING_PROMPT, 80),
    ]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--cases", nargs="+", help="指定开发点位，默认运行样本清单中的全部点位")
    parser.add_argument("--output", help="运行结果目录下的 JSON 文件名")
    parser.add_argument("--matching", action="store_true", help="改做整帧与局部的跨图匹配对照")
    parser.add_argument("--check", action="store_true", help="只核验视频、帧和裁框，不运行模型")
    args = parser.parse_args()
    batch = MATCHING_BATCH if args.matching else BATCH
    manifest = batch / "样本清单.json"
    with manifest.open("rb") as stream:
        manifest_sha = file_digest(stream, "sha256").hexdigest()
    plan = read_json(manifest)
    if args.matching:
        with record_path(plan["source_manifest"]).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != plan["source_manifest_sha256"]:
                raise ValueError("原帧来源清单摘要不符")
    samples = {case["id"]: case for case in plan["cases"]}
    selected = list(dict.fromkeys(args.cases or samples))
    if unknown := set(selected) - samples.keys():
        parser.error(f"样本清单中无此点位：{', '.join(sorted(unknown))}")
    filename = args.output or ("跨图局部匹配.json" if args.matching else "视觉能力诊断_三例.json")
    output_name = Path(filename)
    if output_name.name != filename or output_name.suffix.lower() != ".json":
        parser.error("--output 请填写 JSON 文件名")
    output = batch / "运行结果" / output_name
    if not args.check and output.exists():
        parser.error(f"已有输出，请更换文件名：{output.name}")

    prepare = prepare_matching_case if args.matching else prepare_case
    prepared = {case: prepare(samples[case]) for case in selected}
    if args.check:
        sources = "原帧和候选裁框" if args.matching else "原录像、帧像素和读数裁框"
        print(f"已核验 {len(prepared)} 组{sources}。", flush=True)
        return

    torch, processor, model = load_local_model()
    report = {
        "model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256,
        "device": "CPU", "do_sample": False, "image_long_edge": SIZE,
        "manifest": manifest.relative_to(PROJECT).as_posix(), "manifest_sha256": manifest_sha,
        "requested_cases": selected, "complete": False, "cases": [],
    }
    if not args.matching:
        report["crop_scale"] = CROP_SCALE
    with output.open("x", encoding="utf-8"):
        pass
    write_json(output, report)
    for case, conditions in prepared.items():
        result = {"id": case, "source": samples[case], "conditions": []}
        report["cases"].append(result)
        for name, views, prompt, token_limit in conditions:
            start = perf_counter()
            inputs = prepare_inputs(processor, views, prompt, size=SIZE)
            with torch.inference_mode():
                ids = model.generate(**inputs, max_new_tokens=token_limit, do_sample=False)
            output_tokens = ids[0, inputs["input_ids"].shape[-1]:]
            raw = processor.decode(output_tokens, skip_special_tokens=True).strip()
            seconds = round(perf_counter() - start, 3)
            result["conditions"].append({
                "name": name, "prompt": prompt, "max_new_tokens": token_limit,
                "raw": raw, "tokens": len(output_tokens), "seconds": seconds,
            })
            write_json(output, report)
            print(f"{case} {name} {seconds}s", flush=True)
    report["complete"] = True
    write_json(output, report)
    print(f"报告已保存：{output}", flush=True)


if __name__ == "__main__":
    main()
