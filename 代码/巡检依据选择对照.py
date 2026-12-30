"""用真实模型草稿检验从已有巡检记录定位依据及识别冲突。"""

from argparse import ArgumentParser
from hashlib import sha256
import json
import re
from time import perf_counter

from 巡检图像流程对照 import (
    CONVEYOR_LABELS, FIELDS, GUARD_LABELS, MODEL, MODEL_SHA256, PILOT, REVISION, ImageSource,
    load_local_model, open_sources, original_regions, read_json,
)
from 巡检真实草稿交接复核 import OUTPUT as HANDOFF, recorded_drafts, recorded_observations
from 巡检协作预实验 import load_reviewed_frames


OUTPUT = PILOT / "依据选择与冲突核验结果.json"
SEMANTIC_OUTPUT = PILOT / "依据选择自然回答复查.json"
AGREEMENT_OUTPUT = PILOT / "草稿观察一致性快查.json"
MODES = {
    "固定复核": ("Select the record matching the target point and field.",
                 "Apply the review rule to the draft and retrieved record."),
    "角色协作": ("Act as the evidence-retrieval role. Hand off a record for this point and field.",
                 "Act as a separate verifier. Check the retrieval handoff and then apply the review rule."),
}
ACTIONS = ("KEEP", "REVISE", "DEFER")
ACTION_RULE = (
    "KEEP if a matched observation has the same value as the draft, including UNKNOWN versus UNKNOWN. "
    "REVISE if a matched observation has a different, known value. "
    "DEFER if the matched observation is UNKNOWN but the draft asserts a value, "
    "or if there is no observation for the target point and field."
)


def collect_sources() -> dict:
    sources = {source.point: source for source in open_sources(False) + open_sources(True)}
    record, image, _ = next(row for row in load_reviewed_frames() if row[0]["point"] == "P01")
    sources["P01"] = ImageSource(record["point"], image, sha256(image.read_bytes()).hexdigest(), image)
    return sources


def target_records(cases: list[dict]) -> dict:
    notes = {case["point"]: case["observation"] for case in cases}
    sources = collect_sources()
    records = {}
    for point, observation in notes.items():
        source = sources[point]
        if source.image_sha256 != observation["image_sha256"]:
            raise ValueError(f"{point} 的原图与核验记录不一致")
        regions = original_regions(source)
        labels = [item["label"] for item in regions["objects"]]
        records[point] = {
            **{field: {
                "kind": "observation", "point": point, "field": field, "value": observation["fields"][field],
                "source": observation["source"], "frame": observation["frame"],
            } for field in FIELDS},
            "annotation": {
                "kind": "annotation", "point": point, "source": regions["source_annotation"],
                "conveyor_regions": sum(label in CONVEYOR_LABELS for label in labels),
                "guard_regions": sum(label in GUARD_LABELS for label in labels),
            },
        }
    return records


def record_text(record: dict | None) -> str:
    if record is None:
        return "No applicable observation."
    if record["kind"] == "annotation":
        return (f"Point {record['point']} annotation inventory: {record['conveyor_regions']} conveyor boxes, "
                f"{record['guard_regions']} guard boxes. The inventory does not state a visual finding or relation.")
    return f"Point {record['point']} observation, {record['field']} = {record['value']}."


def action_for(draft: str, observed: str) -> str:
    if draft == observed:
        return "KEEP"
    return "DEFER" if observed == "UNKNOWN" else "REVISE"


def matches_target(record: dict | None, point: str, field: str) -> bool:
    return record is not None and record["kind"] == "observation" and (
        record["point"], record["field"],
    ) == (point, field)


def rotated(items: list, position: int) -> list:
    index = position % len(items)
    return items[index:] + items[:index]


class TextChoices:
    def __init__(self):
        self.torch, self.processor, self.model = load_local_model()
        self.tokenizer = self.processor.tokenizer

    def encode(self, prompt: str):
        messages = [{"role": "user", "content": [{"type": "text", "text": prompt}]}]
        template = self.processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        return self.tokenizer(template, return_tensors="pt", add_special_tokens=False)

    def choose(self, prompt: str, options: tuple[str, ...]) -> dict:
        tokens = [self.tokenizer.encode(option, add_special_tokens=False) for option in options]
        if any(len(ids) != 1 for ids in tokens) or len({ids[0] for ids in tokens}) != len(options):
            raise ValueError("选项需对应不同的单个词元")
        inputs = self.encode(prompt)
        start = perf_counter()
        with self.torch.inference_mode():
            scores = self.model(
                **inputs, use_cache=False, logits_to_keep=1,
            ).logits[0, -1, [ids[0] for ids in tokens]].tolist()
        return {
            "choice": options[max(range(len(options)), key=scores.__getitem__)],
            "scores": dict(zip(options, scores, strict=True)),
            "seconds": round(perf_counter() - start, 4),
            "prompt": prompt,
        }

    def respond(self, prompt: str) -> dict:
        inputs = self.encode(prompt)
        with self.torch.inference_mode():
            tokens = self.model.generate(**inputs, max_new_tokens=12, do_sample=False)
        raw = self.tokenizer.decode(tokens[0, inputs["input_ids"].shape[-1]:], skip_special_tokens=True).strip()
        return {"raw": raw, "prompt": prompt}


def decide(model: TextChoices, stage: str, target: str, draft: str, record: dict | None, actions: dict) -> dict:
    choices = "\n".join(f"{key}: {action}" for key, action in actions.items())
    prompt = (f"{MODES[stage][1]}\n{target}\nDraft value: {draft}.\n"
              f"Retrieved record: {record_text(record)}\nReview rule: {ACTION_RULE}\n"
              f"Answer with a single number.\n{choices}")
    result = model.choose(prompt, tuple(actions))
    result["action"] = actions[result["choice"]]
    return result


def audit_field(model: TextChoices, point: str, field: str, value: str, candidates: dict, actions: dict,
                trusted: dict, stage: str) -> dict:
    target = f"Target: point {point}, field {field}."
    options = "\n".join(f"{key}: {record_text(record)}" for key, record in candidates.items())
    retrieval = model.choose(
        f"{MODES[stage][0]}\n{target}\nChoose the applicable numbered observation, or 0 if none.\n{options}",
        tuple(candidates),
    )
    chosen = candidates[retrieval["choice"]]
    relevant = matches_target(chosen, point, field)
    response = decide(model, stage, target, value, chosen, actions)
    # 用同一条已匹配观察做额外诊断，保留为独立运行。
    given = decide(model, stage, target, value, trusted, actions)
    if not relevant:
        next_state = "待人工核验"
        next_value = None
        gate_reason = "所选记录不对应当前点位和字段"
    elif response["action"] != action_for(value, chosen["value"]):
        next_state = "待人工核验"
        next_value = None
        gate_reason = "处理动作与依据不一致"
    elif response["action"] == "KEEP":
        next_state = "保留草稿"
        next_value = value
        gate_reason = "原草稿与观察一致"
    elif response["action"] == "REVISE":
        next_state = "引用已知观察值"
        next_value = chosen["value"]
        gate_reason = "同帧观察支持已知修订值"
    else:
        next_state = "保留待确认"
        next_value = "UNKNOWN"
        gate_reason = "撤销观察不支持的确定判断"
    return {
        "selection": retrieval, "selected_record": chosen, "selected_correct_scope": relevant,
        "decision": response, "given_matching_evidence": given,
        "checked_handoff": {"status": next_state, "proposed_value": next_value, "reason": gate_reason},
    }


def main() -> None:
    if OUTPUT.exists():
        raise FileExistsError(f"已有运行记录：{OUTPUT}")
    root = read_json(HANDOFF)
    cases = root["cases"]
    stored_drafts, stored_observations = recorded_drafts(), recorded_observations()
    for case in cases:
        point = case["point"]
        if case["input"] != stored_drafts[point] or case["observation"] != stored_observations[point]:
            raise ValueError(f"{point} 的草稿或观察与来源文件不一致")
    records = target_records(cases)
    model = TextChoices()
    tasks = []
    report = {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256,
              "input_sha256": sha256(HANDOFF.read_bytes()).hexdigest(), "complete": False, "tasks": tasks}
    for index, case in enumerate(cases):
        point = case["point"]
        neighbor = cases[(index + 1) % len(cases)]["point"]
        for field in FIELDS:
            order = len(tasks)
            subject = records[point]
            trusted = subject[field]
            items = [trusted, *(subject[key] for key in FIELDS if key != field),
                     records[neighbor][field], subject["annotation"]]
            candidates = dict(zip(("1", "2", "3", "4", "5"), rotated(items, order), strict=True))
            candidates["0"] = None
            actions = dict(zip(("1", "2", "3"), rotated(list(ACTIONS), order), strict=True))
            value = case["input"]["fields"][field]
            stages = tuple(MODES) if order % 2 == 0 else tuple(reversed(MODES))
            methods = {
                stage: audit_field(model, point, field, value, candidates, actions, trusted, stage)
                for stage in stages
            }
            tasks.append({
                "point": point, "field": field, "image_sha256": case["observation"]["image_sha256"],
                "draft_value": value, "reference": trusted, "reference_action": action_for(value, trusted["value"]),
                "candidates": candidates, "actions": actions, "methods": methods,
            })
        report["complete"] = len(tasks) == len(cases) * len(FIELDS)
        pending = OUTPUT.with_suffix(".pending")
        pending.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        pending.replace(OUTPUT)
        print(point, flush=True)


def semantic_action(model: TextChoices, stage: str, target: str, value: str, record: dict | None) -> dict:
    prompt = (f"{MODES[stage][1]}\n{target}\nDraft value: {value}.\nRetrieved record: {record_text(record)}\n"
              f"{ACTION_RULE}\nAnswer with one word: KEEP, REVISE, or DEFER.")
    row = model.respond(prompt)
    match = re.fullmatch(r"(KEEP|REVISE|DEFER)[.!]?", row["raw"], flags=re.IGNORECASE)
    row["action"] = match[1].upper() if match else None
    return row


def review_semantics() -> None:
    if SEMANTIC_OUTPUT.exists():
        raise FileExistsError(f"已有运行记录：{SEMANTIC_OUTPUT}")
    prior = read_json(OUTPUT)
    if not prior["complete"] or prior["model_sha256"] != MODEL_SHA256:
        raise ValueError("数字菜单运行记录不完整或权重不一致")
    model = TextChoices()
    cases = []
    for task in prior["tasks"]:
        if task["draft_value"] == task["reference"]["value"]:
            continue
        point, field, value = task["point"], task["field"], task["draft_value"]
        records = {f"NOTE {key}": record for key, record in task["candidates"].items() if record is not None}
        menu = "\n".join(f"{key}: {record_text(record)}" for key, record in records.items())
        target = f"Target: point {point}, field {field}."
        methods = {}
        for stage in task["methods"]:
            prompt = (f"{MODES[stage][0]}\n{target}\n{menu}\n"
                      "Copy the name of the applicable note as printed, or answer NONE if none is applicable.")
            selection = model.respond(prompt)
            match = re.fullmatch(r"(NOTE\s+[1-5]|NONE)[.!]?", selection["raw"], flags=re.IGNORECASE)
            name = " ".join(match[1].upper().split()) if match else None
            chosen = records.get(name)
            methods[stage] = {
                "selection": selection, "selected_record": chosen, "selected_correct_scope": matches_target(chosen, point, field),
                "decision": semantic_action(model, stage, target, value, chosen),
                "given_matching_evidence": semantic_action(model, stage, target, value, task["reference"]),
            }
        cases.append({
            "point": point, "field": field, "draft_value": value, "reference": task["reference"],
            "reference_action": task["reference_action"], "candidates": records, "methods": methods,
        })
        print(point, field, {name: row["selection"]["raw"] for name, row in methods.items()}, flush=True)
    SEMANTIC_OUTPUT.write_text(json.dumps(
        {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256, "cases": cases},
        ensure_ascii=False, indent=2,
    ) + "\n", encoding="utf-8")


def review_agreement() -> None:
    if AGREEMENT_OUTPUT.exists():
        raise FileExistsError(f"已有运行记录：{AGREEMENT_OUTPUT}")
    prior = read_json(OUTPUT)
    if not prior["complete"] or prior["model_sha256"] != MODEL_SHA256:
        raise ValueError("依据核验记录不完整或权重不一致")
    model = TextChoices()
    cases = []
    for task in prior["tasks"]:
        value = task["draft_value"]
        observation = task["reference"]
        expected = value == observation["value"]
        methods = {}
        for stage in task["methods"]:
            prompt = (f"{MODES[stage][1]}\nPoint {task['point']}, field {task['field']}. "
                      f"The draft value is {value}. The observation value is {observation['value']}. "
                      "Do these two recorded values agree? Answer yes or no.")
            row = model.respond(prompt)
            match = re.match(r"^(yes|no)\b", row["raw"], flags=re.IGNORECASE)
            row["agrees"] = (match[1].lower() == "yes") if match else None
            methods[stage] = row
        cases.append({"point": task["point"], "field": task["field"], "draft": value,
                      "reference": observation, "expected_agreement": expected, "methods": methods})
    AGREEMENT_OUTPUT.write_text(json.dumps(
        {"model": MODEL, "revision": REVISION, "model_sha256": MODEL_SHA256, "cases": cases},
        ensure_ascii=False, indent=2,
    ) + "\n", encoding="utf-8")
    for stage in MODES:
        correct = sum(case["expected_agreement"] == case["methods"][stage]["agrees"] for case in cases)
        conflicts = sum(not case["expected_agreement"] and case["methods"][stage]["agrees"] is False for case in cases)
        print(stage, correct, len(cases), conflicts, flush=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--自然回答", dest="semantic", action="store_true")
    modes.add_argument("--一致性快查", dest="agreement", action="store_true")
    args = parser.parse_args()
    if args.semantic:
        review_semantics()
    elif args.agreement:
        review_agreement()
    else:
        main()
