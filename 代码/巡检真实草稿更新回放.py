"""用已归档的真实修订比较全量重算和证据依赖更新。"""

from hashlib import sha256

from 巡检盲评配对对照 import write_json
from 巡检图像流程对照 import publish
from 巡检真实草稿交接复核 import OUTPUT as SOURCE, read_document, recorded_drafts, recorded_observations, review


OUTPUT = SOURCE.with_name("真实草稿更新回放.json")


def render(point: str, item: dict, source: dict, revised: dict) -> dict:
    observation = revised.get(point)
    fields = observation["fields"] if observation else item["fields"]
    rule = publish(point, source["frame"], fields, candidate=True)
    return {
        "fields": fields,
        "candidate_state": rule.get("judgment", "字段结构未通过"),
        "basis_source": observation["source"] if observation else None,
        "basis": observation["observation"] if observation else None,
    }


def main() -> None:
    if OUTPUT.exists():
        raise FileExistsError(f"已有回放记录：{OUTPUT}")
    source_hash = sha256(SOURCE.read_bytes()).hexdigest()
    archive = read_document(SOURCE)
    drafts, observations = recorded_drafts(), recorded_observations()
    dependencies = {}
    for case in archive["cases"]:
        point = case["point"]
        draft, observation = drafts[point], observations[point]
        if (draft != case["input"] or observation != case["observation"]
                or draft["image_sha256"] != observation["image_sha256"]):
            raise ValueError(f"{point} 的归档与原始来源不一致")
        dependencies[(point, observation["image_sha256"])] = point
    assert len(dependencies) == len(archive["cases"]) == len(drafts) == len(observations)

    revised = {}
    initial = {point: render(point, draft, observations[point], revised) for point, draft in drafts.items()}
    local = initial.copy()
    events = []
    for case in archive["cases"]:
        point = case["point"]
        draft, observation = drafts[point], observations[point]
        changes = review(draft["fields"], observation)
        if changes != case["centralized"]["changes"] or changes != case["role_handoff"]["changes"]:
            raise ValueError(f"{point} 的修订与原始核验不一致")
        if not changes:
            continue
        before = local.copy()
        revised[point] = observation
        full = {k: render(k, v, observations[k], revised) for k, v in drafts.items()}
        affected = dependencies[(point, observation["image_sha256"])]
        local[affected] = render(affected, drafts[affected], observations[affected], revised)
        changed = [k for k in full if full[k] != before[k]]
        if local != full or changed != [point]:
            raise RuntimeError(f"{point} 的局部更新和全量重算不一致")
        if full[point]["candidate_state"] != case["centralized"]["result"]["rule"]["judgment"]:
            raise RuntimeError(f"{point} 的新状态与原核验记录不一致")
        events.append({
            "point": point, "draft_source": draft["source"], "observation": observation,
            "changes": changes, "before": before[point], "after": full[point],
            "full_recomputed": list(full), "local_recomputed": [affected],
            "changed_records": changed, "outputs_equal": local == full,
        })
        print(point, ":", before[point]["candidate_state"], "->", full[point]["candidate_state"])

    fields = sum(len(event["changes"]) for event in events)
    if len(events) != archive["returned"] or fields != archive["corrected_fields"]:
        raise RuntimeError("回放覆盖与归档计数不一致")
    summary = {
        "events": len(events), "changed_fields": fields,
        "candidate_state_changes": sum(e["before"]["candidate_state"] != e["after"]["candidate_state"] for e in events),
        "full_recomputations": sum(len(e["full_recomputed"]) for e in events),
        "local_recomputations": sum(len(e["local_recomputed"]) for e in events),
    }
    write_json(OUTPUT, {
        "source": SOURCE.name, "source_sha256": source_hash,
        "replay_order": "归档顺序，未作为事件的初稿保留作背景",
        "dependency": "点位和图像摘要指向同点位的单条候选判据结果",
        "initial": initial, "events": events, "final": local, "summary": summary,
    })
    print(summary)


if __name__ == "__main__":
    main()
