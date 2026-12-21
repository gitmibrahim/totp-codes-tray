# TOTP Codes Tray

A lightweight system tray app for 2FA (TOTP) codes on **Windows** and **Linux**:
- **Windows**: single-file pure C# 5 app using the built-in .NET Framework compiler (`TotpTray.cs`) — **zero external dependencies**.
- **Linux**: native Python 3 + GTK 3 app (`linux/`) using OS libraries — **zero pip dependencies**, supporting both X11 and Wayland.

## Screenshots

![TOTP Codes Tray states overview across Linux GTK 3 and Windows WinForms](docs/screenshots/states-overview.png)

### Linux (GTK 3)

| Light theme | Dark theme | Copied (`Enter` / click) | Expiring (`<= 5s`) |
| :---: | :---: | :---: | :---: |
| ![Linux light theme](docs/screenshots/linux/popup-light.png) | ![Linux dark theme](docs/screenshots/linux/popup-dark.png) | ![Linux copied state](docs/screenshots/linux/popup-copied.png) | ![Linux expiring countdown](docs/screenshots/linux/popup-expiring.png) |

| Update available | Add account form | Empty state | Tray menu |
| :---: | :---: | :---: | :---: |
| ![Linux update header](docs/screenshots/linux/popup-update-available.png) | ![Linux add form](docs/screenshots/linux/popup-add-form.png) | ![Linux empty state](docs/screenshots/linux/popup-empty.png) | ![Linux tray context menu](docs/screenshots/linux/tray-menu.png) |

| Import (URL / QR) | Export accounts |
| :---: | :---: |
| ![Linux import dialog](docs/screenshots/linux/dialog-import.png) | ![Linux export dialog](docs/screenshots/linux/dialog-export.png) |

| Open shortcut | Update available dialog |
| :---: | :---: |
| ![Linux shortcut dialog](docs/screenshots/linux/dialog-shortcut.png) | ![Linux update dialog](docs/screenshots/linux/dialog-update.png) |

### Windows (WinForms)

| Light theme | Dark theme | Copied (`Enter` / click) | Expiring (`<= 5s`) |
| :---: | :---: | :---: | :---: |
| ![Windows light theme](docs/screenshots/windows/popup-light.png) | ![Windows dark theme](docs/screenshots/windows/popup-dark.png) | ![Windows copied state](docs/screenshots/windows/popup-copied.png) | ![Windows expiring countdown](docs/screenshots/windows/popup-expiring.png) |

| Update available | Add account form | Empty state | Tray menu |
| :---: | :---: | :---: | :---: |
| ![Windows update header](docs/screenshots/windows/popup-update-available.png) | ![Windows add form](docs/screenshots/windows/popup-add-form.png) | ![Windows empty state](docs/screenshots/windows/popup-empty.png) | ![Windows tray context menu](docs/screenshots/windows/tray-menu.png) |

| Import (URL / QR) | Export accounts |
| :---: | :---: |
| ![Windows import dialog](docs/screenshots/windows/dialog-import.png) | ![Windows export dialog](docs/screenshots/windows/dialog-export.png) |

| Open shortcut | Update available dialog |
| :---: | :---: |
| ![Windows shortcut dialog](docs/screenshots/windows/dialog-shortcut.png) | ![Windows update dialog](docs/screenshots/windows/dialog-update.png) |

<sub>All screenshots use synthetic RFC 6238 demo accounts — no real secrets.</sub>

## Features

- **System tray popup** with live 30-second countdown bars and RFC 6238 / 4226 6-digit codes.
- **Fast keyboard workflow**:
  - Customizable global shortcut to toggle the popup (default: **`Win + T`**, configurable from the tray menu).
  - `Up` / `Down` / `Home` / `End` to select an account.
  - **`Enter`** copies the selected code, closes the popup, and returns focus to the previous window so you can paste right away.
  - **`Esc`** closes the popup and restores focus.
- **Import accounts**:
  - Add single accounts manually with Name + Base32 key.
  - Bulk import from `otpauth-migration://offline?data=...` (Google Authenticator) or `otpauth://totp/...` links.
  - Built-in **QR code scanner** (pure C#, zero dependencies):
    - **Scan screen** (drag-to-select overlay across monitors)
    - **Open camera** (live DirectShow webcam scanner with a large 16:9 preview, **Mirror** toggle, **Anti-glare** blackout backdrop, and glare-resistant decoding)
    - **Image file...** (`.png`, `.jpg`, `.jpeg`, `.bmp`, `.gif`)
    - **Paste image** (or press `Ctrl + V` with an image on the clipboard)
- **Export accounts** (45° arrow button in the popup footer or tray menu):
  - Export as a Google Authenticator migration link (`otpauth-migration://`) or standard `otpauth://totp/...` links (one per line).
  - Copy to clipboard or save to a text file.
- **Local encrypted storage**:
  - **Windows**: Secrets are encrypted with Windows **DPAPI** (`CurrentUser`) in `%APPDATA%\TOTP Codes Tray\accounts.dat`.
  - **Linux**: Secrets are encrypted with authenticated HMAC-SHA256-CTR using a key stored in the Linux Secret Service keyring (`libsecret` / `secret-tool`), with a `0600` local keyfile fallback when no keyring daemon is running, in `~/.config/totp-codes-tray/accounts.dat`.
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

## Versioning & Releasing

Windows and Linux share a single [SemVer](https://semver.org/) version tracked in [`VERSION`](VERSION) and documented in [`CHANGELOG.md`](CHANGELOG.md) ([Keep a Changelog](https://keepachangelog.com/) format, with platform prefixes where relevant).

Every push to `master` automatically:
1. Detects the SemVer bump from commit messages since the last tag (`feat:` → minor, `feat!:` / `BREAKING CHANGE:` → major, everything else → patch).
2. Verifies parity and builds **both** `TOTPCodesTraySetup.exe` (Windows) and `totp-codes-tray_<ver>_all.deb` (Linux) stamped with the new version.
3. Only after both builds pass, commits the bumped version files (`[skip ci]`), pushes the `vX.Y.Z` tag atomically, publishes a single GitHub Release with `SHA256SUMS.txt` and release notes, and updates the APT/PPA repos.

To push to `master` without cutting a release, include `[skip release]` in the commit message. You can also manage versions manually with:

```bash
python3 scripts/version.py check
python3 scripts/version.py bump patch   # or: minor | major | set X.Y.Z
```

## Security & Privacy

- All TOTP secrets are encrypted at rest tied to your user account (Windows DPAPI on Windows; Linux Secret Service keyring with `0600` keyfile fallback on Linux).
- No telemetry or cloud sync. The only network request the app makes is checking GitHub for updates.
- Exported `otpauth://` and `otpauth-migration://` links contain unencrypted secrets — store or delete them carefully.
