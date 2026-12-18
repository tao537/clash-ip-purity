#!/usr/bin/env bash
# 安装 / 更新 Clash IP Purity 的 systemd --user 服务
#   - 把仓库里的 unit 模板填充为当前路径，写入 ~/.config/systemd/user/
#   - 启用并立即启动：开机（Linger）随用户会话自动运行，崩溃自动重启
# 用法：./install.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
PYTHON_BIN="${PYTHON:-$(command -v python3 || true)}"
if [ -z "$PYTHON_BIN" ]; then
  echo "错误：找不到 python3（需要 3.9+，仅用标准库）" >&2
  exit 1
fi
PYTHON_BIN="$(readlink -f "$PYTHON_BIN")"

UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
PORT="${PURITY_PORT:-8787}"
mkdir -p "$UNIT_DIR" "$APP_DIR/data"

if ! command -v systemctl >/dev/null 2>&1; then
  echo "错误：未找到 systemctl，无法安装 systemd --user 服务" >&2
  exit 1
fi
if ! systemctl --user show-environment >/dev/null 2>&1; then
  echo "错误：无法连接 systemd 用户实例（请在本机图形会话终端里执行，而不是 SSH/容器里）" >&2
  exit 1
fi

# 旧版（nohup 直启）占着端口/锁时先停掉，交给 systemd 托管
if ! systemctl --user is-active --quiet clash-purity.service 2>/dev/null; then
  if curl -sf --max-time 1 "http://127.0.0.1:${PORT}/api/status" >/dev/null 2>&1; then
    echo "检测到旧版进程占用 ${PORT}，正在停止…"
    if command -v fuser >/dev/null 2>&1; then
      fuser -k "${PORT}/tcp" 2>/dev/null || true
    fi
    pkill -f "purity_bridge.py" 2>/dev/null || true
    sleep 1
  fi
fi

for unit in clash-purity.target clash-purity.service clash-purity-bridge.service; do
  src="$APP_DIR/systemd/$unit"
  if [[ "$unit" == *.service ]]; then
    sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@PYTHON@|$PYTHON_BIN|g" "$src" > "$UNIT_DIR/$unit"
  else
    cp "$src" "$UNIT_DIR/$unit"
  fi
  echo "已写入 $UNIT_DIR/$unit"
done

systemctl --user daemon-reload
systemctl --user enable --now clash-purity.target

# 没有 Linger 时，用户退出登录会停掉服务；开启后可随系统启动常驻
if command -v loginctl >/dev/null 2>&1; then
  if [ "$(loginctl show-user "$(id -un)" -p Linger --value 2>/dev/null || true)" != "yes" ]; then
    echo "提示：如需未登录也常驻，请执行：loginctl enable-linger $(id -un)"
  fi
fi

sleep 1
echo
echo "安装完成："
echo "  本地页面   http://127.0.0.1:${PORT}"
echo "  服务状态   systemctl --user status clash-purity.target"
echo "  查看日志   tail -f $APP_DIR/data/server.log $APP_DIR/data/bridge.log"
echo
echo "下一步：让 Clash Party 带调试端口启动（节点卡片才会显示纯净度徽标）"
echo "  ./install-launcher.sh    # 自动改桌面/菜单/自启入口"
echo "  或手动退出 Clash Party 后运行 $APP_DIR/launch-clash-party.sh"
