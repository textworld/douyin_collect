#!/usr/bin/env bash
# 单独构建前端（生产模式）。start.sh 会自动按需调用。
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FRONTEND_DIR="$SCRIPT_DIR/frontend"

cd "$FRONTEND_DIR"
echo "[*] npm install..."
npm install --no-audit --no-fund
echo "[*] npm run build..."
npm run build
echo "[✓] 前端已构建到 $FRONTEND_DIR/dist"
