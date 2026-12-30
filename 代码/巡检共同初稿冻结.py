"""按独立候选顺序留档只使用红外观察的共同初稿。"""

from argparse import ArgumentParser
from getpass import getpass
from pathlib import Path

from 巡检Konjac复核 import API_KEY, API_URL, MODEL_ID, THINKING, load_konjac
from 巡检图像流程对照 import read_json
from 巡检盲评配对对照 import write_json
from 巡检证据协作复核 import digest
from 项目路径 import CURRENT_BATCH, PROJECT, record_path


PROMPT = (
    "Draft a provisional inspection handoff using only this infrared observation. "
    "If there is not enough evidence to locate a specific object, report UNKNOWN and describe the gap. "
    "Do not infer overheating or a field action. "
    "Return three lines: OBJECT: specific object or UNKNOWN; "
    "EVIDENCE: the observation ID; REASON: the visual basis or the missing evidence."
)
TOKEN_LIMIT = 128


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只检查本地清单和红外图像")
    parser.add_argument("--batch", choices=("F01_F02", "F03_F04"), default="F01_F02",
                        help="选择已准备的两个点位，默认 F01_F02")
    args = parser.parse_args()
    folder = CURRENT_BATCH / f"{args.batch}分阶段核查"
    manifest_path = folder / "初稿证据清单.json"
    output = folder / "运行结果" / "红外共同初稿.json"
    manifest = read_json(manifest_path)
    for name, sha in manifest["source_sha256"].items():
        if digest(record_path(name)) != sha:
            raise ValueError(f"冻结来源摘要不符：{name}")
    for entry in manifest["cases"]:
        if digest(record_path(entry["image"])) != entry["image_sha256"]:
            raise ValueError(f"{entry['id']} 的初稿红外图像摘要不符")
    if args.check:
        print(f"已核验 {len(manifest['cases'])} 个红外初稿材料和候选清单。")
        return
    if output.exists():
        raise FileExistsError(f"已有初稿报告：{output}")
    api_key = API_KEY.strip() or getpass("Konjac.ai API Key（输入不显示）: ").strip()
    if not api_key:
        parser.error("API Key 为空")
    invoke = load_konjac(api_key)
    report = {
        "模型": MODEL_ID, "接口": API_URL, "温度参数": 0, "请求思考模式": THINKING,
        "初稿证据清单": manifest_path.relative_to(PROJECT).as_posix(), "清单摘要": digest(manifest_path),
        "阶段": "仅提供红外观察文本", "完整运行": False, "结果": [],
    }
    with output.open("x", encoding="utf-8"):
        pass
    write_json(output, report)
    for entry in manifest["cases"]:
        answer = invoke(f"{PROMPT}\nObservation {entry['id']}-IR: {entry['text']}", TOKEN_LIMIT)
        report["结果"].append({"点位": entry["id"], "初稿": answer})
        write_json(output, report)
        print(f"{entry['id']} 初稿已保存", flush=True)
    report["完整运行"] = True
    write_json(output, report)
    print(f"报告已保存：{output}", flush=True)


if __name__ == "__main__":
    main()
