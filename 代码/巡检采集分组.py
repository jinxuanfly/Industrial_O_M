"""盘点煤炭输送首帧并生成按采集来源分配的评价候选清单。"""

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re

from 巡检协作预实验 import CONVEYOR_LABELS, GUARD_LABELS, read_annotation


from 项目路径 import DATASET, EXPERIMENT_SOURCES, PROJECT
CAPTURE_NAME = re.compile(r"^(?P<device>\d{10,})_(?P<date>\d{8})_(?P<rest>.+)")
RECORDING = re.compile(r"^session_(\d{4}(?:_\d+)?)(?:_|$)")
DEV_DEVICE = "开发相关设备"
EVAL_DEVICE = "设备互斥评价候选"
EVAL_SEGMENT = "整段留出回放候选"
DEV_EVENT = "已用或关联的无设备号点位"
PENDING = "采集来源待核"

VERIFIED_CAPTURE_LINKS = (
    (
        tuple(f"test:{point:06d}" for point in range(2254, 2263)),
        "同一构造的廊道内，远处火焰与周围灯具位置一致，原图文件的帧号连续（004–012）。保守地整段保留。",
    ),
    (
        (
            *(f"test:{point:06d}" for point in range(2263, 2271)),
            "train:002501", "train:002502", "train:002503",
            "train:002558", "train:002559", "train:002560", "train:002587", "train:002588",
        ),
        "同一机位与厂房背景，画面时间为 2023-07-03 16:19:12 至 16:20:57，按同一短时采集段处理。",
    ),
    (
        tuple(f"train:{point:06d}" for point in range(2504, 2508)),
        "同一立柱、栏杆及邻近火焰，画面时间为 2023-11-30 15:25:04 至 15:25:10。",
    ),
    (
        (
            *(f"train:{point:06d}" for point in range(2509, 2515)),
            *(f"train:{point:06d}" for point in range(2521, 2524)),
        ),
        "机位字样、砖墙和地面构造一致，画面时间为 2024-05-13 16:46:38 至 16:49:30。",
    ),
    (
        tuple(f"train:{point:06d}" for point in range(2515, 2521)),
        "同一地面、纸状物和右侧管线，画面时间为 2023-12-07 13:41:27 至 13:41:39。",
    ),
)


@dataclass(frozen=True)
class Frame:
    key: str
    official_split: str
    source_image: str
    device_id: str | None
    capture_date: str | None
    recording_segment: str | None
    official_grade: str
    annotated_flame: bool
    annotated_conveyor_and_guard: bool
    image_sha256: str


def read_frames() -> list[Frame]:
    frames = []
    for split in ("train", "test"):
        root = DATASET / "data" / split / "DATA_PATH" / split / "Annotations"
        folders = sorted(folder for folder in root.glob("*/coal_conveyor-*") if folder.is_dir())
        if not folders:
            raise FileNotFoundError(f"{split} 目录没有煤炭输送点位：{root}")
        for folder in folders:
            image = folder / f"{folder.name}-001.jpg"
            annotation, image_digest = read_annotation(image)
            source_name = Path(annotation["imagePath"]).name
            capture = CAPTURE_NAME.match(source_name)
            recording = RECORDING.match(capture["rest"]) if capture else None
            labels = {shape["label"] for shape in annotation["shapes"]}
            frames.append(Frame(
                f"{split}:{folder.name.rsplit('-', 1)[-1]}",
                split,
                image.relative_to(PROJECT).as_posix(),
                capture["device"] if capture else None,
                capture["date"] if capture else None,
                recording[1] if recording else None,
                folder.name.split("-")[1],
                "Open Flame" in labels,
                bool(labels & CONVEYOR_LABELS and labels & GUARD_LABELS),
                image_digest,
            ))
    return frames


def used_development_keys() -> set[str]:
    checked = json.loads((EXPERIMENT_SOURCES / "巡检预实验_新点位检查.json").read_text(encoding="utf-8"))
    original = json.loads((EXPERIMENT_SOURCES / "巡检预实验_12点位观察.json").read_text(encoding="utf-8"))
    previous = set(checked["selection"]["excluded_point_suffixes"])
    previous.update(Path(row["image"]).parent.name.rsplit("-", 1)[-1]
                    for row in original["points"] + checked["points"])
    return {f"train:{number}" for number in previous}


def build_groups(frames: list[Frame], seen: set[str]) -> dict:
    by_key = {frame.key: frame for frame in frames}
    if len(by_key) != len(frames) or not seen <= by_key.keys():
        raise ValueError("点位编号重复，或开发记录引用了找不到的点位。")
    linked_capture_keys = {key for keys, _ in VERIFIED_CAPTURE_LINKS for key in keys}
    if not linked_capture_keys <= by_key.keys():
        raise ValueError(f"采集段记录引用不存在的点位：{sorted(linked_capture_keys - by_key.keys())}")
    roots = {key: key for key in by_key}
    devices = defaultdict(list)
    digests = defaultdict(list)
    for frame in frames:
        if frame.device_id:
            devices[frame.device_id].append(frame.key)
        digests[frame.image_sha256].append(frame.key)

    def group_root(key: str) -> str:
        while roots[key] != key:
            key = roots[key]
        return key

    def join(keys: tuple[str, ...] | list[str]) -> None:
        first, *others = keys
        anchor = group_root(first)
        for key in others:
            roots[group_root(key)] = anchor

    for keys in devices.values():
        join(keys)
    duplicates = [keys for keys in digests.values() if len(keys) > 1]
    for keys in duplicates:
        join(keys)
    for keys, _ in VERIFIED_CAPTURE_LINKS:
        join(keys)

    members = defaultdict(list)
    for frame in frames:
        members[group_root(frame.key)].append(frame)

    groups = []
    points = []
    for number, group in enumerate(members.values(), 1):
        identifier = f"G{number:04d}"
        keys = {frame.key for frame in group}
        group_devices = sorted({frame.device_id for frame in group if frame.device_id})
        if keys & seen:
            assignment = DEV_DEVICE if group_devices else DEV_EVENT
        elif len(group_devices) == 1 and all(frame.device_id for frame in group):
            assignment = EVAL_DEVICE
        elif not group_devices and keys <= linked_capture_keys:
            assignment = EVAL_SEGMENT
        else:
            assignment = PENDING
        groups.append({
            "group": identifier,
            "assignment": assignment,
            "device_ids": group_devices,
            "size": len(group),
            "official_splits": dict(Counter(frame.official_split for frame in group)),
            "annotated_flame": sum(frame.annotated_flame for frame in group),
            "annotated_conveyor_and_guard": sum(frame.annotated_conveyor_and_guard for frame in group),
        })
        points.extend(
            {**asdict(frame), "group": identifier, "used_in_development": frame.key in seen}
            for frame in group
        )

    return {
        "scope": "InspecSafe-V1 煤炭输送首帧，涵盖原训练与测试目录",
        "grouping_rule": "同设备号、完全相同图像和已核实采集段采用同一分组。未核实来源的小组保留待核状态。",
        "device_counts_by_official_split": {
            split: len({frame.device_id for frame in frames if frame.official_split == split and frame.device_id})
            for split in ("train", "test")
        },
        "verified_capture_links": [{"points": keys, "basis": basis} for keys, basis in VERIFIED_CAPTURE_LINKS],
        "identical_jpeg_groups": [
            {
                "points": keys,
                "crosses_official_split": len({by_key[key].official_split for key in keys}) > 1,
                "grades": {key: by_key[key].official_grade for key in keys},
            }
            for keys in duplicates
        ],
        "groups": groups,
        "points": points,
    }


def main() -> None:
    frames = read_frames()
    manifest = build_groups(frames, used_development_keys())
    output = EXPERIMENT_SOURCES / "巡检采集分组清单.json"
    output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    observed_devices = {frame.device_id for frame in frames if frame.device_id}
    candidates = [group for group in manifest["groups"] if group["assignment"] == EVAL_DEVICE]
    duplicates = manifest["identical_jpeg_groups"]
    print(f"盘点 {len(frames)} 个点位首帧。{len(observed_devices)} 个可追溯设备，{sum(frame.device_id is not None for frame in frames)} 个点位带设备号。")
    print(f"带明火标注 {sum(frame.annotated_flame for frame in frames)} 个点位，其中 {sum(frame.annotated_flame and bool(frame.device_id) for frame in frames)} 个可读设备号。")
    print(f"相同 JPEG {len(duplicates)} 组，跨原划分 {sum(group['crosses_official_split'] for group in duplicates)} 组。")
    print(f"完全相同图像中官方等级不一致 {sum(len(set(group['grades'].values())) > 1 for group in duplicates)} 组。")
    print(f"设备互斥评价候选 {len(candidates)} 组 {sum(group['size'] for group in candidates)} 个点位。")
    print(f"候选中输送部件与候选防护结构同帧标注 {sum(group['annotated_conveyor_and_guard'] for group in candidates)} 个点位。")
    flame_groups = [group for group in manifest["groups"] if group["annotated_flame"]]
    flame_by_assignment = Counter()
    for group in flame_groups:
        flame_by_assignment[group["assignment"]] += group["annotated_flame"]
    print(f"明火点位按采集分配　{dict(flame_by_assignment)}。")
    print(f"分组清单已保存为 {output.name}。")


if __name__ == "__main__":
    main()
