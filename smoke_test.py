#!/usr/bin/env python3
"""smoke_test.py — 用合成样例对 evalgate.py 做 4 组冒烟验证（零第三方依赖）"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GATE = os.path.join(HERE, "evalgate.py")
PRICING = os.path.join(HERE, "pricing.json")
SMK = os.path.join(HERE, "_smoke")
os.makedirs(SMK, exist_ok=True)

PEAK = "2026-12-29T10:00:00+08:00"   # 周二 10:00 高峰（工作日内 09:00-12:00）
OFF = "2026-12-26T10:00:00+08:00"    # 周六 全天空闲


def row(qid, ok, tin, tout, tcache):
    return {
        "provider": {"id": "openai:chat:deepseek-chat", "label": "deepseek-main"},
        "testCase": {"description": f"Q{qid}"},
        "vars": {"question": f"问题{qid}"},
        "success": bool(ok),
        "tokenUsage": {"prompt": tin, "completion": tout, "cached": tcache},
    }


def results(ok_list, ts, tin, tout, tcache):
    rows = [row(i % 20, ok_list[i], tin, tout, tcache) for i in range(60)]
    return {"results": {"results": rows, "timestamp": ts}}


def wj(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def oklist(pass_count):
    return [True] * pass_count + [False] * (60 - pass_count)


def gate(args):
    return subprocess.run([sys.executable, GATE] + args, cwd=HERE,
                          capture_output=True, text=True)


def scenario(name, base_obj, cur_obj, expected):
    base_r = os.path.join(SMK, name + ".baseline.results.json")
    base_b = os.path.join(SMK, name + ".baseline.json")
    cur_r = os.path.join(SMK, name + ".cur.results.json")
    wj(base_r, base_obj)
    gate([base_r, "--baseline", base_b, "--pricing", PRICING,
          "--update-baseline", "-o", os.path.join(SMK, name + ".baseline.md")])
    wj(cur_r, cur_obj)
    p = gate([cur_r, "--baseline", base_b, "--pricing", PRICING,
              "-o", os.path.join(SMK, name + ".md")])
    flag = "✅" if p.returncode == expected else "❌"
    print(f"{name:24s} expect=exit {expected}  got=exit {p.returncode}  {flag}")
    if p.returncode != expected:
        print("  STDOUT:", p.stdout.strip())
        print("  STDERR:", p.stderr.strip())
    return p.returncode == expected


def main():
    base_93 = results(oklist(56), PEAK, 1000, 100, 500)
    cur_100 = results(oklist(60), PEAK, 1000, 100, 500)
    cur_83 = results(oklist(50), PEAK, 1000, 100, 500)

    base_off = results(oklist(60), OFF, 1000, 100, 500)
    cur_peak = results(oklist(60), PEAK, 1000, 100, 500)

    base_hi_cache = results(oklist(60), PEAK, 10000, 2000, 8000)
    cur_lo_cache = results(oklist(60), PEAK, 10000, 2000, 1000)

    all_ok = True
    all_ok &= scenario("S1_100pct_PASS", base_93, cur_100, 0)
    all_ok &= scenario("S2_true_regression", base_93, cur_83, 10)
    all_ok &= scenario("S3_time_slot_PASS", base_off, cur_peak, 0)
    all_ok &= scenario("S4_cache_drop_exit11", base_hi_cache, cur_lo_cache, 11)

    print("\n整体结果:", "全部通过 ✅" if all_ok else "存在失败 ❌")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
