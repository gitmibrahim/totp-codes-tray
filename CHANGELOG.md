# Changelog

All notable changes to **TOTP Codes Tray** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Windows, Linux, and macOS share a single version number tracked in [`VERSION`](VERSION);
platform-specific entries are prefixed with **Windows**, **Linux**, or **macOS**.

## [Unreleased]

## [1.8.3] - 2026-12-27

### Fixed
- enable Delete key, prevent duplicate Ubuntu tray icons, and truncate status text

## [1.8.2] - 2026-12-27

### Fixed
- align delete icon hit-test with allocated width and stop double-click propagation

## [1.8.1] - 2026-12-27

### Fixed
- fix shortcut registration, enable .deb updates, and stop Wayland resize loop

### Changed
- add delay and progressive backoff for Launchpad PPA uploads [skip release]

## [1.8.0] - 2026-12-27

### Added
- polish Undo flow and animate popup height transitions
- animate popup height smoothly on add, delete, and undo [skip release]
- replace QR with 10s fading Undo persisted across restarts [skip release]

### Fixed
- auto-focus Undo button when reopening popup [skip release]
- prevent record overlap on restore and auto-focus Undo button [skip release]
- lock popup height on delete until closed to prevent jumping [skip release]
- show Deleted status in red and fade Restored status over 3s [skip release]
- style Undo button in blue, widen to prevent clipping, and slide QR icon left [skip release]

### Changed
- update tracked Windows build and installer artifacts [skip release]

## [1.7.0] - 2026-12-27

### Added
- delete accounts via right-click menu or hover trash icon with timed Undo
- show clipboard checkmark on copied row for 5s [skip release]

## [1.6.0] - 2026-12-25

### Added
- pulse clipboard tray icon in blue for 3s on copy

## [1.5.0] - 2026-12-24

### Added
- close immediately on copy and fade clipboard tray icon back to 2FA over 2s

## [1.4.0] - 2026-12-23

### Added
- copy, flash Copied feedback for 400ms, and close on click or Enter

## [1.3.3] - 2026-12-23

### Fixed
- remove focus outline border around account list

### Changed
- use macos-15-intel runner to avoid arm64 capacity timeouts

## [1.3.2] - 2026-12-22

### Fixed
- harden security, prevent data loss, and enable full Tab navigation

## [1.3.1] - 2026-12-21

### Fixed
- close popup and restore focus on Escape from any control

### Changed
- use macos-15, parallel universal Swift builds, module cache, and ULFO DMG

## [1.3.0] - 2026-12-21

### Added
- **All**: Type-to-focus (incremental prefix search) in the account list — typing focuses the first matching account (case-insensitive), keeps narrowing as you type, cycles through matches when repeating the same letter, supports `Backspace`, and resets after 1 second or on navigation/click.

## [1.2.1] - 2026-12-21

### Fixed
- **macOS**: Prevent `FlippedView.draw(_:)` from filling outside its bounds (fixes header bar, border, and TOTP codes being painted over by the footer background on macOS 14+ where `NSView.clipsToBounds` defaults to `false`). Enable `clipsToBounds` on macOS 14+ for `FlippedView`, `CodeListView`, and `CountdownStripView`, and refresh popup views on relayout.
- **All**: Allow spaces in manually added account names (`^[A-Za-z0-9 ._-]+$`).

## [1.2.0] - 2026-12-21

### Added
- **macOS**: Native Swift + AppKit universal menu bar app (`mac/`) with zero external dependencies — monochrome template `"2FA"` menu bar icon, 278px floating popup with live 30s countdown bar & firework sparkles, light/dark theme, macOS Keychain-backed encrypted storage (`0600` keyfile fallback), Carbon global hotkey (`⌃⌘T`, no Accessibility permission required), `otpauth://` and `otpauth-migration://` import/export, Vision + CoreImage QR scanner (interactive screen region, live AVFoundation camera with Mirror & Anti-glare backdrop, image file, clipboard paste), LaunchAgent autostart, and GitHub Releases auto-updater.
- **macOS**: Universal build & DMG packaging script (`mac/build-app.sh`), installer/uninstaller (`mac/install.sh`), cross-platform version parity in `scripts/version.py`, and CI `build-macos` job in `.github/workflows/release.yml` publishing `TOTPCodesTray.dmg`.

## [1.1.1] - 2026-12-21

### Fixed
- **Windows**: Use logical `Cursor.Position` instead of raw `WH_MOUSE_LL` physical coordinates in the outside-click mouse hook so clicks on popup buttons (including quick QR scan) aren't dismissed early on DPI-scaled displays (e.g. 125%/150%).

## [1.1.0] - 2026-12-21

### Added
- persistent Import/Export header and quick camera QR scan

### Changed
- Add Windows and Linux tray icon screenshots [skip release]
- Consolidate screenshots to single Windows set [skip release]
- Add Windows and Linux tray screenshots and AppStream metadata [skip release]

## [1.0.15] - 2026-12-21

### Changed
- Move available update button to blue top header bar

## [1.0.14] - 2026-12-20

### Added
- **All**: Unified single-source-of-truth versioning (`VERSION`, `CHANGELOG.md`, `scripts/version.py`) and cross-platform CI release workflow (`.github/workflows/release.yml`) that verifies version parity and publishes Windows and Linux artifacts together with `SHA256SUMS.txt`.

### Fixed
- **Windows**: Scan recent GitHub releases when `/releases/latest` lacks a `.exe` asset (e.g. Linux-only releases), skipping drafts and prereleases, so updates are no longer missed.

## [1.0.13] - 2026-12-20

### Added
- **Linux**: Auto-restart running user tray instances during `.deb` package upgrade (`debian/postinst`).
- **Linux**: Automated Launchpad PPA uploads (`noble` and `resolute`) with retry on transient FTP errors.

## [1.0.12] - 2026-12-20

### Fixed
- **Linux**: Auto-register global shortcut via GNOME `gsettings` and XDG Desktop Portal.
- **Linux**: Switch tray icon to StatusNotifierItem + dbusmenu with `ItemIsMenu=false` for proper activation.
- **Linux**: Open popup on cold start when invoked with `--show` or `--toggle`.

## [1.0.11] - 2026-12-20

### Added
- **Linux**: Initial GTK 3 tray app, `.deb` packaging, Ubuntu Launchpad PPA documentation, and GPL-3.0 `LICENSE`.

### Changed
- **Windows**: Horizontal countdown bar and sparkles above the seconds counter.

## [1.0.10] - 2026-12-19

### Changed
- **Windows**: Bolder centered countdown timer and wrap-around Up/Down navigation.

## [1.0.9] - 2026-12-19

### Changed
- **Windows**: Dedicated countdown line, focused **Download & Install** button, and sharper 2FA icon.

## [1.0.8] - 2026-12-19

### Changed
- **Windows**: Seamless 3px edge countdown bar overlaid on full-width rows with footer timer.

## [1.0.7] - 2026-12-19

### Changed
- **Windows**: Seamless borderless countdown rail with blue/red last-5s color.

## [1.0.6] - 2026-12-19

### Changed
- **Windows**: Continuous hue shift and thinner smooth countdown bar with fireworks only.

## [1.0.5] - 2026-12-19

### Added
- **Windows**: Left-side countdown rail with hue shift and firework sparkles.

## [1.0.4] - 2026-12-19

### Changed
- **Windows**: Single pinned 30s countdown header and cleaner account rows.

## [1.0.3] - 2026-12-19

### Fixed
- **Windows**: Reliably close tray popup when clicking outside.

## [1.0.2] - 2026-12-19

### Changed
- **Windows**: Focus key input when empty and show **Update** button inside tray popup.

## [1.0.1] - 2026-12-19

### Added
- **Windows**: QR scanner (screen, image, camera with anti-glare backdrop), export, `Win+T` global hotkey, `Enter` copy-and-close, auto-updater, and `README.md`.
