"""按裁决与提议的程序状态，回放监管更正及范围核对。"""

from copy import deepcopy

from 巡检图像流程对照 import read_json
from 巡检盲评配对对照 import write_json
from 巡检证据协作复核 import digest
from 项目路径 import EXPERIMENTS


BATCH = EXPERIMENTS / "预实验" / "监管文档回放"
INPUT = BATCH / "事件记录.json"
OUTPUT = BATCH / "运行结果" / "Shoal_Creek文档回放.json"


def review_rows(state, subjects, event):
    action = event["status"]
    if action not in {"裁定", "提议", "驳回"}:
        raise ValueError(f"未知程序状态：{action}")
    if not set(event["records"]).issubset(event["subjects"]):
        raise ValueError(f"{event['id']} 存在未登记的执法单")
    changes = []
    for order in subjects:
        patch = event["records"].get(order, {})
        if not patch.keys() <= state[order].keys():
            raise ValueError(f"{order} 包含未知字段")
        if action == "裁定":
            for field, after in patch.items():
                before = state[order][field]
                if before != after:
                    changes.append({"执法单": order, "字段": field, "原值": before, "新值": after,
                                    "依据": event["id"]})
                    state[order][field] = after
    return changes


def main():
    if OUTPUT.exists():
        raise FileExistsError(f"已有回放记录：{OUTPUT}")
    source = read_json(INPUT)
    fixed = deepcopy(source["initial"])
    assigned = deepcopy(source["initial"])
    history = []
    for event in source["events"]:
        subjects = event["subjects"]
        if len(set(subjects)) != len(subjects) or not set(subjects) <= fixed.keys():
            raise ValueError(f"{event['id']} 的执法单集合有误")
        fixed_changes = review_rows(fixed, fixed, event)
        assigned_changes = review_rows(assigned, subjects, event)
        if fixed != assigned or fixed_changes != assigned_changes:
            raise RuntimeError(f"{event['id']} 的集中与按编号核对不一致")
        history.append({
            "事件": event["id"], "状态": event["status"], "出处": source["documents"][event["document"]],
            "出处定位": event["locator"], "复核理由": event["reason"],
            "集中核对编号": list(fixed), "分派核对编号": subjects,
            "正式写入": assigned_changes, "事件记录字段": event["records"],
            "事件后正式记录": deepcopy(assigned),
        })
    assert [len(row["正式写入"]) for row in history] == [5, 0, 0]
    assert [assigned[k]["assessed_usd"] for k in ("9704127", "9704128", "9704220")] == [28000, 8500, 8800]
    assert all(row["unwarrantable_failure"] and row["ss"] for row in assigned.values())
    assert sum(row["assessed_usd"] for row in assigned.values()) == 45300
    write_json(OUTPUT, {
        "案例": source["case"], "事件记录摘要": digest(INPUT),
        "范围": "依据已摘记裁决的规则回放。两种核对共用写入规则，未运行模型。",
        "逐步核对": history, "终态": assigned,
    })
    print(f"回放通过：{OUTPUT}")


if __name__ == "__main__":
    main()
