"""用真实交接记录查询观察修订可能影响的下游输出。"""

from collections import defaultdict, deque
from hashlib import sha256

from 巡检盲评配对对照 import write_json
from 巡检图像流程对照 import PILOT, PROJECT, read_json
from 巡检协作预实验 import load_reviewed_frames


from 项目路径 import EXPERIMENT_SOURCES


ARCHIVE = EXPERIMENT_SOURCES / "巡检预实验_12点位核验交接.json"
REPLAY = PILOT / "真实修订下游影响回放.json"
OUTPUT = PILOT / "更正影响图谱核查.json"


def descendants(start: str, outgoing: dict[str, list[str]]) -> list[str]:
    visited = {start}
    pending = deque([start])
    found = []
    while pending:
        for target in outgoing.get(pending.popleft(), []):
            if target not in visited:
                visited.add(target)
                found.append(target)
                pending.append(target)
    return found


def main() -> None:
    if OUTPUT.exists():
        raise FileExistsError(f"已有核查记录：{OUTPUT}")
    archive = read_json(ARCHIVE)
    frames = {row["point"]: (image, frame) for row, image, frame in load_reviewed_frames()}
    nodes = {}
    edges = []
    outgoing = defaultdict(list)

    def connect(source: str, target: str, relation: str) -> None:
        if source not in nodes or target not in nodes:
            raise ValueError(f"依赖端点缺失：{source} -> {target}")
        edges.append({"from": source, "to": target, "relation": relation})
        outgoing[source].append(target)

    for row in archive["recommendations"]:
        point = row["point"]
        image, frame = frames[point]
        if row["frame"] != frame:
            raise ValueError(f"{point} 的汇总和图像帧不一致")
        nodes[f"{point}/图像"] = {"source": image.relative_to(PROJECT).as_posix(), "frame": frame}
        nodes[f"{point}/点位汇总"] = {"record": row}
    for row in archive["handoffs"]:
        point, card = row["point"], row["card"]
        observation, result = f"{point}/{card}/观察", f"{point}/{card}/核验"
        if observation in nodes or row["frame"] != frames[point][1]:
            raise ValueError(f"{point} 的核验重复或帧不一致")
        nodes[observation] = {"observation": row["observation"], "observer": row["observation_source_note"]}
        nodes[result] = {"state": row["rule_result"], "reason": row["rule_reason"]}
        connect(f"{point}/图像", observation, "观察来源")
        connect(observation, result, "支持核验")
        connect(result, f"{point}/点位汇总", "进入汇总")

    checks = []
    for event in read_json(REPLAY)["events"]:
        point = event["point"]
        correction, = event["correction"]
        if correction["field"] != "RELATION":
            raise ValueError("回放包含尚未映射到防护观察的字段")
        start = f"{point}/R01/观察"
        reached = descendants(start, outgoing)
        changed = {f"{p}/{card}/核验" for p, card in event["changed_cards"]}
        changed.update(f"{p}/点位汇总" for p in event["changed_summaries"])
        if set(reached) != changed:
            raise RuntimeError(f"{point} 的图谱查询和既有回放不一致")
        checks.append({
            "point": point, "correction": correction, "start": start,
            "reachable_outputs": reached, "replay_changed_outputs": sorted(changed),
        })
        print(point, " -> ".join([start, *reached]))

    write_json(OUTPUT, {
        "source_sha256": {path.name: sha256(path.read_bytes()).hexdigest() for path in (ARCHIVE, REPLAY)},
        "scope": "使用已知依赖的开发核查；以既有回放检验当前两例",
        "nodes": nodes, "edges": edges, "checks": checks,
    })
    print(len(nodes), len(edges), len(checks))


if __name__ == "__main__":
    main()
