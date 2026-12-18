#!/usr/bin/env bash
# 让 Clash Party 通过 launch-clash-party.sh 启动（带 --remote-debugging-port=9222），
# 这样注入桥才能把纯净度徽标显示到节点卡片上。
# 会改写：桌面图标、应用菜单、开机自启里指向 mihomo-party 的 .desktop 文件，原文件备份到 backup/。
set -euo pipefail

APP_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
WRAP="$APP_DIR/launch-clash-party.sh"
BACKUP_DIR="$APP_DIR/backup"
SYS_ENTRY="/usr/share/applications/mihomo-party.desktop"
TS="$(date +%Y%m%d-%H%M%S)"
chmod +x "$WRAP" 2>/dev/null || true
mkdir -p "$BACKUP_DIR"

patched=0

patch_one() {
  local f="$1"
  [ -f "$f" ] || return 0
  if grep -qF "$WRAP" "$f"; then
    echo "已指向包装器：$f"
    patched=$((patched + 1))
    return 0
  fi
  if ! grep -qE '^Exec=.*mihomo-party' "$f"; then
    return 0
  fi
  cp -a "$f" "$BACKUP_DIR/$(basename "$f").bak-$TS"
  sed -i -E "s|^Exec=.*mihomo-party.*$|Exec=$WRAP %U|" "$f"
  echo "已改写：$f（备份：$BACKUP_DIR/$(basename "$f").bak-$TS）"
  patched=$((patched + 1))
}

# 用户级入口
patch_one "$HOME/.config/autostart/mihomo-party.desktop"
patch_one "$HOME/.local/share/applications/mihomo-party.desktop"
patch_one "$HOME/Desktop/mihomo-party.desktop"
patch_one "$HOME/桌面/mihomo-party.desktop"

# 系统级菜单只有 copy 到用户级才能覆盖
USER_ENTRY="$HOME/.local/share/applications/mihomo-party.desktop"
if [ ! -f "$USER_ENTRY" ] && [ -f "$SYS_ENTRY" ]; then
  mkdir -p "$(dirname "$USER_ENTRY")"
  cp -a "$SYS_ENTRY" "$USER_ENTRY"
  cp -a "$SYS_ENTRY" "$BACKUP_DIR/mihomo-party.system.desktop.bak-$TS"
  sed -i -E "s|^Exec=.*mihomo-party.*$|Exec=$WRAP %U|" "$USER_ENTRY"
  echo "已创建用户级菜单项：$USER_ENTRY（覆盖系统级）"
  patched=$((patched + 1))
fi

if [ "$patched" -eq 0 ]; then
  echo "没有找到可改写的 Clash Party 启动入口。"
  echo "请确认已安装 Clash Party，或手动用以下命令启动："
  echo "  $WRAP"
  exit 1
fi

if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
fi

echo
echo "完成。请完全退出 Clash Party（托盘图标 → 退出）后，从桌面图标或应用菜单重新打开。"
echo "没看到徽标时看日志：tail -n 20 $APP_DIR/data/bridge.log"
