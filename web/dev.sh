#!/usr/bin/env bash
# 开发模式启动器（实际逻辑在 run.py，跨平台）。

set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "$SCRIPT_DIR/run.py" dev