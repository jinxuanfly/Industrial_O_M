"""新主线阶段1：12点位任务级知识图谱最小原型与Q1/Q2/Q3离线查询。"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from pathlib import Path

from 项目路径 import EXPERIMENT_SOURCES, PILOT, PROJECT

ARCHIVE = EXPERIMENT_SOURCES / "巡检预实验_12点位核验交接.json"
OLD_GRAPH = PILOT / "更正影响图谱两类任务核查.json"
OUT_DIR = PROJECT / "实验" / "新主线_阶段1_离线KG原型"
OUTPUT = OUT_DIR / "离线KG原型查询核查_20261230.json"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def rel(path: Path) -> str:
    return path.relative_to(PROJECT).as_posix()


def build() -> dict:
    archive = load_json(ARCHIVE)
    old_graph = load_json(OLD_GRAPH)

    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def add_node(node_id: str, node_type: str, source_ref: str, version: str, **attrs) -> None:
        if node_id in nodes:
            raise ValueError(f"节点重复：{node_id}")
        nodes[node_id] = {
            "id": node_id,
            "type": node_type,
            "source_ref": source_ref,
            "version": version,
            **attrs,
        }

    def add_edge(source: str, target: str, relation: str, source_ref: str, version: str, **attrs) -> None:
        if source not in nodes or target not in nodes:
            raise ValueError(f"端点缺失：{source} -> {target}")
        edges.append({
            "from": source,
            "to": target,
            "relation": relation,
            "source_ref": source_ref,
            "version": version,
            **attrs,
        })

    archive_ref = rel(ARCHIVE)
    old_graph_ref = rel(OLD_GRAPH)

    # 判据节点：沿用记录中的 R01/v1、R02/v2。
    for clause_id, text in archive["rules"].items():
        version = "v1" if clause_id == "R01" else "v2"
        add_node(
            clause_id,
            "Clause",
            f"{archive_ref}#/rules/{clause_id}",
            version,
            text=text,
            applicable_scope="煤炭输送巡检首帧筛查：R01 防护对应关系，R02 明火筛查",
        )

    # 点位、帧、观察、待核主张、核验、汇总交接。
    handoff_by_key = {}
    for i, row in enumerate(archive["handoffs"]):
        handoff_by_key[(row["point"], row["card"])] = (i, row)

    rec_by_point = {row["point"]: (i, row) for i, row in enumerate(archive["recommendations"])}

    point_ids = sorted({row["point"] for row in archive["handoffs"]})
    for point in point_ids:
        rec_i, rec = rec_by_point[point]
        point_ref = f"{archive_ref}#/recommendations/{rec_i}"
        add_node(point, "Point", point_ref, "v1", batch=archive["batch"])
        frame_id = f"{point}/图像"
        frame_ref = f"{archive_ref}#/handoffs/{handoff_by_key[(point, 'R01')][0]}/source_image"
        add_node(
            frame_id,
            "Frame",
            frame_ref,
            "v1",
            point_id=point,
            frame=rec["frame"],
            modality="visible",
            uri=handoff_by_key[(point, "R01")][1]["source_image"],
        )
        add_edge(f"{point}/图像", point, "ABOUT", point_ref, "v1")

        handoff_id = f"{point}/点位汇总"
        add_node(
            handoff_id,
            "Handoff",
            f"{archive_ref}#/recommendations/{rec_i}",
            "v1",
            point_id=point,
            action=rec["action"],
            reason=rec["reason"],
            unresolved_items=rec["evidence_gaps"],
            boundary=archive["scope"],
        )

        for card in ("R01", "R02"):
            hi, row = handoff_by_key[(point, card)]
            row_ref = f"{archive_ref}#/handoffs/{hi}"
            obs_id = f"{point}/{card}/观察"
            claim_id = f"{point}/{card}/待核主张"
            ver_id = f"{point}/{card}/核验"

            add_node(
                obs_id,
                "Observation",
                row_ref,
                "v1",
                point_id=point,
                card=card,
                content=row["observation"],
                observer=row["observation_source_note"],
                uncertainty="uncertain" if row["rule_result"] == "证据不足" else "confirmed",
            )
            add_node(
                claim_id,
                "Claim",
                row_ref,
                "v1",
                point_id=point,
                card=card,
                field=card,
                value=row["question"],
                status="unresolved" if row["rule_result"] == "证据不足" else "supported",
            )
            add_node(
                ver_id,
                "Verification",
                row_ref,
                "v1",
                point_id=point,
                card=card,
                result=row["rule_result"],
                checklist=[row["question"]],
                limitations=row["rule_reason"],
            )

            add_edge(obs_id, frame_id, "OBSERVED_IN", row_ref, "v1")
            add_edge(obs_id, point, "ABOUT", row_ref, "v1")
            add_edge(clause_id := card, point, "APPLIES_TO", f"{archive_ref}#/rules/{card}", "v1" if card == "R01" else "v2")
            add_edge(claim_id, point, "ABOUT", row_ref, "v1")
            add_edge(ver_id, claim_id, "CHECKS", row_ref, "v1", result=row["rule_result"])
            add_edge(ver_id, clause_id, "CHECKS", row_ref, "v1", result=row["rule_result"])
            add_edge(ver_id, obs_id, "USES", row_ref, "v1")
            add_edge(ver_id, obs_id, "DEPENDS_ON", row_ref, "v1")
            add_edge(ver_id, clause_id, "USES", row_ref, "v1")
            add_edge(handoff_id, ver_id, "DEPENDS_ON", f"{archive_ref}#/recommendations/{rec_i}", "v1")
            add_edge(handoff_id, obs_id, "USES", f"{archive_ref}#/recommendations/{rec_i}", "v1")
            add_edge(handoff_id, clause_id, "USES", f"{archive_ref}#/recommendations/{rec_i}", "v1")

    # R04 归属任务：来自既有两类任务核查图中的已核对记录，不另造观察。
    r04_nodes = old_graph["nodes"]
    add_node("R04", "Point", f"{old_graph_ref}#/checks/2/point", "v1", batch="测点归属独立盲评")
    for frame_id, src_ref in (("R04/IR/帧", "R04/IR/帧"), ("R04/RGB/帧", "R04/RGB/帧")):
        snap = r04_nodes[src_ref]
        add_node(
            frame_id,
            "Frame",
            f"{old_graph_ref}#/nodes/{src_ref}",
            "v1",
            point_id="R04",
            frame="0",
            modality="ir" if "IR" in frame_id else "visible",
            uri=snap.get("snapshot"),
            source_detail=snap.get("source"),
        )
    add_node(
        "R04/归属观察",
        "Observation",
        f"{old_graph_ref}#/nodes/R04/归属观察",
        "v1",
        point_id="R04",
        content=r04_nodes["R04/归属观察"]["text"],
        observer="人工参考冻结",
        uncertainty="unknown" if "待" in r04_nodes["R04/归属观察"]["text"] else "confirmed",
    )
    add_node(
        "R04/归属",
        "Claim",
        f"{old_graph_ref}#/nodes/R04/归属",
        "v1",
        point_id="R04",
        field="归属",
        value=r04_nodes["R04/归属"]["record"],
        status="supported",
    )
    add_node(
        "R04/交接",
        "Handoff",
        f"{old_graph_ref}#/nodes/R04/交接",
        "v1",
        point_id="R04",
        action=r04_nodes["R04/交接"]["record"]["建议"],
        reason=r04_nodes["R04/交接"]["record"]["依据"],
        unresolved_items=[r04_nodes["R04/交接"]["record"]["待核实"]],
        boundary="测点归属复核，不转作输送部件测温记录",
    )
    for frame_id in ("R04/IR/帧", "R04/RGB/帧"):
        add_edge("R04/归属观察", frame_id, "OBSERVED_IN", f"{old_graph_ref}#/nodes/R04/归属观察", "v1")
    add_edge("R04/归属观察", "R04", "ABOUT", f"{old_graph_ref}#/nodes/R04/归属观察", "v1")
    add_edge("R04/归属", "R04", "ABOUT", f"{old_graph_ref}#/nodes/R04/归属", "v1")
    add_edge("R04/归属", "R04/归属观察", "USES", f"{old_graph_ref}#/nodes/R04/归属", "v1")
    add_edge("R04/归属", "R04/归属观察", "BASED_ON", f"{old_graph_ref}#/nodes/R04/归属", "v1")
    add_edge("R04/交接", "R04/归属", "DEPENDS_ON", f"{old_graph_ref}#/nodes/R04/交接", "v1")
    add_edge("R04/交接", "R04/归属观察", "USES", f"{old_graph_ref}#/nodes/R04/交接", "v1")

    # 更正节点：直接对应既有三例已核对更正。
    checks = old_graph["checks"]
    for i, check in enumerate(checks):
        point = check["point"]
        cid = f"COR-{point}"
        target = check["start"]
        correction = check.get("correction", {})
        add_node(
            cid,
            "Correction",
            f"{old_graph_ref}#/checks/{i}",
            "v1",
            target_ref=target,
            before=correction.get("submitted", "既有回放前值"),
            after=correction.get("supported", "既有回放后值"),
            reason="更正观察被支持值，按已登记依赖传播",
            affected_expected=check["replay_changed_outputs"],
        )
        for affected in check["replay_changed_outputs"]:
            if affected in nodes:
                add_edge(cid, affected, "REVISES", f"{old_graph_ref}#/checks/{i}", "v1")

    # 构造依赖索引：upstream 供 Q2 回溯依据，dependents 供 Q3 找受影响下游。
    upstream = defaultdict(list)
    dependents = defaultdict(list)
    for e in edges:
        if e["relation"] in {"DEPENDS_ON", "BASED_ON"}:
            upstream[e["from"]].append(e["to"])
            dependents[e["to"]].append(e["from"])

    def ancestors(start: str) -> list[str]:
        if start not in nodes:
            return []
        order = []
        visited = {start}
        queue = deque([start])
        while queue:
            cur = queue.popleft()
            for nxt in upstream.get(cur, []):
                if nxt not in visited:
                    visited.add(nxt)
                    order.append(nxt)
                    queue.append(nxt)
        return order

    def descendants(start: str) -> list[str]:
        if start not in nodes:
            return []
        order = []
        visited = {start}
        queue = deque([start])
        while queue:
            cur = queue.popleft()
            for nxt in dependents.get(cur, []):
                if nxt not in visited:
                    visited.add(nxt)
                    order.append(nxt)
                    queue.append(nxt)
        return order

    def q1_clause_applicability(point: str) -> dict:
        if point not in nodes or nodes[point]["type"] != "Point":
            return {"query": "Q1", "point": point, "status": "unresolved", "reason": "点位不存在，不能生成虚假判据", "source_ref": None}
        clauses = [n for n in nodes if nodes[n]["type"] == "Clause" and any(
            e["relation"] == "APPLIES_TO" and e["from"] == n and e["to"] == point for e in edges
        )]
        if not clauses:
            return {
                "query": "Q1",
                "point": point,
                "status": "not_applicable",
                "applicable_clauses": [],
                "reason": "现有记录中该点位没有已登记的适用判据，不补造判据",
                "source_ref": nodes[point]["source_ref"],
            }
        out = []
        for clause in sorted(clauses):
            ver_ids = [
                e["from"] for e in edges
                if e["relation"] == "CHECKS" and e["to"] == clause
                and nodes[e["from"]]["type"] == "Verification"
                and nodes[e["from"]].get("point_id") == point
            ]
            for vid in sorted(ver_ids):
                v = nodes[vid]
                row = {
                    "clause_id": clause,
                    "clause_version": nodes[clause]["version"],
                    "clause_source_ref": nodes[clause]["source_ref"],
                    "verification_id": vid,
                    "verification_result": v["result"],
                    "status": "insufficient_evidence" if v["result"] == "证据不足" else "supported",
                    "missing_or_limitations": v["limitations"],
                    "verification_source_ref": v["source_ref"],
                }
                out.append(row)
        return {"query": "Q1", "point": point, "status": "ok", "applicable_clauses": out}

    def q2_traceback(handoff_id: str) -> dict:
        if handoff_id not in nodes or nodes[handoff_id]["type"] != "Handoff":
            return {"query": "Q2", "handoff": handoff_id, "status": "unresolved", "reason": "交接不存在，不能生成虚假引用", "source_ref": None}
        dependencies = [n for n in ancestors(handoff_id) if nodes[n]["type"] in {"Verification", "Claim", "Observation", "Clause", "Frame"}]
        chain = []
        missing = []
        for nid in dependencies:
            n = nodes[nid]
            if not n.get("source_ref") or not n.get("version"):
                missing.append(nid)
            chain.append({
                "id": nid,
                "type": n["type"],
                "source_ref": n["source_ref"],
                "version": n["version"],
            })
        return {
            "query": "Q2",
            "handoff": handoff_id,
            "status": "ok" if chain and not missing else "unresolved",
            "chain": chain,
            "missing_source": missing,
            "handoff_source_ref": nodes[handoff_id]["source_ref"],
        }

    def q3_correction_impact(query_id: str) -> dict:
        start = query_id
        if query_id in nodes and nodes[query_id]["type"] == "Correction":
            start = nodes[query_id]["target_ref"]
        if start not in nodes:
            return {"query": "Q3", "input": query_id, "status": "unresolved", "reason": "对象不存在，不能补造影响范围", "affected_outputs": []}
        affected = [n for n in descendants(start) if nodes[n]["type"] in {"Verification", "Claim", "Handoff"}]
        return {
            "query": "Q3",
            "input": query_id,
            "start": start,
            "status": "ok",
            "affected_outputs": sorted(affected),
            "affected_detail": [
                {"id": n, "type": nodes[n]["type"], "source_ref": nodes[n]["source_ref"], "version": nodes[n]["version"]}
                for n in sorted(affected)
            ],
        }

    q1_results = {p: q1_clause_applicability(p) for p in ("P01", "P04", "R04")}
    q2_results = {h: q2_traceback(h) for h in ("P01/点位汇总", "P04/点位汇总", "R04/交接")}
    q3_results = {}
    q3_matches = {}
    for i, check in enumerate(checks):
        point = check["point"]
        result = q3_correction_impact(check["start"])
        q3_results[point] = result
        q3_matches[point] = {
            "expected": check["replay_changed_outputs"],
            "actual": result["affected_outputs"],
            "matched": result["affected_outputs"] == sorted(check["replay_changed_outputs"]),
        }

    unresolved_probe = {
        "q1_unknown_point": q1_clause_applicability("NO_SUCH_POINT"),
        "q2_unknown_handoff": q2_traceback("NO_SUCH_HANDOFF"),
        "q3_unknown_observation": q3_correction_impact("NO_SUCH_OBSERVATION"),
    }

    # 全量来源检查。
    nodes_missing_source = [n for n, v in nodes.items() if not v.get("source_ref") or not v.get("version")]
    edges_missing_source = [i for i, e in enumerate(edges) if not e.get("source_ref") or not e.get("version")]

    report = {
        "date": "2026-12-30",
        "scope": "新主线阶段1：12点位任务级KG最小原型；0次API；不修改冻结文件",
        "source_files": {
            ARCHIVE.name: {"path": rel(ARCHIVE), "sha256": __import__("hashlib").sha256(ARCHIVE.read_bytes()).hexdigest()},
            OLD_GRAPH.name: {"path": rel(OLD_GRAPH), "sha256": __import__("hashlib").sha256(OLD_GRAPH.read_bytes()).hexdigest()},
        },
        "summary": {
            "node_count": len(nodes),
            "edge_count": len(edges),
            "node_types": sorted({v["type"] for v in nodes.values()}),
            "edge_relations": sorted({e["relation"] for e in edges}),
            "nodes_missing_source_or_version": nodes_missing_source,
            "edges_missing_source_or_version": edges_missing_source,
            "q1_checks": {k: v["status"] for k, v in q1_results.items()},
            "q2_checks": {k: v["status"] for k, v in q2_results.items()},
            "q3_matches": q3_matches,
            "api_calls": 0,
        },
        "nodes": nodes,
        "edges": edges,
        "queries": {"Q1": q1_results, "Q2": q2_results, "Q3": q3_results},
        "unresolved_probes": unresolved_probe,
    }
    return report


def main() -> None:
    if OUTPUT.exists():
        raise FileExistsError(f"已有输出，不覆盖：{OUTPUT}")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    report = build()
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    s = report["summary"]
    print(json.dumps({
        "output": str(OUTPUT),
        "nodes": s["node_count"],
        "edges": s["edge_count"],
        "node_types": s["node_types"],
        "all_sources_ok": not s["nodes_missing_source_or_version"] and not s["edges_missing_source_or_version"],
        "q1": s["q1_checks"],
        "q2": s["q2_checks"],
        "q3_matches": s["q3_matches"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()