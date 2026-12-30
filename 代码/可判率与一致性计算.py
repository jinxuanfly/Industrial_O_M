# -*- coding: utf-8 -*-
"""可判率、标注一致性与分歧清单计算。

用途
----
读取 A、B 两份标注表，输出：
  1. 填写进度与列一致性核对；
  2. 归属可判率（S 组、E 组、全体分别报告）；
  3. 归属判定的两人一致性（Cohen's kappa，三值名义变量）；
  4. 需交第三人仲裁的分歧清单（归属、读数各一份）。

约束
----
- 只读原始标注表，不修改、不覆盖、不写回。
- 结果默认只打印，加 --out 才导出，且只写到指定新文件。
- 原先写死的判据见 `判据与评分细则_v1.1_草案.md` 第 7.2、7.6 与第 10.4 节：
  可判率 = (同一对象 + 不是同一对象) / 参与标注例数；
  主闸门分母为 E 组 30 例，S 组 20 例作预检；门槛 70%。

用法
----
    python 可判率与一致性计算.py                 # 读默认路径
    python 可判率与一致性计算.py --selftest      # 用合成数据自检
    python 可判率与一致性计算.py --out 结果.csv  # 另存结果
"""

import argparse
import csv
import io
import os
import sys
import zipfile
from collections import Counter

BASE = r"E:\Industrial O&M\实验\Q1候选普查_20261202\标注工作区"
DEFAULT_A_XLSX = os.path.join(BASE, "A", "标注表_50例_A.xlsx")
DEFAULT_A_ZIP = os.path.join(BASE, "A.zip")
DEFAULT_A_CSV = os.path.join(BASE, "A", "标注表_50例_A.csv")
DEFAULT_B_CSV = os.path.join(BASE, "B", "标注表_50例_B.csv")
DEFAULT_B_XLSX = os.path.join(BASE, "B", "标注表_50例_B.xlsx")

COL_ATTR = "归属判定_同一对象或不是或无法判定"
COL_FRAME = "帧区间_如F2到F4"
COL_GRID = "九宫格_左上到右下"
COL_READ = "读数_首帧十字显示值或不可读"
COL_WHO = "标注人"

ATTR_VALUES = ("同一对象", "不是同一对象", "无法判定")
UNJUDGEABLE = "无法判定"


def read_text(path):
    """按 BOM、严格 UTF-8、GBK 的顺序解码，失败即报错，不静默替换。"""
    raw = open(path, "rb").read()
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk")


def load_table(path=None, zip_path=None, member=None):
    """从 xlsx、普通 csv 或 zip 成员读入标注表，返回 (rows, source)。只读，不改源文件。"""
    if zip_path:
        with zipfile.ZipFile(zip_path) as z:
            txt = z.read(member).decode("utf-8-sig")
        source = "%s :: %s" % (zip_path, member)
        return list(csv.DictReader(io.StringIO(txt))), source

    if path.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(path, data_only=True)
        ws = wb[wb.sheetnames[0]]
        rows_raw = list(ws.iter_rows(values_only=True))
        if not rows_raw:
            return [], path
        hdr = [str(c).strip() if c is not None else "" for c in rows_raw[0]]
        rows = []
        for r in rows_raw[1:]:
            if not any(v is not None and str(v).strip() for v in r):
                continue
            rows.append({hdr[i]: ("" if i >= len(r) or r[i] is None else str(r[i]).strip())
                         for i in range(len(hdr))})
        return rows, "%s [%s]" % (path, wb.sheetnames[0])

    rows = list(csv.DictReader(io.StringIO(read_text(path))))
    return rows, path


def norm(v):
    return (v or "").strip()


def check_schema(rows, source, label):
    """列一致性与行数核对。"""
    print("[%s] 来源 %s" % (label, source))
    if not rows:
        print("  空表")
        return None
    cols = list(rows[0].keys())
    missing = [c for c in (COL_ATTR, COL_READ) if c not in cols]
    print("  行数 %d，列数 %d" % (len(rows), len(cols)))
    if missing:
        print("  缺列：%s" % "、".join(missing))
    return cols


def filled_stats(rows, label):
    n = len(rows)
    attr = sum(1 for r in rows if norm(r.get(COL_ATTR)))
    read = sum(1 for r in rows if norm(r.get(COL_READ)))
    who = sorted({norm(r.get(COL_WHO)) for r in rows if norm(r.get(COL_WHO))})
    print("[%s] 归属已填 %d/%d，读数已填 %d/%d，标注人 %s"
          % (label, attr, n, read, n, "、".join(who) if who else "未署"))
    return attr, read


def join_tables(rows_a, rows_b):
    """按 事件或试标 对齐，返回 [(key, usage, ra, rb)]，并报告对齐异常。"""
    key_a = {norm(r.get("事件或试标")): r for r in rows_a}
    key_b = {norm(r.get("事件或试标")): r for r in rows_b}
    only_a = sorted(set(key_a) - set(key_b))
    only_b = sorted(set(key_b) - set(key_a))
    if only_a:
        print("  仅在 A 出现：%s" % "、".join(only_a))
    if only_b:
        print("  仅在 B 出现：%s" % "、".join(only_b))
    pairs = []
    for k in sorted(set(key_a) & set(key_b)):
        usage = norm(key_a[k].get("用途")) or norm(key_b[k].get("用途"))
        pairs.append((k, usage, key_a[k], key_b[k]))
    return pairs, only_a, only_b


def judgeable_rate(pairs, usage_filter=None):
    """可判率 = (同一对象 + 不是同一对象) / 参与标注例数，两人都填且非空的例才计入。"""
    tot = judgeable = unjudge = 0
    for _k, usage, ra, rb in pairs:
        if usage_filter and usage_filter not in usage:
            continue
        va, vb = norm(ra.get(COL_ATTR)), norm(rb.get(COL_ATTR))
        if not va or not vb:
            continue
        tot += 1
        if va == UNJUDGEABLE or vb == UNJUDGEABLE:
            unjudge += 1
        else:
            judgeable += 1
    rate = (judgeable / tot) if tot else None
    return {"参与": tot, "可判": judgeable, "无法判定": unjudge, "可判率": rate}


def cohen_kappa(pairs, col):
    """三值名义变量的 Cohen's kappa，仅用两人都填的例。"""
    va, vb = [], []
    for _k, _u, ra, rb in pairs:
        a, b = norm(ra.get(col)), norm(rb.get(col))
        if a and b:
            va.append(a)
            vb.append(b)
    n = len(va)
    if n == 0:
        return None, 0
    po = sum(1 for a, b in zip(va, vb) if a == b) / n
    ca, cb = Counter(va), Counter(vb)
    pe = sum(ca[v] * cb[v] for v in set(ca) | set(cb)) / (n * n)
    # 一侧无变异时 kappa 无定义（分母为 0），不得报成 0.000，否则会被读成"完全不一致"
    degenerate = (1 - pe) < 1e-12 or len(set(va)) == 1 or len(set(vb)) == 1
    kappa = None if degenerate else (po - pe) / (1 - pe)
    return {"n": n, "一致率": po, "kappa": kappa}, n


def disagreements(pairs, col):
    out = []
    for k, usage, ra, rb in pairs:
        a, b = norm(ra.get(col)), norm(rb.get(col))
        if a and b and a != b:
            out.append((k, usage, a, b))
    return out


def single_rate(rows, usage_filter=None):
    """只有一人已填时的可判率预检。判定规则同 7.2，不涉及一致性。"""
    tot = judge = un = 0
    for r in rows:
        if usage_filter and usage_filter not in norm(r.get("用途")):
            continue
        v = norm(r.get(COL_ATTR))
        if not v:
            continue
        tot += 1
        if v == UNJUDGEABLE:
            un += 1
        else:
            judge += 1
    return {"参与": tot, "可判": judge, "无法判定": un,
            "可判率": (judge / tot) if tot else None}


def report_single(rows, label):
    print("\n=== 单人可判率预检（%s）===" % label)
    print("  注：仅一人已填，结果为预检，不能替代两人一致后的正式口径")
    for name, flt in (("E 组（主闸门）", "主实验"), ("S 组（预检）", "试标"), ("全体", None)):
        d = single_rate(rows, flt)
        rate = "—" if d["可判率"] is None else "%.1f%%" % (d["可判率"] * 100)
        print("  %-14s 参与 %2d  可判 %2d  无法判定 %2d  可判率 %s"
              % (name, d["参与"], d["可判"], d["无法判定"], rate))
        if d["可判率"] is not None and name.startswith("E"):
            print("     门槛 70%%：%s" % ("达标" if d["可判率"] >= 0.7 else "未达，2b 转描述性报告"))


def report(pairs):
    print("\n=== 可判率 ===")
    for name, flt in (("E 组（主闸门）", "主实验"), ("S 组（预检）", "试标"), ("全体", None)):
        d = judgeable_rate(pairs, flt)
        rate = "—" if d["可判率"] is None else "%.1f%%" % (d["可判率"] * 100)
        print("  %-14s 参与 %2d  可判 %2d  无法判定 %2d  可判率 %s"
              % (name, d["参与"], d["可判"], d["无法判定"], rate))
        if d["可判率"] is not None and name.startswith("E"):
            print("     门槛 70%%：%s" % ("达标" if d["可判率"] >= 0.7 else "未达，2b 转描述性报告"))

    print("\n=== 两人一致性 ===")
    for label, col in (("归属判定", COL_ATTR), ("读数", COL_READ)):
        s, n = cohen_kappa(pairs, col)
        if s is None:
            print("  %-6s 无可计算样本" % label)
        elif s["kappa"] is None:
            print("  %-6s n=%d  一致率 %.1f%%  kappa 不适用（一侧无变异）"
                  % (label, s["n"], s["一致率"] * 100))
        else:
            print("  %-6s n=%d  一致率 %.1f%%  kappa %.3f"
                  % (label, s["n"], s["一致率"] * 100, s["kappa"]))
    print("  说明：读数按逐字比对计一致率；读数为连续取值，kappa 只在归属三值上有意义")

    print("\n=== 待第三人仲裁 ===")
    for label, col in (("归属判定", COL_ATTR), ("读数", COL_READ)):
        d = disagreements(pairs, col)
        print("  %s 分歧 %d 例%s" % (label, len(d), "" if d else "（无）"))
        for k, usage, a, b in d:
            print("    %-6s %-8s A=%s  B=%s" % (k, usage, a, b))


def selftest():
    """合成一对表，验证 kappa 与可判率的算式。"""
    print("=== 自检：合成数据 ===")
    vals_a = ["同一对象"] * 10 + ["不是同一对象"] * 6 + ["无法判定"] * 4 + ["同一对象"] * 10
    vals_b = ["同一对象"] * 9 + ["不是同一对象"] * 1 + ["不是同一对象"] * 6 \
             + ["无法判定"] * 2 + ["同一对象"] * 2 + ["不是同一对象"] * 10
    rows_a, rows_b = [], []
    for i in range(30):
        usage = "试标_可判率" if i < 20 else "主实验参考"
        rows_a.append({"事件或试标": "X%02d" % (i + 1), "用途": usage,
                       COL_ATTR: vals_a[i], COL_READ: "18.9"})
        rows_b.append({"事件或试标": "X%02d" % (i + 1), "用途": usage,
                       COL_ATTR: vals_b[i], COL_READ: "18.9" if i % 7 else "19.0"})
    pairs, _, _ = join_tables(rows_a, rows_b)
    report(pairs)
    d = judgeable_rate(pairs, "试标")
    expect = (sum(1 for i in range(20) if vals_a[i] != UNJUDGEABLE and vals_b[i] != UNJUDGEABLE)) / 20
    ok = abs(d["可判率"] - expect) < 1e-9
    print("\n自检可判率：算得 %.6f，期望 %.6f，%s" % (d["可判率"], expect, "通过" if ok else "不通过"))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true", help="用合成数据自检")
    ap.add_argument("--a", default=None, help="A 表路径（.csv）")
    ap.add_argument("--zip", default=DEFAULT_A_ZIP, help="A 表所在 zip")
    ap.add_argument("--member", default="A/标注表_50例_A.csv", help="zip 内成员名")
    ap.add_argument("--b", default=None, help="B 表路径（缺省自动找 B 目录的 xlsx，其次 csv）")
    ap.add_argument("--out", default=None, help="结果另存路径（默认不写）")
    args = ap.parse_args()

    if args.selftest:
        return selftest()

    # 读 A：显式 csv / xlsx 优先，其次 zip 成员，最后目录内 csv
    try:
        if args.a and os.path.exists(args.a):
            rows_a, src_a = load_table(path=args.a)
        elif os.path.exists(DEFAULT_A_XLSX):
            rows_a, src_a = load_table(path=DEFAULT_A_XLSX)
        elif os.path.exists(args.zip):
            rows_a, src_a = load_table(zip_path=args.zip, member=args.member)
        elif os.path.exists(DEFAULT_A_CSV):
            rows_a, src_a = load_table(path=DEFAULT_A_CSV)
        else:
            print("找不到 A 表：%s / %s / %s" % (DEFAULT_A_XLSX, args.zip, DEFAULT_A_CSV))
            return 2
    except Exception as e:
        print("读 A 表失败：%s" % e)
        return 2

    try:
        b_path = args.b if args.b else (DEFAULT_B_XLSX if os.path.exists(DEFAULT_B_XLSX) else DEFAULT_B_CSV)
        rows_b, src_b = load_table(path=b_path)
    except Exception as e:
        print("读 B 表失败：%s" % e)
        return 2

    cols_a = check_schema(rows_a, src_a, "A")
    cols_b = check_schema(rows_b, src_b, "B")
    if cols_a and cols_b and cols_a != cols_b:
        print("  警告：两表列名不一致")

    fa, _ = filled_stats(rows_a, "A")
    fb, _ = filled_stats(rows_b, "B")
    if fa == 0 and fb == 0:
        print("\n两份表均未填写，可判率与一致性暂无可计算样本。")
        print("表回填后重跑本脚本即可，不需要改参数。")
        return 0
    if fa == 0 or fb == 0:
        print("\n只有一份表已填，暂不做两人一致性与分歧统计。")
        report_single(rows_a if fa else rows_b, "A" if fa else "B")
        print("\n另一份表回填后重跑，即可出正式可判率与 kappa。")
        return 0

    pairs, only_a, only_b = join_tables(rows_a, rows_b)
    print("\n可配对 %d 例，仅在 A %d 例，仅在 B %d 例"
          % (len(pairs), len(only_a), len(only_b)))
    report(pairs)

    if args.out:
        with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["事件", "用途", "归属_A", "归属_B", "读数_A", "读数_B", "是否分歧"])
            for k, usage, ra, rb in pairs:
                va, vb = norm(ra.get(COL_ATTR)), norm(rb.get(COL_ATTR))
                w.writerow([k, usage, va, vb, norm(ra.get(COL_READ)),
                            norm(rb.get(COL_READ)), "是" if va != vb else "否"])
        print("\n已另存 %s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
