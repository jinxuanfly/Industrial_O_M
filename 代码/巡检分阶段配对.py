"""用实际冻结的红外初稿及补充观察进行两例配对。"""

from argparse import ArgumentParser
from getpass import getpass
from pathlib import Path

from 巡检Konjac复核 import API_KEY, API_URL, MODEL_ID, THINKING, load_konjac
from 巡检闭环复核 import BUDGET, FIXED, ROLE, review
from 巡检图像流程对照 import read_json
from 巡检盲评配对对照 import write_json
from 巡检证据协作复核 import digest
from 项目路径 import CURRENT_BATCH, PROJECT, record_path


BATCH = CURRENT_BATCH / "F01_F02分阶段核查"
PLAN = BATCH / "配对证据清单.json"


def prepare_inputs():
    plan = read_json(PLAN)
    source = record_path(plan["draft_run"])
    if digest(source) != plan["draft_run_sha256"]:
        raise ValueError("实际初稿与登记摘要不符")
    run = read_json(source)
    if not run["完整运行"]:
        raise ValueError("初稿阶段尚未结束")
    drafts = {row["点位"]: row["初稿"]["raw"] for row in run["结果"]}
    for case in plan["cases"]:
        case_id = case["id"]
        if case_id not in drafts:
            raise ValueError(f"{case_id} 缺少真实初稿")
        if {item["id"] for item in case["observations"]} != {f"{case_id}-IR", f"{case_id}-RGB"}:
            raise ValueError(f"{case_id} 的证据目录不完整")
        for item in case["observations"]:
            if digest(record_path(item["image"])) != item["image_sha256"]:
                raise ValueError(f"{item['id']} 的原图摘要不符")
        for note in case["observation_sources"]:
            if digest(record_path(note["path"])) != note["sha256"]:
                raise ValueError(f"{case_id} 的观察原始记录发生变化")
    return plan, source, drafts


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只检查初稿、来源和图像")
    parser.add_argument("--output", default="Konjac_F01_F02配对.json")
    args = parser.parse_args()
    plan, source, drafts = prepare_inputs()
    if args.check:
        print(f"已核对 {len(plan['cases'])} 例真实初稿、双图观察及原始填写。")
        return
    name = Path(args.output)
    if name.name != args.output or name.suffix.lower() != ".json":
        parser.error("--output 请填 JSON 文件名")
    path = BATCH / "运行结果" / name
    if path.exists():
        parser.error(f"结果已存在，请更换文件名：{name}")
    api_key = API_KEY.strip() or getpass("Konjac.ai API Key（输入不显示）: ").strip()
    if not api_key:
        parser.error("API Key 为空")
    invoke = load_konjac(api_key)
    report = {
        "模型": MODEL_ID, "后端": "Konjac.ai", "接口": API_URL, "温度参数": 0,
        "请求思考模式": THINKING, "调用上限": BUDGET,
        "证据清单": PLAN.relative_to(PROJECT).as_posix(), "清单摘要": digest(PLAN),
        "共同草稿来源": source.relative_to(PROJECT).as_posix(), "共同草稿摘要": digest(source),
        "范围": "两个按顺序入选的分阶段可行性案例，留待盲评核对。",
        "完整运行": False, "点位": [],
    }
    with path.open("x", encoding="utf-8"):
        pass
    write_json(path, report)
    for index, case in enumerate(plan["cases"]):
        identifier = case["id"]
        order = (FIXED, ROLE) if index % 2 == 0 else (ROLE, FIXED)
        result = {"编号": identifier, "运行顺序": order, "流程": {}}
        report["点位"].append(result)
        for method in order:
            result["流程"][method] = review(identifier, drafts[identifier], case["observations"], method, invoke)
            write_json(path, report)
            print(f"{identifier} {method}：{result['流程'][method]['结果']['校验']}", flush=True)
    report["完整运行"] = True
    write_json(path, report)
    print(f"报告已保存：{path}", flush=True)


if __name__ == "__main__":
    main()
