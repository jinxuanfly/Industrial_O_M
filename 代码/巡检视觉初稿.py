"""从匿名原帧生成测点归属初稿，不读取人工参考。"""

from argparse import ArgumentParser
import json
from hashlib import file_digest
from pathlib import Path
from time import perf_counter

from PIL import Image

from 巡检图像流程对照 import (
    MODEL, MODEL_SHA256, PROJECT, REVISION, load_local_model, prepare_inputs,
)


from 项目路径 import CURRENT_BATCH, record_path


FOLDER = CURRENT_BATCH
OUTPUT = FOLDER / "运行结果" / "视觉初稿原始输出.json"
PROMPT = (
    "Image 1 is infrared. Image 2 is visible light. They show the same inspection point "
    "from possibly different views. Find the red cross in image 1. Read the number next "
    "to it, not the color scale, and describe its location. Use features in both images "
    "to identify the specific object under the cross. If you cannot match it, say unknown "
    "and name the missing visual evidence. Report: Reading, Cross location, Object, Evidence."
)
SIZE = 1024
TOKEN_LIMIT = 120
CASES = tuple(f"C{number:02d}" for number in range(1, 9))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--cases", nargs="+", choices=CASES, default=CASES,
                        help="只运行指定点位，默认运行全部 8 组")
    parser.add_argument("--output", type=Path, default=OUTPUT,
                        help="报告路径，复跑时请使用新文件名")
    args = parser.parse_args()
    cases = tuple(dict.fromkeys(args.cases))
    output = record_path(args.output.absolute())
    if output.exists():
        parser.error(f"报告已存在，请用 --output 指定新文件：{output}")
    if not output.parent.is_dir():
        parser.error(f"报告目录不存在：{output.parent}")
    if output.suffix.lower() != ".json":
        parser.error("--output 必须是 .json 文件")

    torch, processor, model = load_local_model()
    report = {
        "model": MODEL,
        "revision": REVISION,
        "model_sha256": MODEL_SHA256,
        "device": "CPU",
        "prompt": PROMPT,
        "image_long_edge": SIZE,
        "max_new_tokens": TOKEN_LIMIT,
        "do_sample": False,
        "requested_cases": cases,
        "complete": False,
        "cases": [],
    }
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    for case in cases:
        paths = [FOLDER / "图片" / f"{case}-{kind}.png" for kind in ("IR", "RGB")]
        images, sources = [], []
        for path in paths:
            with path.open("rb") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
            with Image.open(path) as image:
                images.append(image.convert("RGB"))
            sources.append({"image": path.relative_to(PROJECT).as_posix(), "sha256": digest})
        start = perf_counter()
        inputs = prepare_inputs(processor, images, PROMPT, size=SIZE)
        with torch.inference_mode():
            result = model.generate(**inputs, max_new_tokens=TOKEN_LIMIT, do_sample=False)
        tokens = result[0, inputs["input_ids"].shape[-1]:]
        answer = processor.decode(tokens, skip_special_tokens=True).strip()
        elapsed = round(perf_counter() - start, 3)
        report["cases"].append({
            "id": case, "sources": sources, "raw": answer,
            "tokens": len(tokens), "seconds": elapsed,
        })
        report["complete"] = len(report["cases"]) == len(cases)
        partial = output.with_suffix(".json.tmp")
        partial.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        partial.replace(output)
        print(f"{case} {elapsed}s", flush=True)
    print(f"报告已保存：{output.resolve()}", flush=True)


if __name__ == "__main__":
    main()
