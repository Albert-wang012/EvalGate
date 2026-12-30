#!/usr/bin/env python3
"""evalgate.py — promptfoo results.json 统计置信门禁 + 峰谷成本 diff（单文件，仅标准库）
用法: python evalgate.py results.json --baseline baseline.json --pricing pricing.json -o report.md
      python evalgate.py results.json --baseline baseline.json --update-baseline
退出码: 0=PASS 10=质量回归 11=成本回归 12=双回归 2=证据不足/数据错误
"""
import argparse
import json
import math
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone

Z = 1.6449
CN = timezone(timedelta(hours=8))
MTOK = 1_000_000  # pricing.json 单位：元/百万 token

def wilson_lower(k, n, z=Z):
    if n == 0:
        return 0.0
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - r) / d)

def pct(x):
    return f"{100 * x:.1f}%"

def parse_ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).astimezone(CN)
    except Exception:
        return datetime.now(CN)

def to_min(s):
    h, m = str(s).split(":")
    return int(h) * 60 + int(m)

def in_window(hm, start, end):
    a, b = to_min(start), to_min(end)
    return a <= hm < b if a <= b else (hm >= a or hm < b)

def is_peak(ts, entry):
    if ts.weekday() >= 5:  # 周六=5/周日=6，周末全天空闲
        return False
    peak = (entry or {}).get("peak") or {}
    hm = ts.hour * 60 + ts.minute
    return any(in_window(hm, w.get("start", "0:00"), w.get("end", "0:00")) for w in peak.get("windows") or [])

def peak_rate(pricing, label):
    e = pricing.get(label) or pricing.get("default") or {}
    return e.get("peak") or e.get("off") or {}

def actual_rate(pricing, label, ts):
    e = pricing.get(label) or pricing.get("default") or {}
    return (e.get("peak") if is_peak(ts, e) else e.get("off") or e.get("peak")) or {}

def tok_cost(rt, tin, tcache, tout):
    return (tcache * rt.get("in_hit", 0) + max(0, tin - tcache) * rt.get("in_miss", 0)
            + tout * rt.get("out", 0)) / MTOK

def collect(data, pricing):
    obj = data.get("results", data)
    rows = obj.get("results") or []
    ts = parse_ts(obj.get("timestamp"))
    cases, n_err = {}, 0
    for r in rows:
        fr = r.get("failureReason")
        if (fr == 2) if fr is not None else bool(r.get("error")):
            n_err += 1
            continue
        prov = r.get("provider")
        label = (prov.get("label") or prov.get("id")) if isinstance(prov, dict) else str(prov or "unknown")
        tc = r.get("testCase") or {}
        desc = tc.get("description") or json.dumps(r.get("vars") or {}, ensure_ascii=False, sort_keys=True)[:60]
        c = cases.setdefault((label, desc), dict(prov=label, desc=desc, seq=[], n=0, k=0,
                                                 cost_act=0.0, cost_norm=0.0, tin=0, tcache=0, tout=0))
        ok = bool(r.get("success"))
        c["seq"].append("P" if ok else "F")
        c["n"] += 1
        c["k"] += ok
        u = r.get("tokenUsage") or {}
        tin = u.get("prompt", 0) or 0
        tout = u.get("completion", 0) or 0
        cd = u.get("completionDetails") or {}
        tcache = (u.get("cached") or 0) or (cd.get("cacheReadInputTokens") or 0)
        c["tin"] += tin
        c["tcache"] += tcache
        c["tout"] += tout
        # 始终按 pricing.json 重算：实际时段费用 + 统一高峰价归一化费用，忽略 promptfoo 自带 cost
        c["cost_norm"] += tok_cost(peak_rate(pricing, label), tin, tcache, tout)
        c["cost_act"] += tok_cost(actual_rate(pricing, label, ts), tin, tcache, tout)
    return cases, len(rows), n_err

def main():
    ap = argparse.ArgumentParser(description="EvalGate: statistical + cost gate over promptfoo results.json")
    ap.add_argument("results")
    ap.add_argument("--baseline", default="baseline.json")
    ap.add_argument("--pricing", default="pricing.json")
    ap.add_argument("-o", "--report", default="evalgate-report.md")
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--tol", type=float, default=0.05, help="通过率下界允许的基线落差(同口径 adj)")
    ap.add_argument("--cost-th", type=float, default=0.25, help="归一化元/次调用单价回归阈值")
    ap.add_argument("--cache-drop", type=float, default=0.15, help="缓存命中率骤降阈值(绝对值)")
    ap.add_argument("--max-error", type=float, default=0.10, help="error行占比上限")
    a = ap.parse_args()

    # 1) results.json 独立读取：不存在是硬错误，直接 exit 2
    try:
        data = json.load(open(a.results, encoding="utf-8"))
    except FileNotFoundError:
        print(f"[evalgate] 找不到结果文件: {a.results}", file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(f"[evalgate] 结果文件解析失败: {e}", file=sys.stderr)
        sys.exit(2)

    # 2) baseline.json 独立读取：不存在视为首轮无基线
    base = {}
    try:
        base = json.load(open(a.baseline, encoding="utf-8"))
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"[evalgate] 基线文件读取失败: {e}", file=sys.stderr)
        sys.exit(2)

    # 3) pricing.json 独立读取
    try:
        pricing = json.load(open(a.pricing, encoding="utf-8"))
    except FileNotFoundError:
        pricing = {}
        print("[evalgate] 警告: 未找到 pricing.json，成本层按 0 计", file=sys.stderr)
    except Exception as e:
        print(f"[evalgate] pricing.json 解析失败: {e}", file=sys.stderr)
        sys.exit(2)

    had_base = bool(base)
    cases, n_rows, n_err = collect(data, pricing)
    if not n_rows or n_err / max(n_rows, 1) > a.max_error:
        print(f"[evalgate] BLOCKED: {n_err}/{n_rows} 行为 provider 错误，证据不足，不下结论", file=sys.stderr)
        sys.exit(2)

    provs = defaultdict(lambda: dict(n=0, k=0, cost_act=0.0, cost_norm=0.0, tin=0, tcache=0, tout=0, flips=0, ncase=0))
    for c in cases.values():
        p = provs[c["prov"]]
        for f in ("n", "k", "cost_act", "cost_norm", "tin", "tcache", "tout"):
            p[f] += c[f]
        p["ncase"] += 1
        p["flips"] += ("P" in c["seq"] and "F" in c["seq"])

    stats, q_reg, c_reg = {}, False, False
    for label, p in provs.items():
        rate = p["k"] / p["n"]
        wl = wilson_lower(p["k"], p["n"])
        adj = wl * p["n"] / (p["n"] + 5)             # n/(n+5) 样本充分度折算
        unit = p["cost_norm"] / max(p["n"], 1)      # 归一化：统一高峰价，元/次有效调用
        chr_ = p["tcache"] / max(p["tin"], 1)        # 缓存命中率
        b = base.get(label, {})
        # 同口径对比：基线保存 adj，不再拿 adj 去对比原始 rate
        q = had_base and bool(b) and adj < b.get("adj", 1) - a.tol
        dunit = (unit - b["unit"]) / b["unit"] if b.get("unit") else None
        dcache = chr_ - b["chr"] if "chr" in b else None
        # 成本回归只看「归一化元/次调用单价」上涨与「缓存命中率」骤降，不再以 tout 作分母
        cr = (dunit is not None and dunit > a.cost_th) or (dcache is not None and dcache < -a.cache_drop)
        q_reg |= q
        c_reg |= cr
        stats[label] = dict(p, rate=rate, wl=wl, adj=adj, unit=unit, chr=chr_, base=b,
                            dunit=dunit, dcache=dcache, q=q, cr=cr)

    code = 12 if q_reg and c_reg else 10 if q_reg else 11 if c_reg else 0
    verdict = {0: "PASS ✅", 10: "质量回归 ❌", 11: "成本回归 ❌", 12: "质量+成本双回归 ❌"}[code]
    if not had_base:
        verdict += "（首轮无基线，仅建立画像，不做回归判定）"

    flaky = sorted([c for c in cases.values() if "P" in c["seq"] and "F" in c["seq"]],
                   key=lambda c: -c["seq"].count("F"))
    L = ["# EvalGate 门禁报告",
         f"- 结论：**{verdict}**（exit {code}）",
         f"- 样本：{n_rows - n_err} 有效行 / {n_err} 错误行剔除 / {len(cases)} 题 / 置信口径：单侧95% Wilson × n/(n+5)", ""]
    if not had_base:
        L += ["> 无基线：本次只画像。跑 `--update-baseline` 建立基线后，下次运行才做回归判定。", ""]
    L += ["## 分 Provider 判定", "",
          "| provider | 通过率 | Wilson下界 | 折算adj | 基线adj | 翻转题 | 实际费用(元) | 归一化元/次调用 | 基线元/次调用 | 成本Δ | 缓存命中 | 判定 |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for label, s in stats.items():
        b = s["base"]
        j = ("质量❌ " if s["q"] else "") + ("成本❌" if s["cr"] else "") or "OK"
        L.append(f"| {label} | {pct(s['rate'])} | {pct(s['wl'])} | {pct(s['adj'])} | "
                 f"{pct(b['adj']) if 'adj' in b else '—'} | {s['flips']}/{s['ncase']} | "
                 f"{s['cost_act']:.4f} | {s['unit']:.4f} | {b.get('unit', '—')} | "
                 f"{('%+.1f%%' % (100 * s['dunit'])) if s['dunit'] is not None else '—'} | "
                 f"{pct(s['chr'])} | {j} |")
    L += ["", f"## 翻转题（同题 repeat 内 P/F 混杂，共 {len(flaky)} 题，前 10）", ""]
    if flaky:
        L += ["| provider | 题目 | 重复序列 | 单题通过率 |", "|---|---|---|---|"]
        L += [f"| {c['prov']} | {c['desc'][:40]} | {''.join(c['seq'])} | {c['k']}/{c['n']} |" for c in flaky[:10]]
    else:
        L.append("本轮无翻转题。")
    fails = [c for c in cases.values() if c["k"] == 0]
    L += ["", f"## 稳定失败题（repeat 全 F，共 {len(fails)} 题）", ""]
    L += [f"- {c['prov']} / {c['desc'][:60]}" for c in fails[:10]] or ["无。"]
    L += ["", "---", "exit 协议：0=PASS；10=质量回归；11=成本回归；12=双回归；2=证据不足/数据错误（CI 应标 BLOCKED 而非 FAIL）"]
    with open(a.report, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")

    if a.update_baseline:
        nb = {label: dict(rate=round(s["rate"], 6), adj=round(s["adj"], 6), n=s["n"],
                          unit=round(s["unit"], 6), chr=round(s["chr"], 4),
                          flip_rate=round(s["flips"] / max(s["ncase"], 1), 4),
                          updated=datetime.now(CN).isoformat(timespec="seconds"))
              for label, s in stats.items()}
        with open(a.baseline, "w", encoding="utf-8") as f:
            json.dump(nb, f, ensure_ascii=False, indent=2)

    print(f"[evalgate] {verdict} | 报告: {a.report} | exit {code}")
    sys.exit(code)

if __name__ == "__main__":
    main()
