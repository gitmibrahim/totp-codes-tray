"""Core logic for TOTP Codes Tray (Linux) — pure Python stdlib, zero pip deps.

Mirrors the behavior and formats of TotpTray.cs:
- RFC 6238 / RFC 4226 TOTP (HMAC-SHA1, 30s period, 6 digits)
- Encrypted local account storage (Secret Service keyring when available,
  0600 local key fallback; authenticated Encrypt-then-MAC stream cipher)
- otpauth://totp/... and otpauth-migration://offline?data=... import & export
- Settings, XDG paths, desktop autostart, shortcut parsing, and GitHub updater
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import random
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

APP_NAME = "TOTP Codes Tray"
APP_ID = "totp-codes-tray"
APP_VERSION = "1.8.3"
REPO_OWNER = "gitmibrahim"
REPO_NAME = "totp-codes-tray"

DEFAULT_SHORTCUT = "Super+T"
BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
STORE_ENTROPY = b"TOTP Codes Tray"


# ---------------------------------------------------------------- paths + settings


class Paths:
    @staticmethod
    def config_dir() -> str:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
            os.path.expanduser("~"), ".config"
        )
        return os.path.join(base, APP_ID)

    @staticmethod
    def data_dir() -> str:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "share"
        )
        return os.path.join(base, APP_ID)

    @staticmethod
    def store_file() -> str:
        return os.path.join(Paths.config_dir(), "accounts.dat")

    @staticmethod
    def undo_file() -> str:
        return os.path.join(Paths.config_dir(), "undo.dat")

    @staticmethod
    def key_file() -> str:
        return os.path.join(Paths.config_dir(), ".store.key")

    @staticmethod
    def settings_file() -> str:
        return os.path.join(Paths.config_dir(), "settings.txt")

    @staticmethod
    def autostart_dir() -> str:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
            os.path.expanduser("~"), ".config"
        )
        return os.path.join(base, "autostart")

    @staticmethod
    def autostart_file() -> str:
        return os.path.join(Paths.autostart_dir(), APP_ID + ".desktop")

    @staticmethod
    def _preferred_runtime_dir() -> str:
        rt = os.environ.get("XDG_RUNTIME_DIR")
        if rt and os.path.isdir(rt):
            return rt
        if hasattr(os, "getuid"):
            uid = os.getuid()
            run_user = f"/run/user/{uid}"
            try:
                if os.path.isdir(run_user) and os.stat(run_user).st_uid == uid:
                    return run_user
            except OSError:
                pass
        return tempfile.gettempdir()

    @staticmethod
    def _runtime_name(ext: str) -> str:
        rt = Paths._preferred_runtime_dir()
        if rt == tempfile.gettempdir() and hasattr(os, "getuid"):
            return os.path.join(rt, f"{APP_ID}-{os.getuid()}.{ext}")
        return os.path.join(rt, f"{APP_ID}.{ext}")

    @staticmethod
    def runtime_socket() -> str:
        return Paths._runtime_name("sock")

    @staticmethod
    def runtime_lock() -> str:
        return Paths._runtime_name("lock")

    @staticmethod
    def runtime_socket_candidates() -> List[str]:
        paths: List[str] = []
        primary = Paths.runtime_socket()
        paths.append(primary)
        if hasattr(os, "getuid"):
            uid = os.getuid()
            run_sock = os.path.join(f"/run/user/{uid}", f"{APP_ID}.sock")
            if run_sock not in paths and os.path.isdir(f"/run/user/{uid}"):
                paths.append(run_sock)
            tmp_sock = os.path.join(tempfile.gettempdir(), f"{APP_ID}-{uid}.sock")
            if tmp_sock not in paths:
                paths.append(tmp_sock)
        return paths

    @staticmethod
    def legacy_dir() -> str:
        return os.path.join(os.path.expanduser("~"), ".totp")

    @staticmethod
    def _quote_cmd_part(part: str) -> str:
        if part and re.match(r"^[A-Za-z0-9_./:+=-]+$", part):
            return part
        return f'"{part}"'

    @staticmethod
    def app_exec_command() -> str:
        """Command line used in autostart .desktop entries and custom shortcuts."""
        here = os.path.abspath(os.path.dirname(__file__))
        sys_bin = shutil.which(APP_ID)
        bin_link = os.path.join(os.path.expanduser("~"), ".local", "bin", APP_ID)
        if here.startswith("/usr/") and sys_bin:
            return Paths._quote_cmd_part(sys_bin)
        if os.path.isfile(bin_link) and os.access(bin_link, os.X_OK):
            return Paths._quote_cmd_part(bin_link)
        if sys_bin:
            return Paths._quote_cmd_part(sys_bin)
        script = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "totp_tray.py")
        )
        return f"{Paths._quote_cmd_part(sys.executable)} {Paths._quote_cmd_part(script)}"


class Settings:
    exists: bool = False
    dark: bool = False
    shortcut: str = DEFAULT_SHORTCUT

    @classmethod
    def load(cls) -> None:
        path = Paths.settings_file()
        cls.exists = os.path.isfile(path)
        if not cls.exists:
            return
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip()
                    if k == "theme":
                        cls.dark = v == "dark"
                    elif k == "shortcut":
                        cls.shortcut = v
        except OSError:
            pass

    @classmethod
    def save(cls) -> None:
        try:
            cfg_dir = Paths.config_dir()
            os.makedirs(cfg_dir, mode=0o700, exist_ok=True)
            data = (
                f"theme={'dark' if cls.dark else 'light'}\n"
                f"shortcut={cls.shortcut or ''}\n"
            )
            path = Paths.settings_file()
            with open(path, "w", encoding="utf-8") as f:
                f.write(data)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
            cls.exists = True
        except OSError:
            pass


class Startup:
    @staticmethod
    def is_on() -> bool:
        return os.path.isfile(Paths.autostart_file())

    @staticmethod
    def set(on: bool) -> None:
        path = Paths.autostart_file()
        if on:
            try:
                os.makedirs(Paths.autostart_dir(), exist_ok=True)
                content = (
                    "[Desktop Entry]\n"
                    "Type=Application\n"
                    f"Name={APP_NAME}\n"
                    "Comment=Lightweight system tray app for 2FA (TOTP) codes\n"
                    f"Exec={Paths.app_exec_command()}\n"
                    f"Icon={APP_ID}\n"
                    "Terminal=false\n"
                    "Categories=Utility;Security;\n"
                    "StartupNotify=false\n"
                    "X-GNOME-Autostart-enabled=true\n"
                )
                with open(path, "w", encoding="utf-8") as f:
                    f.write(content)
            except OSError:
                pass
        else:
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass


# ---------------------------------------------------------------- TOTP


class Totp:
    @staticmethod
    def normalize(key: Optional[str]) -> str:
        if not key:
            return ""
        out = []
        for c in key:
            if c in " -\t\r\n":
                continue
            out.append(c.upper())
        return "".join(out)

    @staticmethod
    def is_valid(key: str) -> bool:
        if not key or not re.match(r"^[A-Z2-7]+=*$", key):
            return False
        try:
            return len(Totp.decode(key)) > 0
        except ValueError:
            return False

    @staticmethod
    def decode(key: str) -> bytes:
        s = key.rstrip("=")
        out = bytearray()
        buf = 0
        bits = 0
        for c in s:
            v = BASE32_ALPHABET.find(c)
            if v < 0:
                raise ValueError("Invalid base32 character")
            buf = (buf << 5) | v
            bits += 5
            if bits >= 8:
                bits -= 8
                out.append((buf >> bits) & 0xFF)
                buf &= (1 << bits) - 1
        return bytes(out)

    @staticmethod
    def encode(data: bytes) -> str:
        if not data:
            return ""
        out = []
        buf = 0
        bits = 0
        for b in data:
            buf = (buf << 8) | b
            bits += 8
            while bits >= 5:
                bits -= 5
                out.append(BASE32_ALPHABET[(buf >> bits) & 0x1F])
                buf &= (1 << bits) - 1
        if bits > 0:
            out.append(BASE32_ALPHABET[(buf << (5 - bits)) & 0x1F])
        return "".join(out)

    @staticmethod
    def code(secret_bytes: Optional[bytes], counter: int) -> str:
        """RFC 6238 / RFC 4226: HMAC-SHA1, 30s step, 6 digits."""
        if not secret_bytes:
            return ""
        msg = struct.pack(">Q", counter & 0xFFFFFFFFFFFFFFFF)
        digest = hmac.new(secret_bytes, msg, hashlib.sha1).digest()
        o = digest[19] & 0x0F
        n = (
            ((digest[o] & 0x7F) << 24)
            | (digest[o + 1] << 16)
            | (digest[o + 2] << 8)
            | digest[o + 3]
        )
        return f"{n % 1000000:06d}"


# ---------------------------------------------------------------- accounts + encrypted store


@dataclass
class Account:
    name: str
    key: str
    secret: Optional[bytes] = None
    counter: int = -1
    code: str = ""


def _derive_subkey(master: bytes, label: bytes) -> bytes:
    return hmac.new(master, label + STORE_ENTROPY, hashlib.sha256).digest()


def _ctr_xor(key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Pure-Python HMAC-SHA256 CTR stream cipher (zero dependencies)."""
    out = bytearray(len(data))
    block_idx = 0
    pos = 0
    while pos < len(data):
        ks = hmac.new(
            key, nonce + struct.pack(">Q", block_idx), hashlib.sha256
        ).digest()
        end = min(len(data), pos + len(ks))
        for i in range(pos, end):
            out[i] = data[i] ^ ks[i - pos]
        pos = end
        block_idx += 1
    return bytes(out)


def _encrypt_secret(master: bytes, plaintext: bytes) -> str:
    enc_key = _derive_subkey(master, b"enc:")
    mac_key = _derive_subkey(master, b"mac:")
    nonce = os.urandom(16)
    ct = _ctr_xor(enc_key, nonce, plaintext)
    tag = hmac.new(mac_key, b"v1" + nonce + ct, hashlib.sha256).digest()
    return "v1:" + base64.b64encode(nonce + tag + ct).decode("ascii")


def _decrypt_secret(master: bytes, token: str) -> bytes:
    if not token.startswith("v1:"):
        raise ValueError("Unsupported encrypted token format")
    raw = base64.b64decode(token[3:])
    if len(raw) < 48:
        raise ValueError("Truncated ciphertext")
    nonce = raw[:16]
    tag = raw[16:48]
    ct = raw[48:]
    mac_key = _derive_subkey(master, b"mac:")
    expected = hmac.new(mac_key, b"v1" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Authentication tag mismatch")
    enc_key = _derive_subkey(master, b"enc:")
    return _ctr_xor(enc_key, nonce, ct)


class KeyringProvider:
    """Stores a 32-byte random master key in Linux Secret Service, with 0600 file fallback."""

    SERVICE = APP_ID
    ATTR_APP = "totp-codes-tray"
    ATTR_KEY = "master-key-v1"
    LABEL = "TOTP Codes Tray Master Key"
    _cached_key: Optional[bytes] = None
    _backend: str = "unknown"

    @classmethod
    def backend_name(cls) -> str:
        if cls._cached_key is None:
            cls.get_or_create_key(create=False)
        return cls._backend

    @classmethod
    def _try_libsecret_get(cls) -> Optional[bytes]:
        try:
            import gi

            gi.require_version("Secret", "1")
            from gi.repository import Secret

            schema = Secret.Schema.new(
                f"org.totpcodestray.Store",
                Secret.SchemaFlags.NONE,
                {
                    "application": Secret.SchemaAttributeType.STRING,
                    "kind": Secret.SchemaAttributeType.STRING,
                },
            )
            val = Secret.password_lookup_sync(
                schema,
                {"application": cls.ATTR_APP, "kind": cls.ATTR_KEY},
                None,
            )
            if val:
                raw = base64.b64decode(val.strip())
                if len(raw) == 32:
                    cls._backend = "libsecret"
                    return raw
        except Exception:
            pass
        return None

    @classmethod
    def _try_libsecret_store(cls, key: bytes) -> bool:
        try:
            import gi

            gi.require_version("Secret", "1")
            from gi.repository import Secret

            schema = Secret.Schema.new(
                f"org.totpcodestray.Store",
                Secret.SchemaFlags.NONE,
                {
                    "application": Secret.SchemaAttributeType.STRING,
                    "kind": Secret.SchemaAttributeType.STRING,
                },
            )
            b64 = base64.b64encode(key).decode("ascii")
            ok = Secret.password_store_sync(
                schema,
                {"application": cls.ATTR_APP, "kind": cls.ATTR_KEY},
                Secret.COLLECTION_DEFAULT,
                cls.LABEL,
                b64,
                None,
            )
            if ok:
                cls._backend = "libsecret"
                return True
        except Exception:
            pass
        return False

    @classmethod
    def _try_secret_tool_get(cls) -> Optional[bytes]:
        if not shutil.which("secret-tool"):
            return None
        try:
            proc = subprocess.run(
                [
                    "secret-tool",
                    "lookup",
                    "application",
                    cls.ATTR_APP,
                    "kind",
                    cls.ATTR_KEY,
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                raw = base64.b64decode(proc.stdout.strip())
                if len(raw) == 32:
                    cls._backend = "secret-tool"
                    return raw
        except Exception:
            pass
        return None

    @classmethod
    def _try_secret_tool_store(cls, key: bytes) -> bool:
        if not shutil.which("secret-tool"):
            return False
        try:
            b64 = base64.b64encode(key).decode("ascii")
            proc = subprocess.run(
                [
                    "secret-tool",
                    "store",
                    "--label",
                    cls.LABEL,
                    "application",
                    cls.ATTR_APP,
                    "kind",
                    cls.ATTR_KEY,
                ],
                input=b64,
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0:
                cls._backend = "secret-tool"
                return True
        except Exception:
            pass
        return False

    @classmethod
    def _read_key_file(cls) -> Optional[bytes]:
        path = Paths.key_file()
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="ascii") as f:
                raw = base64.b64decode(f.read().strip())
            if len(raw) == 32:
                cls._backend = "keyfile"
                return raw
        except Exception:
            pass
        return None

    @classmethod
    def _write_key_file(cls, key: bytes) -> None:
        cfg_dir = Paths.config_dir()
        os.makedirs(cfg_dir, mode=0o700, exist_ok=True)
        path = Paths.key_file()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="ascii") as f:
                f.write(base64.b64encode(key).decode("ascii"))
        finally:
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        cls._backend = "keyfile"

    @classmethod
    def get_or_create_key(cls, create: bool = True) -> Optional[bytes]:
        if cls._cached_key is not None:
            return cls._cached_key

        # Try existing key from keyring first (only on Linux where keyring exists)
        if sys.platform.startswith("linux"):
            key = cls._try_libsecret_get() or cls._try_secret_tool_get()
            if key is not None:
                cls._cached_key = key
                return key

        # Fallback: local 0600 key file
        key = cls._read_key_file()
        if key is not None:
            cls._cached_key = key
            return key

        if not create:
            return None

        new_key = os.urandom(32)
        if sys.platform.startswith("linux"):
            if cls._try_libsecret_store(new_key) or cls._try_secret_tool_store(
                new_key
            ):
                cls._cached_key = new_key
                return new_key

        cls._write_key_file(new_key)
        cls._cached_key = new_key
        return new_key


class Store:
    unreadable_lines: List[str] = []
    locked: bool = False
    load_error: Optional[str] = None

    @staticmethod
    def sanitize_name(s: Optional[str]) -> str:
        if not s:
            return ""
        return s.replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()

    @staticmethod
    def make(name: str, key: str) -> Account:
        norm = Totp.normalize(key)
        secret = None
        try:
            secret = Totp.decode(norm)
        except ValueError:
            secret = None
        return Account(name=name, key=norm, secret=secret)

    @classmethod
    def load(cls) -> List[Account]:
        path = Paths.store_file()
        items: List[Account] = []
        cls.unreadable_lines = []
        cls.locked = False
        cls.load_error = None
        if not os.path.isfile(path):
            return items
        master = KeyringProvider.get_or_create_key(create=False)
        if master is None:
            cls.locked = True
            cls.load_error = "Encryption key unavailable (keyring may be locked)."
            return items
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for raw_line in f:
                    line = raw_line.rstrip("\r\n")
                    if not line:
                        continue
                    tab = line.find("\t")
                    if tab <= 0:
                        cls.unreadable_lines.append(line)
                        continue
                    prefix = line[:tab]
                    token = line[tab + 1 :]
                    try:
                        clear = _decrypt_secret(master, token).decode("utf-8")
                        if prefix == "#v2":
                            sep = clear.find("\t")
                            if sep <= 0:
                                cls.unreadable_lines.append(line)
                                continue
                            items.append(
                                cls.make(
                                    cls.sanitize_name(clear[:sep]), clear[sep + 1 :]
                                )
                            )
                        else:
                            items.append(cls.make(cls.sanitize_name(prefix), clear))
                    except Exception:
                        cls.unreadable_lines.append(line)
                        continue
        except OSError as exc:
            cls.load_error = str(exc)
        return items

    @classmethod
    def save(cls, accounts: List[Account]) -> None:
        if cls.locked or cls.load_error:
            raise OSError(
                cls.load_error or "Refusing to overwrite accounts while store is locked."
            )
        target = Paths.store_file()
        cfg_dir = Paths.config_dir()
        os.makedirs(cfg_dir, mode=0o700, exist_ok=True)
        master = KeyringProvider.get_or_create_key(create=True)
        if master is None:
            raise OSError("Could not obtain encryption key")

        lines = []
        for a in accounts:
            plain = f"{cls.sanitize_name(a.name)}\t{a.key}"
            token = _encrypt_secret(master, plain.encode("utf-8"))
            lines.append(f"#v2\t{token}\n")
        for bad in cls.unreadable_lines:
            lines.append(f"{bad}\n")

        tmp_path = target + ".tmp"
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.writelines(lines)
            f.flush()
            os.fsync(f.fileno())
        if os.path.isfile(target):
            try:
                shutil.copy2(target, target + ".bak")
                os.chmod(target + ".bak", 0o600)
            except OSError:
                pass
        os.replace(tmp_path, target)
        try:
            os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass

    @staticmethod
    def has(accounts: List[Account], name: str) -> bool:
        low = name.lower()
        return any(a.name.lower() == low for a in accounts)

    @classmethod
    def save_undo(cls, acc: Account, index: int, expires_at: float) -> None:
        if cls.locked or cls.load_error:
            return
        try:
            cfg_dir = Paths.config_dir()
            os.makedirs(cfg_dir, mode=0o700, exist_ok=True)
            master = KeyringProvider.get_or_create_key(create=True)
            if master is None:
                return
            plain = f"{expires_at!r}\t{index}\t{cls.sanitize_name(acc.name)}\t{acc.key}"
            token = _encrypt_secret(master, plain.encode("utf-8"))
            target = Paths.undo_file()
            tmp = target + ".tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(token)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, target)
            try:
                os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)
            except OSError:
                pass
        except OSError:
            pass

    @classmethod
    def load_undo(cls) -> Optional[Tuple[Account, int, float]]:
        path = Paths.undo_file()
        if not os.path.isfile(path):
            return None
        master = KeyringProvider.get_or_create_key(create=False)
        if master is None:
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                token = f.read().strip()
            parts = _decrypt_secret(master, token).decode("utf-8").split("\t")
            if len(parts) < 4:
                cls.clear_undo()
                return None
            exp = float(parts[0])
            idx = int(parts[1])
            if time.time() >= exp:
                cls.clear_undo()
                return None
            name = cls.sanitize_name(parts[2])
            key = Totp.normalize(parts[3])
            if not name or not Totp.is_valid(key):
                cls.clear_undo()
                return None
            return (cls.make(name, key), idx, exp)
        except OSError:
            return None
        except Exception:
            cls.clear_undo()
            return None

    @staticmethod
    def clear_undo() -> None:
        try:
            path = Paths.undo_file()
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    @staticmethod
    def import_legacy_dir(accounts: List[Account], directory: str) -> int:
        if not directory or not os.path.isdir(directory):
            return 0
        rx = re.compile(r"^KEY='([A-Za-z2-7=]+)'", re.MULTILINE)
        added = 0
        for fname in sorted(os.listdir(directory)):
            fpath = os.path.join(directory, fname)
            if not os.path.isfile(fpath):
                continue
            clean_name = Store.sanitize_name(fname)
            if not clean_name:
                continue
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    text = f.read()
                m = rx.search(text)
                if not m or Store.has(accounts, clean_name):
                    continue
                accounts.append(Store.make(clean_name, m.group(1)))
                added += 1
            except OSError:
                continue
        return added


# ---------------------------------------------------------------- Google Authenticator / otpauth import & export


@dataclass
class ImportBatch:
    ready: List[Account] = field(default_factory=list)
    duplicates: int = 0
    unsupported: int = 0
    invalid_urls: int = 0
    urls_found: int = 0


class OtpImport:
    _URL_RX = re.compile(r"otpauth(?:-migration)?://[^\s\"'<>]+", re.IGNORECASE)

    @classmethod
    def parse_text(cls, text: str, existing: List[Account]) -> ImportBatch:
        batch = ImportBatch()
        if not text or not text.strip():
            return batch

        matches = cls._URL_RX.findall(text)
        batch.urls_found = len(matches)
        if not matches:
            return batch

        seen = list(existing)
        for raw_url in matches:
            url = raw_url.strip().rstrip(",;)]")
            low = url.lower()
            if low.startswith("otpauth-migration://"):
                try:
                    cls._parse_migration_url(url, seen, batch)
                except Exception:
                    batch.invalid_urls += 1
            elif low.startswith("otpauth://"):
                try:
                    cls._parse_otpauth_url(url, seen, batch)
                except Exception:
                    batch.invalid_urls += 1
        return batch

    @staticmethod
    def _sanitize_name(s: Optional[str]) -> str:
        return Store.sanitize_name(s)

    @classmethod
    def _format_name(cls, raw_name: str, issuer: str) -> str:
        n = cls._sanitize_name(raw_name)
        iss = cls._sanitize_name(issuer)
        if iss and n:
            if n.lower().startswith(iss.lower() + ":") or n.lower() == iss.lower():
                return n
            return f"{iss}: {n}"
        if n:
            return n
        if iss:
            return iss
        return "Account"

    @classmethod
    def _add_candidate(
        cls,
        raw_name: str,
        issuer: str,
        base32_key: str,
        seen: List[Account],
        batch: ImportBatch,
    ) -> None:
        key = Totp.normalize(base32_key)
        if not Totp.is_valid(key):
            batch.invalid_urls += 1
            return

        name = cls._format_name(raw_name, issuer)
        for a in seen:
            if a.key.lower() == key.lower() and a.name.lower() == name.lower():
                batch.duplicates += 1
                return

        unique = name
        suffix = 2
        while Store.has(seen, unique):
            unique = f"{name} ({suffix})"
            suffix += 1

        acc = Store.make(unique, key)
        seen.append(acc)
        batch.ready.append(acc)

    @staticmethod
    def _parse_query(query: str) -> Dict[str, str]:
        result: Dict[str, str] = {}
        if not query:
            return result
        q = query[1:] if query.startswith("?") else query
        for part in q.split("&"):
            if not part:
                continue
            if "=" in part:
                k, v = part.split("=", 1)
                result[urllib.parse.unquote(k.replace("+", " ")).lower()] = (
                    urllib.parse.unquote(v)
                )
            else:
                result[urllib.parse.unquote(part.replace("+", " ")).lower()] = ""
        return result

    @classmethod
    def _parse_otpauth_url(
        cls, url: str, seen: List[Account], batch: ImportBatch
    ) -> None:
        parsed = urllib.parse.urlparse(url)
        if parsed.netloc.lower() != "totp":
            batch.unsupported += 1
            return

        q = cls._parse_query(parsed.query)
        secret = q.get("secret", "")
        if not secret:
            batch.invalid_urls += 1
            return

        alg = q.get("algorithm", "")
        if alg and alg.upper() != "SHA1":
            batch.unsupported += 1
            return

        digits = q.get("digits", "")
        if digits and digits != "6":
            batch.unsupported += 1
            return

        period = q.get("period", "")
        if period and period != "30":
            batch.unsupported += 1
            return

        label = urllib.parse.unquote(parsed.path.lstrip("/"))
        issuer = q.get("issuer", "")
        cls._add_candidate(label, issuer, secret, seen, batch)

    @classmethod
    def _parse_migration_url(
        cls, url: str, seen: List[Account], batch: ImportBatch
    ) -> None:
        parsed = urllib.parse.urlparse(url)
        q = cls._parse_query(parsed.query)
        data = q.get("data", "")
        if not data:
            raise ValueError("Missing data parameter")

        b64 = data.strip().replace(" ", "+").replace("-", "+").replace("_", "/")
        rem = len(b64) % 4
        if rem:
            b64 += "=" * (4 - rem)
        payload = base64.b64decode(b64)
        cls._parse_migration_payload(payload, seen, batch)

    @staticmethod
    def _read_varint(buf: bytes, pos: int) -> Tuple[int, int]:
        result = 0
        shift = 0
        n = len(buf)
        while pos < n:
            b = buf[pos]
            pos += 1
            result |= (b & 0x7F) << shift
            if (b & 0x80) == 0:
                return result, pos
            shift += 7
            if shift >= 64:
                raise ValueError("Varint overflow")
        raise ValueError("Unexpected end of protobuf")

    @classmethod
    def _read_bytes(cls, buf: bytes, pos: int, limit: int) -> Tuple[bytes, int]:
        length, pos = cls._read_varint(buf, pos)
        if length < 0 or pos + length > limit:
            raise ValueError("Truncated bytes")
        return buf[pos : pos + length], pos + length

    @classmethod
    def _skip_field(cls, buf: bytes, pos: int, wire: int, limit: int) -> int:
        if wire == 0:
            _, pos = cls._read_varint(buf, pos)
            return pos
        if wire == 1:
            if pos + 8 > limit:
                raise ValueError("Truncated fixed64")
            return pos + 8
        if wire == 2:
            length, pos = cls._read_varint(buf, pos)
            if length < 0 or pos + length > limit:
                raise ValueError("Truncated length-delimited field")
            return pos + length
        if wire == 5:
            if pos + 4 > limit:
                raise ValueError("Truncated fixed32")
            return pos + 4
        raise ValueError("Unsupported protobuf wire type")

    @classmethod
    def _parse_migration_payload(
        cls, buf: bytes, seen: List[Account], batch: ImportBatch
    ) -> None:
        pos = 0
        limit = len(buf)
        while pos < limit:
            tag, pos = cls._read_varint(buf, pos)
            field_num = tag >> 3
            wire = tag & 7
            if field_num == 1 and wire == 2:
                length, pos = cls._read_varint(buf, pos)
                if length < 0 or pos + length > limit:
                    raise ValueError("Truncated otp_parameters")
                cls._parse_otp_parameters(buf, pos, pos + length, seen, batch)
                pos += length
            else:
                pos = cls._skip_field(buf, pos, wire, limit)

    @classmethod
    def _parse_otp_parameters(
        cls, buf: bytes, start: int, end: int, seen: List[Account], batch: ImportBatch
    ) -> None:
        secret = b""
        name = ""
        issuer = ""
        algorithm = 0
        digits = 0
        otp_type = 0

        pos = start
        while pos < end:
            tag, pos = cls._read_varint(buf, pos)
            field_num = tag >> 3
            wire = tag & 7
            if field_num == 1 and wire == 2:
                secret, pos = cls._read_bytes(buf, pos, end)
            elif field_num == 2 and wire == 2:
                raw, pos = cls._read_bytes(buf, pos, end)
                name = raw.decode("utf-8", errors="replace")
            elif field_num == 3 and wire == 2:
                raw, pos = cls._read_bytes(buf, pos, end)
                issuer = raw.decode("utf-8", errors="replace")
            elif field_num == 4 and wire == 0:
                algorithm, pos = cls._read_varint(buf, pos)
            elif field_num == 5 and wire == 0:
                digits, pos = cls._read_varint(buf, pos)
            elif field_num == 6 and wire == 0:
                otp_type, pos = cls._read_varint(buf, pos)
            else:
                pos = cls._skip_field(buf, pos, wire, end)

        if (
            otp_type not in (0, 2)
            or algorithm not in (0, 1)
            or digits not in (0, 1)
        ):
            batch.unsupported += 1
            return
        if not secret:
            batch.invalid_urls += 1
            return

        cls._add_candidate(name, issuer, Totp.encode(secret), seen, batch)


class OtpExport:
    @staticmethod
    def _split_issuer_and_name(full_name: str) -> Tuple[str, str]:
        name = full_name or "Account"
        idx = name.find(":")
        if 0 < idx < len(name) - 1:
            return name[:idx].strip(), name[idx + 1 :].strip()
        return "", name

    @staticmethod
    def count_exportable(accounts: List[Account]) -> int:
        return sum(1 for a in accounts if a and a.key and Totp.is_valid(a.key))

    @classmethod
    def to_otpauth_urls(cls, accounts: List[Account]) -> str:
        lines = []
        for a in accounts:
            if not a or not a.key or not Totp.is_valid(a.key):
                continue
            issuer, label = cls._split_issuer_and_name(a.name)
            path_label = f"{issuer}:{label}" if issuer else label
            url = (
                "otpauth://totp/"
                + urllib.parse.quote(path_label, safe="")
                + "?secret="
                + urllib.parse.quote(Totp.normalize(a.key), safe="")
            )
            if issuer:
                url += "&issuer=" + urllib.parse.quote(issuer, safe="")
            url += "&algorithm=SHA1&digits=6&period=30"
            lines.append(url)
        return "\n".join(lines)

    @staticmethod
    def _write_varint(dst: bytearray, val: int) -> None:
        while val >= 0x80:
            dst.append((val & 0x7F) | 0x80)
            val >>= 7
        dst.append(val)

    @classmethod
    def _write_varint_field(cls, dst: bytearray, field_num: int, val: int) -> None:
        cls._write_varint(dst, (field_num << 3) | 0)
        cls._write_varint(dst, val)

    @classmethod
    def _write_bytes_field(
        cls, dst: bytearray, field_num: int, data: bytes
    ) -> None:
        cls._write_varint(dst, (field_num << 3) | 2)
        cls._write_varint(dst, len(data))
        dst.extend(data)

    @classmethod
    def to_migration_url(cls, accounts: List[Account]) -> str:
        payload = bytearray()
        count = 0
        for a in accounts:
            if not a or not a.key or not Totp.is_valid(a.key):
                continue
            try:
                secret = Totp.decode(a.key)
            except ValueError:
                continue
            if not secret:
                continue

            issuer, name = cls._split_issuer_and_name(a.name)
            entry = bytearray()
            cls._write_bytes_field(entry, 1, secret)
            if name:
                cls._write_bytes_field(entry, 2, name.encode("utf-8"))
            if issuer:
                cls._write_bytes_field(entry, 3, issuer.encode("utf-8"))
            cls._write_varint_field(entry, 4, 1)  # SHA1
            cls._write_varint_field(entry, 5, 1)  # 6 digits
            cls._write_varint_field(entry, 6, 2)  # TOTP
            cls._write_bytes_field(payload, 1, bytes(entry))
            count += 1

        if count == 0:
            return ""

        cls._write_varint_field(payload, 2, 1)  # version
        cls._write_varint_field(payload, 3, 1)  # batch_size
        cls._write_varint_field(payload, 4, 0)  # batch_index
        cls._write_varint_field(payload, 5, random.randint(1, 0x7FFFFFFF))

        b64 = base64.b64encode(bytes(payload)).decode("ascii")
        return "otpauth-migration://offline?data=" + urllib.parse.quote(b64, safe="")


# ---------------------------------------------------------------- shortcut spec


_KEY_ALIASES = {
    "`": "grave",
    "oemtilde": "grave",
    "-": "minus",
    "oemminus": "minus",
    "=": "equal",
    "oemplus": "equal",
    "[": "bracketleft",
    "oemopenbrackets": "bracketleft",
    "]": "bracketright",
    "oemclosebrackets": "bracketright",
    "\\": "backslash",
    "oempipe": "backslash",
    ";": "semicolon",
    "oemsemicolon": "semicolon",
    "'": "apostrophe",
    "oemquotes": "apostrophe",
    ",": "comma",
    "oemcomma": "comma",
    ".": "period",
    "oemperiod": "period",
    "/": "slash",
    "oemquestion": "slash",
    "return": "Return",
    "enter": "Return",
    "space": "space",
    "tab": "Tab",
    "escape": "Escape",
    "esc": "Escape",
}

_DISPLAY_LABELS = {
    "grave": "`",
    "minus": "-",
    "equal": "=",
    "bracketleft": "[",
    "bracketright": "]",
    "backslash": "\\",
    "semicolon": ";",
    "apostrophe": "'",
    "comma": ",",
    "period": ".",
    "slash": "/",
}


@dataclass
class ShortcutSpec:
    super_key: bool = False
    ctrl: bool = False
    alt: bool = False
    shift: bool = False
    key: str = ""

    @property
    def is_valid(self) -> bool:
        if not self.key:
            return False
        if self.super_key or self.ctrl or self.alt or self.shift:
            return True
        m = re.match(r"^F(\d+)$", self.key, re.IGNORECASE)
        return bool(m and 1 <= int(m.group(1)) <= 24)

    @staticmethod
    def is_modifier_name(name: str) -> bool:
        low = (name or "").lower()
        return low in {
            "super",
            "super_l",
            "super_r",
            "win",
            "windows",
            "lwin",
            "rwin",
            "meta",
            "meta_l",
            "meta_r",
            "ctrl",
            "control",
            "control_l",
            "control_r",
            "controlkey",
            "lcontrolkey",
            "rcontrolkey",
            "alt",
            "alt_l",
            "alt_r",
            "menu",
            "lmenu",
            "rmenu",
            "shift",
            "shift_l",
            "shift_r",
            "shiftkey",
            "lshiftkey",
            "rshiftkey",
        }

    @classmethod
    def parse(cls, text: str) -> "ShortcutSpec":
        spec = cls()
        if not text or not text.strip():
            return spec
        for raw in text.split("+"):
            p = raw.strip()
            if not p:
                continue
            up = p.upper()
            low = p.lower()
            if up in ("WIN", "WINDOWS", "SUPER", "META"):
                spec.super_key = True
            elif up in ("CTRL", "CONTROL"):
                spec.ctrl = True
            elif up == "ALT":
                spec.alt = True
            elif up == "SHIFT":
                spec.shift = True
            elif len(p) == 1 and p.isalpha():
                spec.key = p.upper()
            elif len(p) == 1 and p.isdigit():
                spec.key = p
            elif low.startswith("d") and len(low) == 2 and low[1].isdigit():
                spec.key = low[1]
            elif low in _KEY_ALIASES:
                spec.key = _KEY_ALIASES[low]
            elif re.match(r"^f([1-9]|1\d|2[0-4])$", low):
                spec.key = up
            elif not cls.is_modifier_name(p):
                spec.key = p
        return spec

    def key_label(self) -> str:
        if self.key in _DISPLAY_LABELS:
            return _DISPLAY_LABELS[self.key]
        if len(self.key) == 1:
            return self.key.upper()
        return self.key

    def x11_keysym_name(self) -> str:
        if len(self.key) == 1 and self.key.isalpha():
            return self.key.lower()
        return self.key

    def gtk_accel(self) -> str:
        if not self.is_valid:
            return ""
        parts = []
        if self.super_key:
            parts.append("<Super>")
        if self.ctrl:
            parts.append("<Control>")
        if self.alt:
            parts.append("<Alt>")
        if self.shift:
            parts.append("<Shift>")
        key = self.key.lower() if len(self.key) == 1 and self.key.isalpha() else self.key
        return "".join(parts) + key

    def xdg_trigger(self) -> str:
        if not self.is_valid:
            return ""
        parts = []
        if self.super_key:
            parts.append("LOGO")
        if self.ctrl:
            parts.append("CTRL")
        if self.alt:
            parts.append("ALT")
        if self.shift:
            parts.append("SHIFT")
        key = self.key.lower() if len(self.key) == 1 and self.key.isalpha() else self.key
        parts.append(key)
        return "+".join(parts)

    def to_string(self) -> str:
        if not self.is_valid:
            return ""
        parts = []
        if self.super_key:
            parts.append("Super")
        if self.ctrl:
            parts.append("Ctrl")
        if self.alt:
            parts.append("Alt")
        if self.shift:
            parts.append("Shift")
        parts.append(self.key_label())
        return "+".join(parts)

    def display(self) -> str:
        s = self.to_string()
        return s.replace("+", " + ") if s else "(disabled)"


# ---------------------------------------------------------------- auto-update (GitHub Releases + master fallback)


@dataclass
class UpdateInfo:
    remote_version: Tuple[int, ...]
    tag: str
    download_url: str
    file_name: str
    size_bytes: int = 0
    release_notes: str = ""
    source_label: str = "GitHub"
    is_tarball: bool = False
    is_deb: bool = False
    checksums_url: str = ""


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not Updater.is_allowed_url(newurl):
            raise urllib.error.URLError("Refusing redirect to untrusted URL.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Updater:
    LATEST_RELEASE_API = (
        f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/releases/latest"
    )
    MASTER_CORE_URL = (
        f"https://raw.githubusercontent.com/{REPO_OWNER}/{REPO_NAME}/master/linux/totp_core.py"
    )
    MASTER_TARBALL_URL = (
        f"https://codeload.github.com/{REPO_OWNER}/{REPO_NAME}/tar.gz/refs/heads/master"
    )
    USER_AGENT = "TOTP-Codes-Tray-Linux-Updater"
    ALLOWED_HOSTS = frozenset(
        {
            "github.com",
            "api.github.com",
            "raw.githubusercontent.com",
            "codeload.github.com",
            "objects.githubusercontent.com",
            "release-assets.githubusercontent.com",
        }
    )
    _MAX_FILE_BYTES = 5 * 1024 * 1024
    _MAX_TOTAL_BYTES = 20 * 1024 * 1024

    @classmethod
    def is_allowed_url(cls, url: str) -> bool:
        try:
            parsed = urllib.parse.urlparse(url)
        except ValueError:
            return False
        if parsed.scheme.lower() != "https":
            return False
        host = (parsed.hostname or "").lower()
        return host in cls.ALLOWED_HOSTS

    @classmethod
    def _urlopen(cls, req: urllib.request.Request, timeout: float):
        if not cls.is_allowed_url(req.full_url):
            raise ValueError("Refusing untrusted update URL.")
        opener = urllib.request.build_opener(_SafeRedirectHandler)
        return opener.open(req, timeout=timeout)

    @staticmethod
    def parse_version(text: Optional[str]) -> Optional[Tuple[int, ...]]:
        if not text:
            return None
        s = text.strip()
        if s.lower().startswith("v"):
            s = s[1:].strip()
        m = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?(?:\.(\d+))?", s)
        if not m:
            return None
        parts = [int(g) if g is not None else 0 for g in m.groups()]
        return tuple(parts)

    @classmethod
    def current_version(cls) -> Tuple[int, ...]:
        return cls.parse_version(APP_VERSION) or (1, 0, 0, 0)

    @staticmethod
    def format_version(ver: Optional[Tuple[int, ...]]) -> str:
        if not ver:
            return "v1.0.0"
        if len(ver) >= 4 and ver[3] > 0:
            return f"v{ver[0]}.{ver[1]}.{ver[2]}.{ver[3]}"
        b = ver[2] if len(ver) >= 3 else 0
        return f"v{ver[0]}.{ver[1]}.{b}"

    @classmethod
    def _fetch_text(cls, url: str, timeout: float = 12.0) -> Tuple[int, str]:
        req = urllib.request.Request(url, headers={"User-Agent": cls.USER_AGENT})
        try:
            with cls._urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, ""

    @staticmethod
    def _find_expected_sha256(sums_text: str, file_name: str) -> Optional[str]:
        target = os.path.basename(file_name).lower()
        for raw in sums_text.splitlines():
            line = raw.strip()
            m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
            if not m:
                continue
            listed = os.path.basename(m.group(2).strip()).lower()
            if listed == target:
                return m.group(1).lower()
        return None

    @classmethod
    def parse_release_json(cls, raw_json: str, prefer_deb: bool = False) -> Optional[UpdateInfo]:
        if not raw_json:
            return None
        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        if data.get("draft") or data.get("prerelease"):
            return None
        tag = str(data.get("tag_name") or "")
        ver = cls.parse_version(tag)
        if not ver:
            return None
        notes = str(data.get("body") or "").strip()

        checksums_url = ""
        linux_asset = None
        deb_asset = None
        for asset in data.get("assets") or []:
            name = str(asset.get("name") or "")
            url = str(asset.get("browser_download_url") or "")
            size = int(asset.get("size") or 0)
            if not cls.is_allowed_url(url):
                continue
            low = name.lower()
            if low == "sha256sums.txt":
                checksums_url = url
                continue
            if deb_asset is None and low.endswith(".deb") and APP_ID in low:
                safe_name = os.path.basename(name)
                if re.match(r"^[A-Za-z0-9._-]+\.deb$", safe_name):
                    deb_asset = (safe_name, url, size)
            if linux_asset is None and "linux" in low and (low.endswith(".tar.gz") or low.endswith(".tgz")):
                linux_asset = (os.path.basename(name), url, size)

        if prefer_deb and deb_asset is not None and checksums_url:
            name, url, size = deb_asset
            return UpdateInfo(
                remote_version=ver,
                tag=tag or cls.format_version(ver),
                download_url=url,
                file_name=name,
                size_bytes=size,
                release_notes=notes,
                source_label="GitHub Release (.deb)",
                is_tarball=False,
                is_deb=True,
                checksums_url=checksums_url,
            )

        if linux_asset is not None:
            name, url, size = linux_asset
            return UpdateInfo(
                remote_version=ver,
                tag=tag or cls.format_version(ver),
                download_url=url,
                file_name=name,
                size_bytes=size,
                release_notes=notes,
                source_label="GitHub Release",
                is_tarball=True,
                checksums_url=checksums_url,
            )

        tar_url = str(data.get("tarball_url") or "")
        if cls.is_allowed_url(tar_url):
            return UpdateInfo(
                remote_version=ver,
                tag=tag or cls.format_version(ver),
                download_url=tar_url,
                file_name=f"{REPO_NAME}-{tag or cls.format_version(ver)}.tar.gz",
                size_bytes=0,
                release_notes=notes,
                source_label="GitHub Release",
                is_tarball=True,
                checksums_url=checksums_url,
            )
        return None

    @classmethod
    def check_for_update(cls) -> Optional[UpdateInfo]:
        current = cls.current_version()
        prefer_deb = cls.is_apt_install(os.path.dirname(os.path.abspath(__file__)))
        status, body = cls._fetch_text(cls.LATEST_RELEASE_API)
        if status == 200 and body:
            rel = cls.parse_release_json(body, prefer_deb=prefer_deb)
            if rel and rel.remote_version > current:
                return rel
            return None
        if status != 404:
            raise OSError(f"GitHub API returned HTTP {status}")

        # Fallback: check master/linux/totp_core.py
        src_status, src = cls._fetch_text(cls.MASTER_CORE_URL)
        if src_status == 404:
            return None
        if src_status != 200:
            raise OSError(f"GitHub returned HTTP {src_status}")

        m = re.search(r'APP_VERSION\s*=\s*"([\d.]+)"', src)
        if not m:
            return None
        remote = cls.parse_version(m.group(1))
        if not remote or remote <= current:
            return None

        return UpdateInfo(
            remote_version=remote,
            tag=cls.format_version(remote),
            download_url=cls.MASTER_TARBALL_URL,
            file_name=f"{REPO_NAME}-master.tar.gz",
            size_bytes=0,
            release_notes=f"A newer build ({cls.format_version(remote)}) is available on GitHub.",
            source_label="GitHub (master)",
            is_tarball=True,
        )

    @classmethod
    def download_file(
        cls,
        info: UpdateInfo,
        dest_path: str,
        on_progress: Optional[Callable[[int, int], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> str:
        if not cls.is_allowed_url(info.download_url):
            raise ValueError("Refusing untrusted update URL.")

        expected_sha: Optional[str] = None
        if info.checksums_url and cls.is_allowed_url(info.checksums_url):
            s_code, s_text = cls._fetch_text(info.checksums_url)
            if s_code == 200 and s_text:
                expected_sha = cls._find_expected_sha256(s_text, info.file_name)
        # If downloading a release asset (not GitHub's dynamic source tarball), require a checksum.
        is_dynamic_source = "/tarball/" in info.download_url or "codeload.github.com" in info.download_url
        if not is_dynamic_source and not expected_sha:
            raise ValueError(f"Release is missing SHA-256 checksum for {info.file_name}.")

        req = urllib.request.Request(
            info.download_url, headers={"User-Agent": cls.USER_AGENT}
        )
        hasher = hashlib.sha256()
        with cls._urlopen(req, timeout=30) as resp:
            total_hdr = resp.headers.get("Content-Length")
            total = int(total_hdr) if total_hdr and total_hdr.isdigit() else info.size_bytes
            got = 0
            fd = os.open(dest_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as out:
                while True:
                    if is_cancelled and is_cancelled():
                        raise InterruptedError("Download cancelled.")
                    chunk = resp.read(16384)
                    if not chunk:
                        break
                    out.write(chunk)
                    hasher.update(chunk)
                    got += len(chunk)
                    if got > cls._MAX_TOTAL_BYTES:
                        raise ValueError("Update archive exceeds maximum allowed size.")
                    if on_progress:
                        on_progress(got, total)

        if expected_sha and not hmac.compare_digest(hasher.hexdigest().lower(), expected_sha):
            try:
                os.remove(dest_path)
            except OSError:
                pass
            raise ValueError("SHA-256 checksum verification failed for downloaded update.")
        return dest_path

    @staticmethod
    def is_system_install(install_dir: str) -> bool:
        norm = os.path.abspath(install_dir)
        return norm.startswith("/usr/") or not os.access(norm, os.W_OK)

    @staticmethod
    def is_apt_install(install_dir: str) -> bool:
        if not Updater.is_system_install(install_dir):
            return False
        if not shutil.which("apt-get") or not shutil.which("dpkg-query"):
            return False
        try:
            proc = subprocess.run(
                ["dpkg-query", "-W", "-f=${Status}", APP_ID],
                capture_output=True,
                text=True,
                timeout=3.0,
            )
            return proc.returncode == 0 and "install ok installed" in proc.stdout
        except Exception:
            return False

    @staticmethod
    def apt_upgrade_command() -> str:
        return f"sudo apt update && sudo apt install --only-upgrade {APP_ID}"

    @staticmethod
    def can_pkexec_install() -> bool:
        return bool(shutil.which("pkexec") and shutil.which("apt-get"))

    @staticmethod
    def install_deb_with_pkexec(deb_path: str) -> Tuple[int, str]:
        abs_deb = os.path.abspath(deb_path)
        if not abs_deb.endswith(".deb") or not os.path.isfile(abs_deb):
            return 1, "Downloaded .deb package not found."
        pkexec = shutil.which("pkexec")
        apt_get = shutil.which("apt-get")
        if not pkexec or not apt_get:
            return 1, "pkexec or apt-get is not available."
        proc = subprocess.run(
            [pkexec, apt_get, "install", "-y", abs_deb],
            capture_output=True,
            text=True,
            timeout=300,
        )
        msg = (proc.stderr or proc.stdout or "").strip()
        return proc.returncode, msg

    @staticmethod
    def apply_tarball_update(tar_path: str, install_dir: str) -> None:
        """Safely extracts linux/*.py files from a release tarball into install_dir with rollback."""
        if Updater.is_system_install(install_dir):
            raise PermissionError(
                "Installed system-wide (apt/dpkg). Run: sudo apt update && sudo apt upgrade totp-codes-tray"
            )
        with tempfile.TemporaryDirectory(prefix="totp-update-") as tmp:
            total_extracted = 0
            with tarfile.open(tar_path, "r:gz") as tf:
                members = tf.getmembers()
                extracted: Dict[str, str] = {}
                for m in members:
                    if not m.isfile():
                        continue
                    norm = m.name.replace("\\", "/")
                    parts = [p for p in norm.split("/") if p]
                    # Reject path traversal
                    if ".." in parts:
                        continue
                    fname = parts[-1]
                    if not (fname.endswith(".py") or fname == "install.sh"):
                        continue
                    if m.size < 0 or m.size > Updater._MAX_FILE_BYTES:
                        raise ValueError(f"Unexpected file size in update archive: {fname}")
                    # Match either <root>/linux/<file> or direct <file>
                    if (len(parts) >= 2 and parts[-2] == "linux") or len(parts) == 1:
                        src = tf.extractfile(m)
                        if src is None:
                            continue
                        data = src.read(Updater._MAX_FILE_BYTES + 1)
                        if len(data) > Updater._MAX_FILE_BYTES:
                            raise ValueError(f"Decompressed file too large: {fname}")
                        total_extracted += len(data)
                        if total_extracted > Updater._MAX_TOTAL_BYTES:
                            raise ValueError("Extracted update exceeds maximum allowed size.")
                        dst = os.path.join(tmp, fname)
                        with open(dst, "wb") as out:
                            out.write(data)
                        extracted[fname] = dst

            if "totp_tray.py" not in extracted or "totp_core.py" not in extracted:
                raise ValueError("Update archive does not contain Linux app files.")

            os.makedirs(install_dir, exist_ok=True)
            backups: Dict[str, str] = {}
            replaced: List[str] = []
            try:
                for fname, src_path in extracted.items():
                    target = os.path.join(install_dir, fname)
                    if os.path.isfile(target):
                        bak = os.path.join(tmp, fname + ".bak")
                        shutil.copy2(target, bak)
                        backups[target] = bak
                    stage = target + ".new"
                    shutil.copy2(src_path, stage)
                    if fname in ("totp_tray.py", "install.sh"):
                        os.chmod(stage, 0o755)
                    os.replace(stage, target)
                    replaced.append(target)
            except Exception:
                for target in reversed(replaced):
                    bak = backups.get(target)
                    if bak and os.path.isfile(bak):
                        try:
                            shutil.copy2(bak, target)
                        except OSError:
                            pass
                raise

    @staticmethod
    def restart_app(exit_cb: Optional[Callable[[], None]] = None) -> None:
        if exit_cb:
            exit_cb()
        script = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "totp_tray.py")
        )
        subprocess.Popen(
            [sys.executable, script],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
