#!/usr/bin/env bash
# build-app.sh - Build native macOS "TOTP Codes Tray.app" and TOTPCodesTray.dmg
#
# Zero external dependencies — uses Xcode Command Line Tools (`swiftc`, `iconutil`,
# `codesign`, `lipo`, `hdiutil`).
#
# Usage:
#   bash mac/build-app.sh                  # Universal (arm64 + x86_64) .app + .dmg
#   bash mac/build-app.sh --arch native    # Current architecture only (faster local dev)
#   bash mac/build-app.sh --no-dmg         # Build .app bundle only
#   bash mac/build-app.sh --sign "-"       # Signing identity (default: ad-hoc "-")
#
# Optional env vars for Developer ID distribution:
#   CODESIGN_IDENTITY="Developer ID Application: ..."

set -euo pipefail

APP_NAME="TOTP Codes Tray"
APP_ID="totp-codes-tray"
BUNDLE_ID="com.gitmibrahim.totp-codes-tray"
MIN_MACOS="12.0"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
SRC_DIR="$SCRIPT_DIR/Sources"
BUILD_DIR="$REPO_ROOT/build/mac"
APP_DIR="$BUILD_DIR/${APP_NAME}.app"
CONTENTS="$APP_DIR/Contents"
MACOS_DIR="$CONTENTS/MacOS"
RES_DIR="$CONTENTS/Resources"
DIST_DIR="$REPO_ROOT/dist"
DMG_PATH="$DIST_DIR/TOTPCodesTray.dmg"

ARCH_MODE="universal"
BUILD_DMG=1
SIGN_IDENTITY="${CODESIGN_IDENTITY:--}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --arch)
      ARCH_MODE="${2:-}"
      shift 2
      ;;
    --no-dmg)
      BUILD_DMG=0
      shift
      ;;
    --sign)
      SIGN_IDENTITY="${2:-}"
      shift 2
      ;;
    -h|--help)
      sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Error: mac/build-app.sh must be run on macOS." >&2
  exit 1
fi

for tool in swiftc iconutil codesign; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Error: '$tool' not found. Install Xcode Command Line Tools: xcode-select --install" >&2
    exit 1
  fi
done

if [[ -f "$REPO_ROOT/VERSION" ]]; then
  VERSION="$(tr -d '[:space:]' < "$REPO_ROOT/VERSION")"
else
  VERSION="$(sed -n 's/.*static let appVersion = "\([0-9.]*\)".*/\1/p' "$SRC_DIR/TotpCore.swift" | head -n 1)"
fi

if [[ -z "$VERSION" ]]; then
  echo "Error: Could not determine app version." >&2
  exit 1
fi

echo "Building $APP_NAME v$VERSION (arch=$ARCH_MODE)..."

SOURCES=(
  "$SRC_DIR/TotpCore.swift"
  "$SRC_DIR/Art.swift"
  "$SRC_DIR/PlatformMac.swift"
  "$SRC_DIR/Dialogs.swift"
  "$SRC_DIR/PopupWindow.swift"
  "$SRC_DIR/main.swift"
)

FRAMEWORKS=(
  -framework AppKit
  -framework Foundation
  -framework Security
  -framework Carbon
  -framework AVFoundation
  -framework CoreMedia
  -framework CoreVideo
  -framework CoreImage
  -framework CoreGraphics
  -framework Vision
  -framework QuartzCore
  -framework UniformTypeIdentifiers
)

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

compile_target() {
  local arch="$1"
  local out="$2"
  echo "  -> Compiling $arch..."
  swiftc \
    -O \
    -swift-version 5 \
    -target "${arch}-apple-macos${MIN_MACOS}" \
    "${FRAMEWORKS[@]}" \
    -o "$out" \
    "${SOURCES[@]}"
}

rm -rf "$APP_DIR"
mkdir -p "$MACOS_DIR" "$RES_DIR"

HOST_ARCH="$(uname -m)"
if [[ "$ARCH_MODE" == "universal" ]]; then
  compile_target "arm64" "$WORK/bin-arm64"
  compile_target "x86_64" "$WORK/bin-x86_64"
  lipo -create -output "$MACOS_DIR/$APP_NAME" "$WORK/bin-arm64" "$WORK/bin-x86_64"
  HOST_BIN="$WORK/bin-${HOST_ARCH}"
  if [[ ! -x "$HOST_BIN" ]]; then
    HOST_BIN="$MACOS_DIR/$APP_NAME"
  fi
elif [[ "$ARCH_MODE" == "native" ]]; then
  compile_target "$HOST_ARCH" "$MACOS_DIR/$APP_NAME"
  HOST_BIN="$MACOS_DIR/$APP_NAME"
elif [[ "$ARCH_MODE" == "arm64" || "$ARCH_MODE" == "x86_64" ]]; then
  compile_target "$ARCH_MODE" "$MACOS_DIR/$APP_NAME"
  HOST_BIN="$MACOS_DIR/$APP_NAME"
else
  echo "Error: Invalid --arch '$ARCH_MODE' (expected: universal, native, arm64, x86_64)." >&2
  exit 1
fi
chmod 755 "$MACOS_DIR/$APP_NAME"

# Generate AppIcon.icns using the compiled binary's pure-Swift pixel-art renderer
ICONSET="$WORK/AppIcon.iconset"
"$HOST_BIN" --write-iconset "$ICONSET"
iconutil -c icns -o "$RES_DIR/AppIcon.icns" "$ICONSET"

# Info.plist
cat > "$CONTENTS/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleDisplayName</key>
    <string>${APP_NAME}</string>
    <key>CFBundleExecutable</key>
    <string>${APP_NAME}</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>CFBundleIdentifier</key>
    <string>${BUNDLE_ID}</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>${APP_NAME}</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>${VERSION}</string>
    <key>CFBundleVersion</key>
    <string>${VERSION}</string>
    <key>LSMinimumSystemVersion</key>
    <string>${MIN_MACOS}</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSCameraUsageDescription</key>
    <string>TOTP Codes Tray uses the camera to scan 2FA QR codes from your phone.</string>
    <key>NSHumanReadableCopyright</key>
    <string>Copyright © TOTP Codes Tray. Licensed under GPL-3.0.</string>
</dict>
</plist>
EOF

# Sign app bundle (ad-hoc by default, or Developer ID if CODESIGN_IDENTITY is set)
if [[ "$SIGN_IDENTITY" == "-" ]]; then
  codesign --force --deep --sign - "$APP_DIR"
else
  codesign --force --deep --options runtime --timestamp --sign "$SIGN_IDENTITY" "$APP_DIR"
fi

echo "Built app bundle: $APP_DIR"
lipo -info "$MACOS_DIR/$APP_NAME" || true

if [[ "$BUILD_DMG" -eq 1 ]]; then
  mkdir -p "$DIST_DIR"
  DMG_STAGE="$WORK/dmg-stage"
  mkdir -p "$DMG_STAGE"
  ditto "$APP_DIR" "$DMG_STAGE/${APP_NAME}.app"
  ln -s /Applications "$DMG_STAGE/Applications"

  rm -f "$DMG_PATH"
  hdiutil create \
    -volname "$APP_NAME" \
    -srcfolder "$DMG_STAGE" \
    -ov \
    -format UDZO \
    "$DMG_PATH" >/dev/null

  if [[ "$SIGN_IDENTITY" != "-" ]]; then
    codesign --force --sign "$SIGN_IDENTITY" --timestamp "$DMG_PATH"
  fi
  echo "Built installer DMG: $DMG_PATH"
fi
