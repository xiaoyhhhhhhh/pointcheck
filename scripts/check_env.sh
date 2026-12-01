#!/usr/bin/env bash
# 点检环境前置条件自检（Linux/macOS）。只读，不安装、不下载。
# 用法： bash scripts/check_env.sh
# 退出码：0 = 必需项全部满足；1 = 有必需项缺失。

failed=0
show() { # $1=级别 $2=名称 $3=是否通过 $4=详情 [$5=提示]
    if [ "$3" = "0" ]; then
        mark=PASS
    elif [ "$1" = "必需" ]; then
        mark=FAIL; failed=1
    else
        mark=WARN
    fi
    printf '[%-4s] %-16s %s\n' "$mark" "$2" "$4"
    [ "$mark" != "PASS" ] && [ -n "$5" ] && printf '       -> %s\n' "$5"
    return 0
}

echo "# 环境自检  $(uname -srm)"

# 1. Python 解释器（必需）
py=""
for candidate in "${MUNK_PYTHON:-}" python3 python; do
    [ -n "$candidate" ] && command -v "$candidate" >/dev/null 2>&1 || continue
    "$candidate" -c "import sys" >/dev/null 2>&1 || continue   # 跳过 Windows 商店占位 stub
    py="$candidate"; break
done
if [ -z "$py" ]; then
    show 必需 python 1 "没有可执行的 python3（PATH 中存在但拒绝运行的占位程序也会被跳过）" \
        "安装 Python 3.10-3.12：macOS 用 brew install python@3.12，Debian/Ubuntu 用 apt install python3 python3-venv"
else
    raw="$("$py" --version 2>&1)"
    major="$(echo "$raw" | sed -n 's/Python \([0-9]*\).*/\1/p')"
    minor="$(echo "$raw" | sed -n 's/Python [0-9]*\.\([0-9]*\).*/\1/p')"
    if [ -z "$major" ] || [ "$major" -lt 3 ] || { [ "$major" -eq 3 ] && [ "${minor:-0}" -lt 10 ]; }; then
        show 必需 python 1 "$py -> $raw（低于 3.10）" "安装 Python 3.10 及以上"
    elif [ "$major" -gt 3 ] || [ "${minor:-0}" -ge 13 ]; then
        show 必需 python 0 "$py -> $raw"
        echo "       -> 上游以 3.10.20 构建发布，>=3.13 属未测范围"
    else
        show 必需 python 0 "$py -> $raw"
    fi
    "$py" -m venv --help >/dev/null 2>&1 && show 必需 venv 0 "python -m venv 可用" || \
        show 必需 venv 1 "python -m venv 不可用" "Debian/Ubuntu: apt install python3-venv"
    pip_raw="$("$py" -m pip --version 2>&1)"
    echo "$pip_raw" | grep -q '^pip ' && show 必需 pip 0 "$pip_raw" || \
        show 必需 pip 1 "pip 不可用：$pip_raw" "$py -m ensurepip --upgrade"
fi

# 2. munk 源码基线（必需）：PyPI 上没有 munk-*，只能从源码装
repo=""
if [ -n "${MUNK_REPO:-}" ]; then
    # 显式指定的位置不会被回退覆盖
    [ -f "$MUNK_REPO/src/munk/cli.py" ] && repo="$MUNK_REPO"
else
    for candidate in "$(cd "$(dirname "$0")/../.." && pwd)/munk-ai-full" "$(cd "$(dirname "$0")/../.." && pwd)/munk-ai" ./munk-ai-full; do
        [ -f "$candidate/src/munk/cli.py" ] && { repo="$candidate"; break; }
    done
fi
if [ -z "$repo" ]; then
    show 必需 "munk 源码" 1 "未找到源码根目录$( [ -n "${MUNK_REPO:-}" ] && echo "（MUNK_REPO=$MUNK_REPO 无效）" )" \
        "clone v0.34.1 基线后设置 MUNK_REPO"
else
    count=$(find "$repo" -name pyproject.toml -not -path '*/node_modules/*' -exec grep -l '^name = "munk' {} \; 2>/dev/null | wc -l | tr -d ' ')
    show 必需 "munk 源码" 0 "$repo（$count 个 munk 项目）"
fi

# 3. adb（跑真机需要，离线评测不需要）
if command -v adb >/dev/null 2>&1; then
    ver="$(adb version | sed -n 's/.*Version //p')"
    devices="$(adb devices | awk 'NR>1 && $2=="device"' | wc -l | tr -d ' ')"
    show 可选 adb 0 "adb $ver，已授权设备 $devices 台"
else
    show 可选 adb 1 "找不到 adb" "只跑离线雏形评测可忽略；跑真机前装 Android platform-tools"
fi

# 4. node（只为在浏览器看 web-ui 报告；API 与 judge 不依赖）
if command -v node >/dev/null 2>&1; then
    node_raw="$(node --version)"
    major="$(echo "$node_raw" | sed 's/v\([0-9]*\).*/\1/')"
    [ "$major" -ge 20 ] && show 可选 node 0 "node $node_raw" || show 可选 node 1 "node $node_raw 低于 20" "apps/web-ui 需要 Node 20+"
else
    show 可选 node 1 "未安装 node" "需要 web-ui 报告页时再装 Node 20+"
fi

echo
if [ "$failed" = "1" ]; then
    echo "结论：必需项未满足，先补齐再运行 scripts/setup.sh"
    exit 1
fi
echo "结论：必需项满足。下一步运行 scripts/setup.sh 建立虚拟环境并安装本地包。"
