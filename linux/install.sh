#!/usr/bin/env bash
# install.sh - install or uninstall "TOTP Codes Tray" on Linux
#
# Usage:
#   ./linux/install.sh              install for current user (autostart enabled)
#   ./linux/install.sh --no-autostart
#   ./linux/install.sh --no-start
#   ./linux/install.sh --uninstall  remove app files (keeps encrypted accounts)

set -euo pipefail

APP_ID="totp-codes-tray"
APP_NAME="TOTP Codes Tray"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

XDG_DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
XDG_CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
INSTALL_DIR="$XDG_DATA_HOME/$APP_ID"
BIN_DIR="$HOME/.local/bin"
BIN_LINK="$BIN_DIR/$APP_ID"
DESKTOP_DIR="$XDG_DATA_HOME/applications"
DESKTOP_FILE="$DESKTOP_DIR/$APP_ID.desktop"
AUTOSTART_FILE="$XDG_CONFIG_HOME/autostart/$APP_ID.desktop"
ICON_ROOT="$XDG_DATA_HOME/icons/hicolor"

AUTOSTART=1
START_APP=1
UNINSTALL=0

for arg in "$@"; do
  case "$arg" in
    --no-autostart) AUTOSTART=0 ;;
    --no-start)     START_APP=0 ;;
    --uninstall)    UNINSTALL=1 ;;
    -h|--help)
      sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

stop_app() {
  pkill -f "totp_tray.py" 2>/dev/null || true
}

if [[ "$UNINSTALL" -eq 1 ]]; then
  stop_app
  rm -f "$BIN_LINK" "$DESKTOP_FILE" "$AUTOSTART_FILE"
  rm -rf "$INSTALL_DIR"
  for sz in 16 24 32 48 64 128 256; do
    rm -f "$ICON_ROOT/${sz}x${sz}/apps/$APP_ID.png"
  done
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" 2>/dev/null || true
  command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$ICON_ROOT" 2>/dev/null || true
  echo "Removed $APP_NAME. Your encrypted accounts are still in $XDG_CONFIG_HOME/$APP_ID (delete that folder to remove them)."
  exit 0
fi

# Verify Python 3 and GTK 3 bindings
if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required. Please install Python 3.8+." >&2
  exit 1
fi

if ! python3 -c "import gi; gi.require_version('Gtk', '3.0'); from gi.repository import Gtk; import cairo" >/dev/null 2>&1; then
  cat >&2 <<'EOF'
Missing GTK 3 / PyGObject dependencies. Install them first:

  Ubuntu / Debian:
    sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 gir1.2-secret-1

  Fedora:
    sudo dnf install python3-gobject gtk3 libayatana-appindicator-gtk3 libsecret

  Arch Linux:
    sudo pacman -S python-gobject gtk3 libayatana-appindicator libsecret
EOF
  exit 1
fi

stop_app
mkdir -p "$INSTALL_DIR" "$BIN_DIR" "$DESKTOP_DIR"

cp "$SCRIPT_DIR/totp_core.py" "$SCRIPT_DIR/art.py" "$SCRIPT_DIR/qr_decoder.py" \
   "$SCRIPT_DIR/platform_linux.py" "$SCRIPT_DIR/totp_tray.py" "$SCRIPT_DIR/install.sh" \
   "$INSTALL_DIR/"
chmod 755 "$INSTALL_DIR/totp_tray.py" "$INSTALL_DIR/install.sh"
ln -sf "$INSTALL_DIR/totp_tray.py" "$BIN_LINK"

# Generate app badge icons into hicolor theme
TMP_ICONS="$(mktemp -d)"
trap 'rm -rf "$TMP_ICONS"' EXIT
python3 "$INSTALL_DIR/totp_tray.py" --write-icons "$TMP_ICONS"
for sz in 16 24 32 48 64 128 256; do
  mkdir -p "$ICON_ROOT/${sz}x${sz}/apps"
  cp "$TMP_ICONS/$APP_ID-${sz}.png" "$ICON_ROOT/${sz}x${sz}/apps/$APP_ID.png"
done

cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=$APP_NAME
Comment=Lightweight system tray app for 2FA (TOTP) codes
Exec=$BIN_LINK
Icon=$APP_ID
Terminal=false
Categories=Utility;Security;
StartupNotify=false
EOF

if [[ "$AUTOSTART" -eq 1 ]]; then
  python3 "$INSTALL_DIR/totp_tray.py" --autostart on
fi

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$ICON_ROOT" 2>/dev/null || true

echo "Installed $APP_NAME to $INSTALL_DIR"
echo "Command: $BIN_LINK  (use '$APP_ID --toggle' to bind a global shortcut on Wayland)"

if [[ "$START_APP" -eq 1 ]] && [[ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]]; then
  nohup "$BIN_LINK" >/dev/null 2>&1 &
  echo "Started $APP_NAME."
fi
