"""用真实的模型输出与已有图像观察检查 R01 交接。"""

from hashlib import sha256
import json
from pathlib import Path
import re

from 巡检协作预实验 import GUARD_RULE_VERSION, load_reviewed_frames
from 巡检图像流程对照 import FIELDS, FORM_VALUES, MODEL_SHA256, PILOT, PROJECT, REGION_OUTPUT, open_sources, publish


from 项目路径 import EXPERIMENT_SOURCES


OUTPUT = PILOT / "真实草稿交接复核结果.json"
FORM = PILOT / "复核表.md"
DEVELOPMENT_NOTES = EXPERIMENT_SOURCES / "巡检预实验_12点位观察.json"
CATEGORY_RUN = PILOT / "类别取证运行记录.json"
RELATION_RUN = PILOT / "区段三项复核记录.json"
CALIBRATION = PILOT / "P04区域校准记录.json"
SUPPORT = {True: "YES", False: "NO", None: "UNKNOWN"}
RELATION = {True: "SAME", False: "DIFFERENT", None: "UNKNOWN"}


def read_document(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def recorded_observations() -> dict:
    notes = {}
    sources = {source.point: source for source in open_sources(False)}
    for line_number, line in enumerate(FORM.read_text(encoding="utf-8").splitlines(), 1):
        match = re.match(r"^\| \[(B\d{2})\]", line)
        if not match:
            continue
        point = match[1]
        _, conveyor, guard, relation, note = (cell.strip() for cell in line[1:-1].split("|"))
        source = sources[point]
        image_hash = sha256(source.image.read_bytes()).hexdigest()
        if image_hash != source.image_sha256 or not note or point in notes:
            raise ValueError(f"{point} 的照片或看图记录无法核对")
        frame = "-".join(source.original.stem.rsplit("-", 2)[-2:])
        notes[point] = {
            "source": f"{FORM.relative_to(PROJECT).as_posix()}:{line_number}",
            "observer": "用户试填",
            "frame": frame,
            "image_sha256": image_hash,
            "fields": dict(zip(FIELDS, map(FORM_VALUES.__getitem__, (conveyor, guard, relation)), strict=True)),
            "observation": note,
        }
    if notes.keys() != sources.keys():
        raise ValueError("试填表和来源记录的点位不一致")

    for row, image, frame in load_reviewed_frames():
        point = row["point"]
        if point not in {"P01", "P04"}:
            continue
        guard = row["guard"]
        if guard["objects_located"] is not True:
            raise ValueError(f"{point} 的旧记录未分别支持两类对象")
        notes[point] = {
            "source": f"{DEVELOPMENT_NOTES.name}#{point}/guard",
            "observer": row["review_source"],
            "frame": frame,
            "image_sha256": sha256(image.read_bytes()).hexdigest(),
            "fields": {"CONVEYOR": SUPPORT[guard["objects_located"]], "GUARD": SUPPORT[guard["objects_located"]],
                       "RELATION": RELATION[guard["same_segment"]]},
            "observation": guard["observation"],
        }
    return notes


def recorded_drafts() -> dict:
    drafts = {}
    for path in (REGION_OUTPUT, CALIBRATION):
        run = read_document(path)
        if not run["complete"] or run["model_sha256"] != MODEL_SHA256:
            raise ValueError(f"{path.name} 未完成或模型权重不一致")
        for case in run["cases"]:
            record = case["methods"]["角色协作"]
            point = case["id"]
            if point in drafts:
                raise ValueError(f"{point} 的模型输出来源重复")
            drafts[point] = {
                "source": f"{path.relative_to(PROJECT).as_posix()}#{point}/角色协作",
                "image_sha256": case["image_sha256"],
                "fields": {field: record["parsed"][field] for field in FIELDS},
                "model_output": record["raw"],
                "previous_release": record["publication"],
            }

    category_run = read_document(CATEGORY_RUN)
    relation_run = read_document(RELATION_RUN)
    if not category_run["complete"] or any(run["model_sha256"] != MODEL_SHA256 for run in (category_run, relation_run)):
        raise ValueError("P01 的模型输出记录不完整或权重不一致")
    located, = [case for case in category_run["cases"] if case["point"] == "P01"]
    relation, = [case for case in relation_run["cases"] if case["point"] == "P01"]
    if located["image_sha256"] != relation["image_sha256"] or located["candidates"] != relation["candidates"]:
        raise ValueError("P01 的对象和区段判断对应不同照片或证据")
    checked = relation["methods"]["角色协作"]
    drafts["P01"] = {
        "source": [f"{CATEGORY_RUN.relative_to(PROJECT).as_posix()}#P01/角色协作",
                   f"{RELATION_RUN.relative_to(PROJECT).as_posix()}#P01/角色协作"],
        "image_sha256": relation["image_sha256"],
        "fields": {**located["methods"]["角色协作"]["fields"], "RELATION": checked["retained"]},
        "model_output": {"CONVEYOR": located["raw_checks"]["CONVEYOR"]["角色协作"]["raw"],
                         "GUARD": located["raw_checks"]["GUARD"]["角色协作"]["raw"], "RELATION": checked["raw"]},
    }
    return drafts


def review(fields: dict, observation: dict) -> list[dict]:
    supported = observation["fields"]
    return [
        {"field": field, "submitted": fields[field], "supported": supported[field], "source": observation["source"]}
        for field in FIELDS if fields[field] != supported[field]
    ]


def finalize(point: str, fields: dict, observation: dict) -> dict:
    if review(fields, observation):
        raise ValueError(f"{point} 存在未修订的字段差异")
    judgment = publish(point, observation["frame"], {**fields, "BASIS": observation["observation"]})
    if judgment["status"] != "已发布":
        raise RuntimeError(f"{point} 的观察字段未通过结构核对")
    return {"fields": fields, "rule_version": GUARD_RULE_VERSION, "rule": judgment,
            "observation": observation["observation"], "observation_source": observation["source"]}


def centralized(point: str, fields: dict, observation: dict) -> dict:
    differences = review(fields, observation)
    updated = fields | {item["field"]: item["supported"] for item in differences}
    return {
        "changes": differences, "result": finalize(point, updated, observation),
    }


def role_handoff(point: str, fields: dict, observation: dict) -> dict:
    history = [{"role": "提交", "fields": fields}]
    differences = review(fields, observation)
    history.append({"role": "核验", "decision": "退回修订" if differences else "通过",
                    "source": observation["source"], "differences": differences})
    if differences:
        fields = fields | {item["field"]: item["supported"] for item in differences}
        history.append({"role": "修订", "fields": fields, "source": observation["source"]})
    result = finalize(point, fields, observation)
    if differences:
        history.append({"role": "复核", "decision": "通过", "source": observation["source"]})
    history.append({"role": "生成判据结果", "state": result["rule"]["judgment"],
                    "source": observation["source"]})
    return {"history": history, "changes": differences, "result": result}


def main() -> None:
    drafts = recorded_drafts()
    observations = recorded_observations()
    if drafts.keys() != observations.keys():
        raise ValueError("待核验的模型输出和已有观察点位不一致")
    cases = []
    for point, draft in drafts.items():
        observation = observations[point]
        if observation["image_sha256"] != draft["image_sha256"]:
            raise ValueError(f"{point} 的模型输出和照片观察不能匹配")
        fixed = centralized(point, draft["fields"], observation)
        staged = role_handoff(point, draft["fields"], observation)
        if staged["result"] != fixed["result"] or staged["changes"] != fixed["changes"]:
            raise RuntimeError(f"{point} 的两种核验输出不一致")
        cases.append({"point": point, "input": draft, "observation": observation,
                      "centralized": fixed, "role_handoff": staged})
        print(point, len(staged["changes"]), staged["result"]["fields"]["RELATION"],
              staged["result"]["rule"]["judgment"])
    report = {"cases": cases, "reviewed": len(cases),
              "returned": sum(bool(case["role_handoff"]["changes"]) for case in cases),
              "corrected_fields": sum(len(case["role_handoff"]["changes"]) for case in cases)}
    temporary = OUTPUT.with_suffix(".pending")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(OUTPUT)


if __name__ == "__main__":
    main()
