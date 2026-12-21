#!/usr/bin/env python3
"""Single-source-of-truth version manager for TOTP Codes Tray (Windows + Linux + macOS).

Uses only the Python standard library.

Commands:
    check [--tag vX.Y.Z]       Verify all platform files match VERSION (and optional git tag)
    show                       Print current version from VERSION
    next {patch|minor|major}   Print the next SemVer without modifying files
    detect-bump [RANGE]        Inspect git commits and print major|minor|patch
    set X.Y.Z [--notes-file F] [--date D]
                               Sync VERSION, TotpTray.cs, linux/totp_core.py, mac/Sources/TotpCore.swift, debian/changelog, CHANGELOG.md
    bump {patch|minor|major} [--notes-file F] [--date D]
                               Increment SemVer and run `set`
    notes [X.Y.Z]              Print the Markdown release notes section from CHANGELOG.md
    unreleased-or-commits [RANGE]
                               Print [Unreleased] notes if non-empty, else format git commits as Markdown
"""

from __future__ import annotations

import argparse
import datetime
import email.utils
import pathlib
import re
import subprocess
import sys
from typing import List, Optional, Tuple

ROOT = pathlib.Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"
WIN_SRC = ROOT / "TotpTray.cs"
LINUX_CORE = ROOT / "linux" / "totp_core.py"
MAC_CORE = ROOT / "mac" / "Sources" / "TotpCore.swift"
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


def read_mac_version() -> Optional[str]:
    text = MAC_CORE.read_text(encoding="utf-8")
    m = re.search(r'^\s*static\s+let\s+appVersion\s*=\s*"([\d.]+)"', text, flags=re.MULTILINE)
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

    mac_ver = read_mac_version()
    if mac_ver != ver:
        errors.append(f"mac/Sources/TotpCore.swift appVersion is '{mac_ver}', expected '{ver}'")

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

    print(f"Version check OK: {ver} (Windows {expected_win}, Linux {ver}, macOS {ver}, Debian {ver}, CHANGELOG present)")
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


def update_mac_source(ver: str) -> None:
    text = MAC_CORE.read_text(encoding="utf-8")
    new_text, n = re.subn(
        r'^(\s*static\s+let\s+appVersion\s*=\s*")[\d.]+(")',
        rf"\g<1>{ver}\g<2>",
        text,
        count=1,
        flags=re.MULTILINE,
    )
    if n != 1:
        raise RuntimeError("Could not locate appVersion in mac/Sources/TotpCore.swift")
    MAC_CORE.write_text(new_text, encoding="utf-8")


def promote_changelog_md(ver: str, today: str, fallback_notes: Optional[str] = None) -> str:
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
        body = (fallback_notes or "").strip() or f"### Changed\n- Release {ver}."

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


def _compute_next_version(current: str, part: str) -> str:
    major, minor, patch = parse_semver(current)
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    if part == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"Unknown bump part: {part}")


def _git_commits(rev_range: Optional[str]) -> List[Tuple[str, str]]:
    """Return list of (subject, body) tuples for commits in rev_range."""
    sep_field = "\x1f"
    sep_rec = "\x1e"
    args = ["git", "log", f"--pretty=format:%s{sep_field}%b{sep_rec}"]
    if rev_range:
        args.append(rev_range)
    else:
        args.extend(["-n", "1"])
    res = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        return []
    commits: List[Tuple[str, str]] = []
    for raw in res.stdout.split(sep_rec):
        raw = raw.strip()
        if not raw:
            continue
        if sep_field in raw:
            subj, body = raw.split(sep_field, 1)
        else:
            subj, body = raw, ""
        subj = subj.strip()
        if not subj or subj.startswith("chore(release):"):
            continue
        commits.append((subj, body.strip()))
    return commits


def _detect_bump_from_commits(commits: List[Tuple[str, str]]) -> str:
    bump = "patch"
    breaking_subj_re = re.compile(r"^[a-zA-Z]+(?:\([^)]+\))?!:")
    feat_subj_re = re.compile(r"^feat(?:\([^)]+\))?:")
    for subj, body in commits:
        if breaking_subj_re.match(subj) or "BREAKING CHANGE:" in body or "BREAKING-CHANGE:" in body:
            return "major"
        if feat_subj_re.match(subj):
            bump = "minor"
    return bump


def _format_commits_as_markdown(commits: List[Tuple[str, str]]) -> str:
    added: List[str] = []
    fixed: List[str] = []
    changed: List[str] = []
    feat_re = re.compile(r"^feat(?:\([^)]+\))?!?:\s*", re.IGNORECASE)
    fix_re = re.compile(r"^fix(?:\([^)]+\))?!?:\s*", re.IGNORECASE)
    other_re = re.compile(r"^(?:perf|refactor|chore|docs|style|test|build|ci)(?:\([^)]+\))?!?:\s*", re.IGNORECASE)
    for subj, _body in commits:
        if feat_re.match(subj):
            added.append(feat_re.sub("", subj).strip())
        elif fix_re.match(subj):
            fixed.append(fix_re.sub("", subj).strip())
        else:
            changed.append(other_re.sub("", subj).strip())
    sections: List[str] = []
    if added:
        sections.append("### Added\n" + "\n".join(f"- {item}" for item in added))
    if fixed:
        sections.append("### Fixed\n" + "\n".join(f"- {item}" for item in fixed))
    if changed:
        sections.append("### Changed\n" + "\n".join(f"- {item}" for item in changed))
    return "\n\n".join(sections)


def cmd_next(part: str) -> int:
    print(_compute_next_version(read_version_file(), part))
    return 0


def cmd_detect_bump(rev_range: Optional[str]) -> int:
    print(_detect_bump_from_commits(_git_commits(rev_range)))
    return 0


def cmd_unreleased_or_commits(rev_range: Optional[str]) -> int:
    if CHANGELOG_MD.is_file():
        text = CHANGELOG_MD.read_text(encoding="utf-8")
        m = re.search(
            r"^##\s+\[Unreleased\]\s*$(.*?)(?=^##\s+|\Z)",
            text,
            flags=re.MULTILINE | re.DOTALL,
        )
        if m and m.group(1).strip():
            print(m.group(1).strip())
            return 0
    md = _format_commits_as_markdown(_git_commits(rev_range))
    if md:
        print(md)
    else:
        print(f"### Changed\n- Release {read_version_file()}.")
    return 0


def cmd_set(target: str, notes_file: Optional[str] = None, date_str: Optional[str] = None) -> int:
    parse_semver(target)
    today = date_str.strip() if date_str else datetime.date.today().isoformat()
    fallback_notes: Optional[str] = None
    if notes_file:
        fallback_notes = pathlib.Path(notes_file).read_text(encoding="utf-8")

    VERSION_FILE.write_text(target + "\n", encoding="utf-8")
    update_windows_source(target)
    update_linux_source(target)
    update_mac_source(target)
    section = promote_changelog_md(target, today, fallback_notes=fallback_notes)
    bullets = changelog_bullets_for_debian(section, target)
    update_debian_changelog(target, bullets)

    print(f"Updated all version files to {target}.")
    return cmd_check(None)


def cmd_bump(part: str, notes_file: Optional[str] = None, date_str: Optional[str] = None) -> int:
    target = _compute_next_version(read_version_file(), part)
    return cmd_set(target, notes_file=notes_file, date_str=date_str)


def cmd_notes(version: Optional[str]) -> int:
    ver = version.lstrip("v") if version else read_version_file()
    notes = extract_changelog_section(ver)
    if not notes:
        print(f"No CHANGELOG.md section found for version {ver}", file=sys.stderr)
        return 1
    print(notes)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage versions across Windows, Linux, and macOS.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="Validate version parity across all files")
    p_check.add_argument("--tag", default=None, help="Verify git tag matches VERSION (e.g. v1.0.14)")

    sub.add_parser("show", help="Print the current version from VERSION")

    p_next = sub.add_parser("next", help="Print next SemVer without modifying files")
    p_next.add_argument("part", choices=("patch", "minor", "major"))

    p_detect = sub.add_parser("detect-bump", help="Detect SemVer bump from git commits")
    p_detect.add_argument("rev_range", nargs="?", default=None)

    p_notes_auto = sub.add_parser(
        "unreleased-or-commits",
        help="Print [Unreleased] notes if non-empty, else format git commits as Markdown",
    )
    p_notes_auto.add_argument("rev_range", nargs="?", default=None)

    p_set = sub.add_parser("set", help="Set exact SemVer (X.Y.Z) everywhere")
    p_set.add_argument("version")
    p_set.add_argument("--notes-file", default=None, help="Fallback Markdown notes if [Unreleased] is empty")
    p_set.add_argument("--date", dest="date_str", default=None, help="Override release date (YYYY-MM-DD)")

    p_bump = sub.add_parser("bump", help="Bump SemVer part everywhere")
    p_bump.add_argument("part", choices=("patch", "minor", "major"))
    p_bump.add_argument("--notes-file", default=None, help="Fallback Markdown notes if [Unreleased] is empty")
    p_bump.add_argument("--date", dest="date_str", default=None, help="Override release date (YYYY-MM-DD)")

    p_notes = sub.add_parser("notes", help="Extract CHANGELOG.md notes for a version")
    p_notes.add_argument("version", nargs="?", default=None)

    args = parser.parse_args()
    try:
        if args.cmd == "check":
            return cmd_check(args.tag)
        if args.cmd == "show":
            return cmd_show()
        if args.cmd == "next":
            return cmd_next(args.part)
        if args.cmd == "detect-bump":
            return cmd_detect_bump(args.rev_range)
        if args.cmd == "unreleased-or-commits":
            return cmd_unreleased_or_commits(args.rev_range)
        if args.cmd == "set":
            return cmd_set(args.version, notes_file=args.notes_file, date_str=args.date_str)
        if args.cmd == "bump":
            return cmd_bump(args.part, notes_file=args.notes_file, date_str=args.date_str)
        if args.cmd == "notes":
            return cmd_notes(args.version)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
