"""比较相同观察记录下的固定复核与角色交接。"""

from argparse import ArgumentParser
from hashlib import file_digest
from pathlib import Path
from time import perf_counter

from 巡检图像流程对照 import MODEL, MODEL_SHA256, REVISION, load_local_model, read_json
from 巡检盲评配对对照 import write_json
from 项目路径 import EXPERIMENTS, PROJECT, THERMAL_REVIEW, record_path


BATCH = EXPERIMENTS / "预实验" / "证据协作复核"
PLAN = BATCH / "证据清单.json"
BUDGET = (96, 128)
METHODS = {
    "固定复核": (
        "You are the inspection reviewer. Check the draft against the observations. Record supported links and gaps.",
        "You are the same inspection reviewer. Use your previous notes and original records to finalize the handoff.",
    ),
    "角色交接": (
        "You are the evidence verifier. Send a verification note with supported links and gaps to the handoff role.",
        "You are the handoff reviewer. Check the evidence verifier's note against the original records and finalize the handoff.",
    ),
}
RULE = (
    "Use only recorded observations. A specific attribution requires a defensible link between the two views. "
    "Otherwise retain unknown and give the specific gap. Do not infer unsafe temperature or a field action. "
    "Cite record IDs when reporting a reason."
)
FINAL = "Return: Attribution; Keep or revise; Evidence IDs and reason; Handoff or remaining gap."


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def prepare(plan_path=PLAN, original_run=None):
    plan = read_json(plan_path)
    if original_run is None:
        original_run = THERMAL_REVIEW / "配对运行记录.json"
    if digest(original_run) != plan["draft_run_sha256"]:
        raise ValueError("共同草稿的原始运行摘要不符")
    if note := plan.get("correspondence_note"):
        if digest(record_path(note["path"])) != note["sha256"]:
            raise ValueError("双图对应补充记录摘要不符")
    drafts = {case["point"]: case["draft"]["raw"] for case in read_json(original_run)["cases"]}
    contexts = {}
    for case in plan["cases"]:
        name = case["id"]
        notes = []
        for evidence in case["observations"]:
            if digest(record_path(evidence["image"])) != evidence["image_sha256"]:
                raise ValueError(f"{evidence['id']} 原图摘要不符")
            notes.append(f"{evidence['id']}: {evidence['text']}")
        contexts[name] = "\n".join([f"Common draft: {drafts[name]}", *notes, RULE])
    return contexts


def ask(torch, tokenizer, model, prompt, limit):
    start = perf_counter()
    template = tokenizer.apply_chat_template(
        [{"role": "user", "content": prompt}], tokenize=False, add_generation_prompt=True,
    )
    inputs = tokenizer(template, add_special_tokens=False, return_tensors="pt")
    with torch.inference_mode():
        ids = model.generate(**inputs, max_new_tokens=limit, do_sample=False)
    tokens = ids[0, inputs["input_ids"].shape[-1]:]
    return {"prompt": prompt, "raw": tokenizer.decode(tokens, skip_special_tokens=True).strip(),
            "max_new_tokens": limit, "tokens": len(tokens), "seconds": round(perf_counter()-start, 3)}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只核对草稿和证据出处")
    parser.add_argument("--output", default="证据协作_R04_R03.json", help="运行结果目录内的文件名")
    args = parser.parse_args()
    contexts = prepare()
    if args.check:
        print(f"已核验 {len(contexts)} 例共同草稿及原图出处。")
        return
    name = Path(args.output)
    if name.name != args.output or name.suffix.lower() != ".json":
        parser.error("--output 请填写 JSON 文件名")
    path = BATCH / "运行结果" / name
    if path.exists():
        parser.error(f"结果已存在，请更换文件名：{name}")
    torch, processor, model = load_local_model()
    result = {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256, "device": "CPU",
              "do_sample": False, "plan": PLAN.relative_to(PROJECT).as_posix(), "plan_sha256": digest(PLAN),
              "budgets": BUDGET, "complete": False, "cases": []}
    with path.open("x", encoding="utf-8"):
        pass
    write_json(path, result)
    for index, (case, context) in enumerate(contexts.items()):
        order = list(METHODS) if index % 2 == 0 else list(reversed(METHODS))
        record = {"id": case, "order": order, "methods": {}}
        result["cases"].append(record)
        for method in order:
            first, second = METHODS[method]
            note = ask(torch, processor.tokenizer, model, f"{context}\n{first}", BUDGET[0])
            record["methods"][method] = {"first": note}
            write_json(path, result)
            prompt = f"{context}\n{second}\nPrior note, which may be wrong: {note['raw']}\n{FINAL}"
            record["methods"][method]["final"] = ask(torch, processor.tokenizer, model, prompt, BUDGET[1])
            write_json(path, result)
            print(f"{case} {method} 已保存", flush=True)
    result["complete"] = True
    write_json(path, result)
    print(f"报告已保存：{path}", flush=True)


if __name__ == "__main__":
    main()
