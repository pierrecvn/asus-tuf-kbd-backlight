#!/usr/bin/env bash
set -euo pipefail

echo "=== ASUS TUF Keyboard Backlight — uninstaller ==="

if [[ $EUID -ne 0 ]]; then
    echo "error: run this script with sudo"
    echo "  sudo ./uninstall.sh"
    exit 1
fi

echo "[1/3] stopping & disabling service"
systemctl stop asus-kbd-backlight.service 2>/dev/null || true
systemctl disable asus-kbd-backlight.service 2>/dev/null || true

echo "[2/3] removing service file"
rm -f /etc/systemd/system/asus-kbd-backlight.service
systemctl daemon-reload

echo "[3/3] removing script"
rm -f /usr/local/bin/asus-kbd-backlight-init

echo "done — everything removed."
