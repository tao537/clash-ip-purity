#!/usr/bin/env bash
# 卸载 systemd --user 服务与 unit 文件（保留数据 data/ 与备份 backup/）
set -euo pipefail

UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
  systemctl --user disable --now clash-purity.target clash-purity-bridge.service clash-purity.service 2>/dev/null || true
  systemctl --user daemon-reload 2>/dev/null || true
fi

rm -f "$UNIT_DIR/clash-purity.target" "$UNIT_DIR/clash-purity.service" "$UNIT_DIR/clash-purity-bridge.service"
echo "已卸载 systemd 服务（data/results.json 与 backup/ 保留在原目录）。"
echo "如需恢复 Clash Party 原始启动方式，可从 backup/ 取回 .desktop 备份覆盖。"
