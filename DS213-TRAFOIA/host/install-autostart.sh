#!/usr/bin/env bash
# install-autostart.sh -- run the DS213 browser GUI automatically (Linux/systemd).
#
# What this does: installs a systemd *user* service that keeps gui.py running on
# http://127.0.0.1:8213. The GUI self-discovers the scope, so it sits idle ("waiting…")
# until you plug the device in with PC-link enabled, then connects automatically -- and
# survives unplug/replug and the reboot button. That is the closest you can get to "starts
# up on connection": a true USB-autorun off the device itself is not possible (modern OSes
# disable it, and the scope is a mass-storage device that can't launch PC code).
#
# Usage:
#   ./install-autostart.sh            # install + enable + start
#   ./install-autostart.sh --uninstall
#   PORT=9000 ./install-autostart.sh  # override the port (default 8213)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GUI="$HERE/gui.py"
PORT="${PORT:-8213}"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/ds213-gui.service"
PY="$(command -v python3)"

if [[ "${1:-}" == "--uninstall" ]]; then
  systemctl --user disable --now ds213-gui.service 2>/dev/null || true
  rm -f "$UNIT"; systemctl --user daemon-reload 2>/dev/null || true
  echo "removed ds213-gui.service"; exit 0
fi

command -v systemctl >/dev/null || { echo "systemd not found; just run: python3 $GUI"; exit 1; }
[[ -f "$GUI" ]] || { echo "gui.py not found at $GUI"; exit 1; }

mkdir -p "$UNIT_DIR"
cat > "$UNIT" <<EOF
[Unit]
Description=DS213 browser oscilloscope GUI
After=default.target

[Service]
ExecStart=$PY $GUI --port $PORT
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now ds213-gui.service
# survive logout so it can come up at boot (best-effort; needs lingering enabled)
loginctl enable-linger "$USER" 2>/dev/null || true

echo "installed + started ds213-gui.service  ->  http://127.0.0.1:$PORT"
echo "the GUI is now always up; it connects automatically when the scope is plugged in (PC-link on)."
echo "logs:   journalctl --user -u ds213-gui -f"
echo "stop:   systemctl --user stop ds213-gui   ·   remove: $0 --uninstall"
