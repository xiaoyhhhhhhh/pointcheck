#Requires -Version 5.1
<#
  点检环境前置条件自检（Windows）。只读，不安装、不下载、不改动任何文件。
  用法： powershell -ExecutionPolicy Bypass -File scripts\check_env.ps1
  退出码：0 = 必需项全部满足；1 = 有必需项缺失。
#>
[CmdletBinding()]
param(
    [string]$Repo = $env:MUNK_REPO,
    [string]$Python
)

try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }

$script:failed = $false

function Show-Check {
    param([string]$Level, [string]$Name, [bool]$Ok, [string]$Detail, [string]$Hint = "")
    $mark = if ($Ok) { "PASS" } else { if ($Level -eq "必需") { $script:failed = $true; "FAIL" } else { "WARN" } }
    Write-Host ("[{0,-4}] {1,-16} {2}" -f $mark, $Name, $Detail)
    if (-not $Ok -and $Hint) { Write-Host ("       -> {0}" -f $Hint) }
}

function Get-Python {
    if ($Python) { return $Python }
    foreach ($candidate in @("python", "python3")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    foreach ($ver in @("3.12", "3.11", "3.10")) {
        $cmd = Get-Command "py-$ver" -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    return $null
}

Write-Host "# 环境自检  $([System.Runtime.InteropServices.RuntimeInformation]::OSDescription)"

# 1. Python 解释器（必需）
$py = Get-Python
if (-not $py) {
    Show-Check "必需" "python" $False "PATH 中找不到 python" "安装 Python 3.10-3.12 并勾选 Add to PATH"
} else {
    $raw = (& $py --version 2>&1) -join ""
    $ver = if ($raw -match "(\d+)\.(\d+)\.(\d+)") { [version]"$($Matches[1]).$($Matches[2]).$($Matches[3])" } else { $null }
    if (-not $ver) {
        Show-Check "必需" "python" $False "$py 无法解析版本" "确认是 CPython 而非商店占位程序"
    } elseif ($ver -lt [version]"3.10") {
        Show-Check "必需" "python" $False "$py -> $raw（低于 3.10）" "安装 Python 3.10 及以上"
    } elseif ($ver -ge [version]"3.13") {
        Show-Check "必需" "python" $True "$py -> $raw"
        Write-Host "       -> 上游以 3.10.20 构建发布，3.13 属未测范围；依赖编译失败时降级到 3.10-3.12"
    } else {
        Show-Check "必需" "python" $True "$py -> $($ver.ToString())"
    }

    # 2. venv / pip（必需）：虚拟环境和装包能力
    $venvOk = ((& $py -m venv --help 2>&1) -join "").Length -gt 0 -and $LASTEXITCODE -eq 0
    Show-Check "必需" "venv" $venvOk $(if ($venvOk) { "python -m venv 可用" } else { "python -m venv 不可用" }) `
        $(if (-not $venvOk) { "换用完整 Python 发行版（Windows 安装器默认带 ensurepip）" } else { "" })
    $pipRaw = (& $py -m pip --version 2>&1) -join ""
    Show-Check "必需" "pip" ($pipRaw -match "pip \d") $pipRaw $(if ($pipRaw -notmatch "pip \d") { "python -m ensurepip --upgrade" } else { "" })
}

# 3. munk 源码基线（必需）：PyPI 上没有 munk-*，只能从源码装
if ($Repo) {
    if (-not (Test-Path (Join-Path $Repo "src\munk\cli.py"))) {
        Show-Check "必需" "munk 源码" $False "-Repo 指向的目录不是 munk 源码根：$Repo" "确认 clone 完整"
    } else {
        $found = $Repo
    }
} else {
    $found = @("$PSScriptRoot\..\..\munk-ai-full", "$PSScriptRoot\..\..\munk-ai", ".\munk-ai-full") |
        Where-Object { Test-Path (Join-Path $_ "src\munk\cli.py") } | Select-Object -First 1
    if (-not $found) {
        Show-Check "必需" "munk 源码" $False "未找到源码根目录" "clone v0.34.1 基线后用 -Repo 指定，或设置 MUNK_REPO"
    }
}
if ($found) {
    $count = @(Get-ChildItem -Path $found -Recurse -Filter pyproject.toml -ErrorAction SilentlyContinue |
        Where-Object { Select-String -Path $_.FullName -Pattern '^name = "munk' -Quiet }).Count
    Show-Check "必需" "munk 源码" $True "$((Resolve-Path $found).Path)（$count 个 munk 项目）"
}

# 4. adb（跑真机需要，离线评测不需要）
$adb = Get-Command adb -ErrorAction SilentlyContinue
if (-not $adb) {
    Show-Check "可选" "adb" $False "PATH 中找不到 adb" "只跑离线雏形评测可忽略；跑真机前装 Android platform-tools"
} else {
    $adbVer = ((& adb version 2>&1) | Select-String "Version").Line -replace ".*Version\s+", ""
    $devices = @((& adb devices 2>&1) | Where-Object { $_ -match "\tdevice$" }).Count
    Show-Check "可选" "adb" $True "adb $adbVer，已授权设备 $devices 台"
}

# 5. node（只为在浏览器看 web-ui 报告；API 与 judge 不依赖）
$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) {
    Show-Check "可选" "node" $False "未安装 node" "需要 web-ui 报告页时再装 Node 20+"
} else {
    $nodeRaw = (& node --version) -join ""
    $major = [int]($nodeRaw -replace "v(\d+).*", '$1')
    Show-Check "可选" "node" ($major -ge 20) "node $nodeRaw" $(if ($major -lt 20) { "apps/web-ui 需要 Node 20 及以上" } else { "" })
}

Write-Host ""
if ($script:failed) {
    Write-Host "结论：必需项未满足，先补齐再运行 scripts\setup.ps1"
    exit 1
}
Write-Host "结论：必需项满足。下一步运行 scripts\setup.ps1 建立虚拟环境并安装本地包。"
exit 0
