"""在两条真实开发观察上验收归属更新及交接追溯。"""

from 巡检更正影响图谱 import descendants
from 巡检图像流程对照 import read_json
from 巡检盲评配对对照 import write_json
from 巡检证据协作复核 import BATCH, PLAN, digest, prepare
from 项目路径 import THERMAL_REVIEW


OUTPUT = BATCH / "运行结果" / "证据规则验收_R04_R03.json"
FACTS = BATCH / "规则输入.json"
INITIAL_HANDOFF = "保留读数，待核对测点对应对象"


def attribute(fact):
    if fact["cross_view_object"]:
        return {"状态": "其他对象", "对象": fact["cross_view_object"]}
    return {"状态": "待确认", "对象": None}


def handoff(attribution, fact, evidence):
    if attribution["对象"]:
        advice = f"存档为{attribution['对象']}测点线索，暂不转作输送部件测温记录"
    else:
        advice = INITIAL_HANDOFF
    return {
        "建议": advice, "依据或缺项": fact["reason"],
        "来源": [{"编号": note["id"], "图像": note["image"], "帧": note["frame"],
                  "图像摘要": note["image_sha256"]} for note in evidence],
    }


def main():
    if OUTPUT.exists():
        raise FileExistsError(f"已有验收输出：{OUTPUT}")
    prepare()
    plan = read_json(PLAN)
    facts = read_json(FACTS)
    facts_by_case = {item["id"]: item for item in facts["cases"]}
    observations = {case["id"]: case["observations"] for case in plan["cases"]}
    if facts_by_case.keys() != observations.keys():
        raise ValueError("规则输入与证据点位不一致")
    draft_run = THERMAL_REVIEW / "配对运行记录.json"
    draft = {item["point"]: item["draft"]["raw"] for item in read_json(draft_run)["cases"]}
    before = {}
    graph = {}
    for case in observations:
        if draft[case].strip() != "Unknown.":
            raise ValueError(f"{case} 的开发前态超出本次验收范围")
        before[f"{case}/归属"] = {"状态": "待确认", "对象": None}
        before[f"{case}/交接"] = {"建议": INITIAL_HANDOFF, "依据或缺项": None, "来源": []}
        graph[f"{case}/观察"] = [f"{case}/归属"]
        graph[f"{case}/归属"] = [f"{case}/交接"]

    def compute(key, state, available):
        case, kind = key.split("/")
        if case not in available:
            return before[key]
        fact = available[case]
        if kind == "归属":
            return attribute(fact)
        return handoff(state[f"{case}/归属"], fact, observations[case])

    active = {}
    state = before.copy()
    steps = []
    for case in ("R03", "R04"):
        active[case] = facts_by_case[case]
        start = f"{case}/观察"
        affected = descendants(start, graph)
        previous = state.copy()
        for target in affected:
            state[target] = compute(target, state, active)
        full = {}
        for target in before:
            full[target] = compute(target, full, active)
        changed = [key for key in state if state[key] != previous[key]]
        if full != state or not set(changed).issubset(affected):
            raise RuntimeError(f"{case} 的局部更新与全量重算不一致")
        steps.append({"点位": case, "重算记录": affected, "内容变更": changed,
                      "全量重算记录数": len(full), "全量与局部一致": True})

    reference = read_json(THERMAL_REVIEW / "R04草稿复核回放.json")
    if (state["R04/归属"]["状态"] != reference["after"]["归属"]["状态"]
            or state["R04/归属"]["对象"] != reference["after"]["归属"]["对象"]
            or steps[1]["内容变更"] != reference["changes"]
            or state["R03/归属"] != before["R03/归属"]
            or steps[0]["内容变更"] != ["R03/交接"]):
        raise RuntimeError("两例的状态或更新范围未通过验收")
    write_json(OUTPUT, {
        "范围": "开发规则验收。结构化观察由人工复核整理，不评价模型识别或角色协作收益。",
        "输入摘要": {path.name: digest(path) for path in (PLAN, FACTS, draft_run)},
        "真实草稿": {case: draft[case] for case in observations},
        "初始状态": before, "依赖关系": graph, "逐步核查": steps, "最终状态": state,
    })
    print(f"验收通过，报告已保存：{OUTPUT}")


if __name__ == "__main__":
    main()
