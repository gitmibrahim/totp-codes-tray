# TOTP Codes Tray

A lightweight system tray app for 2FA (TOTP) codes on **Windows**, **Linux**, and **macOS**:
- **Windows**: single-file pure C# 5 app using the built-in .NET Framework compiler (`TotpTray.cs`) — **zero external dependencies**.
- **Linux**: native Python 3 + GTK 3 app (`linux/`) using OS libraries — **zero pip dependencies**, supporting both X11 and Wayland.
- **macOS**: native Swift + AppKit universal menu bar app (`mac/`) using built-in macOS frameworks (`Security`, `Carbon`, `AVFoundation`, `Vision`, `CoreImage`) — **zero external dependencies**.

## Screenshots

![TOTP Codes Tray key popup states](docs/screenshots/states-overview.png)

| Light theme | Dark theme | Copied (`Enter` / click) | Expiring (`<= 5s`) |
| :---: | :---: | :---: | :---: |
| ![Light theme](docs/screenshots/popup-light.png) | ![Dark theme](docs/screenshots/popup-dark.png) | ![Copied state](docs/screenshots/popup-copied.png) | ![Expiring countdown](docs/screenshots/popup-expiring.png) |

| Update available | Add account form | Empty state | Tray menu |
| :---: | :---: | :---: | :---: |
| ![Update header](docs/screenshots/popup-update-available.png) | ![Add form](docs/screenshots/popup-add-form.png) | ![Empty state](docs/screenshots/popup-empty.png) | ![Tray context menu](docs/screenshots/tray-menu.png) |

| Import (URL / QR) | Export accounts |
| :---: | :---: |
| ![Import dialog](docs/screenshots/dialog-import.png) | ![Export dialog](docs/screenshots/dialog-export.png) |

| Open shortcut | Update available dialog |
| :---: | :---: |
| ![Shortcut dialog](docs/screenshots/dialog-shortcut.png) | ![Update dialog](docs/screenshots/dialog-update.png) |

### System tray icon (adaptive dark / light)

| Windows taskbar | Linux top bar / panel |
| :---: | :---: |
| ![Windows system tray icon](docs/screenshots/tray-icon-windows.png) | ![Linux panel tray icon](docs/screenshots/tray-icon-linux.png) |

<sub>Screenshots use synthetic RFC 6238 demo accounts — no real secrets.</sub>

## Features

- **System tray popup** with live 30-second countdown bars and RFC 6238 / 4226 6-digit codes.
- **Fast keyboard workflow**:
  - Customizable global shortcut to toggle the popup (default: **`Win + T`** on Windows, **`Super + T`** on Linux, **`⌃⌘T`** (`Ctrl + Cmd + T`) on macOS — configurable from the tray menu).
  - `Up` / `Down` / `Home` / `End` to select an account.
  - **Type to focus**: start typing an account name to jump directly to the first matching row (keep typing to narrow, repeat the same letter to cycle through matches, `Backspace` to trim, resets after 1s).
  - **`Enter`** copies the selected code, closes the popup, and returns focus to the previous window so you can paste right away.
  - **`Esc`** closes the popup and restores focus.
- **Import & quick add accounts**:
  - Add single accounts manually with Name + Base32 key, or click the QR scan icon next to **Add account** to open the camera directly.
  - Click **Import** in the header to bulk import from `otpauth-migration://offline?data=...` (Google Authenticator) or `otpauth://totp/...` links.
  - **Built-in QR code scanner** (zero external dependencies — pure C# on Windows, Python/os helpers on Linux, Apple **Vision + CoreImage** on macOS):
    - **Scan screen** (drag-to-select overlay across monitors)
    - **Open camera** (live DirectShow webcam scanner with a large 16:9 preview, **Mirror** toggle, **Anti-glare** blackout backdrop, and glare-resistant decoding)
    - **Image file...** (`.png`, `.jpg`, `.jpeg`, `.bmp`, `.gif`)
    - **Paste image** (or press `Ctrl + V` with an image on the clipboard)
- **Export accounts** (**Export** button in the popup header or tray menu):
  - Export as a Google Authenticator migration link (`otpauth-migration://`) or standard `otpauth://totp/...` links (one per line).
  - Copy to clipboard or save to a text file.
- **Local encrypted storage**:
  - **Windows**: Secrets are encrypted with Windows **DPAPI** (`CurrentUser`) in `%APPDATA%\TOTP Codes Tray\accounts.dat`.
  - **Linux**: Secrets are encrypted with authenticated HMAC-SHA256-CTR using a key stored in the Linux Secret Service keyring (`libsecret` / `secret-tool`), with a `0600` local keyfile fallback when no keyring daemon is running, in `~/.config/totp-codes-tray/accounts.dat`.
  - **macOS**: Secrets are encrypted with authenticated HMAC-SHA256-CTR using a master key stored in the **macOS Keychain** (`Security.framework`, with a `0600` keyfile fallback), in `~/Library/Application Support/TOTP Codes Tray/accounts.dat`.
- **Light / dark theme** (plus automatic taskbar/panel-matched monochrome tray icon).
- **Start at login** toggle in the tray menu (**Start with Windows** / **Start at login**).
- **Automatic updates** from GitHub Releases (checks in the background and via **Check for updates...** in the tray menu, with one-click download, silent upgrade, and automatic restart).

## Download & Install

Download the latest **`TOTPCodesTraySetup.exe`** from [Releases](https://github.com/gitmibrahim/totp-codes-tray/releases/latest) and run it. No admin rights are required for a per-user install.

## Build from Source

No SDK or NuGet packages needed — `build.ps1` uses the built-in Windows .NET Framework 4 compiler (`csc.exe`):

```powershell
# Build, install locally with autostart enabled, and launch
powershell -ExecutionPolicy Bypass -File build.ps1

# Build the shippable setup wizard (requires Inno Setup 6; auto-installed via winget if missing)
powershell -ExecutionPolicy Bypass -File build.ps1 -Installer

# Remove the locally installed copy (keeps encrypted accounts in %APPDATA%)
powershell -ExecutionPolicy Bypass -File build.ps1 -Uninstall
```

## Linux Install & Usage

### Option 1: Ubuntu PPA (Launchpad)

```bash
sudo add-apt-repository ppa:muhammed-ibrahim/totp-codes-tray
sudo apt update
sudo apt install totp-codes-tray
```

### Option 2: Debian / Ubuntu `.deb` package

Download `totp-codes-tray_<version>_all.deb` from [Releases](https://github.com/gitmibrahim/totp-codes-tray/releases/latest) (attached automatically on `v*` tags by `.github/workflows/release.yml`), or build it locally on Linux / WSL:

```bash
bash linux/build-deb.sh
sudo apt install ./dist/totp-codes-tray_<version>_all.deb
```

### Option 3: Self-hosted APT repository (GitHub Pages)

Once `APT_GPG_PRIVATE_KEY` (and optional `APT_GPG_PASSPHRASE`) are set in GitHub Actions secrets and **Settings → Pages → Source** is set to **GitHub Actions**, every `v*` tag publishes a GPG-signed APT repository:

```bash
curl -fsSL https://gitmibrahim.github.io/totp-codes-tray/pubkey.gpg | sudo tee /etc/apt/keyrings/totp-codes-tray.gpg >/dev/null
echo "deb [signed-by=/etc/apt/keyrings/totp-codes-tray.gpg] https://gitmibrahim.github.io/totp-codes-tray stable main" | sudo tee /etc/apt/sources.list.d/totp-codes-tray.list
sudo apt update
sudo apt install totp-codes-tray
```

### Option 4: User install script

Install the system GTK 3 / PyGObject packages (no `pip` packages needed):

```bash
# Ubuntu / Debian
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 gir1.2-secret-1

# Fedora
sudo dnf install python3-gobject gtk3 libayatana-appindicator-gtk3 libsecret

# Arch Linux
sudo pacman -S python-gobject gtk3 libayatana-appindicator libsecret
```

Optional helpers for faster camera/screen QR scanning: `zbar-tools` (`zbarimg`), `gstreamer1.0-plugins-good` + `gir1.2-gstreamer-1.0` or `ffmpeg`, and `grim` (Wayland) / `scrot` or `gnome-screenshot` (X11).

Then install for your user (adds desktop entry, icons, `~/.local/bin/totp-codes-tray`, and enables autostart):

```bash
chmod +x linux/install.sh
./linux/install.sh

# Uninstall (keeps encrypted accounts in ~/.config/totp-codes-tray)
./linux/install.sh --uninstall
```

On **X11**, the global shortcut (default **`Super + T`**) works out of the box. On **Wayland**, bind your preferred shortcut in your desktop settings to:

```bash
totp-codes-tray --toggle
```

## macOS Install & Usage

### Option 1: One-line install (recommended, no Xcode or git clone needed)

Downloads the latest universal (`arm64` + `x86_64`) DMG, installs to `/Applications` (or `~/Applications`), clears the quarantine flag, enables autostart at login, and launches the app:

```bash
curl -fsSL https://raw.githubusercontent.com/gitmibrahim/totp-codes-tray/master/mac/install.sh | bash
```

To uninstall (keeps Keychain key and encrypted accounts):

```bash
curl -fsSL https://raw.githubusercontent.com/gitmibrahim/totp-codes-tray/master/mac/install.sh | bash -s -- --uninstall
```

### Option 2: Download DMG manually (Universal: Apple Silicon + Intel)

Download **`TOTPCodesTray.dmg`** from [Releases](https://github.com/gitmibrahim/totp-codes-tray/releases/latest), open it, and drag **TOTP Codes Tray** to **Applications**.

If macOS Gatekeeper warns about an unsigned (ad-hoc signed) app on first launch:

```bash
xattr -dr com.apple.quarantine "/Applications/TOTP Codes Tray.app"
```

### Option 3: Build & install from source

Requires only Xcode Command Line Tools (`xcode-select --install`) — no Homebrew, CocoaPods, or Swift packages:

```bash
chmod +x mac/build-app.sh mac/install.sh

# Build native binary, install to /Applications, enable LaunchAgent autostart, and launch
./mac/install.sh --from-source

# Install to ~/Applications instead (no admin needed)
./mac/install.sh --from-source --user

# Build the shippable universal DMG (arm64 + x86_64) -> dist/TOTPCodesTray.dmg
bash mac/build-app.sh

# Uninstall (keeps encrypted accounts in ~/Library/Application Support and Keychain)
./mac/install.sh --uninstall
```

- **Global shortcut**: Default **`⌃⌘T`** (`Ctrl + Cmd + T`) uses macOS Carbon `RegisterEventHotKey`, so it works globally **without** requiring Accessibility permission. Customize or disable it from the menu bar right-click menu.
- **CLI triggers**: `"/Applications/TOTP Codes Tray.app/Contents/MacOS/TOTP Codes Tray" --toggle` (or `--show`).
- **Menu bar icon**: Monochrome template `"2FA"` icon automatically adapts to light/dark menu bars.

## Versioning & Releasing

Windows, Linux, and macOS share a single [SemVer](https://semver.org/) version tracked in [`VERSION`](VERSION) and documented in [`CHANGELOG.md`](CHANGELOG.md) ([Keep a Changelog](https://keepachangelog.com/) format, with platform prefixes where relevant).

Every push to `master` automatically:
1. Detects the SemVer bump from commit messages since the last tag (`feat:` → minor, `feat!:` / `BREAKING CHANGE:` → major, everything else → patch).
2. Verifies parity and builds **all three** artifacts stamped with the new version: `TOTPCodesTraySetup.exe` (Windows), `totp-codes-tray_<ver>_all.deb` (Linux), and `TOTPCodesTray.dmg` (macOS universal).
3. Only after all builds pass, commits the bumped version files (`[skip ci]`), pushes the `vX.Y.Z` tag atomically, publishes a single GitHub Release with `SHA256SUMS.txt` and release notes, and updates the APT/PPA repos.

To push to `master` without cutting a release, include `[skip release]` in the commit message. You can also manage versions manually with:

```bash
python3 scripts/version.py check
python3 scripts/version.py bump patch   # or: minor | major | set X.Y.Z
```

## Security & Privacy

- All TOTP secrets are encrypted at rest tied to your user account (Windows DPAPI on Windows; Linux Secret Service keyring with `0600` keyfile fallback on Linux; macOS Keychain with `0600` keyfile fallback on macOS).
- No telemetry or cloud sync. The only network request the app makes is checking GitHub for updates.
- Exported `otpauth://` and `otpauth-migration://` links contain unencrypted secrets — store or delete them carefully.
