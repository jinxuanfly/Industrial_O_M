"""项目目录位置及已存实验记录中旧路径的解析。"""

from pathlib import Path


PROJECT = Path(__file__).resolve().parent.parent
DATASET = PROJECT / "数据" / "InspecSafe-V1"
EXPERIMENT_SOURCES = PROJECT / "数据" / "实验来源"
EXPERIMENTS = PROJECT / "实验"
PILOT = EXPERIMENTS / "预实验" / "巡检盲审试填"
POINT_REVIEW = EXPERIMENTS / "预实验" / "巡检新点位盲评"
THERMAL_REVIEW = EXPERIMENTS / "预实验" / "测点归属独立盲评"
CURRENT_BATCH = EXPERIMENTS / "正式更正实验候选"

_LEGACY_FOLDERS = {
    "InspecSafe-V1": DATASET,
    PILOT.name: PILOT,
    POINT_REVIEW.name: POINT_REVIEW,
    THERMAL_REVIEW.name: THERMAL_REVIEW,
    CURRENT_BATCH.name: CURRENT_BATCH,
}
_LEGACY_SOURCES = {
    "巡检采集分组清单.json",
    "巡检分组回放观察.json",
    "巡检预实验_12点位对象证据.json",
    "巡检预实验_12点位观察.json",
    "巡检预实验_12点位核验交接.json",
    "巡检预实验_新点位检查.json",
}
_LEGACY_DOCUMENTS = {
    "正式评价样本核查与实施方案.md": PROJECT / "论文" / "正式评价样本核查与实施方案.md",
}


def record_path(value: str | Path) -> Path:
    """本地旧记录继续使用原始路径文字，读取时定位到整理后的文件。"""
    path = Path(value)
    if path.is_absolute():
        if not path.is_relative_to(PROJECT):
            return path
        path = path.relative_to(PROJECT)
    if path.parts and path.parts[0] in _LEGACY_FOLDERS:
        relocated = _LEGACY_FOLDERS[path.parts[0]].joinpath(*path.parts[1:])
        if relocated.parent == CURRENT_BATCH and relocated.name.startswith("视觉初稿"):
            return CURRENT_BATCH / "运行结果" / relocated.name
        return relocated
    if len(path.parts) == 1 and path.name in _LEGACY_SOURCES:
        return EXPERIMENT_SOURCES / path.name
    if len(path.parts) == 1 and path.name in _LEGACY_DOCUMENTS:
        return _LEGACY_DOCUMENTS[path.name]
    return PROJECT / path
