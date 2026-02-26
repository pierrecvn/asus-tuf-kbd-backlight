#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "=== ASUS TUF Keyboard Backlight — installer ==="

# ---- checks ----------------------------------------------------------------
if [[ $EUID -ne 0 ]]; then
    echo "error: run this script with sudo"
    echo "  sudo ./install.sh"
    exit 1
fi

if ! command -v python3 &>/dev/null; then
    echo "error: python3 is required"
    exit 1
fi

# ---- install script ---------------------------------------------------------
echo "[1/3] installing script → /usr/local/bin/asus-kbd-backlight-init"
install -m 755 "$SCRIPT_DIR/asus-kbd-backlight-init.py" \
    /usr/local/bin/asus-kbd-backlight-init

# ---- install service --------------------------------------------------------
echo "[2/3] installing systemd service"
install -m 644 "$SCRIPT_DIR/asus-kbd-backlight.service" \
    /etc/systemd/system/asus-kbd-backlight.service
systemctl daemon-reload
systemctl enable asus-kbd-backlight.service

# ---- run now ----------------------------------------------------------------
echo "[3/3] starting service"
systemctl start asus-kbd-backlight.service

echo ""
echo "done — keyboard backlight should be on now."
echo "it will also start automatically on every boot."
echo ""
echo "useful commands:"
echo "  sudo asus-kbd-backlight-init              # autonomous mode (EC settings)"
echo "  sudo asus-kbd-backlight-init -c ff0000    # force red"
echo "  sudo asus-kbd-backlight-init -c 00ffcc    # force cyan"
echo "  sudo systemctl status asus-kbd-backlight  # check service"
