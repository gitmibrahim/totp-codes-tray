# TOTP Codes Tray

A lightweight, single-file Windows system tray app for 2FA (TOTP) codes. Built in pure C# 5 using the .NET Framework compiler that ships with Windows — **zero external dependencies**.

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
- **Local encrypted storage**: Secrets are encrypted with Windows **DPAPI** (`CurrentUser`) in `%APPDATA%\TOTP Codes Tray\accounts.dat`.
- **Light / dark theme** (plus automatic taskbar-matched monochrome tray icon).
- **Start with Windows** toggle in the tray menu.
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

## Security & Privacy

- All TOTP secrets are encrypted at rest with Windows DPAPI tied to your Windows user account.
- No telemetry or cloud sync. The only network request the app makes is checking GitHub for updates.
- Exported `otpauth://` and `otpauth-migration://` links contain unencrypted secrets — store or delete them carefully.
