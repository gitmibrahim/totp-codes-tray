"""Linux desktop integration helpers (zero pip dependencies).

- Wayland / X11 detection
- Panel light/dark theme detection
- Single-instance Unix domain socket IPC (--show / --toggle)
- X11 global hotkey manager & active-window focus save/restore via libX11 ctypes
- Screen capture across Wayland & X11
- V4L2 camera listing and live frame capture via GStreamer or ffmpeg
"""

from __future__ import annotations

import ast
import ctypes
import ctypes.util
import fcntl
import os
import select
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from totp_core import APP_ID, APP_NAME, Paths, ShortcutSpec


# ---------------------------------------------------------------- environment


def is_wayland() -> bool:
    st = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if st == "wayland":
        return True
    if st == "x11":
        return False
    return bool(os.environ.get("WAYLAND_DISPLAY"))


def has_x11_display() -> bool:
    return bool(os.environ.get("DISPLAY"))


def is_gnome() -> bool:
    """True on GNOME / Ubuntu / Unity / Budgie / Pop!_OS / Zorin sessions."""
    desk = " ".join(
        (
            os.environ.get("XDG_CURRENT_DESKTOP", ""),
            os.environ.get("XDG_SESSION_DESKTOP", ""),
            os.environ.get("DESKTOP_SESSION", ""),
            os.environ.get("GDMSESSION", ""),
        )
    ).lower()
    if any(tok in desk for tok in ("gnome", "ubuntu", "unity", "budgie", "pop", "zorin")):
        return True
    return bool(os.environ.get("GNOME_DESKTOP_SESSION_ID"))


def panel_is_light() -> bool:
    """Best-effort check whether the desktop panel/theme is light."""
    try:
        if shutil.which("gsettings"):
            # GNOME 42+ color-scheme
            p = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            if p.returncode == 0:
                val = p.stdout.strip().strip("'").lower()
                if "dark" in val:
                    return False
                if "light" in val or "default" in val:
                    # Check gtk-theme too in case a dark theme is set
                    p2 = subprocess.run(
                        ["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"],
                        capture_output=True,
                        text=True,
                        timeout=1.5,
                    )
                    if p2.returncode == 0 and "dark" in p2.stdout.lower():
                        return False
                    return val == "prefer-light"
    except Exception:
        pass
    # Ubuntu/GNOME top bar is dark by default, so default to False (white glyph)
    return False


# ---------------------------------------------------------------- single instance IPC


_SINGLE_INSTANCE_BUS_NAME = "io.github.gitmibrahim.TotpCodesTray"
_SINGLE_INSTANCE_OBJ_PATH = "/io/github/gitmibrahim/TotpCodesTray"
_SINGLE_INSTANCE_IFACE = "io.github.gitmibrahim.TotpCodesTray"
_SINGLE_INSTANCE_XML = f"""
<node>
  <interface name="{_SINGLE_INSTANCE_IFACE}">
    <method name="SendCommand">
      <arg name="cmd" type="s" direction="in"/>
    </method>
  </interface>
</node>
"""


def _send_socket_command(sock_path: str, cmd: str) -> bool:
    if not os.path.exists(sock_path):
        return False
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(1.0)
        s.connect(sock_path)
        s.sendall(cmd.encode("utf-8"))
        s.close()
        return True
    except OSError:
        return False


def _send_dbus_command(cmd: str) -> bool:
    if cmd == "PING":
        return False
    try:
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            _SINGLE_INSTANCE_BUS_NAME,
            _SINGLE_INSTANCE_OBJ_PATH,
            _SINGLE_INSTANCE_IFACE,
            "SendCommand",
            GLib.Variant("(s)", (cmd,)),
            None,
            Gio.DBusCallFlags.NO_AUTO_START,
            1000,
            None,
        )
        return True
    except Exception:
        return False


def send_instance_command(cmd: str = "SHOW") -> bool:
    for sock_path in Paths.runtime_socket_candidates():
        if _send_socket_command(sock_path, cmd):
            return True
    return _send_dbus_command(cmd)


class SingleInstanceServer:
    """Enforces a single instance per desktop session via D-Bus, flock, and Unix socket."""

    def __init__(self, on_command: Callable[[str], None]):
        self._on_command = on_command
        self._path = Paths.runtime_socket()
        self._lock_path = Paths.runtime_lock()
        self._lock_fd: Optional[int] = None
        self._sock: Optional[socket.socket] = None
        self._bus = None
        self._dbus_reg_id = 0
        self._dbus_owned = False
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _try_acquire_dbus(self) -> Optional[bool]:
        """Return True if acquired, False if already owned elsewhere, None if D-Bus unavailable."""
        try:
            from gi.repository import Gio, GLib

            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            # DBUS_NAME_FLAG_DO_NOT_QUEUE = 0x4
            res = bus.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "RequestName",
                GLib.Variant("(su)", (_SINGLE_INSTANCE_BUS_NAME, 0x4)),
                GLib.VariantType("(u)"),
                Gio.DBusCallFlags.NONE,
                1000,
                None,
            ).unpack()[0]
            # 1 = PRIMARY_OWNER, 4 = ALREADY_OWNER, 3 = EXISTS
            if res not in (1, 4):
                return False
            self._bus = bus
            self._dbus_owned = True
            info = Gio.DBusNodeInfo.new_for_xml(_SINGLE_INSTANCE_XML).interfaces[0]
            self._dbus_reg_id = bus.register_object(
                _SINGLE_INSTANCE_OBJ_PATH,
                info,
                self._dbus_method_call,
                None,
                None,
            )
            return True
        except Exception:
            return None

    def _dbus_method_call(
        self, _conn, _sender, _path, _iface, method_name, parameters, invocation
    ) -> None:
        try:
            if method_name == "SendCommand":
                (cmd,) = parameters.unpack()
                clean = str(cmd or "").strip().upper()
                if clean in ("SHOW", "TOGGLE"):
                    self._on_command(clean)
            invocation.return_value(None)
        except Exception as exc:
            invocation.return_dbus_error(f"{_SINGLE_INSTANCE_IFACE}.Error", str(exc))

    def _try_acquire_flock(self) -> bool:
        lock_dir = os.path.dirname(self._lock_path)
        os.makedirs(lock_dir, mode=0o700, exist_ok=True)
        old_umask = os.umask(0o077)
        fd: Optional[int] = None
        try:
            fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._lock_fd = fd
            return True
        except OSError:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            return False
        finally:
            os.umask(old_umask)

    def try_acquire(self) -> bool:
        dbus_res = self._try_acquire_dbus()
        if dbus_res is False:
            return False

        if not self._try_acquire_flock():
            self.close()
            return False

        # We now hold the exclusive flock (and D-Bus name if available),
        # so any existing socket file is guaranteed stale and safe to remove.
        if os.path.exists(self._path):
            if _send_socket_command(self._path, "PING"):
                self.close()
                return False
            try:
                os.remove(self._path)
            except OSError:
                self.close()
                return False

        sock_dir = os.path.dirname(self._path)
        os.makedirs(sock_dir, mode=0o700, exist_ok=True)
        # Ensure fallback /tmp socket is created with 0600 permissions atomically (no bind/chmod race).
        old_umask = os.umask(0o077)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(self._path)
            os.chmod(self._path, 0o600)
            sock.listen(5)
            sock.setblocking(False)
        except OSError:
            sock.close()
            self.close()
            return False
        finally:
            os.umask(old_umask)

        self._sock = sock
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return True

    def _loop(self) -> None:
        while not self._stop.is_set() and self._sock is not None:
            try:
                rlist, _, _ = select.select([self._sock], [], [], 0.25)
            except (OSError, ValueError):
                break
            if not rlist:
                continue
            try:
                conn, _ = self._sock.accept()
                conn.settimeout(0.5)
                data = conn.recv(64).decode("utf-8", errors="ignore").strip().upper()
                conn.close()
                if data in ("SHOW", "TOGGLE"):
                    self._on_command(data)
            except OSError:
                continue

    def close(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
            try:
                if os.path.exists(self._path):
                    os.remove(self._path)
            except OSError:
                pass
        if self._bus is not None:
            if self._dbus_reg_id:
                try:
                    self._bus.unregister_object(self._dbus_reg_id)
                except Exception:
                    pass
                self._dbus_reg_id = 0
            if self._dbus_owned:
                try:
                    from gi.repository import Gio, GLib

                    self._bus.call_sync(
                        "org.freedesktop.DBus",
                        "/org/freedesktop/DBus",
                        "org.freedesktop.DBus",
                        "ReleaseName",
                        GLib.Variant("(s)", (_SINGLE_INSTANCE_BUS_NAME,)),
                        GLib.VariantType("(u)"),
                        Gio.DBusCallFlags.NONE,
                        500,
                        None,
                    )
                except Exception:
                    pass
                self._dbus_owned = False
            self._bus = None
        if self._lock_fd is not None:
            try:
                os.close(self._lock_fd)
            except OSError:
                pass
            self._lock_fd = None


# ---------------------------------------------------------------- X11 focus + global hotkey (ctypes)

_X_KEYPRESS = 2
_X_REVERT_TO_PARENT = 2
_X_GRAB_MODE_ASYNC = 1

_SHIFT_MASK = 1 << 0
_LOCK_MASK = 1 << 1
_CONTROL_MASK = 1 << 2
_MOD1_MASK = 1 << 3  # Alt
_MOD2_MASK = 1 << 4  # NumLock
_MOD4_MASK = 1 << 6  # Super / Win


class _XKeyEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("root", ctypes.c_ulong),
        ("subwindow", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("x_root", ctypes.c_int),
        ("y_root", ctypes.c_int),
        ("state", ctypes.c_uint),
        ("keycode", ctypes.c_uint),
        ("same_screen", ctypes.c_int),
    ]


class _XEvent(ctypes.Union):
    _fields_ = [
        ("type", ctypes.c_int),
        ("xkey", _XKeyEvent),
        ("pad", ctypes.c_long * 24),
    ]


_XErrorHandler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_last_x11_error = False


def _ignore_x_error(_display, _event) -> int:
    global _last_x11_error
    _last_x11_error = True
    return 0


_x_err_cb = _XErrorHandler(_ignore_x_error)


def _load_x11():
    if not has_x11_display():
        return None
    name = ctypes.util.find_library("X11") or "libX11.so.6"
    try:
        lib = ctypes.CDLL(name)
    except OSError:
        return None

    lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    lib.XOpenDisplay.restype = ctypes.c_void_p
    lib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    lib.XDefaultRootWindow.restype = ctypes.c_ulong
    lib.XStringToKeysym.argtypes = [ctypes.c_char_p]
    lib.XStringToKeysym.restype = ctypes.c_ulong
    lib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    lib.XKeysymToKeycode.restype = ctypes.c_ubyte
    lib.XGrabKey.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_uint,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
    ]
    lib.XUngrabKey.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_uint,
        ctypes.c_ulong,
    ]
    lib.XConnectionNumber.argtypes = [ctypes.c_void_p]
    lib.XConnectionNumber.restype = ctypes.c_int
    lib.XPending.argtypes = [ctypes.c_void_p]
    lib.XPending.restype = ctypes.c_int
    lib.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XEvent)]
    lib.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.XFlush.argtypes = [ctypes.c_void_p]
    lib.XGetInputFocus.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_int),
    ]
    lib.XSetInputFocus.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    lib.XSetErrorHandler.argtypes = [ctypes.c_void_p]
    lib.XSetErrorHandler.restype = ctypes.c_void_p
    return lib


_x11 = _load_x11()
_x_err_cb_ptr = ctypes.cast(_x_err_cb, ctypes.c_void_p)


class X11Focus:
    """Best-effort X11 active window save/restore."""

    @staticmethod
    def get_active_window() -> int:
        if _x11 is None or is_wayland():
            return 0
        dpy = _x11.XOpenDisplay(None)
        if not dpy:
            return 0
        try:
            win = ctypes.c_ulong(0)
            revert = ctypes.c_int(0)
            _x11.XGetInputFocus(dpy, ctypes.byref(win), ctypes.byref(revert))
            return int(win.value)
        finally:
            _x11.XCloseDisplay(dpy)

    @staticmethod
    def restore_window(win_id: int) -> None:
        if not win_id or _x11 is None or is_wayland():
            return
        dpy = _x11.XOpenDisplay(None)
        if not dpy:
            return
        prev = _x11.XSetErrorHandler(_x_err_cb_ptr)
        try:
            _x11.XSetInputFocus(dpy, ctypes.c_ulong(win_id), _X_REVERT_TO_PARENT, 0)
            _x11.XSync(dpy, 0)
        finally:
            _x11.XSetErrorHandler(prev)
            _x11.XCloseDisplay(dpy)


# ---------------------------------------------------------------- GNOME & Portal global shortcuts


class GnomeShortcutHelper:
    """Registers a custom global shortcut via GNOME gsettings (Wayland & X11)."""

    MEDIA_KEYS_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
    CUSTOM_BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings"
    SLOT_PATH = f"{CUSTOM_BASE}/{APP_ID}/"
    CUSTOM_SCHEMA = f"org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:{SLOT_PATH}"

    @classmethod
    def _run_gsettings(cls, args: List[str]) -> Optional[subprocess.CompletedProcess]:
        if not shutil.which("gsettings"):
            return None
        try:
            return subprocess.run(
                ["gsettings"] + args,
                capture_output=True,
                text=True,
                timeout=2.0,
            )
        except Exception:
            return None

    @classmethod
    def _get_paths(cls) -> Optional[List[str]]:
        p = cls._run_gsettings(["get", cls.MEDIA_KEYS_SCHEMA, "custom-keybindings"])
        if p is None or p.returncode != 0:
            return None
        raw = p.stdout.strip()
        if not raw or raw == "@as []":
            return []
        try:
            val = ast.literal_eval(raw)
        except Exception:
            return None
        if not isinstance(val, (list, tuple)):
            return None
        return [str(x) for x in val]

    @staticmethod
    def _format_list(items: List[str]) -> str:
        if not items:
            return "[]"
        return "[" + ", ".join("'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'" for s in items) + "]"

    @classmethod
    def is_available(cls) -> bool:
        return is_gnome() and cls._get_paths() is not None

    @classmethod
    def register(cls, spec: ShortcutSpec) -> bool:
        if not spec or not spec.is_valid:
            return cls.unregister()
        paths = cls._get_paths()
        if paths is None:
            return False
        accel = spec.gtk_accel()
        if not accel:
            return False
        cmd = f"{Paths.app_exec_command()} --toggle"

        # Populate the slot keys BEFORE registering SLOT_PATH in custom-keybindings
        # so gsd-media-keys reads complete values immediately when notified.
        for key, value in (("name", APP_NAME), ("command", cmd), ("binding", accel)):
            p = cls._run_gsettings(["set", cls.CUSTOM_SCHEMA, key, value])
            if p is None or p.returncode != 0:
                return False

        if cls.SLOT_PATH not in paths:
            paths.append(cls.SLOT_PATH)
            p = cls._run_gsettings(
                ["set", cls.MEDIA_KEYS_SCHEMA, "custom-keybindings", cls._format_list(paths)]
            )
            if p is None or p.returncode != 0:
                return False
        return True

    @classmethod
    def unregister(cls) -> bool:
        paths = cls._get_paths()
        if paths is None:
            return False
        if cls.SLOT_PATH in paths:
            new_paths = [x for x in paths if x != cls.SLOT_PATH]
            cls._run_gsettings(
                [
                    "set",
                    cls.MEDIA_KEYS_SCHEMA,
                    "custom-keybindings",
                    cls._format_list(new_paths),
                ]
            )
        for key in ("name", "command", "binding"):
            cls._run_gsettings(["reset", cls.CUSTOM_SCHEMA, key])
        return True


class PortalGlobalShortcuts:
    """XDG Desktop Portal GlobalShortcuts client over Gio D-Bus (Wayland)."""

    BUS_NAME = "org.freedesktop.portal.Desktop"
    OBJECT_PATH = "/org/freedesktop/portal/desktop"
    IFACE = "org.freedesktop.portal.GlobalShortcuts"
    REQ_IFACE = "org.freedesktop.portal.Request"
    SES_IFACE = "org.freedesktop.portal.Session"
    SHORTCUT_ID = "toggle-popup"

    def __init__(self, on_hotkey: Callable[[], None]):
        self._on_hotkey = on_hotkey
        self._bus = None
        self._session_handle: Optional[str] = None
        self._subs: List[int] = []
        self._counter = 0
        self._active = False
        self._spec: Optional[ShortcutSpec] = None
        self._on_result: Optional[Callable[[bool], None]] = None

    @property
    def active(self) -> bool:
        return self._active

    def _next_token(self, prefix: str) -> str:
        self._counter += 1
        return f"totp_{prefix}_{os.getpid()}_{self._counter}"

    def _ensure_bus(self):
        if self._bus is not None:
            return self._bus
        try:
            from gi.repository import Gio

            self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            return self._bus
        except Exception:
            return None

    def is_available(self) -> bool:
        bus = self._ensure_bus()
        if bus is None:
            return False
        try:
            from gi.repository import Gio, GLib

            res = bus.call_sync(
                self.BUS_NAME,
                self.OBJECT_PATH,
                "org.freedesktop.DBus.Properties",
                "Get",
                GLib.Variant("(ss)", (self.IFACE, "version")),
                GLib.VariantType("(v)"),
                Gio.DBusCallFlags.NONE,
                1000,
                None,
            )
            ver = res.unpack()[0]
            return int(ver) >= 1
        except Exception:
            return False

    def apply(
        self, spec: ShortcutSpec, on_result: Optional[Callable[[bool], None]] = None
    ) -> bool:
        self.dispose()
        self._on_result = on_result
        if not spec or not spec.is_valid:
            return False
        if not self.is_available():
            return False
        self._spec = spec
        try:
            from gi.repository import Gio, GLib

            bus = self._bus
            sender = bus.get_unique_name().replace(".", "_").lstrip(":")
            handle_token = self._next_token("req")
            session_token = self._next_token("ses")
            req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{handle_token}"

            sub_id = bus.signal_subscribe(
                self.BUS_NAME,
                self.REQ_IFACE,
                "Response",
                req_path,
                None,
                Gio.DBusSignalFlags.NO_MATCH_RULE,
                self._on_create_session_response,
            )
            self._subs.append(sub_id)
            bus.call(
                self.BUS_NAME,
                self.OBJECT_PATH,
                self.IFACE,
                "CreateSession",
                GLib.Variant(
                    "(a{sv})",
                    (
                        {
                            "handle_token": GLib.Variant("s", handle_token),
                            "session_handle_token": GLib.Variant("s", session_token),
                        },
                    ),
                ),
                None,
                Gio.DBusCallFlags.NONE,
                -1,
                None,
                None,
            )
            return True
        except Exception:
            self.dispose()
            return False

    def _report_result(self, ok: bool) -> None:
        self._active = ok
        cb = self._on_result
        self._on_result = None
        if cb is not None:
            try:
                cb(ok)
            except Exception:
                pass

    def _on_create_session_response(
        self, _conn, _sender, _obj_path, _iface, _signal, params
    ) -> None:
        try:
            from gi.repository import Gio, GLib

            code, results = params.unpack()
            if code != 0 or not self._spec:
                self._report_result(False)
                return
            self._session_handle = results.get("session_handle")
            if not self._session_handle:
                self._report_result(False)
                return

            bus = self._bus
            sender = bus.get_unique_name().replace(".", "_").lstrip(":")
            handle_token = self._next_token("bind")
            req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{handle_token}"

            self._subs.append(
                bus.signal_subscribe(
                    self.BUS_NAME,
                    self.REQ_IFACE,
                    "Response",
                    req_path,
                    None,
                    Gio.DBusSignalFlags.NO_MATCH_RULE,
                    self._on_bind_response,
                )
            )
            self._subs.append(
                bus.signal_subscribe(
                    self.BUS_NAME,
                    self.IFACE,
                    "Activated",
                    self._session_handle,
                    None,
                    Gio.DBusSignalFlags.NO_MATCH_RULE,
                    self._on_activated,
                )
            )

            shortcuts = [
                (
                    self.SHORTCUT_ID,
                    {
                        "description": GLib.Variant("s", f"Toggle {APP_NAME}"),
                        "preferred_trigger": GLib.Variant("s", self._spec.xdg_trigger()),
                    },
                )
            ]
            bus.call(
                self.BUS_NAME,
                self.OBJECT_PATH,
                self.IFACE,
                "BindShortcuts",
                GLib.Variant(
                    "(oa(sa{sv})sa{sv})",
                    (
                        self._session_handle,
                        shortcuts,
                        "",
                        {"handle_token": GLib.Variant("s", handle_token)},
                    ),
                ),
                None,
                Gio.DBusCallFlags.NONE,
                -1,
                None,
                None,
            )
        except Exception:
            self._report_result(False)

    def _on_bind_response(
        self, _conn, _sender, _obj_path, _iface, _signal, params
    ) -> None:
        try:
            code, _results = params.unpack()
            self._report_result(code == 0)
        except Exception:
            self._report_result(False)

    def _on_activated(
        self, _conn, _sender, _obj_path, _iface, _signal, params
    ) -> None:
        try:
            _session_handle, shortcut_id, _ts, _opts = params.unpack()
            if shortcut_id == self.SHORTCUT_ID:
                self._on_hotkey()
        except Exception:
            pass

    def dispose(self) -> None:
        self._active = False
        self._on_result = None
        if self._bus is not None:
            for sub_id in self._subs:
                try:
                    self._bus.signal_unsubscribe(sub_id)
                except Exception:
                    pass
            self._subs.clear()
            if self._session_handle:
                try:
                    from gi.repository import Gio

                    self._bus.call(
                        self.BUS_NAME,
                        self._session_handle,
                        self.SES_IFACE,
                        "Close",
                        None,
                        None,
                        Gio.DBusCallFlags.NONE,
                        -1,
                        None,
                        None,
                    )
                except Exception:
                    pass
                self._session_handle = None


class HotKeyManager:
    """Global hotkey manager across GNOME (Wayland & X11), Portal Wayland, and X11.

    Modes: 'gnome', 'portal', 'x11', 'wayland', 'conflict', 'unavailable', 'disabled'.
    """

    def __init__(self, on_hotkey: Callable[[], None]):
        self._on_hotkey = on_hotkey
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._paused = False
        self._current = ShortcutSpec()
        self._pending_spec: Optional[ShortcutSpec] = None
        self._apply_done = threading.Event()
        self._wake_r, self._wake_w = os.pipe()
        self._thread: Optional[threading.Thread] = None
        self._portal = PortalGlobalShortcuts(on_hotkey)
        self.mode: str = "disabled"

    @property
    def current(self) -> ShortcutSpec:
        return self._current

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        self._paused = False

    def _wake(self) -> None:
        try:
            os.write(self._wake_w, b"\x01")
        except OSError:
            pass

    def _clear_x11_grab(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            with self._lock:
                self._pending_spec = ShortcutSpec()
            self._wake()

    def apply(self, spec: ShortcutSpec) -> str:
        prev_mode = self.mode
        self._current = spec if spec is not None else ShortcutSpec()
        if not self._current.is_valid:
            self._portal.dispose()
            self._clear_x11_grab()
            if prev_mode == "gnome" or GnomeShortcutHelper.is_available():
                GnomeShortcutHelper.unregister()
            self.mode = "disabled"
            return self.mode

        # On GNOME (both Wayland & X11), register a custom keybinding via gsettings
        # pointing to `<app> --toggle` so Super+T works immediately out of the box.
        if GnomeShortcutHelper.is_available():
            self._portal.dispose()
            self._clear_x11_grab()
            if GnomeShortcutHelper.register(self._current):
                self.mode = "gnome"
                return self.mode

        if is_wayland():
            self._clear_x11_grab()
            self.mode = "portal_pending"

            def _on_portal_done(ok: bool) -> None:
                if self.mode == "portal_pending":
                    self.mode = "portal" if ok else "wayland"

            if self._portal.apply(self._current, on_result=_on_portal_done):
                return self.mode
            self.mode = "wayland"
            return self.mode

        self._portal.dispose()
        if _x11 is None:
            self.mode = "unavailable"
            return self.mode

        with self._lock:
            self._pending_spec = self._current
        self._apply_done.clear()
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run_x11, daemon=True)
            self._thread.start()
        self._wake()
        self._apply_done.wait(timeout=0.5)
        return self.mode

    def _run_x11(self) -> None:
        global _last_x11_error
        dpy = _x11.XOpenDisplay(None)
        if not dpy:
            self.mode = "unavailable"
            return
        root = _x11.XDefaultRootWindow(dpy)
        xfd = _x11.XConnectionNumber(dpy)
        grabbed: List[Tuple[int, int]] = []

        def ungrab_all() -> None:
            prev = _x11.XSetErrorHandler(_x_err_cb_ptr)
            try:
                for kc, mod in grabbed:
                    _x11.XUngrabKey(dpy, kc, mod, root)
                grabbed.clear()
                _x11.XSync(dpy, 0)
            finally:
                _x11.XSetErrorHandler(prev)

        def grab_spec(spec: ShortcutSpec) -> None:
            global _last_x11_error
            ungrab_all()
            if not spec or not spec.is_valid:
                self.mode = "disabled"
                return
            ks = _x11.XStringToKeysym(spec.x11_keysym_name().encode("utf-8"))
            if not ks:
                self.mode = "unavailable"
                return
            kc = int(_x11.XKeysymToKeycode(dpy, ks))
            if not kc:
                self.mode = "unavailable"
                return

            base_mod = 0
            if spec.super_key:
                base_mod |= _MOD4_MASK
            if spec.ctrl:
                base_mod |= _CONTROL_MASK
            if spec.alt:
                base_mod |= _MOD1_MASK
            if spec.shift:
                base_mod |= _SHIFT_MASK

            _last_x11_error = False
            ok = False
            prev = _x11.XSetErrorHandler(_x_err_cb_ptr)
            try:
                for extra in (0, _MOD2_MASK, _LOCK_MASK, _MOD2_MASK | _LOCK_MASK):
                    mod = base_mod | extra
                    _x11.XGrabKey(
                        dpy, kc, mod, root, 0, _X_GRAB_MODE_ASYNC, _X_GRAB_MODE_ASYNC
                    )
                    grabbed.append((kc, mod))
                    ok = True
                _x11.XSync(dpy, 0)
            finally:
                _x11.XSetErrorHandler(prev)
            if _last_x11_error:
                ungrab_all()
                self.mode = "conflict"
            else:
                self.mode = "x11" if ok else "unavailable"

        ev = _XEvent()
        try:
            while not self._stop.is_set():
                pending = None
                with self._lock:
                    if self._pending_spec is not None:
                        pending = self._pending_spec
                        self._pending_spec = None
                if pending is not None:
                    grab_spec(pending)
                    self._apply_done.set()

                try:
                    rlist, _, _ = select.select([xfd, self._wake_r], [], [], 0.25)
                except (OSError, ValueError):
                    break

                if self._wake_r in rlist:
                    try:
                        os.read(self._wake_r, 64)
                    except OSError:
                        pass

                if xfd in rlist:
                    while _x11.XPending(dpy) > 0:
                        _x11.XNextEvent(dpy, ctypes.byref(ev))
                        if ev.type == _X_KEYPRESS and not self._paused:
                            self._on_hotkey()
        finally:
            ungrab_all()
            _x11.XCloseDisplay(dpy)

    def dispose(self) -> None:
        self._portal.dispose()
        self._stop.set()
        self._wake()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        for fd in (self._wake_r, self._wake_w):
            try:
                os.close(fd)
            except OSError:
                pass


# ---------------------------------------------------------------- StatusNotifierItem tray (Gio D-Bus)

_SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <method name="ProvideXdgActivationToken">
      <arg name="token" type="s" direction="in"/>
    </method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
  </interface>
</node>
"""

_DBUSMENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
    <signal name="ItemActivationRequested">
      <arg name="id" type="i"/>
      <arg name="timestamp" type="u"/>
    </signal>
  </interface>
</node>
"""


def _rgba_to_argb_bytes(rgba: bytes) -> bytes:
    """Convert tightly packed RGBA bytes to big-endian ARGB32 bytes for SNI IconPixmap."""
    out = bytearray(len(rgba))
    out[0::4] = rgba[3::4]
    out[1::4] = rgba[0::4]
    out[2::4] = rgba[1::4]
    out[3::4] = rgba[2::4]
    return bytes(out)


@dataclass
class TrayMenuItem:
    item_id: int
    label: str = ""
    is_separator: bool = False
    is_check: bool = False
    checked: bool = False
    enabled: bool = True
    visible: bool = True
    on_activate: Optional[Callable[[bool], None]] = None


class StatusNotifierTray:
    """Pure-Gio org.kde.StatusNotifierItem + com.canonical.dbusmenu implementation.

    Sets ItemIsMenu=False and implements Activate/SecondaryActivate so panels
    that honor the SNI spec open the popup directly on left-click while keeping
    the full right-click context menu.
    """

    ITEM_PATH = "/StatusNotifierItem"
    MENU_PATH = "/MenuBar"
    WATCHER_NAME = "org.kde.StatusNotifierWatcher"
    WATCHER_PATH = "/StatusNotifierWatcher"
    WATCHER_IFACE = "org.kde.StatusNotifierWatcher"

    def __init__(
        self,
        app_id: str,
        title: str,
        icon_name: str,
        icon_theme_path: str,
        icon_rgba: bytes,
        icon_size: int,
        menu_items: List[TrayMenuItem],
        on_activate: Callable[[], None],
        on_context_menu: Optional[Callable[[int, int], None]] = None,
    ):
        self._app_id = app_id
        self._title = title
        self._tooltip = title
        self._icon_name = icon_name
        self._icon_theme_path = icon_theme_path
        self._icon_size = icon_size
        self._icon_argb = _rgba_to_argb_bytes(icon_rgba)
        self._menu_items = menu_items
        self._items_by_id: Dict[int, TrayMenuItem] = {i.item_id: i for i in menu_items}
        self._on_activate = on_activate
        self._on_context_menu = on_context_menu
        self._revision = 1
        self._bus = None
        self._bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._own_id = 0
        self._watch_id = 0
        self._sni_reg_id = 0
        self._menu_reg_id = 0
        self._name_owned = False
        self._watcher_owner: Optional[str] = None
        self._registered_watcher_owner: Optional[str] = None
        self.last_activation_token: str = ""

    def start(self) -> bool:
        try:
            from gi.repository import Gio, GLib

            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            has_watcher = bus.call_sync(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "NameHasOwner",
                GLib.Variant("(s)", (self.WATCHER_NAME,)),
                GLib.VariantType("(b)"),
                Gio.DBusCallFlags.NONE,
                1000,
                None,
            ).unpack()[0]
            if not has_watcher:
                return False

            self._bus = bus
            sni_info = Gio.DBusNodeInfo.new_for_xml(_SNI_XML).interfaces[0]
            menu_info = Gio.DBusNodeInfo.new_for_xml(_DBUSMENU_XML).interfaces[0]

            self._sni_reg_id = bus.register_object(
                self.ITEM_PATH,
                sni_info,
                self._sni_method_call,
                self._sni_get_property,
                None,
            )
            self._menu_reg_id = bus.register_object(
                self.MENU_PATH,
                menu_info,
                self._menu_method_call,
                self._menu_get_property,
                None,
            )

            self._own_id = Gio.bus_own_name_on_connection(
                bus,
                self._bus_name,
                Gio.BusNameOwnerFlags.NONE,
                self._on_name_acquired,
                self._on_name_lost,
            )
            self._watch_id = Gio.bus_watch_name_on_connection(
                bus,
                self.WATCHER_NAME,
                Gio.BusNameWatcherFlags.NONE,
                self._on_watcher_appeared,
                self._on_watcher_vanished,
            )
            return True
        except Exception:
            self.dispose()
            return False

    def _on_name_acquired(self, _conn, _name) -> None:
        self._name_owned = True
        self._maybe_register_with_watcher()

    def _on_name_lost(self, _conn, _name) -> None:
        self._name_owned = False
        self._registered_watcher_owner = None

    def _on_watcher_appeared(self, _conn, _name, name_owner: str) -> None:
        self._watcher_owner = name_owner or ""
        self._maybe_register_with_watcher()

    def _on_watcher_vanished(self, _conn, _name) -> None:
        self._watcher_owner = None
        self._registered_watcher_owner = None

    def _maybe_register_with_watcher(self) -> None:
        if not self._name_owned or not self._watcher_owner:
            return
        if self._registered_watcher_owner == self._watcher_owner:
            return
        self._registered_watcher_owner = self._watcher_owner
        self._register_with_watcher()

    def _register_with_watcher(self) -> None:
        if self._bus is None:
            return
        try:
            from gi.repository import Gio, GLib

            self._bus.call(
                self.WATCHER_NAME,
                self.WATCHER_PATH,
                self.WATCHER_IFACE,
                "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (self._bus_name,)),
                None,
                Gio.DBusCallFlags.NONE,
                -1,
                None,
                None,
            )
        except Exception:
            pass

    def _emit_sni(self, signal_name: str, params=None) -> None:
        if self._bus is None:
            return
        try:
            self._bus.emit_signal(
                None,
                self.ITEM_PATH,
                "org.kde.StatusNotifierItem",
                signal_name,
                params,
            )
        except Exception:
            pass

    def set_icon(self, icon_name: str, icon_rgba: bytes) -> None:
        self._icon_name = icon_name
        self._icon_argb = _rgba_to_argb_bytes(icon_rgba)
        self._emit_sni("NewIcon", None)

    def set_tooltip(self, text: str) -> None:
        self._tooltip = text
        self._emit_sni("NewToolTip", None)

    def update_item(
        self,
        item_id: int,
        *,
        label: Optional[str] = None,
        checked: Optional[bool] = None,
        enabled: Optional[bool] = None,
        visible: Optional[bool] = None,
    ) -> None:
        item = self._items_by_id.get(item_id)
        if item is None:
            return
        changed = False
        if label is not None and item.label != label:
            item.label = label
            changed = True
        if checked is not None and item.checked != checked:
            item.checked = checked
            changed = True
        if enabled is not None and item.enabled != enabled:
            item.enabled = enabled
            changed = True
        if visible is not None and item.visible != visible:
            item.visible = visible
            changed = True
        if not changed or self._bus is None:
            return
        try:
            from gi.repository import GLib

            self._revision += 1
            props = self._item_props(item, [])
            self._bus.emit_signal(
                None,
                self.MENU_PATH,
                "com.canonical.dbusmenu",
                "ItemsPropertiesUpdated",
                GLib.Variant("(a(ia{sv})a(ias))", ([(item.item_id, props)], [])),
            )
            self._bus.emit_signal(
                None,
                self.MENU_PATH,
                "com.canonical.dbusmenu",
                "LayoutUpdated",
                GLib.Variant("(ui)", (self._revision, 0)),
            )
        except Exception:
            pass

    def _sni_get_property(self, _conn, _sender, _path, _iface, prop_name):
        from gi.repository import GLib

        if prop_name == "Category":
            return GLib.Variant("s", "ApplicationStatus")
        if prop_name == "Id":
            return GLib.Variant("s", self._app_id)
        if prop_name == "Title":
            return GLib.Variant("s", self._title)
        if prop_name == "Status":
            return GLib.Variant("s", "Active")
        if prop_name == "WindowId":
            return GLib.Variant("i", 0)
        if prop_name == "IconThemePath":
            return GLib.Variant("s", self._icon_theme_path)
        if prop_name == "Menu":
            return GLib.Variant("o", self.MENU_PATH)
        if prop_name == "ItemIsMenu":
            return GLib.Variant("b", False)
        if prop_name == "IconName":
            return GLib.Variant("s", self._icon_name)
        if prop_name == "IconPixmap":
            return GLib.Variant(
                "a(iiay)", [(self._icon_size, self._icon_size, self._icon_argb)]
            )
        if prop_name in ("OverlayIconName", "AttentionIconName", "AttentionMovieName"):
            return GLib.Variant("s", "")
        if prop_name in ("OverlayIconPixmap", "AttentionIconPixmap"):
            return GLib.Variant("a(iiay)", [])
        if prop_name == "ToolTip":
            return GLib.Variant("(sa(iiay)ss)", ("", [], self._tooltip, ""))
        return None

    def _sni_method_call(
        self, _conn, _sender, _path, _iface, method_name, parameters, invocation
    ) -> None:
        try:
            from gi.repository import GLib

            if method_name in ("Activate", "SecondaryActivate"):
                GLib.idle_add(lambda: (self._on_activate(), False)[1])
            elif method_name == "ContextMenu":
                x, y = parameters.unpack()
                if self._on_context_menu is not None:
                    GLib.idle_add(lambda: (self._on_context_menu(x, y), False)[1])
            elif method_name == "ProvideXdgActivationToken":
                (token,) = parameters.unpack()
                self.last_activation_token = str(token or "")
            invocation.return_value(None)
        except Exception as exc:
            invocation.return_dbus_error(
                "org.kde.StatusNotifierItem.Error", str(exc)
            )

    def _item_props(self, item: TrayMenuItem, prop_names: List[str]):
        from gi.repository import GLib

        if item.is_separator:
            props = {
                "type": GLib.Variant("s", "separator"),
                "visible": GLib.Variant("b", item.visible),
            }
        else:
            props = {
                "label": GLib.Variant("s", item.label),
                "enabled": GLib.Variant("b", item.enabled),
                "visible": GLib.Variant("b", item.visible),
            }
            if item.is_check:
                props["toggle-type"] = GLib.Variant("s", "checkmark")
                props["toggle-state"] = GLib.Variant("i", 1 if item.checked else 0)
        if prop_names:
            return {k: v for k, v in props.items() if k in prop_names}
        return props

    def _menu_get_property(self, _conn, _sender, _path, _iface, prop_name):
        from gi.repository import GLib

        if prop_name == "Version":
            return GLib.Variant("u", 3)
        if prop_name == "TextDirection":
            return GLib.Variant("s", "ltr")
        if prop_name == "Status":
            return GLib.Variant("s", "normal")
        if prop_name == "IconThemePath":
            return GLib.Variant("as", [])
        return None

    def _menu_method_call(
        self, _conn, _sender, _path, _iface, method_name, parameters, invocation
    ) -> None:
        try:
            from gi.repository import GLib

            if method_name == "GetLayout":
                parent_id, depth, prop_names = parameters.unpack()
                if parent_id == 0:
                    root_props = {"children-display": GLib.Variant("s", "submenu")}
                    if prop_names:
                        root_props = {
                            k: v for k, v in root_props.items() if k in prop_names
                        }
                    children = []
                    if depth != 0:
                        for item in self._menu_items:
                            children.append(
                                GLib.Variant(
                                    "(ia{sv}av)",
                                    (item.item_id, self._item_props(item, prop_names), []),
                                )
                            )
                    layout = (0, root_props, children)
                else:
                    item = self._items_by_id.get(parent_id)
                    if item is None:
                        layout = (parent_id, {}, [])
                    else:
                        layout = (parent_id, self._item_props(item, prop_names), [])
                invocation.return_value(
                    GLib.Variant("(u(ia{sv}av))", (self._revision, layout))
                )
            elif method_name == "GetGroupProperties":
                ids, prop_names = parameters.unpack()
                result = []
                wanted = set(ids) if ids else None
                if wanted is None or 0 in wanted:
                    rp = {"children-display": GLib.Variant("s", "submenu")}
                    if prop_names:
                        rp = {k: v for k, v in rp.items() if k in prop_names}
                    result.append((0, rp))
                for item in self._menu_items:
                    if wanted is None or item.item_id in wanted:
                        result.append((item.item_id, self._item_props(item, prop_names)))
                invocation.return_value(GLib.Variant("(a(ia{sv}))", (result,)))
            elif method_name == "GetProperty":
                item_id, name = parameters.unpack()
                if item_id == 0 and name == "children-display":
                    val = GLib.Variant("s", "submenu")
                else:
                    item = self._items_by_id.get(item_id)
                    props = self._item_props(item, [name]) if item else {}
                    val = props.get(name)
                    if val is None:
                        val = GLib.Variant("s", "")
                invocation.return_value(GLib.Variant("(v)", (val,)))
            elif method_name == "Event":
                item_id, event_id, _data, _ts = parameters.unpack()
                self._dispatch_menu_event(item_id, event_id)
                invocation.return_value(None)
            elif method_name == "EventGroup":
                events = parameters.unpack()[0]
                for item_id, event_id, _data, _ts in events:
                    self._dispatch_menu_event(item_id, event_id)
                invocation.return_value(GLib.Variant("(ai)", ([],)))
            elif method_name == "AboutToShow":
                invocation.return_value(GLib.Variant("(b)", (False,)))
            elif method_name == "AboutToShowGroup":
                invocation.return_value(GLib.Variant("(aiai)", ([], [])))
            else:
                invocation.return_value(None)
        except Exception as exc:
            invocation.return_dbus_error("com.canonical.dbusmenu.Error", str(exc))

    def _dispatch_menu_event(self, item_id: int, event_id: str) -> None:
        if event_id != "clicked":
            return
        item = self._items_by_id.get(item_id)
        if item is None or item.is_separator or not item.enabled:
            return
        if item.is_check:
            new_state = not item.checked
            self.update_item(item_id, checked=new_state)
        else:
            new_state = False
        if item.on_activate is not None:
            from gi.repository import GLib

            cb = item.on_activate
            GLib.idle_add(lambda: (cb(new_state), False)[1])

    def dispose(self) -> None:
        from gi.repository import Gio

        self._name_owned = False
        self._watcher_owner = None
        self._registered_watcher_owner = None
        if self._watch_id:
            try:
                Gio.bus_unwatch_name(self._watch_id)
            except Exception:
                pass
            self._watch_id = 0
        if self._own_id:
            try:
                Gio.bus_unown_name(self._own_id)
            except Exception:
                pass
            self._own_id = 0
        if self._bus is not None:
            for reg_id in (self._sni_reg_id, self._menu_reg_id):
                if reg_id:
                    try:
                        self._bus.unregister_object(reg_id)
                    except Exception:
                        pass
            self._sni_reg_id = 0
            self._menu_reg_id = 0
            self._bus = None


# ---------------------------------------------------------------- screen capture


def capture_screen_to_pixbuf():
    """Capture the full screen as a GdkPixbuf.Pixbuf (X11 & Wayland).

    Returns (pixbuf_or_none, error_message_or_none).
    """
    from gi.repository import Gdk, GdkPixbuf

    tmp_dir = tempfile.mkdtemp(prefix="totp-snip-")
    tmp_path = os.path.join(tmp_dir, "screen.png")
    try:
        commands: List[List[str]] = []
        if is_wayland():
            if shutil.which("grim"):
                commands.append(["grim", tmp_path])
            if shutil.which("gnome-screenshot"):
                commands.append(["gnome-screenshot", "-f", tmp_path])
            if shutil.which("spectacle"):
                commands.append(["spectacle", "-b", "-n", "-f", "-o", tmp_path])
        else:
            if shutil.which("scrot"):
                commands.append(["scrot", "-o", tmp_path])
            if shutil.which("maim"):
                commands.append(["maim", tmp_path])
            if shutil.which("gnome-screenshot"):
                commands.append(["gnome-screenshot", "-f", tmp_path])
            if shutil.which("spectacle"):
                commands.append(["spectacle", "-b", "-n", "-f", "-o", tmp_path])
            if shutil.which("import"):
                commands.append(["import", "-window", "root", tmp_path])

        for cmd in commands:
            try:
                p = subprocess.run(cmd, capture_output=True, timeout=8)
                if p.returncode == 0 and os.path.getsize(tmp_path) > 0:
                    pb = GdkPixbuf.Pixbuf.new_from_file(tmp_path)
                    if pb is not None:
                        return pb, None
            except Exception:
                continue

        # Fallback: direct GDK root window capture (works on X11 with no CLI tools)
        if not is_wayland():
            root = Gdk.get_default_root_window()
            if root is not None:
                w = root.get_width()
                h = root.get_height()
                if w > 0 and h > 0:
                    pb = Gdk.pixbuf_get_from_window(root, 0, 0, w, h)
                    if pb is not None:
                        return pb, None

        if is_wayland():
            return None, (
                "Could not capture the screen on Wayland.\n"
                "Install 'grim' (wlroots/Sway/Hyprland) or 'gnome-screenshot', "
                "or use 'Paste image' / 'Image file...' instead."
            )
        return None, (
            "Could not capture the screen.\n"
            "Install 'scrot', 'maim', or 'gnome-screenshot', or use 'Image file...'."
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


# ---------------------------------------------------------------- V4L2 camera capture


@dataclass
class CameraDevice:
    index: int
    path: str
    name: str

    def __str__(self) -> str:
        return self.name


def list_camera_devices() -> List[CameraDevice]:
    devices: List[CameraDevice] = []
    v4l_dir = "/sys/class/video4linux"
    if not os.path.isdir(v4l_dir):
        return devices

    entries = []
    for entry in os.listdir(v4l_dir):
        if not entry.startswith("video"):
            continue
        suffix = entry[5:]
        if not suffix.isdigit():
            continue
        idx = int(suffix)
        dev_path = f"/dev/{entry}"
        if not os.path.exists(dev_path):
            continue
        # Prefer index 0 nodes when available (higher indices are often metadata)
        node_index = 0
        idx_file = os.path.join(v4l_dir, entry, "index")
        try:
            with open(idx_file, "r", encoding="utf-8") as f:
                node_index = int(f.read().strip())
        except Exception:
            pass
        if node_index != 0:
            continue
        name = entry
        name_file = os.path.join(v4l_dir, entry, "name")
        try:
            with open(name_file, "r", encoding="utf-8", errors="replace") as f:
                n = f.read().strip()
                if n:
                    name = f"{n} ({dev_path})"
        except Exception:
            pass
        entries.append((idx, dev_path, name))

    entries.sort(key=lambda t: t[0])
    for idx, dev_path, name in entries:
        devices.append(CameraDevice(index=idx, path=dev_path, name=name))
    return devices


class CameraCapture:
    """Streams live RGB24 frames from /dev/video* via GStreamer or ffmpeg."""

    def __init__(self, width: int = 640, height: int = 480):
        self.width = width
        self.height = height
        self._lock = threading.Lock()
        self._latest: Optional[Tuple[bytes, int, int]] = None
        self._running = False
        self._proc: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._gst_pipeline = None

    def start(self, device: CameraDevice) -> None:
        self.stop()
        # Try GStreamer first (low latency, preinstalled on most GNOME/Ubuntu desktops)
        if self._try_start_gstreamer(device):
            return
        # Fallback to ffmpeg rawvideo pipe
        if self._try_start_ffmpeg(device):
            return
        raise RuntimeError(
            "Install 'gstreamer1.0-plugins-good' + 'gir1.2-gstreamer-1.0', or 'ffmpeg'."
        )

    def _try_start_gstreamer(self, device: CameraDevice) -> bool:
        try:
            import gi

            gi.require_version("Gst", "1.0")
            from gi.repository import Gst

            Gst.init(None)
            pipe = Gst.Pipeline.new("totp-cam")
            src = Gst.ElementFactory.make("v4l2src", "src")
            conv = Gst.ElementFactory.make("videoconvert", "conv")
            scale = Gst.ElementFactory.make("videoscale", "scale")
            caps_filter = Gst.ElementFactory.make("capsfilter", "caps")
            sink = Gst.ElementFactory.make("appsink", "sink")
            if not all((pipe, src, conv, scale, caps_filter, sink)):
                return False
            src.set_property("device", device.path)
            caps_filter.set_property(
                "caps",
                Gst.Caps.from_string(
                    f"video/x-raw,format=RGB,width={self.width},height={self.height}"
                ),
            )
            sink.set_property("emit-signals", True)
            sink.set_property("max-buffers", 1)
            sink.set_property("drop", True)
            sink.set_property("sync", False)
            for elem in (src, conv, scale, caps_filter, sink):
                pipe.add(elem)
            if not (src.link(conv) and conv.link(scale) and scale.link(caps_filter) and caps_filter.link(sink)):
                return False

            def on_new_sample(appsink):
                sample = appsink.emit("pull-sample")
                if sample is None:
                    return Gst.FlowReturn.OK
                caps = sample.get_caps()
                s = caps.get_structure(0)
                w = s.get_value("width")
                h = s.get_value("height")
                buf = sample.get_buffer()
                ok, mapinfo = buf.map(Gst.MapFlags.READ)
                if ok:
                    try:
                        data = bytes(mapinfo.data)
                        with self._lock:
                            self._latest = (data, w, h)
                    finally:
                        buf.unmap(mapinfo)
                return Gst.FlowReturn.OK

            sink.connect("new-sample", on_new_sample)
            ret = pipe.set_state(Gst.State.PLAYING)
            if ret == Gst.StateChangeReturn.FAILURE:
                pipe.set_state(Gst.State.NULL)
                return False
            self._gst_pipeline = pipe
            self._running = True
            return True
        except Exception:
            return False

    def _try_start_ffmpeg(self, device: CameraDevice) -> bool:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return False
        cmd = [
            ffmpeg,
            "-loglevel",
            "error",
            "-f",
            "v4l2",
            "-video_size",
            f"{self.width}x{self.height}",
            "-i",
            device.path,
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
        except OSError:
            return False

        self._proc = proc
        self._running = True
        frame_bytes = self.width * self.height * 3

        def reader() -> None:
            while self._running and proc.poll() is None and proc.stdout is not None:
                buf = bytearray()
                while len(buf) < frame_bytes and self._running:
                    chunk = proc.stdout.read(frame_bytes - len(buf))
                    if not chunk:
                        return
                    buf.extend(chunk)
                if len(buf) == frame_bytes:
                    with self._lock:
                        self._latest = (bytes(buf), self.width, self.height)

        self._thread = threading.Thread(target=reader, daemon=True)
        self._thread.start()
        return True

    def grab_frame(self) -> Optional[Tuple[bytes, int, int]]:
        with self._lock:
            return self._latest

    def stop(self) -> None:
        self._running = False
        if self._gst_pipeline is not None:
            try:
                from gi.repository import Gst

                self._gst_pipeline.set_state(Gst.State.NULL)
            except Exception:
                pass
            self._gst_pipeline = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._thread is not None:
            self._thread.join(timeout=0.5)
            self._thread = None
        with self._lock:
            self._latest = None
