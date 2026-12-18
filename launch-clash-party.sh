#!/usr/bin/env bash
# Clash Party 启动包装（桌面入口 / 开机自启指向这里）：
# 1) 确保 systemd --user 的纯净度服务（8787）与注入桥在跑；未安装服务时用 nohup 兜底；
# 2) 带 --remote-debugging-port=9222 启动 Clash Party；
# 3) 注入桥把纯净度数字显示到每个节点卡片的延迟数字旁。
set -u

APP_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
BASE="$APP_DIR"
PY="${PYTHON:-$(command -v python3 || echo /usr/bin/python3)}"
DEBUG_PORT="${PURITY_CLASH_DEBUG_PORT:-9222}"
API_PORT="${PURITY_PORT:-8787}"
CLASH_BIN="${CLASH_PARTY_BIN:-/opt/clash-party/mihomo-party}"
mkdir -p "$BASE/data"

# 1) 优先交给 systemd --user 托管（由 ./install.sh 安装）
if command -v systemctl >/dev/null 2>&1; then
  if systemctl --user cat clash-purity.target >/dev/null 2>&1; then
    systemctl --user start clash-purity.target >/dev/null 2>&1 || true
  fi
fi

# 2) 兜底：没装 systemd 服务（或启动失败）时，后台直启（桥自带单实例文件锁）
if ! curl -sf --max-time 1 "http://127.0.0.1:${API_PORT}/api/status" >/dev/null 2>&1; then
  ( cd "$BASE" && nohup "$PY" "$BASE/server.py" >>"$BASE/data/server.log" 2>&1 </dev/null & )
fi
( cd "$BASE" && CLASH_DEBUG_PORT="$DEBUG_PORT" PURITY_URL="http://127.0.0.1:${API_PORT}" \
    nohup "$PY" "$BASE/purity_bridge.py" >>"$BASE/data/bridge.log" 2>&1 </dev/null & )

exec "$CLASH_BIN" --remote-debugging-port="$DEBUG_PORT" "$@"
