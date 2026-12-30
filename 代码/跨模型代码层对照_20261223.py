# -*- coding: utf-8 -*-
"""跨模型复现代码层封存与对照分析（纯本地，不调用 API）。"""
import csv
import hashlib
import json
import math
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

ROOT = Path(r"E:\Industrial O&M")
EXP = ROOT / "实验/Q1候选普查_20261202"
GPT_STAGE = EXP / "跨模型运行_v03_20261223"
GPT_FINAL = GPT_STAGE / "运行结果_恢复01"
GPT_ORIG = GPT_STAGE / "运行结果"
DS_FINAL = EXP / "扩样主实验_v04_20261222/运行结果_恢复04"
OUT = EXP / "跨模型分析_20261223"
PREP = EXP / "扩展准备_20261221"
SUBSET = EXP / "跨模型准备_20261223/跨模型复现子集_40_20261223_冻结.json"
SUBSET_CSV = EXP / "跨模型准备_20261223/跨模型复现子集_40_20261223_冻结.csv"
PREREG = PREP / "扩样预登记_v0.3_20261222_冻结.json"
GPT_RUN_SCRIPT = ROOT / "代码/跨模型三条件运行器_20261223.py"
GPT_REC_SCRIPT = ROOT / "代码/跨模型三条件运行器_恢复01_20261223.py"

CASES = [f"N{i:03d}" for i in range(1, 41)]
CASE_SET = set(CASES)
CONDS = [
    ("C0_single_agent", "C0", "C0 Single-Role"),
    ("C1_sequential_mas", "C1", "C1 Sequential-MAS"),
    ("C2_proposed", "C2", "C2 Proposed"),
]
COND_CODE = {k: code for k, code, _ in CONDS}
COND_ORDER = ["C0_single_agent", "C1_sequential_mas", "C2_proposed"]
COND_SHORT = {"C0_single_agent": "C0", "C1_sequential_mas": "C1", "C2_proposed": "C2"}
MODEL_ORDER = ["deepseek", "gpt"]
MODEL_LABEL = {"deepseek": "DeepSeek-V4-Flash", "gpt": "GPT-6.1-Sol"}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def write_csv(path, rows, fieldnames=None):
    if not rows:
        raise ValueError("empty rows: " + str(path))
    fieldnames = fieldnames or list(rows[0].keys())
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


def pct(n, d):
    return round(100.0 * n / d, 1) if d else None


def call_group(call):
    p = (call.get("request_file") or "").replace("/", "\\")
    parts = p.split("\\")
    if "共享观察" in parts:
        i = parts.index("共享观察")
        case = parts[i + 1] if len(parts) > i + 1 else None
        return "shared", case
    if "条件运行" in parts:
        i = parts.index("条件运行")
        folder = parts[i + 1] if len(parts) > i + 1 else ""
        bits = folder.split("_")
        case = bits[0] if bits else None
        code = bits[1] if len(bits) > 1 else None
        return code, case
    return "other", None


def call_usage(call):
    u = call.get("usage") or {}
    return (int(u.get("prompt_tokens", 0) or 0),
            int(u.get("completion_tokens", 0) or 0),
            int(u.get("total_tokens", 0) or 0))


def failure_type(run):
    v = run.get("validation")
    if run.get("fatal"):
        return "传输/接口停止：其他"
    if v is None:
        s = str(run.get("stop_reason") or "").strip()
        for pref in ("当前条件停止，不重试: ", "当前条件停止，不重试："):
            if s.startswith(pref):
                s = s[len(pref):]
        parts = [p.strip() for p in s.split(";") if p.strip()]
        parts = list(dict.fromkeys(parts))
        return "流程/规则停止：" + "；".join(parts) if parts else "流程/规则停止：未记录原因"
    if v.get("structure_valid"):
        return "结构有效"
    issues = list(dict.fromkeys(v.get("hard_issues") or ["未记录硬错误"]))
    return "结构校验失败：" + "；".join(issues)


def coarse_failure(run):
    ft = failure_type(run)
    if ft == "结构有效":
        return "valid"
    if ft.startswith("结构校验失败"):
        return "structure_fail"
    return "process_stop"


def exact_mcnemar_p(b, c):
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(0, min(b, c) + 1)) / (2 ** n)
    return min(1.0, 2.0 * tail)


def subset_rows(runs):
    return [r for r in runs if r.get("case_id") in CASE_SET]


def aggregate_calls(calls):
    groups = {}
    for g in ["shared", "C0", "C1", "C2", "other"]:
        groups[g] = {"calls": 0, "ok": 0, "transport_error": 0, "usage_missing": 0,
                     "prompt": 0, "completion": 0, "total": 0}
    for c in calls:
        g, case = call_group(c)
        if g not in ("shared", "C0", "C1", "C2"):
            g = "other"
        if case not in CASE_SET:
            continue
        d = groups[g]
        d["calls"] += 1
        if c.get("category") == "ok":
            d["ok"] += 1
        elif c.get("category") == "transport_error":
            d["transport_error"] += 1
        if c.get("usage") is None:
            d["usage_missing"] += 1
        p, q, t = call_usage(c)
        d["prompt"] += p
        d["completion"] += q
        d["total"] += t
    return groups


def summarize_runs(rows):
    per_cond = {}
    for cond in COND_ORDER:
        rs = [r for r in rows if r["condition"] == cond]
        valid = sum(1 for r in rs if (r.get("validation") or {}).get("structure_valid"))
        fatal = sum(1 for r in rs if r.get("fatal"))
        calls_used = [int(r.get("calls_used") or 0) for r in rs]
        per_cond[cond] = {
            "slots": len(rs),
            "valid": valid,
            "invalid": len(rs) - valid,
            "valid_rate": pct(valid, len(rs)),
            "fatal": fatal,
            "calls_used_sum": sum(calls_used),
            "calls_used_mean": round(sum(calls_used) / len(rs), 2) if rs else None,
            "calls_used_distribution": dict(sorted(Counter(calls_used).items())),
        }
        if cond == "C2_proposed":
            reached = 0
            trace_ok = 0
            for r in rs:
                pre = r.get("pre_handoff_check") or {}
                if pre.get("passed") is True:
                    reached += 1
                v = r.get("validation") or {}
                if v.get("trace_consistent") is True:
                    trace_ok += 1
            per_cond[cond]["precheck_passed"] = reached
            per_cond[cond]["precheck_not_reached_or_failed"] = len(rs) - reached
            per_cond[cond]["trace_consistent_true"] = trace_ok
    failures = Counter()
    for r in rows:
        ft = failure_type(r)
        if ft != "结构有效":
            failures[(r["condition"], ft)] += 1
    return per_cond, failures


def main():
    if OUT.exists():
        raise FileExistsError("分析目录已存在，不覆盖: " + str(OUT))
    OUT.mkdir(parents=True)

    gpt = load_json(GPT_FINAL / "运行汇总.json")
    gpt_orig = load_json(GPT_ORIG / "运行汇总.json")
    ds = load_json(DS_FINAL / "运行汇总.json")
    subset = load_json(SUBSET)
    prereg = load_json(PREREG)

    # ---------- 1. 冻结校验 ----------
    gpt_runs = subset_rows(gpt["runs"])
    ds_runs = subset_rows(ds["runs"])
    gpt_shared = gpt["shared_observations"]
    ds_shared = ds["shared_observations"]

    checks = {}
    checks["summary_completed"] = gpt.get("script_completed") is True
    checks["summary_not_fatal"] = gpt.get("fatal") is False
    checks["shared_observations_n"] = len(gpt_shared)
    checks["shared_observations_ok"] = sum(1 for r in gpt_shared.values() if r.get("status") == "ok")
    checks["runs_n_subset"] = len(gpt_runs)
    checks["runs_n_all"] = len(gpt["runs"])
    checks["cases_n"] = len({r["case_id"] for r in gpt_runs})
    checks["conditions_n"] = {c: sum(1 for r in gpt_runs if r["condition"] == c) for c in COND_ORDER}
    slot_set = [(r["case_id"], r["condition"]) for r in gpt_runs]
    checks["missing_slots"] = len([(c, cond) for c in CASES for cond in COND_ORDER if (c, cond) not in set(slot_set)])
    checks["duplicate_slots"] = len(slot_set) - len(set(slot_set))
    checks["semantic_scores_all_null"] = all(r.get("semantic_score") is None for r in gpt_runs)
    checks["complete_handoff_pass_all_null"] = all(r.get("complete_handoff_pass") is None for r in gpt_runs)
    checks["scoring_flag_consistent"] = all(
        bool(r.get("final_used_for_scoring")) == bool((r.get("validation") or {}).get("structure_valid"))
        for r in gpt_runs
    )
    checks["returned_model_values"] = dict(Counter(
        c.get("returned_model") for c in gpt["calls"] if c.get("category") == "ok"
    ))
    checks["calls_categories"] = dict(Counter(c.get("category") for c in gpt["calls"]))
    checks["calls_total"] = len(gpt["calls"])
    checks["calls_usage_missing"] = sum(1 for c in gpt["calls"] if c.get("usage") is None)
    gpt_calls = aggregate_calls(gpt["calls"])
    checks["tokens"] = {
        "prompt_tokens": sum(v["prompt"] for v in gpt_calls.values()),
        "completion_tokens": sum(v["completion"] for v in gpt_calls.values()),
        "total_tokens": sum(v["total"] for v in gpt_calls.values()),
    }
    checks["original_round_fatal"] = gpt_orig.get("fatal") is True
    checks["original_round_completed"] = gpt_orig.get("script_completed") is True
    checks["recovery_log"] = gpt.get("recovery_log")
    checks["subset_entries_n"] = len(subset.get("entries", []))
    checks["subset_slots"] = [e.get("slot") for e in subset.get("entries", [])]

    # 目录清单与哈希
    manifest_csv = OUT / "运行结果_恢复01_文件清单_20261223.csv"
    manifest_rows = []
    total_bytes = 0
    for p in sorted(GPT_FINAL.rglob("*")):
        if p.is_file():
            rel = p.relative_to(GPT_FINAL).as_posix()
            size = p.stat().st_size
            total_bytes += size
            manifest_rows.append({"relative_path": rel, "bytes": size, "sha256": sha256(p)})
    write_csv(manifest_csv, manifest_rows, ["relative_path", "bytes", "sha256"])
    checks["directory_manifest"] = {
        "file": manifest_csv.name,
        "files": len(manifest_rows),
        "bytes": total_bytes,
        "sha256": sha256(manifest_csv),
    }
    checks["shared_dir_count"] = len([p for p in (GPT_FINAL / "共享观察").iterdir() if p.is_dir()])
    checks["condition_dir_count"] = len([p for p in (GPT_FINAL / "条件运行").iterdir() if p.is_dir()])
    checks["condition_summary_files"] = len(list((GPT_FINAL / "条件运行").glob("*/条件汇总.json")))
    checks["original_fatal_run"] = next(
        ({"case_id": r.get("case_id"), "condition": r.get("condition"),
          "stop_reason": r.get("stop_reason"), "fatal": r.get("fatal")}
         for r in gpt_orig.get("runs", []) if r.get("fatal")), None)
    fatal_calls = [c for c in gpt_orig.get("calls", []) if c.get("category") == "transport_error"]
    checks["original_transport_error_calls"] = len(fatal_calls)

    key_paths = [
        ("prereg_v0.3", PREREG),
        ("cross_model_subset_json", SUBSET),
        ("cross_model_subset_csv", SUBSET_CSV),
        ("stage_settings", GPT_STAGE / "事前设置.json"),
        ("stage_input_package", GPT_STAGE / "输入包_仅原图与规则.json"),
        ("original_run_summary", GPT_ORIG / "运行汇总.json"),
        ("original_fatal_request", GPT_ORIG / "条件运行/N014_C2_proposed/01_initial_review_请求.json"),
        ("original_fatal_response", GPT_ORIG / "条件运行/N014_C2_proposed/01_initial_review_原始响应.json"),
        ("original_fatal_result", GPT_ORIG / "条件运行/N014_C2_proposed/01_initial_review_结果.json"),
        ("original_fatal_condition_summary", GPT_ORIG / "条件运行/N014_C2_proposed/条件汇总.json"),
        ("final_run_summary", GPT_FINAL / "运行汇总.json"),
        ("final_recovery_settings", GPT_FINAL / "事前设置.json"),
        ("final_recovery_input_package", GPT_FINAL / "输入包_仅原图与规则.json"),
        ("gpt_runner", GPT_RUN_SCRIPT),
        ("gpt_recovery_runner", GPT_REC_SCRIPT),
        ("gpt_runner_snapshot", GPT_FINAL / "跨模型三条件运行器_20261223.py"),
        ("gpt_recovery_runner_snapshot", GPT_FINAL / "跨模型三条件运行器_恢复01_20261223.py"),
        ("original_run_log", GPT_STAGE / "运行日志.txt"),
        ("recovery_run_log", GPT_STAGE / "恢复01运行日志.txt"),
        ("recovery_error_log", GPT_STAGE / "恢复01运行错误日志.txt"),
    ]
    key_files = []
    for name, p in key_paths:
        if not p.exists():
            raise FileNotFoundError("冻结关键文件缺失: " + str(p))
        key_files.append({"name": name, "path": str(p), "relative_path": p.relative_to(ROOT).as_posix(),
                          "bytes": p.stat().st_size, "sha256": sha256(p)})

    freeze = {
        "freeze_id": "cross-model-gpt61-run-freeze-20261223",
        "frozen_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "gpt-6.1-sol 40点跨模型复现运行结果封存与完整性校验；纯本地操作，未调用API",
        "final_result_dir": str(GPT_FINAL),
        "original_failed_dir": str(GPT_ORIG),
        "key_files": key_files,
        "checks": checks,
        "result_summary_sha256": sha256(GPT_FINAL / "运行汇总.json"),
    }
    freeze_json = OUT / "跨模型运行冻结清单_20261223.json"
    write_text(freeze_json, json.dumps(freeze, ensure_ascii=False, indent=2) + "\n")

    # 冻结记录 markdown
    md = []
    md.append("# 跨模型复现运行冻结记录（2026-12-23）\n")
    md.append("本记录封存 `gpt-6.1-sol` 在 N001—N040 共 40 个冻结点位上的三条件复现运行结果，"
              "并核对原轮失败记录、恢复轮记录、输入与脚本摘要。封存操作只读，不调用 API。\n")
    md.append("## 最终状态\n")
    md.append(f"- 运行目录：`{GPT_FINAL}`")
    md.append(f"- 最终汇总：`{GPT_FINAL / '运行汇总.json'}`")
    md.append(f"- `script_completed={gpt.get('script_completed')}`，`fatal={gpt.get('fatal')}`")
    md.append(f"- 共享观察：{checks['shared_observations_ok']}/{checks['shared_observations_n']} 有效")
    md.append(f"- 条件槽位：{checks['runs_n_subset']}/120，点位 {checks['cases_n']}/40，"
              f"分布 C0/C1/C2 = {checks['conditions_n']['C0_single_agent']}/"
              f"{checks['conditions_n']['C1_sequential_mas']}/{checks['conditions_n']['C2_proposed']}")
    md.append(f"- 记录调用：{checks['calls_total']} 次（成功响应 {checks['calls_categories'].get('ok', 0)} 次；"
              f"传输失败 {checks['calls_categories'].get('transport_error', 0)} 次；"
              f"无 usage 记录 {checks['calls_usage_missing']} 次）")
    md.append(f"- 用量：prompt {checks['tokens']['prompt_tokens']:,}，completion {checks['tokens']['completion_tokens']:,}，"
              f"total {checks['tokens']['total_tokens']:,} tokens")
    md.append(f"- 语义评分与完整交接通过率：全部保持 `null`（`semantic_scores_all_null={checks['semantic_scores_all_null']}`，"
              f"`complete_handoff_pass_all_null={checks['complete_handoff_pass_all_null']}`）")
    md.append(f"- 失败槽位：无；缺失槽位 {checks['missing_slots']}，重复槽位 {checks['duplicate_slots']}")
    md.append(f"- `final_used_for_scoring` 与结构有效标记一致：{checks['scoring_flag_consistent']}")
    md.append(f"- 成功调用返回模型分布：`{json.dumps(checks['returned_model_values'], ensure_ascii=False)}`\n")
    md.append("## 原轮失败与恢复记录\n")
    md.append(f"- 原轮目录：`{GPT_ORIG}`")
    md.append(f"- 原轮汇总：`script_completed={gpt_orig.get('script_completed')}`，`fatal={gpt_orig.get('fatal')}`；"
              f"`transport_error` 调用 {len(fatal_calls)} 次")
    fr = checks.get("original_fatal_run") or {}
    md.append(f"- 原轮失败槽位：{fr.get('case_id')} `{fr.get('condition')}`，"
              f"原因：`{fr.get('stop_reason')}`")
    md.append("- 原轮失败文件与目录保持原位，未删除、未覆盖；恢复轮位于 `运行结果_恢复01`，"
              "复用原轮 40 个共享观察和 41 条非致命条件结果，仅从 N014 C2 继续。")
    rec_log = gpt.get("recovery_log") or []
    if rec_log:
        r0 = rec_log[0]
        md.append(f"- 恢复日志：prior_total_calls={r0.get('prior_total_calls')}，kept_runs={r0.get('kept_runs')}，"
                  f"dropped_fatal_runs={json.dumps(r0.get('dropped_fatal_runs'), ensure_ascii=False)}")
    md.append("")
    md.append("## 冻结关键文件（SHA-256）\n")
    md.append("| 文件 | 字节数 | SHA-256 |")
    md.append("|---|---:|---|")
    for kf in key_files:
        md.append(f"| `{kf['relative_path']}` | {kf['bytes']:,} | `{kf['sha256']}` |")
    md.append("")
    md.append(f"- `运行结果_恢复01` 全目录文件清单：{checks['directory_manifest']['files']} 个文件，"
              f"{checks['directory_manifest']['bytes']:,} 字节，清单文件 "
              f"`{manifest_csv.name}`，SHA-256 `{checks['directory_manifest']['sha256']}`。")
    md.append(f"- 冻结清单 JSON：`{freeze_json.name}`。")
    md.append("")
    md.append("## 边界\n")
    md.append("- 本记录只证明运行完成与代码层完整性，不构成语义评分结果，也不构成跨模型语义等价或优越结论。")
    md.append("- 所有语义字段保持 `null`，后续统计不得用结构有效替代完整交接通过。")
    write_text(OUT / "跨模型运行冻结记录_20261223.md", "\n".join(md))

    # ---------- 2. 代码层对照 ----------
    gpt_per_cond, gpt_failures = summarize_runs(gpt_runs)
    ds_per_cond, ds_failures = summarize_runs(ds_runs)
    ds_calls = aggregate_calls(ds["calls"])
    gpt_calls = aggregate_calls(gpt["calls"])
    ds_shared_ok = sum(1 for c in CASES if (ds_shared.get(c) or {}).get("status") == "ok")

    # 配对结构有效性
    gpt_map = {(r["case_id"], r["condition"]): r for r in gpt_runs}
    ds_map = {(r["case_id"], r["condition"]): r for r in ds_runs}
    paired = {}
    for cond in COND_ORDER:
        joint = Counter()
        for c in CASES:
            dv = bool((ds_map[(c, cond)].get("validation") or {}).get("structure_valid"))
            gv = bool((gpt_map[(c, cond)].get("validation") or {}).get("structure_valid"))
            joint[("DS" if dv else "X", "GPT" if gv else "X")] += 1
        both = joint[("DS", "GPT")]
        ds_only = joint[("DS", "X")]
        gpt_only = joint[("X", "GPT")]
        neither = joint[("X", "X")]
        ds_n = ds_per_cond[cond]["valid"]
        gpt_n = gpt_per_cond[cond]["valid"]
        paired[cond] = {
            "deepseek_valid": ds_n, "gpt_valid": gpt_n,
            "deepseek_rate": pct(ds_n, 40), "gpt_rate": pct(gpt_n, 40),
            "difference_pp": round(pct(gpt_n, 40) - pct(ds_n, 40), 1),
            "both_valid": both, "deepseek_only_valid": ds_only,
            "gpt_only_valid": gpt_only, "both_invalid": neither,
            "discordant_n": ds_only + gpt_only,
            "exact_mcnemar_p": exact_mcnemar_p(ds_only, gpt_only),
        }

    # 逐点位 CSV
    point_rows = []
    for c in CASES:
        row = {"case_id": c}
        for model_key, mp in (("DS", ds_map), ("GPT", gpt_map)):
            for cond in COND_ORDER:
                code = COND_SHORT[cond]
                r = mp[(c, cond)]
                valid = bool((r.get("validation") or {}).get("structure_valid"))
                row[f"{model_key}_{code}_valid"] = 1 if valid else 0
                row[f"{model_key}_{code}_failure"] = "" if valid else failure_type(r)
        point_rows.append(row)
    write_csv(OUT / "逐点位跨模型结构对照_20261223.csv", point_rows)

    # 失败清单 CSV
    failure_rows = []
    for model_key, rows in (("DeepSeek", ds_runs), ("GPT", gpt_runs)):
        for r in rows:
            ft = failure_type(r)
            if ft == "结构有效":
                continue
            v = r.get("validation") or {}
            failure_rows.append({
                "model": model_key,
                "case_id": r["case_id"],
                "condition": COND_SHORT[r["condition"]],
                "fatal": r.get("fatal"),
                "calls_used": r.get("calls_used"),
                "structure_valid": v.get("structure_valid"),
                "failure_type": ft,
                "coarse_failure": coarse_failure(r),
                "hard_issues": "；".join(v.get("hard_issues") or []),
                "stop_reason": r.get("stop_reason") or "",
            })
    write_csv(OUT / "跨模型失败清单_20261223.csv", failure_rows)

    # 调用与 token 明细 CSV + JSON
    call_rows = []
    for key, label, groups in (
        ("deepseek", MODEL_LABEL["deepseek"], ds_calls),
        ("gpt", MODEL_LABEL["gpt"], gpt_calls),
    ):
        for stage in ["shared", "C0", "C1", "C2"]:
            d = groups[stage]
            call_rows.append({"model": label, "stage": stage, "calls": d["calls"], "ok": d["ok"],
                              "transport_error": d["transport_error"], "usage_missing": d["usage_missing"],
                              "prompt_tokens": d["prompt"], "completion_tokens": d["completion"],
                              "total_tokens": d["total"]})
        d = {k: sum(groups[s][k] for s in ["shared", "C0", "C1", "C2"]) for k in
             ["calls", "ok", "transport_error", "usage_missing", "prompt", "completion", "total"]}
        call_rows.append({"model": label, "stage": "total", "calls": d["calls"], "ok": d["ok"],
                          "transport_error": d["transport_error"], "usage_missing": d["usage_missing"],
                          "prompt_tokens": d["prompt"], "completion_tokens": d["completion"],
                          "total_tokens": d["total"]})
    write_csv(OUT / "跨模型调用与token统计_20261223.csv", call_rows)

    # 数据 JSON
    data = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "同一批40点 N001—N040；DeepSeek取自主实验120点同点位子集；GPT为40点跨模型复现；仅代码层指标",
        "model_labels": MODEL_LABEL,
        "boundary": "语义评分与完整交接通过率保持null；不作语义优劣结论",
        "models": {
            "deepseek": {
                "requested_model": "deepseek-v4-flash",
                "expected_returned_model": "deepseek-v4-1-flash-261017",
                "shared_observations_ok": ds_shared_ok,
                "shared_observations_n": 40,
                "runs_n": len(ds_runs),
                "conditions": ds_per_cond,
                "calls_by_stage": ds_calls,
                "final_run_calls_used_total": sum(v["calls_used_sum"] for v in ds_per_cond.values()),
            },
            "gpt": {
                "requested_model": gpt.get("model_requested"),
                "expected_returned_model": gpt.get("expected_returned_model"),
                "shared_observations_ok": checks["shared_observations_ok"],
                "shared_observations_n": 40,
                "runs_n": len(gpt_runs),
                "conditions": gpt_per_cond,
                "calls_by_stage": gpt_calls,
                "final_run_calls_used_total": sum(v["calls_used_sum"] for v in gpt_per_cond.values()),
                "calls_total": checks["calls_total"],
                "calls_usage_missing": checks["calls_usage_missing"],
                "tokens": checks["tokens"],
            },
        },
        "paired_structure_comparison": paired,
        "failure_counts": {
            "deepseek": {f"{COND_SHORT[k]}::{k2}": v for (k, k2), v in sorted(ds_failures.items())},
            "gpt": {f"{COND_SHORT[k]}::{k2}": v for (k, k2), v in sorted(gpt_failures.items())},
        },
        "figure_data": {
            "conditions": [label for _, _, label in CONDS],
            "deepseek_valid": [ds_per_cond[c]["valid"] for c in COND_ORDER],
            "gpt_valid": [gpt_per_cond[c]["valid"] for c in COND_ORDER],
            "per_condition_n": 40,
            "deepseek_coarse": [{
                "valid": ds_per_cond[c]["valid"],
                "structure_fail": sum(1 for r in ds_runs if r["condition"] == c and coarse_failure(r) == "structure_fail"),
                "process_stop": sum(1 for r in ds_runs if r["condition"] == c and coarse_failure(r) == "process_stop"),
            } for c in COND_ORDER],
            "gpt_coarse": [{
                "valid": gpt_per_cond[c]["valid"],
                "structure_fail": sum(1 for r in gpt_runs if r["condition"] == c and coarse_failure(r) == "structure_fail"),
                "process_stop": sum(1 for r in gpt_runs if r["condition"] == c and coarse_failure(r) == "process_stop"),
            } for c in COND_ORDER],
            "calls_by_stage": {
                "stages": ["shared", "C0", "C1", "C2"],
                "deepseek": [ds_calls[s]["calls"] for s in ["shared", "C0", "C1", "C2"]],
                "gpt": [gpt_calls[s]["calls"] for s in ["shared", "C0", "C1", "C2"]],
            },
            "c2_calls_used_distribution": {
                "deepseek": ds_per_cond["C2_proposed"]["calls_used_distribution"],
                "gpt": gpt_per_cond["C2_proposed"]["calls_used_distribution"],
            },
            "tokens_by_stage": {
                "stages": ["shared", "C0", "C1", "C2"],
                "deepseek": [ds_calls[s]["total"] for s in ["shared", "C0", "C1", "C2"]],
                "gpt": [gpt_calls[s]["total"] for s in ["shared", "C0", "C1", "C2"]],
            },
        },
    }
    write_text(OUT / "跨模型代码层对照数据_20261223.json", json.dumps(data, ensure_ascii=False, indent=2) + "\n")

    # 对照 Markdown
    lines = []
    lines.append("# 跨模型代码层对照表（2026-12-23）\n")
    lines.append("对照范围：同一批 40 个冻结点位 N001—N040。DeepSeek 数据取自主实验 120 点中同点位子集；"
                 "GPT 为独立生成的 40 点跨模型复现。以下全部为代码层结构与流程检查；"
                 "所有语义评分和完整交接通过率保持 `null`，不作语义通过率或优劣结论。\n")
    lines.append("## 表 1 运行与用量概况\n")
    lines.append("| 项目 | DeepSeek-V4-Flash | GPT-6.1-Sol |")
    lines.append("|---|---:|---:|")
    lines.append(f"| 冻结点位 | 40 | 40 |")
    lines.append(f"| 共享观察有效 | {ds_shared_ok}/40 | {checks['shared_observations_ok']}/40 |")
    lines.append(f"| 条件槽位 | {len(ds_runs)}/120 | {len(gpt_runs)}/120 |")
    lines.append(f"| 累计记录调用（含早期失败尝试） | {sum(v['calls'] for v in ds_calls.values())} | {checks['calls_total']} |")
    lines.append(f"| 成功响应调用 | {sum(v['ok'] for v in ds_calls.values())} | {checks['calls_categories'].get('ok', 0)} |")
    lines.append(f"| 传输失败调用 | {sum(v['transport_error'] for v in ds_calls.values())} | {checks['calls_categories'].get('transport_error', 0)} |")
    lines.append(f"| 最终保留槽位 calls_used 合计 | {data['models']['deepseek']['final_run_calls_used_total']} | {data['models']['gpt']['final_run_calls_used_total']} |")
    lines.append(f"| prompt tokens | {sum(v['prompt'] for v in ds_calls.values()):,} | {checks['tokens']['prompt_tokens']:,} |")
    lines.append(f"| completion tokens | {sum(v['completion'] for v in ds_calls.values()):,} | {checks['tokens']['completion_tokens']:,} |")
    lines.append(f"| total tokens | {sum(v['total'] for v in ds_calls.values()):,} | {checks['tokens']['total_tokens']:,} |")
    lines.append("")
    lines.append("注：DeepSeek 的 40 点子集累计调用含原主实验早期恢复留下的 3 次传输失败与重试记录；"
                 "GPT 含原轮 1 次传输超时失败记录。最终保留槽位的 calls_used 只统计进入最终 120 条结果的成功调用。\n")
    lines.append("## 表 2 同点位结构有效率与配对对照\n")
    lines.append("| 条件 | DeepSeek 有效 n/N (%) | GPT 有效 n/N (%) | 差值 GPT−DS (pp) | 双有效 | 仅 DS 有效 | 仅 GPT 有效 | 双无效 | 精确 McNemar p（探索性） |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for cond in COND_ORDER:
        p = paired[cond]
        p_str = "<0.0001" if p["exact_mcnemar_p"] < 0.0001 else f"{p['exact_mcnemar_p']:.4f}"
        lines.append(f"| {COND_SHORT[cond]} | {p['deepseek_valid']}/40 ({p['deepseek_rate']:.1f}%) | "
                     f"{p['gpt_valid']}/40 ({p['gpt_rate']:.1f}%) | {p['difference_pp']:+.1f} | "
                     f"{p['both_valid']} | {p['deepseek_only_valid']} | {p['gpt_only_valid']} | {p['both_invalid']} | "
                     f"{p_str} |")
    lines.append("")
    lines.append("注：表中有效指 `validation.structure_valid=true`；分母固定为每条件 40 个槽位，结构或流程失败计入分母。"
                 "精确 McNemar 只用于描述同点位配对差异，未作为预注册确证性检验。\n")
    # 失败类型表
    lines.append("## 表 3 代码层失败与流程停止类型\n")
    lines.append("| 模型 | 条件 | 失败/停止类型 | 条数 |")
    lines.append("|---|---:|---|---:|")
    for model_key, fail_counter in (("deepseek", ds_failures), ("gpt", gpt_failures)):
        for cond in COND_ORDER:
            items = [(ft, n) for (cc, ft), n in fail_counter.items() if cc == cond]
            items.sort(key=lambda x: (-x[1], x[0]))
            for ft, n in items:
                lines.append(f"| {MODEL_LABEL[model_key]} | {COND_SHORT[cond]} | {ft} | {n} |")
    lines.append("")
    lines.append("注：C0/C1 的失败来自最终交接 JSON 的代码结构校验；C2 的失败为流程/规则检查在形成可评分交接前停止。"
                 "原始停止原因全部保留在 `跨模型失败清单_20261223.csv`。\n")
    # 流程轨迹表
    lines.append("## 表 4 C2 流程轨迹与调用分布\n")
    lines.append("| 模型 | 槽位 | 到达并通过交接前检查 | 未到达或停止 | trace_consistent=true | C2 calls_used 合计 | 平均 | calls_used 分布（实际取值） |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---|")
    for model_key, per in (("deepseek", ds_per_cond), ("gpt", gpt_per_cond)):
        c2 = per["C2_proposed"]
        dist = c2["calls_used_distribution"]
        dist_str = ", ".join(f"{k}次:{v}" for k, v in sorted(dist.items(), key=lambda kv: int(kv[0])))
        lines.append(f"| {MODEL_LABEL[model_key]} | 40 | {c2['precheck_passed']} | {c2['precheck_not_reached_or_failed']} | "
                     f"{c2['trace_consistent_true']} | {c2['calls_used_sum']} | {c2['calls_used_mean']:.2f} | {dist_str} |")
    lines.append("")
    lines.append("## 表 5 分阶段调用与 token\n")
    lines.append("| 模型 | 阶段 | 记录调用 | 成功响应 | 传输失败 | prompt tokens | completion tokens | total tokens |")
    lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
    for row in call_rows:
        if row["stage"] == "total":
            continue
        lines.append(f"| {row['model']} | {row['stage']} | {row['calls']} | {row['ok']} | {row['transport_error']} | "
                     f"{row['prompt_tokens']:,} | {row['completion_tokens']:,} | {row['total_tokens']:,} |")
    for row in call_rows:
        if row["stage"] == "total":
            lines.append(f"| {row['model']} | total | {row['calls']} | {row['ok']} | {row['transport_error']} | "
                         f"{row['prompt_tokens']:,} | {row['completion_tokens']:,} | {row['total_tokens']:,} |")
    lines.append("")
    lines.append("注：`shared` 为每点位 1 次共同视觉观察，不参与三条件效果比较；token 为调用响应中的 usage 汇总，"
                 "传输失败且无 usage 的调用不计 token、不补零。\n")
    lines.append("## 读取要点\n")
    c0p, c1p, c2p = paired["C0_single_agent"], paired["C1_sequential_mas"], paired["C2_proposed"]
    lines.append(f"- C0 的跨模型结构有效差距最大：DeepSeek {c0p['deepseek_valid']}/40，GPT {c0p['gpt_valid']}/40；"
                 f"GPT 主要失败类型为“缺少依据”（{gpt_failures.get(('C0_single_agent', '结构校验失败：缺少依据'), 0)} 条）。")
    lines.append(f"- C1 两模型结构有效率均为 {c1p['deepseek_valid']}/40 与 {c1p['gpt_valid']}/40。")
    lines.append(f"- C2 两模型结构有效率接近但失败来源不同：DeepSeek {c2p['deepseek_valid']}/40，GPT {c2p['gpt_valid']}/40；"
                 f"GPT 主要停在“结果包含未登记字段”（{gpt_failures.get(('C2_proposed', '流程/规则停止：结果包含未登记字段'), 0)} 条），"
                 f"DeepSeek 为多种任务/状态核验规则停止。")
    lines.append("- 以上均为代码层事实；不据此推断语义质量或整体协作效果。")
    write_text(OUT / "跨模型代码层对照表_20261223.md", "\n".join(lines))

    # ---------- 3. 图件 ----------
    plt.rcParams.update({
        "font.family": "sans-serif",
        "font.sans-serif": ["Microsoft YaHei", "Arial", "SimHei"],
        "axes.unicode_minus": False,
        "font.size": 9,
        "axes.titlesize": 10.5,
        "axes.titleweight": "bold",
        "axes.labelsize": 9,
        "xtick.labelsize": 8.5,
        "ytick.labelsize": 8.5,
        "legend.fontsize": 8,
        "figure.facecolor": "white",
        "axes.facecolor": "white",
        "savefig.facecolor": "white",
        "svg.fonttype": "none",
    })
    COL = {"deepseek": "#4E79A7", "gpt": "#F28E2B", "valid": "#59A14F",
           "structure_fail": "#F28E2B", "process_stop": "#E15759",
           "ink": "#222222", "muted": "#666666", "grid": "#DDDDDD"}

    def style_axes(ax, grid_axis="y"):
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color("#999999")
        ax.spines["bottom"].set_color("#999999")
        ax.tick_params(colors=COL["ink"], length=3, width=0.7)
        if grid_axis:
            ax.grid(axis=grid_axis, color=COL["grid"], linewidth=0.6, alpha=0.8, zorder=0)
            ax.set_axisbelow(True)

    def save_fig(fig, stem):
        fig.savefig(OUT / (stem + ".png"), dpi=600, bbox_inches="tight", facecolor="white")
        fig.savefig(OUT / (stem + ".svg"), bbox_inches="tight", facecolor="white")
        plt.close(fig)

    # Figure 1
    fig = plt.figure(figsize=(12.2, 4.3))
    gs = fig.add_gridspec(1, 2, width_ratios=[1.0, 1.35], wspace=0.34)
    ax1 = fig.add_subplot(gs[0, 0])
    cond_labels = ["C0 Single-Role", "C1 Sequential-MAS", "C2 Proposed"]
    x = list(range(3))
    w = 0.34
    ds_vals = [ds_per_cond[c]["valid"] / 40 * 100 for c in COND_ORDER]
    gpt_vals = [gpt_per_cond[c]["valid"] / 40 * 100 for c in COND_ORDER]
    b1 = ax1.bar([i - w / 2 for i in x], ds_vals, width=w, color=COL["deepseek"], label="DeepSeek-V4-Flash", zorder=3)
    b2 = ax1.bar([i + w / 2 for i in x], gpt_vals, width=w, color=COL["gpt"], label="GPT-6.1-Sol", zorder=3)
    for i, (dv, gv) in enumerate(zip(ds_per_cond, gpt_per_cond)):
        pass
    for i, c in enumerate(COND_ORDER):
        ax1.text(i - w / 2, ds_vals[i] + 1.8, f"{ds_per_cond[c]['valid']}/40", ha="center", va="bottom", fontsize=7.8, color=COL["ink"])
        ax1.text(i + w / 2, gpt_vals[i] + 1.8, f"{gpt_per_cond[c]['valid']}/40", ha="center", va="bottom", fontsize=7.8, color=COL["ink"])
    ax1.set_xticks(x)
    ax1.set_xticklabels(cond_labels, rotation=12, ha="right")
    ax1.set_ylim(0, 112)
    ax1.set_ylabel("结构有效率（%）")
    ax1.set_title("(a) 同 40 点位结构有效率", loc="left")
    ax1.legend(frameon=False, loc="upper left", ncol=2, handlelength=1.2, columnspacing=0.9)
    style_axes(ax1)
    ax2 = fig.add_subplot(gs[0, 1])
    row_labels = []
    seg_vals = []
    for cond, code in zip(COND_ORDER, ["C0", "C1", "C2"]):
        for model_key, per in (("deepseek", ds_per_cond), ("gpt", gpt_per_cond)):
            row_labels.append(f"{code} {MODEL_LABEL[model_key].split('-V4')[0].split('-6.1')[0]}")
            seg_vals.append((model_key, cond))
    # 逐行绘制横向堆叠
    y_positions = list(range(len(seg_vals)))[::-1]
    labels_short = []
    for model_key, cond in seg_vals:
        labels_short.append(f"{COND_SHORT[cond]} {'DeepSeek' if model_key == 'deepseek' else 'GPT'}")
    for y, (model_key, cond) in zip(y_positions, seg_vals):
        rows = ds_runs if model_key == "deepseek" else gpt_runs
        crs = [r for r in rows if r["condition"] == cond]
        nv = sum(1 for r in crs if coarse_failure(r) == "valid")
        ns = sum(1 for r in crs if coarse_failure(r) == "structure_fail")
        np_ = sum(1 for r in crs if coarse_failure(r) == "process_stop")
        left = 0
        for n, color, lab in ((nv, COL["valid"], "结构有效"), (ns, COL["structure_fail"], "结构校验失败"),
                              (np_, COL["process_stop"], "流程/规则停止")):
            if n <= 0:
                continue
            ax2.barh(y, n, left=left, height=0.62, color=color, edgecolor="white", linewidth=0.7, zorder=3)
            if n >= 2:
                ax2.text(left + n / 2, y, str(n), ha="center", va="center", fontsize=7.5,
                         color="white" if color != COL["structure_fail"] else COL["ink"], fontweight="bold")
            left += n
    ax2.set_yticks(y_positions)
    ax2.set_yticklabels(labels_short)
    ax2.set_xlim(0, 40)
    ax2.set_xlabel("槽位数（每条件 n=40）")
    ax2.set_title("(b) 槽位结果构成", loc="left")
    legend_handles = [Patch(facecolor=COL["valid"], label="结构有效"),
                      Patch(facecolor=COL["structure_fail"], label="结构校验失败"),
                      Patch(facecolor=COL["process_stop"], label="流程/规则停止")]
    ax2.legend(handles=legend_handles, frameon=False, loc="lower center", bbox_to_anchor=(0.5, -0.30),
               ncol=3, handlelength=1.2, columnspacing=1.2)
    style_axes(ax2, grid_axis="x")
    fig.text(0.01, -0.08, "注：同 40 点 N001—N040；分母均为每条件 40 个槽位；语义评分保持 null。",
             fontsize=7.5, color=COL["muted"])
    save_fig(fig, "fig_cross_model_structure_20261223")

    # Figure 2
    fig = plt.figure(figsize=(12.8, 4.2))
    gs = fig.add_gridspec(1, 3, width_ratios=[1.1, 1.1, 1.05], wspace=0.36)
    # (a) calls by stage
    ax = fig.add_subplot(gs[0, 0])
    stages = ["shared", "C0", "C1", "C2"]
    stage_labels = ["共享观察", "C0", "C1", "C2"]
    sv_ds = [ds_calls[s]["calls"] for s in stages]
    sv_gpt = [gpt_calls[s]["calls"] for s in stages]
    x = list(range(len(stages)))
    w = 0.36
    ax.bar([i - w / 2 for i in x], sv_ds, width=w, color=COL["deepseek"], label="DeepSeek", zorder=3)
    ax.bar([i + w / 2 for i in x], sv_gpt, width=w, color=COL["gpt"], label="GPT", zorder=3)
    for i in x:
        ax.text(i - w / 2, sv_ds[i] + 2, str(sv_ds[i]), ha="center", va="bottom", fontsize=7.5)
        ax.text(i + w / 2, sv_gpt[i] + 2, str(sv_gpt[i]), ha="center", va="bottom", fontsize=7.5)
    ax.set_xticks(x)
    ax.set_xticklabels(stage_labels)
    ax.set_ylim(0, max(sv_gpt + sv_ds) * 1.18)
    ax.set_ylabel("记录调用数")
    ax.set_title("(a) 分阶段记录调用", loc="left")
    ax.legend(frameon=False, loc="upper left", handlelength=1.2)
    style_axes(ax)
    # (b) C2 calls distribution
    ax = fig.add_subplot(gs[0, 1])
    keys = list(range(1, 7))
    ds_dist = ds_per_cond["C2_proposed"]["calls_used_distribution"]
    gpt_dist = gpt_per_cond["C2_proposed"]["calls_used_distribution"]
    dv = [ds_dist.get(k, ds_dist.get(str(k), 0)) for k in keys]
    gv = [gpt_dist.get(k, gpt_dist.get(str(k), 0)) for k in keys]
    x = list(range(len(keys)))
    w = 0.36
    ax.bar([i - w / 2 for i in x], dv, width=w, color=COL["deepseek"], label=f"DeepSeek (mean {ds_per_cond['C2_proposed']['calls_used_mean']:.2f})", zorder=3)
    ax.bar([i + w / 2 for i in x], gv, width=w, color=COL["gpt"], label=f"GPT (mean {gpt_per_cond['C2_proposed']['calls_used_mean']:.2f})", zorder=3)
    for i in x:
        if dv[i]:
            ax.text(i - w / 2, dv[i] + 0.4, str(dv[i]), ha="center", va="bottom", fontsize=7.2)
        if gv[i]:
            ax.text(i + w / 2, gv[i] + 0.4, str(gv[i]), ha="center", va="bottom", fontsize=7.2)
    ax.set_xticks(x)
    ax.set_xticklabels([str(k) for k in keys])
    ax.set_xlabel("每个 C2 槽位 calls_used")
    ax.set_ylabel("槽位数")
    ax.set_ylim(0, max(dv + gv + [1]) * 1.25)
    ax.set_title("(b) C2 最终槽位调用分布", loc="left")
    ax.legend(frameon=False, loc="upper left", fontsize=7.5)
    style_axes(ax)
    # (c) tokens by stage
    ax = fig.add_subplot(gs[0, 2])
    tk_ds = [ds_calls[s]["total"] / 1e6 for s in stages]
    tk_gpt = [gpt_calls[s]["total"] / 1e6 for s in stages]
    x = list(range(len(stages)))
    w = 0.36
    ax.bar([i - w / 2 for i in x], tk_ds, width=w, color=COL["deepseek"], label="DeepSeek", zorder=3)
    ax.bar([i + w / 2 for i in x], tk_gpt, width=w, color=COL["gpt"], label="GPT", zorder=3)
    for i in x:
        ax.text(i - w / 2, tk_ds[i] + 0.03, f"{tk_ds[i]:.2f}", ha="center", va="bottom", fontsize=7.2)
        ax.text(i + w / 2, tk_gpt[i] + 0.03, f"{tk_gpt[i]:.2f}", ha="center", va="bottom", fontsize=7.2)
    ax.set_xticks(x)
    ax.set_xticklabels(stage_labels)
    ax.set_ylabel("tokens（百万）")
    ax.set_ylim(0, max(tk_gpt + tk_ds) * 1.2)
    ax.set_title("(c) 分阶段 token 用量", loc="left")
    ax.legend(frameon=False, loc="upper left", handlelength=1.2)
    style_axes(ax)
    fig.text(0.01, -0.07, "注：调用数含早期失败尝试记录；token 仅汇总有 usage 的响应，缺失不补零；shared 不参与三条件效果比较。",
             fontsize=7.5, color=COL["muted"])
    save_fig(fig, "fig_cross_model_workload_20261223")

    print("OUT", OUT)
    print("freeze_ok", checks["summary_completed"], checks["shared_observations_ok"], checks["runs_n_subset"],
          checks["missing_slots"], checks["duplicate_slots"])
    print("calls", checks["calls_total"], checks["calls_categories"], checks["tokens"])
    print("paired", json.dumps(paired, ensure_ascii=False))
    print("ds_valid", [ds_per_cond[c]["valid"] for c in COND_ORDER],
          "gpt_valid", [gpt_per_cond[c]["valid"] for c in COND_ORDER])
    print("c2_dist_ds", ds_per_cond["C2_proposed"]["calls_used_distribution"],
          "c2_dist_gpt", gpt_per_cond["C2_proposed"]["calls_used_distribution"])
    print("files", len(list(OUT.iterdir())))


if __name__ == "__main__":
    main()