"""从公开原图标注和现有观察笔记运行固定口径的巡检原型。"""

from argparse import ArgumentParser
from base64 import b64decode
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from pathlib import Path

from 项目路径 import DATASET, EXPERIMENT_SOURCES, record_path


OBJECTS_VISIBLE = "能分别定位皮带及候选防护结构"
SAME_SEGMENT = "能确认两者位于同一个区段"
GUARD_CONDITIONS = (OBJECTS_VISIBLE, SAME_SEGMENT)
GUARD_RULE_VERSION = "研究口径 R01 v1"
FLAME_RULE_VERSION = "研究口径 R02 v2"


@dataclass(frozen=True)
class Evidence:
    point: str
    frame: str
    observation: str
    objects_located: bool | None
    same_segment: bool | None


@dataclass(frozen=True)
class Assessment:
    evidence: Evidence
    checks: tuple[tuple[str, bool | None], ...]

    @property
    def recommendation(self) -> str:
        return "可进入条款核对" if all(ok for _, ok in self.checks) else "证据不足"

    @property
    def reason(self) -> str:
        for condition, supported in self.checks:
            if supported is None:
                return f"尚无法确认「{condition}」"
            if supported is False:
                if condition == SAME_SEGMENT:
                    return "可定位输送部件与候选防护结构，两者位于不同可见区段"
                return "本帧未能同时定位输送部件与候选防护结构"
        return "已有观察支持本轮全部证据要求"


def assess(samples: tuple[Evidence, ...]) -> tuple[Assessment, ...]:
    return tuple(Assessment(
        evidence, tuple(zip(GUARD_CONDITIONS, (evidence.objects_located, evidence.same_segment))),
    ) for evidence in samples)


@dataclass(frozen=True)
class FlameEvidence:
    point: str
    frame: str
    image_position: str
    area: str | None
    flame_visible: bool | None


BELT_AREA = "输送带紧邻区域"
WALKWAY = "旁侧人员通道"
FLAME_SCOPE = frozenset({BELT_AREA, WALKWAY})
AREA_NAMES = {"belt": BELT_AREA, "walkway": WALKWAY, None: None}


def review_flame(evidence: FlameEvidence, scope: frozenset[str]) -> tuple[str, str]:
    if evidence.area is None:
        return "证据不足", "缺少确认筛查区域的画面参照"
    if evidence.area not in scope:
        return "不适用", f"「{evidence.area}」超出当前筛查范围"
    if evidence.flame_visible is None:
        return "证据不足", "目标区域内的光源或火焰形态难以确认"
    if evidence.flame_visible:
        return "触发明火线索复核", f"「{evidence.area}」在筛查范围内，且可定位火焰"
    return "本帧未观察到", "目标区域清楚，当前画面未见明火"


def review_flames(
    samples: tuple[FlameEvidence, ...],
    scope: frozenset[str],
) -> dict[str, tuple[str, str]]:
    return {item.point: review_flame(item, scope) for item in samples}


PRIORITY_REVIEW = "建议优先复核"
ROUTINE_REVIEW = "留在常规流程"


@dataclass(frozen=True)
class PointRecommendation:
    flame: FlameEvidence
    guard: Assessment | None
    flame_version: str
    flame_status: str
    flame_reason: str
    action: str
    action_reason: str
    gaps: tuple[str, ...]


def build_recommendations(
    flames: tuple[FlameEvidence, ...],
    guards: tuple[Assessment, ...],
    flame_results: dict[str, tuple[str, str]],
    flame_version: str,
) -> dict[str, PointRecommendation]:
    guards_by_point = {item.evidence.point: item for item in guards}
    if len(guards_by_point) != len(guards) or len({item.point for item in flames}) != len(flames):
        raise ValueError("合并建议时发现点位重复。")
    recommendations = {}
    for flame in flames:
        guard = guards_by_point.get(flame.point)
        if guard is not None and guard.evidence.frame != flame.frame:
            raise ValueError(f"{flame.point} 的防护图像与明火图像帧号不一致。")

        flame_status, flame_reason = flame_results[flame.point]
        action = ROUTINE_REVIEW
        action_reason = flame_reason
        if flame_status == "触发明火线索复核":
            action = PRIORITY_REVIEW
        elif flame_status == "证据不足" and flame.flame_visible is True and flame.area is None:
            action = PRIORITY_REVIEW
            action_reason = "当前帧有可见火焰，所在区域待确认"

        gaps = []
        if guard is None:
            gaps.append("R01 防护观察待录入")
        elif guard.recommendation == "证据不足":
            gaps.append(f"R01 {guard.reason}")
        if flame_status == "证据不足":
            gaps.append(f"R02 {flame_reason}")

        recommendations[flame.point] = PointRecommendation(
            flame, guard, flame_version, flame_status, flame_reason,
            action, action_reason, tuple(gaps),
        )
    return recommendations


def load_reviewed_frames(manifest: Path | None = None) -> list[tuple[dict, Path, str]]:
    if manifest is None:
        manifest = EXPERIMENT_SOURCES / "巡检预实验_12点位观察.json"
    records = json.loads(manifest.read_text(encoding="utf-8"))["points"]
    image_root = (DATASET / "data/train/DATA_PATH/train/Annotations").resolve()
    frames = []
    seen_points = set()
    seen_images = set()
    for record in records:
        point = record["point"]
        image = (image_root / record["image"]).resolve()
        if not image.is_relative_to(image_root):
            raise ValueError(f"{point} 的原图路径超出指定训练图像目录。")
        if point in seen_points or image in seen_images:
            raise ValueError(f"{point} 的点位编号或原图重复。")
        if image.name != f"{image.parent.name}-001.jpg" or not image.is_file():
            raise ValueError(f"{point} 的首帧缺失或命名不符。")
        seen_points.add(point)
        seen_images.add(image)
        frame = "-".join(image.stem.rsplit("-", 2)[-2:])
        frames.append((record, image, frame))
    return frames


def guard_evidence(point: str, frame: str, row: dict) -> Evidence:
    objects_located, same_segment = row["objects_located"], row["same_segment"]
    if any(value is not None and type(value) is not bool for value in (objects_located, same_segment)):
        raise ValueError(f"{point} 的防护观察状态应为 true、false 或 null。")
    if same_segment is not None and objects_located is not True:
        raise ValueError(f"{point} 的区段关系已确认，但两类对象尚未定位。")
    return Evidence(point, frame, row["observation"], objects_located, same_segment)


def flame_evidence(point: str, frame: str, row: dict) -> FlameEvidence:
    visible = row["visible"]
    if visible is not None and type(visible) is not bool:
        raise ValueError(f"{point} 的明火可见性应为 true、false 或 null。")
    return FlameEvidence(point, frame, row["observation"], AREA_NAMES[row["area"]], visible)


def load_reviewed_batch(manifest: Path | None = None) -> tuple[tuple[Evidence, ...], tuple[FlameEvidence, ...]]:
    guards = []
    flames = []
    for record, _, frame in load_reviewed_frames(manifest):
        point = record["point"]
        guards.append(guard_evidence(point, frame, record["guard"]))
        flames.append(flame_evidence(point, frame, record["flame"]))

    return tuple(guards), tuple(flames)


CONVEYOR_LABELS = frozenset({"Belt", "Idler Roller"})
GUARD_LABELS = frozenset({"Protective Net", "Guardrail"})
OBSERVATION_LABELS = CONVEYOR_LABELS | GUARD_LABELS | {"Open Flame", "Lamp"}


def read_annotation(image: Path) -> tuple[dict, str]:
    annotation = json.loads(image.with_suffix(".json").read_text(encoding="utf-8-sig"))
    embedded = annotation.get("imageData")
    image_bytes = image.read_bytes()
    if not embedded or b64decode(embedded, validate=True) != image_bytes:
        raise ValueError(f"{image.name} 的原图与标注内嵌图像无法核对。")
    return annotation, sha256(image_bytes).hexdigest()


def extract_annotation_objects(
    image: Path, *, expected_sha256: str | None = None,
) -> tuple[tuple[int, int], list[dict]]:
    annotation, image_digest = read_annotation(image)
    if expected_sha256 is not None and image_digest != expected_sha256:
        raise ValueError(f"{image.name} 的原图摘要与分组清单不一致。")
    size = (annotation["imageWidth"], annotation["imageHeight"])
    objects = []
    for index, shape in enumerate(annotation["shapes"]):
        if shape["label"] not in OBSERVATION_LABELS:
            continue
        xs, ys = zip(*shape["points"])
        objects.append({
            "label": shape["label"],
            "bbox_xyxy_px": [min(xs), min(ys), max(xs), max(ys)],
            "source_shape_index": index,
        })
    return size, objects


def annotation_evidence(
    point: str, image: Path, frame: str, *, expected_sha256: str | None = None,
) -> dict:
    size, objects = extract_annotation_objects(image, expected_sha256=expected_sha256)
    return {
        "point": point,
        "frame": frame,
        "image_width_px": size[0],
        "image_height_px": size[1],
        "objects": objects,
    }


def run_annotation_evidence() -> None:
    frames = load_reviewed_frames()
    evidence = []
    total_labels: Counter[str] = Counter()
    unresolved_guard = []
    unresolved_flame_area = []
    unresolved_without_flame_label = []
    for observation, image, frame in frames:
        point = observation["point"]
        packet = annotation_evidence(point, image, frame)
        objects = packet["objects"]
        labels = {item["label"] for item in objects}
        total_labels.update(item["label"] for item in objects)
        if labels & CONVEYOR_LABELS and labels & GUARD_LABELS and observation["guard"]["same_segment"] is not True:
            unresolved_guard.append(point)
        if "Open Flame" in labels and observation["flame"]["area"] is None:
            unresolved_flame_area.append(point)
        if "Open Flame" not in labels and observation["flame"]["visible"] is None:
            unresolved_without_flame_label.append(point)
        evidence.append(packet)

    payload = {
        "batch": "煤炭输送 12 点位首帧",
        "source": "InspecSafe-V1 公开对象标注",
        "source_shape_index_base": 0,
        "points": evidence,
    }
    output = EXPERIMENT_SOURCES / "巡检预实验_12点位对象证据.json"
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    labels_summary = " / ".join(f"{key} {value}" for key, value in sorted(total_labels.items()))
    print(f"{len(evidence)} 张原图已与标注内嵌图核对，提取 {sum(total_labels.values())} 个对象区域。")
    print(f"对象计数　{labels_summary}")
    print(f"两类对象同帧标注、观察笔记未确认区段　{'、'.join(unresolved_guard)}")
    print(f"有明火标注、观察笔记未确认区域　{'、'.join(unresolved_flame_area)}")
    print(f"缺少明火标注、观察笔记未确认可见性　{'、'.join(unresolved_without_flame_label)}")
    print(f"对象证据已写入 {output.name}。")


@dataclass(frozen=True)
class VerificationTask:
    point: str
    frame: str
    card: str
    question: str
    source_shape_indices: tuple[int, ...]


def route_annotation_evidence(points: list[dict]) -> tuple[VerificationTask, ...]:
    tasks = []
    seen = set()
    for record in points:
        point, frame = record["point"], record["frame"]
        if point in seen:
            raise ValueError(f"{point} 有重复的对象证据记录。")
        seen.add(point)
        objects = record["objects"]
        labels = {obj["label"] for obj in objects}
        guard_indices = tuple(
            obj["source_shape_index"] for obj in objects
            if obj["label"] in CONVEYOR_LABELS or obj["label"] in GUARD_LABELS
        )
        flame_indices = tuple(
            obj["source_shape_index"] for obj in objects
            if obj["label"] in {"Open Flame", "Lamp", "Belt", "Guardrail", "Protective Net"}
        )
        guard_question = "核对输送部件与候选防护结构是否对应同一区段"
        if not (labels & CONVEYOR_LABELS and labels & GUARD_LABELS):
            guard_question = "核对输送部件和候选防护结构是否都能在本帧定位"
        flame_question = "核对本帧能否支持明火判断"
        if "Open Flame" in labels:
            flame_question = "核对标注的火焰位于哪个筛查区域"
        tasks.extend((
            VerificationTask(point, frame, "R01", guard_question, guard_indices),
            VerificationTask(point, frame, "R02", flame_question, flame_indices),
        ))
    return tuple(tasks)


def apply_verification(
    tasks: tuple[VerificationTask, ...],
    guard_observations: tuple[Evidence, ...],
    flame_observations: tuple[FlameEvidence, ...],
) -> tuple[list[dict], dict[str, PointRecommendation]]:
    guards_by_source = {(item.point, item.frame): item for item in guard_observations}
    flames_by_source = {(item.point, item.frame): item for item in flame_observations}
    if len(guards_by_source) != len(guard_observations) or len(flames_by_source) != len(flame_observations):
        raise ValueError("观察记录存在重复点位和帧。")
    if len({(item.point, item.card) for item in tasks}) != len(tasks):
        raise ValueError("任务存在重复点位和判据。")
    guards = []
    flames = []
    history = []
    for task in tasks:
        source = (task.point, task.frame)
        row = asdict(task)
        row["verification_status"] = "待核验"
        if task.card == "R01" and source in guards_by_source:
            guard = guards_by_source[source]
            guards.append(guard)
            row.update(verification_status="已回填", observation=guard.observation)
        if task.card == "R02" and source in flames_by_source:
            flame = flames_by_source[source]
            flames.append(flame)
            row.update(verification_status="已回填", observation=flame.image_position)
        history.append(row)

    guard_results = assess(tuple(guards))
    flame_records = tuple(flames)
    flame_results = review_flames(flame_records, FLAME_SCOPE)
    guard_by_point = {item.evidence.point: item for item in guard_results}
    for row in history:
        if row["verification_status"] == "已回填":
            point = row["point"]
            if row["card"] == "R01":
                guard = guard_by_point[point]
                row.update(rule_result=guard.recommendation, rule_reason=guard.reason)
            else:
                result, reason = flame_results[point]
                row.update(rule_result=result, rule_reason=reason)

    recommendations = build_recommendations(flame_records, guard_results, flame_results, FLAME_RULE_VERSION)
    return history, recommendations


def run_evidence_handoff() -> None:
    frames = load_reviewed_frames()
    points = [annotation_evidence(record["point"], image, frame) for record, image, frame in frames]
    tasks = route_annotation_evidence(points)
    guards, flames = load_reviewed_batch()
    history, recommendations = apply_verification(tasks, guards, flames)
    if any(row["verification_status"] != "已回填" for row in history):
        raise RuntimeError("开发点位存在无法匹配到来源的核验任务。")
    by_point = {record["point"]: record for record, _, _ in frames}
    for row in history:
        record = by_point[row["point"]]
        row["observation_source_note"] = record["review_source"]
        row["source_image"] = record["image"]

    output = {
        "batch": "煤炭输送 12 点位首帧",
        "scope": "开发流程记录",
        "verification_source": "已有图像观察笔记，包含用户反馈和助手观察",
        "rule_source": "研究者定义的筛查口径",
        "rules": {"R01": GUARD_RULE_VERSION, "R02": FLAME_RULE_VERSION},
        "handoffs": history,
        "recommendations": [
            {
                "point": item.flame.point,
                "frame": item.flame.frame,
                "action": item.action,
                "reason": item.action_reason,
                "evidence_gaps": item.gaps,
            }
            for item in recommendations.values()
        ],
    }
    output_path = EXPERIMENT_SOURCES / "巡检预实验_12点位核验交接.json"
    output_path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(points)} 个点位，生成并回填 {len(history)} 条核验任务。")
    for question, count in Counter(task.question for task in tasks).items():
        print(f"{question}　{count} 条")
    for point in ("P02", "P05", "P09"):
        for row in history:
            if row["point"] == point:
                print(f"{point} {row['card']}　{row['question']} → {row['rule_result']}")
    print(f"{len(recommendations)} 条建议由固定研究口径根据已有观察笔记生成。")
    print(f"核验交接已写入 {output_path.name}。")


def run_additional_development_check() -> None:
    manifest = EXPERIMENT_SOURCES / "巡检预实验_新点位检查.json"
    dataset = json.loads(manifest.read_text(encoding="utf-8"))
    for name, expected_digest in dataset["development_snapshot"].items():
        if sha256(record_path(name).read_bytes()).hexdigest() != expected_digest:
            raise RuntimeError(f"{name} 与冻结的开发记录不一致。")

    selected = dataset["points"]
    frames = load_reviewed_frames(manifest)
    paths = {image for _, image, _ in frames}
    if paths.intersection(image for _, image, _ in load_reviewed_frames()):
        raise RuntimeError("新点位检查与开发批次有相同的原图路径。")

    packets = [annotation_evidence(record["point"], image, frame) for record, image, frame in frames]
    tasks = route_annotation_evidence(packets)
    guards, flames = load_reviewed_batch(manifest)
    history, recommendations = apply_verification(tasks, guards, flames)
    handoff_by_key = {(row["point"], row["card"]): row for row in history}

    if len(recommendations) != len(selected) or any(row["verification_status"] != "已回填" for row in history):
        raise RuntimeError("补充开发点位存在无法匹配到来源的任务或建议。")
    print(f"补充开发点位检查｜{len(selected)} 张首帧｜已有观察笔记和同一研究口径")
    for record in selected:
        point = record["point"]
        if record.get("known_capture_overlap"):
            print(f"  {point} {record['known_capture_overlap']}")
        action = recommendations[point].action
        guard = handoff_by_key[point, "R01"]["rule_result"]
        flame = handoff_by_key[point, "R02"]["rule_result"]
        print(f"{point}　R01 {guard}｜R02 {flame}｜{action}")

    print(f"匹配 {len(history)} 条任务与 {len(recommendations)} 条派生建议。")
    overlap = [record["point"] for record in selected if record.get("known_capture_overlap")]
    print(f"记录到采集来源与开发批次接近的点位　{'、'.join(overlap)}")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    experiments = parser.add_mutually_exclusive_group()
    experiments.add_argument("--提取证据", dest="annotation_evidence", action="store_true", help="从十二张首帧标注提取带位置的对象证据")
    experiments.add_argument("--证据交接", "--十二点位", dest="evidence_handoff", action="store_true",
                             help="按已有观察笔记生成十二个开发点位的交接")
    experiments.add_argument("--新点位检查", dest="development_check", action="store_true",
                             help="复算六个补充开发点位并检查口径一致性")
    args = parser.parse_args()
    if args.development_check:
        run_additional_development_check()
    elif args.annotation_evidence:
        run_annotation_evidence()
    else:
        run_evidence_handoff()
