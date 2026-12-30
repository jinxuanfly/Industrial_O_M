"""核验已分组的原始图像来源，按固定研究口径复算已有观察记录。"""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from 巡检协作预实验 import (
    FLAME_RULE_VERSION, FLAME_SCOPE, annotation_evidence, assess,
    build_recommendations, flame_evidence, guard_evidence, review_flames,
)
from 巡检采集分组 import EVAL_DEVICE, EVAL_SEGMENT


from 项目路径 import DATASET, EXPERIMENT_SOURCES, record_path


DATA = DATASET / "data"


def verify_sources(candidates: list[dict], observations: list[dict], selection: str) -> dict:
    recorded = {row["key"]: row for row in observations}
    if len(recorded) != len(observations) or len({row["id"] for row in observations}) != len(observations):
        raise ValueError("观察记录存在重复编号或重复原图。")
    sources = {}
    for row in candidates:
        image = record_path(row["source_image"]).resolve()
        if not image.is_relative_to(DATA) or not image.name.endswith("-001.jpg"):
            raise ValueError(f"{row['key']} 的首帧不在原始数据目录内。")
        key = row["key"]
        observation = recorded.get(key)
        if observation is not None and (row["group"], row["source_image"]) != (
            observation["group"], observation["path"],
        ):
            raise ValueError(f"{observation['id']} 的分组或原图与清单不一致。")
        frame = "-".join(image.stem.rsplit("-", 2)[-2:])
        sources[key] = annotation_evidence(key, image, frame, expected_sha256=row["image_sha256"])
    missing = recorded.keys() - sources.keys()
    if missing:
        raise ValueError(f"{selection}观察指向了候选范围之外的首帧：{sorted(missing)}")
    return sources


def main() -> None:
    plan = json.loads((EXPERIMENT_SOURCES / "巡检分组回放观察.json").read_text(encoding="utf-8"))
    group_bytes = (EXPERIMENT_SOURCES / "巡检采集分组清单.json").read_bytes()
    if sha256(group_bytes).hexdigest() != plan["source_group_digest"]:
        raise ValueError("当前采集分组清单与观察记录的来源清单不一致。")
    grouped = json.loads(group_bytes)
    allocation = {group["group"]: group["assignment"] for group in grouped["groups"]}
    guard_candidates = [row for row in grouped["points"] if allocation[row["group"]] == EVAL_DEVICE]
    flame_candidates = [row for row in grouped["points"] if allocation[row["group"]] == EVAL_SEGMENT]

    guard_records = plan["guard_observations"]
    flame_records = plan["flame_observations"]
    guard_sources = verify_sources(guard_candidates, guard_records, "防护")
    flame_sources = verify_sources(flame_candidates, flame_records, "明火")
    if {row["key"] for row in flame_records} != flame_sources.keys():
        raise ValueError("明火记录未覆盖整段原始首帧。")

    guards = tuple(guard_evidence(row["id"], guard_sources[row["key"]]["frame"], row) for row in guard_records)
    flames = tuple(flame_evidence(row["id"], flame_sources[row["key"]]["frame"], row) for row in flame_records)
    judgments = assess(guards)
    flame_results = review_flames(flames, FLAME_SCOPE)
    advice = build_recommendations(flames, (), flame_results, FLAME_RULE_VERSION)
    print(f"原图与标注配对核验：防护候选 {len(guard_sources)} 张，明火采集段 {len(flame_sources)} 张。")
    print(f"已有防护观察笔记 {len(guards)} 张，固定口径复算：{dict(Counter(item.recommendation for item in judgments))}。")
    print(f"已有明火观察笔记 {len(flames)} 张，固定口径复算：{dict(Counter(item[0] for item in flame_results.values()))}。")
    print(f"同一明火采集段的点位建议：{dict(Counter(item.action for item in advice.values()))}。")
    print("判断和建议来自项目观察笔记及研究口径，正式评估尚待独立标注。")


if __name__ == "__main__":
    main()
