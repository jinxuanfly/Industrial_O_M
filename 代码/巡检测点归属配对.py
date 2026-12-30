"""在已见的真实录像上检验热像观察是否应提前交给复核角色。"""

from hashlib import file_digest, sha256
import sys
from pathlib import Path
import re
from time import perf_counter

from 巡检图像流程对照 import MODEL, MODEL_SHA256, PROJECT, REVISION, load_local_model, prepare_inputs, read_json
from 巡检盲评配对对照 import MANIFEST, write_json
from 项目路径 import EXPERIMENT_SOURCES, PILOT, THERMAL_REVIEW, record_path


OUTPUT = PILOT / "测点归属开发对照.json"
OBSERVATIONS = {
    "000570": ("Cross inside a horizontal cylindrical outline near its right end. An inclined cylinder adjoins it on the right.",
               "Below the belt is a horizontal idler roller, with a slanted roller adjoining its right end."),
    "000877": ("Cross lies in a continuous broad surface beyond the top edge of the bent foreground rail.",
               "A bent foreground rail stands in front of a broad continuous belt surface."),
    "Q11": ("Cross lies on parallel tube shapes low on the left of the passage.",
            "Parallel tubes run low along the left wall. The conveyor structure lies on the right of the passage."),
    "Q06": ("Cross lies in a broad bright patch behind the near rail and below the upper sloping surface. Its boundary overlaps nearby shapes.",
            "Below the belt and behind the near rail, several partly hidden components are visible."),
}
# 帧号、读数和大致测点位置取自方案所列原始视频。参考归属不进入运行输入。
CASES = (
    ("000570", "train:000570", 0, 0, "17.6", (860, 673)),
    ("000877", "train:000877", 0, 0, "25.2", (1095, 663)),
    ("Q11", None, 166, 166, "32.8", (365, 770)),
    ("Q06", None, 289, 331, "24.5", (583, 885)),
)
TOKEN_LIMIT = 64
ANSWER = (
    "Choose roller, belt, motor, other, or unknown. Use unknown if the cross cannot be tied to a specific "
    "object across the images. Start with 'Object: <choice>'. Then give one short reason naming a visual "
    "feature from each image, or explain what correspondence is missing."
)


def extract(path: Path, index: int) -> tuple:
    import cv2
    from PIL import Image

    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            raise OSError(f"无法读取录像 {path}")
        for _ in range(index + 1):
            ok, frame = cap.read()
            if not ok:
                raise ValueError(f"无法读取 {path.name} 的第 {index} 帧")
        seconds = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
    finally:
        cap.release()
    image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    with path.open("rb") as source:
        video_hash = file_digest(source, "sha256").hexdigest()
    return image, {
        "video": path.relative_to(PROJECT).as_posix(), "video_sha256": video_hash,
        "frame": index, "seconds": round(seconds, 3), "image_size": list(image.size),
        "decoded_rgb_sha256": sha256(image.tobytes()).hexdigest(),
    }


def parse_object(text: str) -> str | None:
    match = re.match(r"\s*(?:object\s*:\s*)?(roller|belt|motor|other|unknown)\b", text, re.IGNORECASE)
    return match[1].lower() if match else None


def run(with_observations: bool = False, *, independent: bool = False) -> None:
    output = OUTPUT.with_name("测点归属观察对照.json") if with_observations else OUTPUT
    cases = CASES
    if independent:
        batch = THERMAL_REVIEW
        output = batch / "配对运行记录.json"
        manifest = read_json(batch / "来源清单.json")
        cases = [(c["id"], c["key"], c["sources"]["RGB"]["frame"], c["sources"]["IR"]["frame"], None, None)
                 for c in manifest["cases"]]
    if output.exists():
        raise FileExistsError(f"已有原始记录：{output}")
    prior = {c["point"]: c for c in read_json(OUTPUT)["cases"]} if with_observations else {}
    points = {row["key"]: row for row in read_json(EXPERIMENT_SOURCES / "巡检采集分组清单.json")["points"]}
    blind = {row["id"]: row["point_key"] for row in read_json(MANIFEST)["images"]}
    torch, processor, model = load_local_model()
    report = {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256,
              "token_limit": TOKEN_LIMIT, "complete": False, "cases": []}

    for number, (point, key, rgb_index, ir_index, reading, position) in enumerate(cases):
        key = key or blind[point]
        source = record_path(points[key]["source_image"])
        directory = source.parents[3] / "Other_modalities" / source.parent.name
        rgb, rgb_source = extract(directory / f"{source.parent.name}-visible.mp4", rgb_index)
        ir, ir_source = extract(directory / f"{source.parent.name}-infrared.mp4", ir_index)
        position_note = ("Trace the red cross in the thermal image. The thermal color bar at the right is "
                         "a legend. Attribute the cross, not the number or nearby hot areas.")
        if position is not None:
            x, y = position
            if not (0 <= x < ir.width and 0 <= y < ir.height):
                raise ValueError(f"{point} 的测点位置超出原图")
            position_note = (f"Trace the red cross for {reading} C, about {x / ir.width:.0%} from the left and "
                             f"{y / ir.height:.0%} from the top of the thermal image. The thermal color bar "
                             "at the right is a legend. Attribute the cross, not the number or nearby hot areas.")
        paired = [ir, rgb]
        thermal = [ir]

        def vision(views: list):
            tokens = prepare_inputs(processor, views, "Inspect the provided images.", size=896)
            with torch.inference_mode():
                return model.get_image_features(
                    tokens["pixel_values"], tokens["pixel_attention_mask"], return_dict=True,
                ).pooler_output

        pair_features = vision(paired)

        def ask(views: list, features, prompt: str) -> dict:
            inputs = prepare_inputs(processor, views, prompt, size=896)
            if int((inputs["input_ids"] == model.config.image_token_id).sum()) != features.numel() // features.shape[-1]:
                raise RuntimeError(f"{point} 的图像占位与图像特征不符")
            start = perf_counter()
            with torch.inference_mode():
                result = model.generate(
                    input_ids=inputs["input_ids"], attention_mask=inputs["attention_mask"],
                    image_hidden_states=features, max_new_tokens=TOKEN_LIMIT, do_sample=False,
                )
            seconds = round(perf_counter() - start, 3)
            output_tokens = result[0, inputs["input_ids"].shape[-1]:]
            raw = processor.decode(output_tokens, skip_special_tokens=True).strip()
            return {"prompt": prompt, "raw": raw, "object": parse_object(raw), "seconds": seconds,
                    "generated_tokens": len(output_tokens)}

        common = f"Image 1 is thermal and image 2 is visible light, from the same inspection point. {position_note}"
        evidence = {}
        if with_observations:
            sources = {"IR": ir_source, "RGB": rgb_source}
            previous = {
                mode: {**value, "video": record_path(value["video"]).relative_to(PROJECT).as_posix()}
                for mode, value in prior[point]["frame_sources"].items()
            }
            if sources != previous:
                raise ValueError(f"{point} 与共同初稿的来源不一致")
            evidence = {
                modality: {"id": f"{point}-{modality}", "observed_in": sources[modality], "observer": "助手",
                           "observation": observation}
                for modality, observation in zip(("IR", "RGB"), OBSERVATIONS[point], strict=True)
            }
            ir_note = {"raw": f"[{point}-IR] {OBSERVATIONS[point][0]}"}
            common += f"\nVisible-light observation [{point}-RGB]: {OBSERVATIONS[point][1]}"
            draft = prior[point]["draft"]
        else:
            draft = ask(paired, pair_features, f"{common}\nDraft an attribution for inspection handoff. {ANSWER}")
            ir_note = ask(thermal, vision(thermal), f"{position_note}\nIn one sentence, describe the shape under the "
                          "cross and a stable neighboring feature. Say what is unclear. Report only thermal-image observations.")
        branches = {}
        order = ("固定复核", "协作交接") if number % 2 == 0 else ("协作交接", "固定复核")
        for method in order:
            context = f"{common}\nCommon draft, which may be incorrect: {draft['raw']}"
            if method == "协作交接":
                context += f"\nUnverified upstream thermal observation: {ir_note['raw']}"
            verifier = ask(paired, pair_features, f"{context}\nCross-check the indicated thermal point against "
                           f"the visible-light image using stable shapes or landmarks. {ANSWER}")
            summary = ask(paired, pair_features, f"{common}\nCommon draft: {draft['raw']}\n"
                          f"Thermal observation: {ir_note['raw']}\nCross-check: {verifier['raw']}\n"
                          f"State the final candidate handoff. Verify evidence against the two images. {ANSWER}")
            branches[method] = {"verifier": verifier, "summary": summary, "status": "待独立核验证据"}

        report["cases"].append({"point": point, "source_point": key, "frame_sources": {"IR": ir_source, "RGB": rgb_source},
                                "temperature_display": reading, "approximate_ir_pixel": position, "draft": draft,
                                "ir_note": ir_note, "branch_order": order, "methods": branches,
                                "source_observations": evidence})
        write_json(output, report)
        print(point, {method: result["summary"]["raw"] for method, result in branches.items()}, flush=True)
    report["complete"] = len(report["cases"]) == len(cases)
    write_json(output, report)


if __name__ == "__main__":
    run("--观察" in sys.argv[1:], independent="--独立" in sys.argv[1:])
