"""用真实共同草稿和观察记录验收查询、补查与候选交接。"""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from 巡检更正影响图谱 import descendants
from 巡检图像流程对照 import MODEL, MODEL_SHA256, REVISION, load_local_model, read_json
from 巡检盲评配对对照 import write_json
from 巡检证据协作复核 import PLAN, RULE, ask, digest, prepare
from 项目路径 import EXPERIMENTS, PROJECT, THERMAL_REVIEW


BATCH = EXPERIMENTS / "预实验" / "闭环复核验收"
BUDGET = (32, 128)
FIXED, ROLE = "固定复核", "角色协作"
QWEN_MODEL = "qwen2.5:1.5b-instruct"
QWEN_DIGEST_PREFIX = "65ec06548149"
HANDOFF = (
    "Use the available observations to produce three lines. "
    "OBJECT: specific object or UNKNOWN. "
    "EVIDENCE: exact observation IDs separated by commas. "
    "REASON: specific correspondence across views or the specific unresolved gap."
)


class EvidenceLookup:
    def __init__(self, entries):
        self.entries = {item["id"].rsplit("-", 1)[1]: item for item in entries}
        self.available = {}
        self.history = []

    def request(self, modes, requester, reason):
        returned = [self.entries[mode] for mode in modes]
        self.available.update((item["id"], item) for item in returned)
        self.history.append({
            "动作": "查询", "请求者": requester, "理由": reason, "返回": returned,
        })

    def text(self):
        return "\n".join(f"{item['id']}: {item['text']}" for item in self.available.values())


def complete_handoff(case, raw, available):
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    match = re.fullmatch(
        r"OBJECT:[ \t]*([^\n]+)\nEVIDENCE:[ \t]*([^\n]+)\nREASON:[ \t]*([^\n]+)",
        "\n".join(lines), re.IGNORECASE,
    )
    if not match:
        return {"校验": "退回", "原因": "未取得三项结构化交接字段", "候选写入": {}}
    obj, references, reason = (x.strip() for x in match.groups())
    citations = list(dict.fromkeys(part.strip() for part in references.split(",")))
    unknown = obj.casefold().rstrip(".") == "unknown"
    if (not obj or not reason or not set(citations) <= available.keys()
            or (not unknown and len(citations) != 2)):
        return {"校验": "退回", "原因": "引用不可回查或具体归属缺双图引用", "候选写入": {}}
    affected = descendants(f"{case}/观察", {
        f"{case}/观察": [f"{case}/归属"], f"{case}/归属": [f"{case}/交接"],
    })
    values = {
        f"{case}/归属": {"状态": "待确认" if unknown else "提出具体归属", "对象": None if unknown else obj},
        f"{case}/交接": {"理由": reason, "来源": [available[key] for key in citations]},
    }
    if unknown:
        del values[f"{case}/归属"]
    return {"校验": "格式与引用通过，待人工核对论证", "候选写入": {key: values[key] for key in affected if key in values}}


def review(case, draft, entries, method, invoke):
    store = EvidenceLookup(entries)
    history = store.history
    if method == FIXED:
        store.request(("IR", "RGB"), "固定复核", "按固定清单同时查两类观察")
        task = "Check the observations under the fixed checklist. Give a short review note."
    else:
        store.request(("IR",), "核验角色", "先查红外测点")
        task = (
            "Available unqueried record type: RGB, the visible-light observation. "
            "If the draft needs the visible-light observation to check the object, answer RGB. "
            "Otherwise answer STOP. Reply with one word."
        )
    context = f"Common draft: {draft}\n{RULE}"
    first = invoke(f"{context}\n{store.text()}\n{task}", BUDGET[0])
    history.append({"动作": "初审", "调用": first})
    if method == ROLE:
        decision = first["raw"].strip().rstrip(".").upper()
        if decision not in {"RGB", "STOP"}:
            history.append({"动作": "退回", "原因": "模型未返回有效查询动作"})
            return {"日志": history, "结果": {"校验": "退回", "候选写入": {}}}
        if decision == "RGB":
            history.append({"动作": "退回取证", "缺项": "可见光对应观察"})
            store.request(("RGB",), "取证角色", "响应核验角色的 RGB 请求")
    final = invoke(f"{context}\n{store.text()}\nPrior note or request: {first['raw']}\n{HANDOFF}", BUDGET[1])
    history.append({"动作": "交接", "调用": final})
    return {"日志": history, "结果": complete_handoff(case, final["raw"], store.available)}


def load_ollama():
    client = build_opener(ProxyHandler({}))

    def api(endpoint, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(
            f"http://127.0.0.1:11434/api/{endpoint}",
            data=data,
            headers={"Content-Type": "application/json"} if data else {},
        )
        try:
            with client.open(request, timeout=300) as response:
                return json.load(response)
        except HTTPError as exc:
            raise RuntimeError(f"Ollama {endpoint} 返回 {exc.code}：{exc.read().decode('utf-8', errors='replace')}") from exc
        except (URLError, TimeoutError) as exc:
            raise RuntimeError("无法连接本机 Ollama，或本地推理超时。请检查 Ollama 是否正在运行。") from exc

    entries = api("tags")["models"]
    item = next((entry for entry in entries if entry.get("name") == QWEN_MODEL), None)
    if item is None:
        raise ValueError(f"本机缺少模型，请先执行 ollama pull {QWEN_MODEL}")
    model_digest = item["digest"]
    if not model_digest.removeprefix("sha256:").startswith(QWEN_DIGEST_PREFIX):
        raise ValueError(f"本机 {QWEN_MODEL} 的摘要与预定版本不符：{model_digest}")
    options = {"temperature": 0, "seed": 42, "num_ctx": 2048, "num_gpu": 0, "num_thread": 2}

    def invoke(prompt, limit):
        start = perf_counter()
        response = api("chat", {
            "model": QWEN_MODEL, "messages": [{"role": "user", "content": prompt}],
            "stream": False, "options": {**options, "num_predict": limit},
        })
        if not response["done"]:
            raise RuntimeError("Ollama 未完成该次生成")
        return {"prompt": prompt, "raw": response["message"]["content"].strip(),
                "max_new_tokens": limit, "tokens": response["eval_count"],
                "seconds": round(perf_counter() - start, 3), "done_reason": response.get("done_reason")}

    return invoke, {
        "模型": QWEN_MODEL, "模型摘要": model_digest, "Ollama版本": api("version")["version"],
        "后端": "Ollama", "设备": "CPU", "生成设置": options,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="核对真实输入和原图出处，不运行模型")
    parser.add_argument("--backend", choices=("smolvlm", "ollama"), default="smolvlm")
    parser.add_argument("--cases", nargs="+", help="仅运行列出的点位，如 R04")
    parser.add_argument("--output", help="结果目录内的 JSON 文件名")
    args = parser.parse_args()
    verified = prepare()
    plan = read_json(PLAN)
    original = THERMAL_REVIEW / "配对运行记录.json"
    drafts = {row["point"]: row["draft"]["raw"] for row in read_json(original)["cases"]}
    requested = set(args.cases or verified)
    if missing := requested - verified.keys():
        parser.error(f"点位不在清单中：{', '.join(sorted(missing))}")
    cases = [case for case in plan["cases"] if case["id"] in requested]
    for case in cases:
        assert case["id"] in verified and drafts[case["id"]] == "Unknown."
        assert {row["id"] for row in case["observations"]} == {f"{case['id']}-IR", f"{case['id']}-RGB"}
    if args.check:
        for case in cases:
            store = EvidenceLookup(case["observations"])
            store.request(("IR",), "输入核查", "先读红外")
            assert list(store.available) == [f"{case['id']}-IR"]
            store.request(("RGB",), "输入核查", "检查补取可见光")
            assert list(store.available) == [f"{case['id']}-IR", f"{case['id']}-RGB"]
        print(f"已核对 {len(cases)} 个点位的真实草稿、双图出处和按模态分步读取。")
        return
    output = args.output or ("替代模型_Qwen_R04_R03.json" if args.backend == "ollama" else "闭环复核_R04_R03.json")
    name = Path(output)
    if name.name != output or name.suffix.lower() != ".json":
        parser.error("--output 请填 JSON 文件名")
    path = BATCH / "运行结果" / name
    if path.exists():
        parser.error(f"结果已存在：{path}")
    if args.backend == "ollama":
        invoke, metadata = load_ollama()
    else:
        torch, processor, model = load_local_model()

        def invoke(prompt, limit):
            return ask(torch, processor.tokenizer, model, prompt, limit)

        metadata = {"模型": MODEL, "版本": REVISION, "模型摘要": MODEL_SHA256, "设备": "CPU"}
    report = {**metadata,
              "调用上限": BUDGET, "证据清单": PLAN.relative_to(PROJECT).as_posix(), "清单摘要": digest(PLAN),
              "共同草稿来源": original.relative_to(PROJECT).as_posix(), "共同草稿摘要": digest(original),
              "请求点位": [case["id"] for case in cases], "完整运行": False, "点位": []}
    with path.open("x", encoding="utf-8"):
        pass
    write_json(path, report)
    for index, case in enumerate(cases):
        identifier = case["id"]
        order = (FIXED, ROLE) if index % 2 == 0 else (ROLE, FIXED)
        row = {"编号": identifier, "运行顺序": order, "流程": {}}
        report["点位"].append(row)
        for method in order:
            row["流程"][method] = review(identifier, drafts[identifier], case["observations"], method, invoke)
            write_json(path, report)
            print(f"{identifier} {method}：{row['流程'][method]['结果']['校验']}", flush=True)
    report["完整运行"] = True
    write_json(path, report)
    print(f"报告已保存：{path}", flush=True)


if __name__ == "__main__":
    main()
