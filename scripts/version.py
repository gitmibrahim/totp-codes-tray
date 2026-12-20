#!/usr/bin/env python3
"""Single-source-of-truth version manager for TOTP Codes Tray (Windows + Linux).

Uses only the Python standard library.

Commands:
    check [--tag vX.Y.Z]       Verify all platform files match VERSION (and optional git tag)
    show                       Print current version from VERSION
    set X.Y.Z                  Sync VERSION, TotpTray.cs, linux/totp_core.py, debian/changelog, CHANGELOG.md
    bump {patch|minor|major}   Increment SemVer and run `set`
    notes [X.Y.Z]              Print the Markdown release notes section from CHANGELOG.md
"""

from __future__ import annotations

import argparse
import datetime
import email.utils
import pathlib
import re
import sys
from typing import List, Optional, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"
WIN_SRC = ROOT / "TotpTray.cs"
LINUX_CORE = ROOT / "linux" / "totp_core.py"
DEB_CHANGELOG = ROOT / "debian" / "changelog"
CHANGELOG_MD = ROOT / "CHANGELOG.md"

SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
DEB_PKG = "totp-codes-tray"
DEB_MAINTAINER = "Muhammed Ibrahim <muhammed.ibrahim.me@gmail.com>"


def parse_semver(value: str) -> Tuple[int, int, int]:
    m = SEMVER_RE.match(value.strip())
    if not m:
        raise ValueError(f"Invalid SemVer '{value}' (expected MAJOR.MINOR.PATCH, e.g. 1.0.14)")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def read_version_file() -> str:
    if not VERSION_FILE.is_file():
        raise FileNotFoundError(f"Missing {VERSION_FILE}")
    raw = VERSION_FILE.read_text(encoding="utf-8").strip()
    parse_semver(raw)
    return raw


def read_windows_versions() -> Tuple[Optional[str], Optional[str]]:
    text = WIN_SRC.read_text(encoding="utf-8")
    m_asm = re.search(r'\[assembly:\s*AssemblyVersion\("([\d.]+)"\)\]', text)
    m_file = re.search(r'\[assembly:\s*AssemblyFileVersion\("([\d.]+)"\)\]', text)
    return (
        m_asm.group(1) if m_asm else None,
        m_file.group(1) if m_file else None,
    )


def read_linux_version() -> Optional[str]:
    text = LINUX_CORE.read_text(encoding="utf-8")
    m = re.search(r'^APP_VERSION\s*=\s*"([\d.]+)"', text, flags=re.MULTILINE)
    return m.group(1) if m else None


def read_debian_upstream_version() -> Optional[str]:
    text = DEB_CHANGELOG.read_text(encoding="utf-8").lstrip()
    m = re.match(r"^\S+\s+\(([^)\s]+)\)", text)
    if not m:
        return None
    full_ver = m.group(1)
    # Strip Debian revision (e.g. 1.0.13-1~noble1 -> 1.0.13)
    return full_ver.split("-", 1)[0]


def extract_changelog_section(version: str) -> Optional[str]:
    if not CHANGELOG_MD.is_file():
        return None
    text = CHANGELOG_MD.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"^##\s+\[{re.escape(version)}\](?:\s*-\s*\d{{4}}-\d{{2}}-\d{{2}})?\s*$(.*?)(?=^##\s+|\Z)",
        flags=re.MULTILINE | re.DOTALL,
    )
    m = pattern.search(text)
    if not m:
        return None
    return m.group(1).strip()


def cmd_show() -> int:
    print(read_version_file())
    return 0


def cmd_check(tag: Optional[str]) -> int:
    errors: List[str] = []
    ver = read_version_file()
    expected_win = f"{ver}.0"

    asm_ver, file_ver = read_windows_versions()
    if asm_ver != expected_win:
        errors.append(f"TotpTray.cs AssemblyVersion is '{asm_ver}', expected '{expected_win}'")
    if file_ver != expected_win:
        errors.append(f"TotpTray.cs AssemblyFileVersion is '{file_ver}', expected '{expected_win}'")

    linux_ver = read_linux_version()
    if linux_ver != ver:
        errors.append(f"linux/totp_core.py APP_VERSION is '{linux_ver}', expected '{ver}'")

    deb_ver = read_debian_upstream_version()
    if deb_ver != ver:
        errors.append(f"debian/changelog top upstream version is '{deb_ver}', expected '{ver}'")

    notes = extract_changelog_section(ver)
    if notes is None:
        errors.append(f"CHANGELOG.md is missing a '## [{ver}]' section")

    if tag is not None:
        clean_tag = tag.strip()
        if clean_tag.startswith("refs/tags/"):
            clean_tag = clean_tag[len("refs/tags/"):]
        expected_tag = f"v{ver}"
        if clean_tag != expected_tag:
            errors.append(f"Git tag '{clean_tag}' does not match VERSION ('{expected_tag}')")

    if errors:
        print("Version check FAILED:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(f"Version check OK: {ver} (Windows {expected_win}, Linux {ver}, Debian {ver}, CHANGELOG present)")
    return 0


def update_windows_source(ver: str) -> None:
    text = WIN_SRC.read_text(encoding="utf-8")
    win_ver = f"{ver}.0"
    new_text, n_asm = re.subn(
        r'(\[assembly:\s*AssemblyVersion\(")[\d.]+("\)\])',
        rf"\g<1>{win_ver}\g<2>",
        text,
        count=1,
    )
    new_text, n_file = re.subn(
        r'(\[assembly:\s*AssemblyFileVersion\(")[\d.]+("\)\])',
        rf"\g<1>{win_ver}\g<2>",
        new_text,
        count=1,
    )
    if n_asm != 1 or n_file != 1:
        raise RuntimeError("Could not locate AssemblyVersion / AssemblyFileVersion in TotpTray.cs")
    WIN_SRC.write_text(new_text, encoding="utf-8")


def update_linux_source(ver: str) -> None:
    text = LINUX_CORE.read_text(encoding="utf-8")
    new_text, n = re.subn(
        r'^(APP_VERSION\s*=\s*")[\d.]+(")',
        rf"\g<1>{ver}\g<2>",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if n != 1:
        raise RuntimeError("Could not locate APP_VERSION in linux/totp_core.py")
    LINUX_CORE.write_text(new_text, encoding="utf-8")


def promote_changelog_md(ver: str, today: str) -> str:
    """Promote ## [Unreleased] content to ## [ver] - YYYY-MM-DD and return bullets."""
    text = CHANGELOG_MD.read_text(encoding="utf-8")
    if extract_changelog_section(ver) is not None:
        return extract_changelog_section(ver) or ""

    unreleased_re = re.compile(
        r"^(##\s+\[Unreleased\]\s*$)(.*?)(?=^##\s+|\Z)",
        flags=re.MULTILINE | re.DOTALL,
    )
    m = unreleased_re.search(text)
    if not m:
        raise RuntimeError("CHANGELOG.md is missing a '## [Unreleased]' section")

    body = m.group(2).strip()
    if not body:
        body = f"### Changed\n- Release {ver}."

    replacement = f"## [Unreleased]\n\n## [{ver}] - {today}\n\n{body}\n\n"
    new_text = text[: m.start()] + replacement + text[m.end() :].lstrip("\n")
    CHANGELOG_MD.write_text(new_text, encoding="utf-8")
    return body


def changelog_bullets_for_debian(md_section: str, ver: str) -> List[str]:
    bullets: List[str] = []
    for line in md_section.splitlines():
        s = line.strip()
        if s.startswith("- "):
            # Strip simple Markdown bold markers for clean Debian changelog prose
            item = re.sub(r"\*\*([^*]+)\*\*", r"\1", s[2:].strip())
            item = item.replace("`", "")
            bullets.append(item)
    return bullets or [f"Release {ver}."]


def update_debian_changelog(ver: str, bullets: List[str]) -> None:
    text = DEB_CHANGELOG.read_text(encoding="utf-8").strip()
    blocks = re.split(r"\n(?=\S+\s+\()", text) if text else []
    top = blocks[0] if blocks else ""
    m_hdr = re.match(r"^(\S+)\s+\(([^)]+)\)\s+([^;]+);\s*urgency=.*", top)
    if m_hdr and m_hdr.group(2).split("-", 1)[0] == ver:
        # Already has top entry for this upstream version; keep existing bullets
        return

    now = email.utils.formatdate(localtime=True)
    bullet_lines = "\n".join(f"  * {b}" for b in bullets)
    entry = (
        f"{DEB_PKG} ({ver}-1~noble1) noble; urgency=medium\n\n"
        f"{bullet_lines}\n\n"
        f" -- {DEB_MAINTAINER}  {now}"
    )
    blocks.insert(0, entry)
    DEB_CHANGELOG.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")


def cmd_set(target: str) -> int:
    parse_semver(target)
    today = datetime.date.today().isoformat()

    VERSION_FILE.write_text(target + "\n", encoding="utf-8")
    update_windows_source(target)
    update_linux_source(target)
    section = promote_changelog_md(target, today)
    bullets = changelog_bullets_for_debian(section, target)
    update_debian_changelog(target, bullets)

    print(f"Updated all version files to {target}.")
    return cmd_check(None)


def cmd_bump(part: str) -> int:
    major, minor, patch = parse_semver(read_version_file())
    if part == "major":
        target = f"{major + 1}.0.0"
    elif part == "minor":
        target = f"{major}.{minor + 1}.0"
    elif part == "patch":
        target = f"{major}.{minor}.{patch + 1}"
    else:
        raise ValueError(f"Unknown bump part: {part}")
    return cmd_set(target)


def cmd_notes(version: Optional[str]) -> int:
    ver = version.lstrip("v") if version else read_version_file()
    notes = extract_changelog_section(ver)
    if not notes:
        print(f"No CHANGELOG.md section found for version {ver}", file=sys.stderr)
        return 1
    print(notes)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage versions across Windows and Linux.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="Validate version parity across all files")
    p_check.add_argument("--tag", default=None, help="Verify git tag matches VERSION (e.g. v1.0.14)")

    sub.add_parser("show", help="Print the current version from VERSION")

    p_set = sub.add_parser("set", help="Set exact SemVer (X.Y.Z) everywhere")
    p_set.add_argument("version")

    p_bump = sub.add_parser("bump", help="Bump SemVer part everywhere")
    p_bump.add_argument("part", choices=("patch", "minor", "major"))

    p_notes = sub.add_parser("notes", help="Extract CHANGELOG.md notes for a version")
    p_notes.add_argument("version", nargs="?", default=None)

    args = parser.parse_args()
    try:
        if args.cmd == "check":
            return cmd_check(args.tag)
        if args.cmd == "show":
            return cmd_show()
        if args.cmd == "set":
            return cmd_set(args.version)
        if args.cmd == "bump":
            return cmd_bump(args.part)
        if args.cmd == "notes":
            return cmd_notes(args.version)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
