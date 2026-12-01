#!/usr/bin/env bash
# 一键安装点检运行环境（Linux/macOS）：建虚拟环境 + 可编辑方式安装 munk 源码包。
# munk-* 不在 PyPI 上，必须从源码装；第三方依赖由 pip 自动解析下载。
# 用法： bash scripts/setup.sh [--dry-run]
#       国内网络 export PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO="${MUNK_REPO:-}"
VENV="${VENV:-$SCRIPT_DIR/../.venv}"
PY="${MUNK_PYTHON:-}"
dry_run=0
[ "${1:-}" = "--dry-run" ] && dry_run=1

if [ -z "$PY" ]; then
    for candidate in python3 python; do
        command -v "$candidate" >/dev/null 2>&1 || continue
        "$candidate" -c "import sys" >/dev/null 2>&1 || continue   # 跳过 Windows 商店占位 stub
        PY="$candidate"; break
    done
fi
[ -n "$PY" ] || { echo "找不到 Python，先运行 scripts/check_env.sh" >&2; exit 1; }

# 显式指定的源码位置不会被回退覆盖，避免测错目录
if [ -n "$REPO" ]; then
    [ -f "$REPO/src/munk/cli.py" ] || { echo "MUNK_REPO 指向的目录不是 munk 源码根：$REPO" >&2; exit 1; }
else
    for candidate in "$(cd "$SCRIPT_DIR/../.." && pwd)/munk-ai-full" "$(cd "$SCRIPT_DIR/../.." && pwd)/munk-ai" ./munk-ai-full; do
        [ -f "$candidate/src/munk/cli.py" ] && { REPO="$candidate"; break; }
    done
fi
[ -n "$REPO" ] || { echo "找不到 munk 源码根目录，设置 MUNK_REPO" >&2; exit 1; }

echo "源码： $REPO"
echo "解释器： $PY"
echo "虚拟环境： $VENV"
[ -n "${PIP_INDEX_URL:-}" ] && echo "索引： $PIP_INDEX_URL"

mapfile -t projects < <(find "$REPO" -name pyproject.toml -not -path '*/node_modules/*' -not -path '*/dist/*' \
    -not -path '*/.venv/*' -exec grep -l '^name = "munk' {} \; | xargs -n1 dirname | sort)
[ "${#projects[@]}" -ge 2 ] || { echo "未发现本地 munk 包，源码不完整" >&2; exit 1; }

echo "待装本地包： ${#projects[@]} 个"
for project in "${projects[@]}"; do echo "  - $(basename "$project")"; done

if [ "$dry_run" = "1" ]; then
    echo
    echo "DryRun：以上为将要执行的内容，未创建虚拟环境、未联网。"
    exit 0
fi

if [ ! -x "$VENV/bin/python" ]; then
    echo "创建虚拟环境 $VENV"
    "$PY" -m venv "$VENV"
fi

index_args=()
[ -n "${PIP_INDEX_URL:-}" ] && index_args=(--index-url "$PIP_INDEX_URL")
editable=()
for project in "${projects[@]}"; do editable+=(-e "$project"); done

echo "安装 ${#projects[@]} 个本地包（可编辑）……"
"$VENV/bin/python" -m pip install --disable-pip-version-check "${index_args[@]+"${index_args[@]}"}" "${editable[@]}"

echo
echo "完成。"
echo "  激活     source $VENV/bin/activate"
echo "  启动服务 $VENV/bin/munk serve --port 16888"
