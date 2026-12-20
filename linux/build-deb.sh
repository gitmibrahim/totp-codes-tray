#!/usr/bin/env bash
# build-deb.sh - build a Debian/Ubuntu .deb package for TOTP Codes Tray
#
# Output:  dist/totp-codes-tray_<version>_all.deb
#
# Install locally with:
#   sudo apt install ./dist/totp-codes-tray_<version>_all.deb

set -euo pipefail

APP_ID="totp-codes-tray"
APP_NAME="TOTP Codes Tray"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
OUT_DIR="$REPO_ROOT/dist"

if ! command -v dpkg-deb >/dev/null 2>&1; then
  echo "dpkg-deb is required (install package 'dpkg')." >&2
  exit 1
fi

VERSION="$(python3 -c "import re; s=open('$SCRIPT_DIR/totp_core.py').read(); print(re.search(r'APP_VERSION\s*=\s*\"([\d.]+)\"', s).group(1))")"
PKG_NAME="${APP_ID}_${VERSION}_all"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

ROOT="$STAGE/$PKG_NAME"
SHARE="$ROOT/usr/share/$APP_ID"
BIN_DIR="$ROOT/usr/bin"
DESKTOP_DIR="$ROOT/usr/share/applications"
ICON_ROOT="$ROOT/usr/share/icons/hicolor"
DEBIAN="$ROOT/DEBIAN"

mkdir -p "$SHARE" "$BIN_DIR" "$DESKTOP_DIR" "$DEBIAN"

# Application files
install -m 0644 "$SCRIPT_DIR/totp_core.py" "$SCRIPT_DIR/art.py" \
  "$SCRIPT_DIR/qr_decoder.py" "$SCRIPT_DIR/platform_linux.py" "$SHARE/"
install -m 0755 "$SCRIPT_DIR/totp_tray.py" "$SHARE/"

# Executable entrypoint
ln -s "/usr/share/$APP_ID/totp_tray.py" "$BIN_DIR/$APP_ID"

# Icons
TMP_ICONS="$STAGE/icons"
python3 "$SCRIPT_DIR/totp_tray.py" --write-icons "$TMP_ICONS"
for sz in 16 24 32 48 64 128 256; do
  mkdir -p "$ICON_ROOT/${sz}x${sz}/apps"
  install -m 0644 "$TMP_ICONS/$APP_ID-${sz}.png" "$ICON_ROOT/${sz}x${sz}/apps/$APP_ID.png"
done

# Desktop entry
cat > "$DESKTOP_DIR/$APP_ID.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$APP_NAME
Comment=Lightweight system tray app for 2FA (TOTP) codes
Exec=/usr/bin/$APP_ID
Icon=$APP_ID
Terminal=false
Categories=Utility;Security;
StartupNotify=false
EOF
chmod 0644 "$DESKTOP_DIR/$APP_ID.desktop"

# Debian package metadata
INSTALLED_KB="$(du -sk "$ROOT/usr" | cut -f1)"
cat > "$DEBIAN/control" <<EOF
Package: $APP_ID
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Installed-Size: $INSTALLED_KB
Maintainer: TOTP Codes Tray <https://github.com/gitmibrahim/totp-codes-tray>
Homepage: https://github.com/gitmibrahim/totp-codes-tray
Depends: python3 (>= 3.8), python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1 | gir1.2-appindicator3-0.1
Recommends: gir1.2-secret-1 | libsecret-tools, gstreamer1.0-plugins-good, gir1.2-gstreamer-1.0, zbar-tools, grim | scrot | gnome-screenshot
Suggests: ffmpeg
Description: Lightweight system tray app for 2FA (TOTP) codes
 TOTP Codes Tray displays RFC 6238 / 4226 6-digit 2FA codes in a compact
 popup with live countdown bars, keyboard navigation, encrypted local storage
 (Secret Service keyring with 0600 keyfile fallback), otpauth / Google
 Authenticator migration import & export, and a built-in QR code scanner
 (screen snip, webcam, image file, and clipboard paste).
EOF

cat > "$DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
  command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 0755 "$DEBIAN/postinst"

cat > "$DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "purge" ]; then
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
  command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 0755 "$DEBIAN/postrm"

mkdir -p "$OUT_DIR"
OUT_DEB="$OUT_DIR/${PKG_NAME}.deb"
dpkg-deb --root-owner-group --build "$ROOT" "$OUT_DEB"
echo "Built $OUT_DEB"
