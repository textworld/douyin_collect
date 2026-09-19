#!/usr/bin/env bash
# 停止后台运行的 web 服务。
# 实际逻辑在 run.py（跨平台）。

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/run.py" stop