"""用真实修订和同一张依赖图验收两种更新交接流程。"""

from collections import defaultdict
from dataclasses import replace
from hashlib import sha256

from 巡检盲评配对对照 import write_json
from 巡检更正影响图谱 import ARCHIVE, OUTPUT as GRAPH, REPLAY, descendants
from 巡检图像流程对照 import PILOT, read_json
from 巡检协作预实验 import (
    annotation_evidence, apply_verification, load_reviewed_batch, load_reviewed_frames,
    route_annotation_evidence,
)
from 巡检真实草稿交接复核 import OUTPUT as DRAFT_ARCHIVE


OUTPUT = PILOT / "真实更正交接对照.json"


def run_rules(tasks, guards, flames) -> dict:
    cards, summaries = apply_verification(tasks, guards, flames)
    return {
        **{f"{r['point']}/{r['card']}/核验": {"state": r["rule_result"], "reason": r["rule_reason"]} for r in cards},
        **{f"{p}/点位汇总": {"action": r.action, "reason": r.action_reason,
                            "evidence_gaps": list(r.gaps)} for p, r in summaries.items()},
    }


def update(event, graph, outgoing, before, tasks, guards, flames, *, role_handoff: bool) -> dict:
    point, correction = event["point"], event["correction"]
    start = f"{point}/R01/观察"
    affected = descendants(start, outgoing)
    if not affected or start not in graph["nodes"]:
        raise ValueError(f"{point} 没有可追溯的依赖")
    verified = guards[0]
    if graph["nodes"][start]["observation"] != verified.observation:
        raise ValueError(f"{point} 的图谱观察与原观察不一致")
    recalculated = run_rules(tasks, guards, flames)
    updated = {}
    for key in affected:
        if key not in before or key not in recalculated:
            raise ValueError(f"{key} 缺少原记录或更新结果")
        updated[key] = recalculated[key]
    change_log = {
        key: {"before": before[key], "after": value, "source": correction["source"],
              "evidence": verified.observation}
        for key, value in updated.items()
    }
    if role_handoff:
        trace = [
            {"role": "接收更正", "revision": correction, "draft_source": event["draft_source"]},
            {"role": "查询依赖", "input_from": "接收更正", "start": start, "requested_outputs": affected},
            {"role": "重算并核验", "input_from": "查询依赖", "checked_outputs": affected},
            {"role": "交接", "input_from": "重算并核验", "records": affected},
        ]
    else:
        trace = [{"step": "固定流程统一处理", "revision": correction, "start": start, "records": affected}]
    return {"written": affected, "trace": trace, "change_log": change_log, "result": before | updated}


def main() -> None:
    if OUTPUT.exists():
        raise FileExistsError(f"已有对照记录：{OUTPUT}")
    graph = read_json(GRAPH)
    for path in (ARCHIVE, REPLAY):
        if sha256(path.read_bytes()).hexdigest() != graph["source_sha256"][path.name]:
            raise ValueError(f"图谱来源发生变化：{path.name}")

    outgoing = defaultdict(list)
    for edge in graph["edges"]:
        outgoing[edge["from"]].append(edge["to"])
    frames = load_reviewed_frames()
    tasks = route_annotation_evidence([annotation_evidence(r["point"], image, frame) for r, image, frame in frames])
    guards, flames = load_reviewed_batch()
    full = run_rules(tasks, guards, flames)
    reference = {r["point"]: r for r in read_json(REPLAY)["events"]}
    drafts = {r["point"]: r for r in read_json(DRAFT_ARCHIVE)["cases"]}
    results = []
    for point in ("P01", "P04"):
        archived = drafts[point]
        correction, = archived["centralized"]["changes"]
        if correction["field"] != "RELATION" or correction["submitted"] not in {"SAME", "UNKNOWN"}:
            raise ValueError(f"{point} 的归档修订超出本次范围")
        event = {"point": point, "correction": correction, "draft_source": archived["input"]["source"]}
        initial = tuple(replace(g, same_segment=True if correction["submitted"] == "SAME" else None)
                        if g.point == point else g for g in guards)
        before = run_rules(tasks, initial, flames)
        actual = {k for k in full if full[k] != before[k]}
        prior = reference[point]
        expected = {f"{p}/{card}/核验" for p, card in prior["changed_cards"]}
        expected.update(f"{p}/点位汇总" for p in prior["changed_summaries"])
        if actual != expected:
            raise RuntimeError(f"{point} 的全量重算与此前回放不一致")
        local_tasks = tuple(t for t in tasks if t.point == point)
        local_guards = tuple(g for g in guards if g.point == point)
        local_flames = tuple(f for f in flames if f.point == point)
        branches = {
            method: update(event, graph, outgoing, before, local_tasks, local_guards, local_flames,
                           role_handoff=role_handoff)
            for method, role_handoff in (("固定流程", False), ("角色交接", True))
        }
        for branch in branches.values():
            written = set(branch["written"])
            branch["audit"] = {
                "missed": sorted(actual - written), "unaffected_written": sorted(written - actual),
                "matches_full": branch.pop("result") == full,
            }
            if branch["audit"] != {"missed": [], "unaffected_written": [], "matches_full": True}:
                raise RuntimeError(f"{point} 未通过影响范围核对")
        results.append({"event": event, "changed_by_full": sorted(actual), "methods": branches})
        print(point, sorted(actual))
    write_json(OUTPUT, {
        "graph_sha256": sha256(GRAPH.read_bytes()).hexdigest(),
        "comparison": "规则化原型，同一图谱、查询函数、判据及更正。角色交接按阶段记录，由程序执行。",
        "cases": results,
    })


if __name__ == "__main__":
    main()
