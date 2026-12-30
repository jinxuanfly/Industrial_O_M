"""使用本地图谱和模型生成更正提议，保留所有实际输入与回答。"""

from collections import defaultdict
from hashlib import sha256
import re

from 巡检盲评配对对照 import write_json
from 巡检更正影响图谱 import OUTPUT as GRAPH
from 巡检更正交接对照 import OUTPUT as BASELINE
from 巡检图像流程对照 import MODEL, MODEL_SHA256, PILOT, load_local_model, read_json
from 巡检真实草稿交接复核 import OUTPUT as DRAFTS


OUTPUT = PILOT / "智能体更正提议记录.json"
LIMIT = 64


def parse_scope(raw: str, outputs: dict[str, str]) -> list[str] | None:
    match = re.match(r"\s*UPDATE:\s*([A-Z][0-9]+(?:\s*,\s*[A-Z][0-9]+)*)\s*(?=\n|$)", raw, re.IGNORECASE)
    if not match:
        return None
    ids = [key.strip().upper() for key in match[1].split(",")]
    if len(set(ids)) != len(ids) or any(key not in outputs for key in ids):
        return None
    return [outputs[key] for key in ids]


def main() -> None:
    if OUTPUT.exists():
        raise FileExistsError(f"已有原始记录：{OUTPUT}")
    graph = read_json(GRAPH)
    nodes = graph["nodes"]
    outgoing = defaultdict(list)
    for edge in graph["edges"]:
        outgoing[edge["from"]].append(edge["to"])
    torch, processor, model = load_local_model()

    def ask(prompt: str) -> dict:
        chat = processor.apply_chat_template([{"role": "user", "content": [{"type": "text", "text": prompt}]}],
                                             add_generation_prompt=True, tokenize=False)
        inputs = processor.tokenizer(chat, return_tensors="pt")
        with torch.inference_mode():
            result = model.generate(**inputs, max_new_tokens=LIMIT, do_sample=False)
        tokens = result[0, inputs["input_ids"].shape[-1]:]
        return {"prompt": prompt, "raw": processor.decode(tokens, skip_special_tokens=True).strip(),
                "generated_tokens": len(tokens)}

    archive = {row["point"]: row for row in read_json(DRAFTS)["cases"]}
    observation_ids = {f"O{i}": f"{p}/{card}/观察" for i, (p, card) in enumerate(
        ((p, card) for p in ("P01", "P04") for card in ("R01", "R02")), 1)}
    cases = []
    for point in ("P01", "P04"):
        row = archive[point]
        correction, = row["centralized"]["changes"]
        if correction["field"] != "RELATION" or correction["source"] != row["observation"]["source"]:
            raise ValueError(f"{point} 的真实更正超出本次范围")
        direction = ("same section to unclear" if correction["supported"] == "UNKNOWN"
                     else "unclear to same section")
        event = (f"{point}: guard and conveyor section relation was corrected from {direction}. "
                 f"Observation source: {correction['source']}.")
        catalog = ", ".join(f"{i}={node.split('/')[0]} {node.split('/')[1]}" for i, node in observation_ids.items())
        lookup = ask(f"{event}\nR01 is the guard check; R02 is the flame check. Observation index: {catalog}. "
                     "Which one observation should be queried for this correction? Reply LOOKUP: followed by one ID.")
        match = re.fullmatch(r"\s*(?:LOOKUP:\s*)?(O[1-4])\.?\s*", lookup["raw"], re.IGNORECASE)
        chosen = observation_ids[match[1].upper()] if match else None
        actual_start = f"{point}/R01/观察"
        if nodes[actual_start]["observation"] != row["observation"]["observation"]:
            raise ValueError(f"{point} 的原观察与图谱不一致")
        lookup["requested_node"] = chosen
        lookup["returned_direct_edges"] = outgoing.get(chosen, [])

        # Both proposal routes receive the same point subgraph, even if the lookup attempt failed.
        same_point = {
            f"{point}/R01/观察": "guard observation",
            f"{point}/R02/观察": "flame observation",
            f"{point}/R01/核验": "G1",
            f"{point}/R02/核验": "F1",
            f"{point}/点位汇总": "S1",
        }
        ids = {label: node for node, label in same_point.items() if label in {"G1", "F1", "S1"}}
        edges = [f"{label} -> {same_point[t]}" for n, label in same_point.items()
                 for t in outgoing.get(n, []) if t in same_point]
        context = (f"{event}\nG1 = guard result; F1 = flame result; S1 = site summary.\n"
                   f"Graph dependencies: {'; '.join(edges)}.\n"
                   "List only downstream outputs that need updating, not upstream observations. "
                   "Use two lines: UPDATE: comma-separated output IDs; REASON: explain the path from the revision.")
        methods = {}
        for method, stage in (("固定模型流程", "Check your draft against the graph."),
                              ("模型角色交接", "You are a separate verifier. Check the upstream proposal against the graph.")):
            proposal = ask(context)
            final = ask(f"{context}\nPrior proposal (may be wrong): {proposal['raw']}\n{stage} Give the final two lines.")
            methods[method] = {"proposal": proposal, "final": final, "selected": parse_scope(final["raw"], ids)}
        cases.append({"point": point, "revision": correction, "lookup": lookup, "anchored_query": actual_start,
                      "graph_edges": edges, "outputs": ids, "methods": methods})
        print(point, repr(lookup["raw"]), {k: v["final"]["raw"] for k, v in methods.items()}, flush=True)

    baseline = read_json(BASELINE)
    graph_hash = sha256(GRAPH.read_bytes()).hexdigest()
    if baseline["graph_sha256"] != graph_hash:
        raise ValueError("图谱版本与程序基线不一致")
    actual = {c["event"]["point"]: set(c["changed_by_full"]) for c in baseline["cases"]}
    for case in cases:
        for record in case["methods"].values():
            selected = set(record["selected"] or [])
            record["scope_audit"] = {"valid_format": record["selected"] is not None,
                                     "missed": sorted(actual[case["point"]] - selected),
                                     "unaffected_selected": sorted(selected - actual[case["point"]])}
    write_json(OUTPUT, {"graph_sha256": graph_hash, "model": MODEL, "model_sha256": MODEL_SHA256,
                        "max_generated_tokens": LIMIT, "cases": cases})


if __name__ == "__main__":
    main()
