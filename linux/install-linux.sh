#!/usr/bin/env bash
set -euo pipefail

# Overseer Linux installer (CachyOS/Arch-friendly).
# Safe by default: no auto-approve, no daemon, no external network.
#
# Usage:
#   ./linux/install-linux.sh
#   ./linux/install-linux.sh --no-deps      # skip pacman
#   ./linux/install-linux.sh --systemd      # also install+enable user service

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/overseer-menubar"
SYSTEMD_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

INSTALL_DEPS=1
INSTALL_SYSTEMD=0
INSTALL_AUTOSTART=0

for arg in "$@"; do
  case "$arg" in
    --no-deps) INSTALL_DEPS=0 ;;
    --systemd) INSTALL_SYSTEMD=1 ;;
    --autostart) INSTALL_AUTOSTART=1 ;;
    -h|--help)
      sed -n '1,60p' "$0"; exit 0 ;;
    *)
      echo "Unknown arg: $arg" >&2; exit 2 ;;
  esac
done

mkdir -p "$BIN_DIR" "$APP_DIR" "$CONFIG_DIR"

if [ "$INSTALL_DEPS" -eq 1 ]; then
  if command -v pacman >/dev/null 2>&1; then
    echo "Installing dependencies with pacman (sudo may prompt)..."
    sudo pacman -S --needed python python-psutil python-gobject libappindicator-gtk3 libnotify xdg-utils
  else
    echo "pacman not found; skipping package install. Install manually: python python-psutil python-gobject libappindicator-gtk3 libnotify xdg-utils"
  fi
fi

# Launchers
cat > "$BIN_DIR/overseer-tray" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="$ROOT\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/env python3 "$ROOT/linux/overseer_tray.py" "\$@"
EOF
chmod +x "$BIN_DIR/overseer-tray"

cat > "$BIN_DIR/overseer-panel" <<EOF
#!/usr/bin/env bash
set -euo pipefail
export PYTHONPATH="$ROOT\${PYTHONPATH:+:\$PYTHONPATH}"
exec /usr/bin/env python3 "$ROOT/linux/overseer_panel.py" "\$@"
EOF
chmod +x "$BIN_DIR/overseer-panel"

# Desktop entries
sed -e "s|Name=.*|Name=Overseer|" -e "s|Exec=.*|Exec=$BIN_DIR/overseer-panel|" -e "s|Comment=.*|Comment=Read-only agent monitor panel with explicit approvals|" "$ROOT/linux/overseer-tray.desktop" > "$APP_DIR/overseer-panel.desktop"
sed -e "s|Name=.*|Name=Overseer Tray|" -e "s|Exec=.*|Exec=$BIN_DIR/overseer-tray|" -e "s|Comment=.*|Comment=Overseer tray (minimal)|" "$ROOT/linux/overseer-tray.desktop" > "$APP_DIR/overseer-tray.desktop"

# Default focus mapping (user-editable)
if [ ! -f "$CONFIG_DIR/focus-map.json" ]; then
  cat > "$CONFIG_DIR/focus-map.json" <<'JSON'
{
  "bundle_to_desktop": {
    "ai.opencode.desktop": ["opencode.desktop", "OpenCode.desktop", "io.opencode.OpenCode.desktop"]
  },
  "bundle_to_command": {
    "ai.opencode.desktop": []
  }
}
JSON
fi

# Optional autostart (desktop entry)
AUTOSTART_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
if [ "$INSTALL_AUTOSTART" -eq 1 ]; then
  mkdir -p "$AUTOSTART_DIR"
  cp "$APP_DIR/overseer-panel.desktop" "$AUTOSTART_DIR/overseer-panel.desktop"
  echo "Installed autostart: $AUTOSTART_DIR/overseer-panel.desktop"
fi

# Optional systemd user service (panel by default)
if [ "$INSTALL_SYSTEMD" -eq 1 ]; then
  mkdir -p "$SYSTEMD_DIR"
  sed "s|ExecStart=.*|ExecStart=$BIN_DIR/overseer-panel|" "$ROOT/linux/systemd-user/overseer-tray.service" > "$SYSTEMD_DIR/overseer-tray.service"
  if command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload || true
    systemctl --user enable --now overseer-tray.service || true
    echo "Installed systemd user service: overseer-tray.service"
  else
    echo "systemctl not found; copied service file only: $SYSTEMD_DIR/overseer-tray.service"
  fi
fi

# Quick preflight (no GUI required)
echo "Running preflight..."
PYTHONPATH="$ROOT" python3 -m overseer_core.cli --json --approvals > /tmp/overseer-install-smoke.json
python3 - <<'PY'
import json
d=json.load(open('/tmp/overseer-install-smoke.json'))
assert 'rows' in d and 'counts' in d
print('Preflight OK: rows=%d approvals=%d' % (len(d.get('rows') or []), len(d.get('approvals') or [])))
PY

echo
echo "Installed:"
echo "  $BIN_DIR/overseer-panel"
echo "  $BIN_DIR/overseer-tray"
echo "  $APP_DIR/overseer-panel.desktop"
echo "  $APP_DIR/overseer-tray.desktop"
echo "  $CONFIG_DIR/focus-map.json"
[ "$INSTALL_AUTOSTART" -eq 1 ] && echo "  $AUTOSTART_DIR/overseer-panel.desktop"
[ "$INSTALL_SYSTEMD" -eq 1 ] && echo "  $SYSTEMD_DIR/overseer-tray.service"
echo
echo "Run: overseer-panel"
echo "Fallback: overseer-tray"
echo "Test: $ROOT/linux/smoke-linux.sh"
