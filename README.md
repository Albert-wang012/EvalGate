# EvalGate

> **在 promptfoo 之上加一层「统计置信 + 成本归一化」门禁：219 行、单文件、零第三方依赖（仅 Python 标准库）。**
>
> *A 219-line, zero-dependency statistical & cost gate on top of promptfoo: Wilson lower-bound quality gating with same-metric baseline comparison, peak-price-normalized per-call cost diff, and prefix-cache collapse detection. Exit codes designed for CI.*

promptfoo 负责跑题和断言，EvalGate 负责回答一个它默认不回答的问题：**这次改动到底有没有「统计上可信」的质量回归和「口径干净」的成本回归？** 判定结果用退出码交给 CI。

## 为什么需要这一层

- **原始通过率会骗人**：n=60 的小样本，100% 通过率的单侧 95% Wilson 下界也只有 95.7%。EvalGate 用 `Wilson 下界 × n/(n+5)` 折算成保守分 `adj`，且基线保存同口径 `adj`，杜绝「拿折算分对比原始通过率」的口径错位假回归。
- **账单会骗人**：峰谷时段、前缀缓存命中率都会影响单次费用。EvalGate 始终按 `pricing.json` 重算（忽略 promptfoo 自带 cost），同时输出「实际时段费用」和「统一按高峰价归一化的元/次有效调用单价」，成本回归只看归一化单价上涨与缓存命中率骤降，不受跑测时段干扰。
- **错误行会污染统计**：provider 报错行单独剔除，错误占比超阈值（默认 10%）直接判「证据不足」，不下结论。

## Exit Code 协议

| exit | 含义 | CI 建议处理 |
|---|---|---|
| 0 | PASS（或首轮无基线，仅画像） | 通过 |
| 10 | 质量回归：`adj < 基线adj − tol`（默认 tol=0.05） | FAIL |
| 11 | 成本回归：归一化单价涨幅 > 25%，或缓存命中率绝对降幅 > 15pp | FAIL |
| 12 | 质量 + 成本双回归 | FAIL |
| 2 | 证据不足 / 数据错误（results 缺失、错误行超限等） | **BLOCKED**（中性，别标 FAIL） |

阈值均可调：`--tol`、`--cost-th`、`--cache-drop`、`--max-error`。

## 3 步快速开始

环境：Python 3.11+（仅标准库）、Node.js（npx 跑 promptfoo）。被测模型与 judge 走 OpenAI 兼容接口，配置见 `promptfooconfig.yaml`（当前为千问 AI 平台单 Key：DeepSeek-V4.1-Flash 被测 + Qwen3.8-Flash 异厂盲评，均关闭思考模式）。

```powershell
# ① 设置 API Key（仅当前窗口生效，不落盘）
$env:QIANWEN_API_KEY = "<你的 Key>"

# ② 首轮跑测并建立基线（20 题 × repeat 3 = 60 次调用）
.\run-d1.ps1 -UpdateBaseline

# ③ 日常门禁：改 prompt / 换模型后复跑，exit code 即结论
.\run-d1.ps1
# 想验证门禁真的能拦住回归？注入退化 prompt 打一遍：
.\run-d1.ps1 -Regressed
```

不用脚本也可以手动两步（跨平台）：

```bash
PROMPTFOO_DISABLE_TELEMETRY=1 PROMPTFOO_PASS_RATE_THRESHOLD=0 \
  npx promptfoo eval -c promptfooconfig.yaml --repeat 3 --no-cache -o results.json
python evalgate.py results.json --baseline baseline.json --pricing pricing.json -o report.md
# 首次建基线加 --update-baseline
```

注意：`--no-cache` 必开（promptfoo 磁盘缓存会污染翻转率与真实缓存统计）；`PROMPTFOO_PASS_RATE_THRESHOLD=0` 关掉 promptfoo 自带门禁，把判定权交给 EvalGate。

## GitHub Actions 接线示例

```yaml
name: eval-gate
on: [pull_request]
jobs:
  gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with: { node-version: 20 }
      - uses: actions/setup-python@v5
        with: { python-version: "3.11" }
      - name: Run promptfoo
        env:
          QIANWEN_API_KEY: ${{ secrets.QIANWEN_API_KEY }}
          PROMPTFOO_DISABLE_TELEMETRY: "1"
          PROMPTFOO_PASS_RATE_THRESHOLD: "0"
        run: npx --yes promptfoo eval -c promptfooconfig.yaml --repeat 3 --no-cache --max-concurrency 4 --no-progress-bar --no-table --no-share -o results.json
      - name: EvalGate
        run: |
          python evalgate.py results.json --baseline baseline.json --pricing pricing.json -o report.md
          code=$?
          cat report.md >> "$GITHUB_STEP_SUMMARY"
          if [ "$code" -eq 2 ]; then echo "::warning::BLOCKED - 证据不足"; exit 0; fi
          exit "$code"
```

（`baseline.json` 随仓库提交；results_*.json 已被 `.gitignore` 排除，完整问答明文不会进公开仓库。）

## 今日 4 轮实测对照（2026-12-29，20 题 × repeat 3，全部真实数据）

| 轮次 | 变更 | 通过率 | Wilson下界 | adj | 翻转题 | 缓存命中 | 输出tok | 实际费用(元) | 归一化元/次 | exit |
|---|---|---|---|---|---|---|---|---|---|---|
| 1️⃣ 15:54 | 死板 contains 断言 | 76.7% (46/60) | 66.7% | 61.5% | 2/20 | 90.6% | 15,405 | 0.0681 | 0.001136 | —（未建基线） |
| 2️⃣ 16:11 | regex 降噪 → 建基线 | 100% (60/60) | 95.7% | 88.3% | 0/20 | 97.4% | 15,609 | 0.0677 | 0.001128 | 0 |
| 3️⃣ 16:25 | 正常复跑 | 100% (60/60) | 95.7% | 88.3% | 0/20 | 97.4% | 15,856 | 0.0687 | 0.001144 (+1.4%) | **0 PASS** |
| 4️⃣ 16:50 | D6 注入退化 prompt | 85.0% (51/60) | 75.9% | 70.1% | 2/20 | 59.4% | 18,143 | 0.0752 | 0.001254 (+11.2%) | **12 双回归** |

第 4 轮把 627 字符的防幻觉 System Prompt 换成 127 字符的「鼓励编造」版：每次调用输入 token 从 394.4 降到 84.4（−78.6%），但前缀缓存命中率 97.4%→59.4%、输出 token +16.2%、归一化单价 +11.2%、通过率 −15pp——**prompt 变短 ≠ 变便宜**。成本门禁由「缓存命中率骤降 38pp（>15pp 阈值）」触发，单价涨幅 11.2% 本身未超 25% 阈值。

首轮 14 个失败行全部是 contains 误杀（llm-rubric 全通过）：模型答 `299 792 458`（千分位空格）匹配不上 `299792458`；合法拒答「未查到」匹配不上指定词「需核实」。换 regex（容忍千分位/空格 + 同义拒答备选）后 100% 通过。

### 踩过的 2 个 promptfoo v3 协议坑（已在 evalgate.py 中防御）

1. **`failureReason=1`（断言失败）也带 `error` 字段**，内容是断言失败消息，但 `stats.errors=0`。用 `if r.get("error")` 判 provider 错误会把有效失败行当错误剔除。正确口径：`failureReason==2` 才是 provider 错误（无该字段时才回退看 error）。
2. **顶层 `tokenUsage.cached` 恒为 0**，真实前缀缓存 token 藏在 `tokenUsage.completionDetails.cacheReadInputTokens`。只读顶层字段会把缓存命中率算成 0%，触发假成本回归。

## 诚实边界

- **样本小**：单模型、单 judge、20 题 × 3 = 60 次调用/轮；`n/(n+5)` 是样本充分度启发式折算，不是严格统计学定理；结论只覆盖这 20 类脱敏常识/防幻觉/边界题。
- **temperature=0 ≠ 完全确定**：第 1、4 轮各出现 2 道翻转题（同题 repeat 内 P/F 混杂），这正是需要 repeat + 翻转率画像的原因。
- **费用是按 `pricing.json` 的重算值**：当前平台全天统一价（峰谷 windows 留空，代码支持工作日多时段峰谷）；其中缓存命中价 0.2 元/百万 token 为占位值，待真实账单核对。judge 模型消耗未计价（default 档为 0 占位）。4 轮被测模型合计约 0.28 元。
- **JD 抽样（`JD抽样表_20条.md`）**：20 条真实可核验 JD 中 10 条命中评测要求（50%），最保守口径 33.3%；但为方便抽样、BOSS 直聘 7 条中 6 条已关闭、命中组公开薪资样本仅 2 条——薪资溢价无统计学结论。
- 报告与文章中的全部数字可在本目录 results/报告文件中复核（results 明文不入库，报告只含聚合指标）。

## 文件结构

```
.github/workflows/evalgate.yml  # GitHub Actions 示例（默认手动触发）
LICENSE                      # MIT 许可证
evalgate.py                  # 门禁本体（219 行，仅标准库）
pricing.json                 # 元/百万 token 计价表（含 default 占位档）
promptfooconfig.yaml         # 正常配置（regex + 异厂 llm-rubric 双层断言）
promptfooconfig.regressed.yaml / prompt-regressed.txt   # D6 注入回归用
prompt.txt / golden.csv      # 防幻觉约束 prompt + 20 题脱敏题库
run-d1.ps1                   # 一键跑测（-UpdateBaseline / -Regressed）
smoke_test.py                # 4 场景合成冒烟（exit 0/10/0/11）
baseline.json                # 基线（同口径 adj + 归一化单价 + 缓存命中率）
JD抽样表_20条.md             # 20 条岗位 JD 抽样与命中核验（真实链接）
```
