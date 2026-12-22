#!/usr/bin/env bash
# install.sh - One-line installer / uninstaller for "TOTP Codes Tray" on macOS
#
# By default, downloads the prebuilt universal TOTPCodesTray.dmg from GitHub Releases
# (no Xcode, Homebrew, or git clone needed), installs it, strips quarantine, enables
# LaunchAgent autostart, and launches the app.
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/gitmibrahim/totp-codes-tray/master/mac/install.sh | bash
#
# Options:
#   --from-source    build locally using mac/build-app.sh instead of downloading the DMG
#   --user           install to ~/Applications instead of /Applications
#   --universal      (with --from-source) build universal arm64 + x86_64 binary
#   --no-autostart   do not enable LaunchAgent autostart
#   --no-start       do not launch after installing
#   --uninstall      remove app & LaunchAgent (keeps encrypted Keychain & accounts)

set -euo pipefail

APP_NAME="TOTP Codes Tray"
APP_BUNDLE="${APP_NAME}.app"
BUNDLE_ID="com.gitmibrahim.totp-codes-tray"
DMG_URL="https://github.com/gitmibrahim/totp-codes-tray/releases/latest/download/TOTPCodesTray.dmg"
SUMS_URL="https://github.com/gitmibrahim/totp-codes-tray/releases/latest/download/SHA256SUMS.txt"

DEST_DIR="/Applications"
FROM_SOURCE=0
ARCH_MODE="native"
AUTOSTART=1
START_APP=1
UNINSTALL=0

for arg in "$@"; do
  case "$arg" in
    --from-source)  FROM_SOURCE=1 ;;
    --user)         DEST_DIR="$HOME/Applications" ;;
    --universal)    ARCH_MODE="universal" ;;
    --no-autostart) AUTOSTART=0 ;;
    --no-start)     START_APP=0 ;;
    --uninstall)    UNINSTALL=1 ;;
    -h|--help)
      sed -n '2,18p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Error: mac/install.sh must be run on macOS." >&2
  exit 1
fi

stop_app() {
  pkill -f "${APP_BUNDLE}/Contents/MacOS/${APP_NAME}" 2>/dev/null || true
}

PLIST_FILE="$HOME/Library/LaunchAgents/${BUNDLE_ID}.plist"
SUPPORT_DIR="$HOME/Library/Application Support/${APP_NAME}"

if [[ "$UNINSTALL" -eq 1 ]]; then
  stop_app
  rm -f "$PLIST_FILE"
  rm -rf "/Applications/$APP_BUNDLE" "$HOME/Applications/$APP_BUNDLE"
  echo "Removed $APP_NAME. Your encrypted accounts remain in:"
  echo "  $SUPPORT_DIR"
  echo "  (Keychain service: $BUNDLE_ID)"
  exit 0
fi

# Fall back to ~/Applications automatically if /Applications is not writable
if [[ ! -w "$DEST_DIR" ]]; then
  DEST_DIR="$HOME/Applications"
  mkdir -p "$DEST_DIR"
fi
TARGET_APP="$DEST_DIR/$APP_BUNDLE"

WORK="$(mktemp -d)"
MOUNT_DIR=""
cleanup() {
  if [[ -n "$MOUNT_DIR" && -d "$MOUNT_DIR" ]]; then
    hdiutil detach "$MOUNT_DIR" -force -quiet 2>/dev/null || true
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

if [[ "$FROM_SOURCE" -eq 1 ]]; then
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
  bash "$SCRIPT_DIR/build-app.sh" --arch "$ARCH_MODE" --no-dmg
  SRC_APP="$REPO_ROOT/build/mac/$APP_BUNDLE"
  if [[ ! -d "$SRC_APP" ]]; then
    echo "Error: Build did not produce $SRC_APP" >&2
    exit 1
  fi
else
  DMG_FILE="$WORK/TOTPCodesTray.dmg"
  SUMS_FILE="$WORK/SHA256SUMS.txt"
  echo "Downloading latest TOTP Codes Tray for macOS..."
  curl -fsSL "$DMG_URL" -o "$DMG_FILE"
  echo "Verifying SHA-256 checksum..."
  curl -fsSL "$SUMS_URL" -o "$SUMS_FILE"
  EXPECTED_SHA="$(awk '$2 == "TOTPCodesTray.dmg" || $2 == "*TOTPCodesTray.dmg" { print tolower($1); exit }' "$SUMS_FILE")"
  if [[ -z "$EXPECTED_SHA" ]]; then
    echo "Error: SHA256SUMS.txt did not contain an entry for TOTPCodesTray.dmg." >&2
    exit 1
  fi
  ACTUAL_SHA="$(shasum -a 256 "$DMG_FILE" | awk '{ print tolower($1) }')"
  if [[ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]]; then
    echo "Error: Checksum mismatch for TOTPCodesTray.dmg (expected $EXPECTED_SHA, got $ACTUAL_SHA)." >&2
    exit 1
  fi

  MOUNT_DIR="$WORK/mnt"
  mkdir -p "$MOUNT_DIR"
  hdiutil attach -nobrowse -readonly -mountpoint "$MOUNT_DIR" "$DMG_FILE" >/dev/null
  SRC_APP="$MOUNT_DIR/$APP_BUNDLE"
  if [[ ! -d "$SRC_APP" ]]; then
    echo "Error: $APP_BUNDLE not found inside downloaded DMG." >&2
    exit 1
  fi
fi

stop_app
mkdir -p "$DEST_DIR"
rm -rf "$TARGET_APP"
ditto "$SRC_APP" "$TARGET_APP"
xattr -dr com.apple.quarantine "$TARGET_APP" 2>/dev/null || true

if [[ -n "$MOUNT_DIR" ]]; then
  hdiutil detach "$MOUNT_DIR" -quiet 2>/dev/null || true
  MOUNT_DIR=""
fi

EXE="$TARGET_APP/Contents/MacOS/$APP_NAME"
if [[ "$AUTOSTART" -eq 1 ]]; then
  "$EXE" --autostart on
fi

echo "Installed $APP_NAME to $TARGET_APP"
if [[ "$START_APP" -eq 1 ]]; then
  open -n "$TARGET_APP"
  echo "Started $APP_NAME."
fi
