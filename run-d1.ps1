# run-d1.ps1 — EvalGate D1/D6 一键跑测
# 用法：先设置密钥环境变量，再执行 .\run-d1.ps1（-UpdateBaseline 更新基线；-Regressed 跑 D6 注入回归测试）
param([switch]$UpdateBaseline, [switch]$Regressed)
$root = $PSScriptRoot
Set-Location $root

if ($Regressed -and $UpdateBaseline) {
    Write-Host "[run-d1] 参数冲突：-Regressed 不能与 -UpdateBaseline 同时使用（防止把退化结果写入基线）" -ForegroundColor Red
    exit 1
}

# 1) 密钥检查（只判断是否存在，绝不回显密钥）
if ([string]::IsNullOrWhiteSpace($env:QIANWEN_API_KEY)) {
    Write-Host "[run-d1] 缺少环境变量：QIANWEN_API_KEY" -ForegroundColor Red
    Write-Host ""
    Write-Host "请先在当前 PowerShell 窗口临时设置（仅本窗口生效，密钥不会写入文件）："
    Write-Host '  $env:QIANWEN_API_KEY = "<在千问AI平台复制的 sk- 开头的 API Key>"'
    Write-Host ""
    Write-Host "设置完成后重新运行： .\run-d1.ps1"
    exit 1
}

# 2) 关遥测 + 关 promptfoo 自带门禁（判定权交给 evalgate）
$env:PROMPTFOO_DISABLE_TELEMETRY  = "1"
$env:PROMPTFOO_PASS_RATE_THRESHOLD = "0"

# 3) 前置文件检查
$configFile = if ($Regressed) { "promptfooconfig.regressed.yaml" } else { "promptfooconfig.yaml" }
$promptFile = if ($Regressed) { "prompt-regressed.txt" } else { "prompt.txt" }
foreach ($f in @($configFile, $promptFile, "golden.csv", "pricing.json", "evalgate.py")) {
    if (-not (Test-Path (Join-Path $root $f))) {
        Write-Host "[run-d1] 缺少文件：$f" -ForegroundColor Red
        exit 1
    }
}

# 4) 跑 promptfoo（D2 建议锁版本：把下面改成 "promptfoo@0.x.y"）
$PROMPTFOO_PKG = "promptfoo"
$ts = Get-Date -Format "yyyyMMdd_HHmm"
$outName = if ($Regressed) { "results_regressed_$ts.json" } else { "results_$ts.json" }
$out = Join-Path $root $outName

$modeTag = if ($Regressed) { "D6 注入真回归" } else { "常规跑测" }
Write-Host "[run-d1] [$modeTag] 正在运行 promptfoo（--repeat 3 --no-cache）..."
npx --yes $PROMPTFOO_PKG eval -c $configFile `
    --repeat 3 --no-cache --max-concurrency 4 `
    --no-progress-bar --no-table --no-share `
    -o $out
if ($LASTEXITCODE -ne 0) {
    Write-Host "[run-d1] promptfoo 退出码 $LASTEXITCODE（自带门禁已关，忽略，判定交给 evalgate）" -ForegroundColor Yellow
}

# 5) 调 evalgate 出报告
#    首轮无基线会只画像并 exit 0；建立基线请加 -UpdateBaseline
$pyExe = $null
$pyPrefix = @()
if (-not [string]::IsNullOrWhiteSpace($env:EVALGATE_PYTHON) -and (Test-Path $env:EVALGATE_PYTHON)) {
    $pyExe = $env:EVALGATE_PYTHON
} else {
    foreach ($cand in @("python", "python3", "py")) {
        $cmd = Get-Command $cand -ErrorAction SilentlyContinue
        if ($cmd -and ($cmd.Source -notlike "*\WindowsApps\*")) {
            $pyExe = $cmd.Source
            if ($cand -eq "py") { $pyPrefix = @("-3") }
            break
        }
    }
}
if (-not $pyExe) {
    Write-Host "[run-d1] 未找到可用 Python 3.11+，请将其加入 PATH 或设置 `$env:EVALGATE_PYTHON" -ForegroundColor Red
    exit 1
}
$reportName = if ($Regressed) { "evalgate-report-regressed.md" } else { "evalgate-report.md" }
$report = Join-Path $root $reportName
$gateArgs = @(
    (Join-Path $root "evalgate.py"), $out,
    "--baseline", (Join-Path $root "baseline.json"),
    "--pricing", (Join-Path $root "pricing.json"),
    "-o", $report
)
if ($UpdateBaseline) {
    $gateArgs += "--update-baseline"
}
& $pyExe @pyPrefix @gateArgs
$gate = $LASTEXITCODE

if ($UpdateBaseline) {
    Write-Host "[run-d1] 已更新 baseline.json" -ForegroundColor Cyan
}
$color = if ($gate -eq 0) { "Green" } else { "Red" }
Write-Host "[run-d1] evalgate 判定 exit $gate | 报告：$report" -ForegroundColor $color
exit $gate
