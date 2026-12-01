#Requires -Version 5.1
<#
  一键安装点检运行环境（Windows）：建虚拟环境 + 以可编辑方式安装 munk 源码包。
  munk-* 不在 PyPI 上，必须从源码装；第三方依赖由 pip 自动解析下载。
  用法： powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
        国内网络加 -IndexUrl https://pypi.tuna.tsinghua.edu.cn/simple
#>
[CmdletBinding()]
param(
    [string]$Repo = $env:MUNK_REPO,
    [string]$Venv = "$PSScriptRoot\..\.venv",
    [string]$Python,
    [string]$IndexUrl = $env:PIP_INDEX_URL,
    [switch]$DryRun
)

try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }
$ErrorActionPreference = "Stop"

if (-not $Python) {
    foreach ($candidate in @("python", "python3", "py-3.12", "py-3.11", "py-3.10")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if ($cmd) { $Python = $cmd.Source; break }
    }
}
if (-not $Python) { throw "找不到 Python，先运行 scripts\check_env.ps1" }

# 显式指定的源码位置不会被回退覆盖，避免测错目录
if ($Repo) {
    if (-not (Test-Path (Join-Path $Repo "src\munk\cli.py"))) { throw "-Repo 指向的目录不是 munk 源码根：$Repo" }
    $repo = (Resolve-Path $Repo).Path
} else {
    $found = @("$PSScriptRoot\..\..\munk-ai-full", "$PSScriptRoot\..\..\munk-ai", ".\munk-ai-full") |
        Where-Object { Test-Path (Join-Path $_ "src\munk\cli.py") } | Select-Object -First 1
    if (-not $found) { throw "找不到 munk 源码根目录，用 -Repo 指定或设置 MUNK_REPO" }
    $repo = (Resolve-Path $found).Path
}

Write-Host "源码： $repo"
Write-Host "解释器： $Python"
Write-Host "虚拟环境： $Venv"
if ($IndexUrl) { Write-Host "索引： $IndexUrl" }

# 根包 + packages/ 下所有 munk-* 项目一次性装入，让 pip 自行解析交叉依赖
$projects = @(Get-ChildItem -Path $repo -Recurse -Filter pyproject.toml -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\(node_modules|dist|\.venv|\.git)\\' -and
                   (Select-String -Path $_.FullName -Pattern '^name = "munk' -Quiet) } |
    ForEach-Object { $_.DirectoryName })
if ($projects.Count -lt 2) { throw "未发现本地 munk 包，源码不完整" }
Write-Host "待装本地包： $($projects.Count) 个"
$projects | ForEach-Object { Write-Host "  - $(Split-Path $_ -Leaf)" }

if ($DryRun) {
    Write-Host ""
    Write-Host "DryRun：以上为将要执行的内容，未创建虚拟环境、未联网。"
    exit 0
}

if (-not (Test-Path (Join-Path $Venv "Scripts\python.exe"))) {
    Write-Host "创建虚拟环境 $Venv"
    & $Python -m venv $Venv
    if ($LASTEXITCODE -ne 0) { throw "venv 创建失败" }
}
$venvPy = Join-Path $Venv "Scripts\python.exe"

$pipArgs = @("-m", "pip", "install", "--disable-pip-version-check")
if ($IndexUrl) { $pipArgs += @("--index-url", $IndexUrl) }
foreach ($project in $projects) { $pipArgs += @("-e", $project) }

Write-Host "安装 $($projects.Count) 个本地包（可编辑）……"
& $venvPy @pipArgs
if ($LASTEXITCODE -ne 0) { throw "pip install 失败" }

Write-Host ""
Write-Host "完成。"
Write-Host "  激活     . $(Join-Path $Venv 'Scripts\Activate.ps1')"
Write-Host "  启动服务 $(Join-Path $Venv 'Scripts\munk.exe') serve --port 16888"
