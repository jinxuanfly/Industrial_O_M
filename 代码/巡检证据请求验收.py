"""用已有模型草稿复现按检查表取证及按实际问题派发核验。"""

from hashlib import sha256
import json

from 巡检依据选择对照 import collect_sources
from 巡检图像流程对照 import CONVEYOR_LABELS, FIELDS, GUARD_LABELS, PILOT, PROJECT, original_regions
from 巡检真实草稿交接复核 import finalize, recorded_drafts, recorded_observations


POINTS = ("P04", "P01", "B02")
OUTPUT = PILOT / "证据请求验收结果.json"
OBJECT_FIELDS = FIELDS[:2]
LABELS = {"CONVEYOR": CONVEYOR_LABELS, "GUARD": GUARD_LABELS}


class EvidenceRequests:
    def __init__(self, observation: dict, catalog: dict):
        self.observation = observation
        self.catalog = catalog
        self.events = []
        self.opened = False

    def request(self, fields: tuple[str, ...], role: str, reason: str) -> dict:
        if self.opened is False:
            self.opened = True
            self.events.append({"event": "匹配同帧证据", "frame": self.observation["frame"],
                                "annotation": self.catalog["source_annotation"],
                                "observation": self.observation["source"]})
        values = {field: self.observation["fields"][field] for field in fields}
        object_regions = {
            field: [box["id"] for box in self.catalog["objects"] if box["label"] in LABELS[field]]
            for field in fields if field in LABELS
        }
        missing = [field for field, regions in object_regions.items() if not regions]
        event = {"event": "请求核验", "role": role, "fields": fields, "trigger": reason,
                 "available_regions": object_regions, "no_matching_annotation": missing,
                 "received_fields": values, "receiving_source": self.observation["source"]}
        self.events.append(event)
        return values

    def finish(self, point: str, fields: dict, submitted: dict) -> dict:
        result = finalize(point, fields, self.observation)
        changes = {field: {"draft": submitted[field], "reviewed": fields[field]}
                   for field in FIELDS if fields[field] != submitted[field]}
        self.events.append({"event": "生成判据结果", "judgment": result["rule"]["judgment"],
                            "changes": changes,
                            "source": result["observation_source"]})
        return {"result": result, "events": self.events, "changes": changes,
                "logical_requests": sum(event["event"] == "请求核验" for event in self.events),
                "fields_requested": sum(len(event["fields"]) for event in self.events if event["event"] == "请求核验"),
                "matching_record_opens": sum(event["event"] == "匹配同帧证据" for event in self.events)}


def fixed_review(point: str, submitted: dict, evidence: EvidenceRequests) -> dict:
    fields = evidence.request(FIELDS, "固定检查表", "按检查表核对同帧的三项观察")
    return evidence.finish(point, fields, submitted)


def handoff_review(point: str, submitted: dict, evidence: EvidenceRequests) -> dict:
    fields = {}
    missing_objects = tuple(field for field in OBJECT_FIELDS if submitted[field] != "YES")
    contradicted = submitted["RELATION"] != "UNKNOWN" and bool(missing_objects)
    if contradicted:
        fields.update(evidence.request(missing_objects, "对象核验", "草稿已给区段结论，但有对象未定位"))
        fields.update(evidence.request(("RELATION",), "区段核验", "重查与对象字段矛盾的区段结论"))
    else:
        reason = ("草稿缺区段结论" if submitted["RELATION"] == "UNKNOWN"
                  else "草稿的确定区段结论缺少同帧观察依据")
        fields.update(evidence.request(("RELATION",), "区段核验", reason))

    unconfirmed = tuple(field for field in OBJECT_FIELDS if field not in fields)
    if unconfirmed:
        fields.update(evidence.request(unconfirmed, "对象核验", "补查尚未核实的对象字段"))
    return evidence.finish(point, fields, submitted)


def main() -> None:
    drafts, observations, sources = recorded_drafts(), recorded_observations(), collect_sources()
    cases = []
    for point in POINTS:
        draft, observation, source = drafts[point], observations[point], sources[point]
        original_hash = sha256(source.original.read_bytes()).hexdigest()
        if not (original_hash == source.image_sha256 == draft["image_sha256"] == observation["image_sha256"]):
            raise ValueError(f"{point} 的原图、草稿和观察无法匹配")
        catalog = original_regions(source)
        fixed = fixed_review(point, draft["fields"], EvidenceRequests(observation, catalog))
        roles = handoff_review(point, draft["fields"], EvidenceRequests(observation, catalog))
        if fixed["result"] != roles["result"] or fixed["changes"] != roles["changes"]:
            raise RuntimeError(f"{point} 的两个流程得到不同结果")
        cases.append({
            "point": point, "draft_fields": draft["fields"], "draft_source": draft["source"],
            "source_image": source.original.relative_to(PROJECT).as_posix(), "image_sha256": original_hash,
            "annotation": catalog["source_annotation"], "observer": observation["observer"],
            "fixed_review": fixed, "role_handoff": roles,
        })
        print(point, fixed["result"]["rule"]["judgment"], roles["result"]["fields"]["RELATION"],
              fixed["logical_requests"], roles["logical_requests"])
    pending = OUTPUT.with_suffix(".pending")
    pending.write_text(json.dumps({"cases": cases}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pending.replace(OUTPUT)


if __name__ == "__main__":
    main()
