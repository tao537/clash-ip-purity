#!/usr/bin/env bash
# 前台运行纯净度检测服务（开发 / 调试用；已用 ./install.sh 交给 systemd 托管时无需执行）
set -euo pipefail

APP_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$APP_DIR"

PORT="${PURITY_PORT:-8787}"
if curl -fsS --max-time 1 "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1; then
  echo "服务已在运行: http://127.0.0.1:${PORT}"
  exit 0
fi

export PYTHONDONTWRITEBYTECODE=1
echo "Clash 纯净度检测: http://127.0.0.1:${PORT}"
exec "${PYTHON:-python3}" server.py
