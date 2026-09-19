#!/usr/bin/env bash
# 一键启动 douyin-collect web 服务。
# 实际逻辑在 run.py（跨平台）。这个 shell 别加只是过渡。
#
# 用法：./start.sh           # 前台运行（Ctrl-C 退出）
#       ./start.sh --bg      # 后台运行

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/run.py" start "$@"