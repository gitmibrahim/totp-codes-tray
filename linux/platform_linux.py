"""Linux desktop integration helpers (zero pip dependencies).

- Wayland / X11 detection
- Panel light/dark theme detection
- Single-instance Unix domain socket IPC (--show / --toggle)
- X11 global hotkey manager & active-window focus save/restore via libX11 ctypes
- Screen capture across Wayland & X11
- V4L2 camera listing and live frame capture via GStreamer or ffmpeg
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import select
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from totp_core import Paths, ShortcutSpec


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


def send_instance_command(cmd: str = "SHOW") -> bool:
    sock_path = Paths.runtime_socket()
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


class SingleInstanceServer:
    """Listens on a Unix socket so second launches or --toggle signal the running app."""

    def __init__(self, on_command: Callable[[str], None]):
        self._on_command = on_command
        self._path = Paths.runtime_socket()
        self._sock: Optional[socket.socket] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def try_acquire(self) -> bool:
        # Remove stale socket if nobody answers
        if os.path.exists(self._path):
            if send_instance_command("PING"):
                return False
            try:
                os.remove(self._path)
            except OSError:
                return False

        os.makedirs(os.path.dirname(self._path), exist_ok=True)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(self._path)
            os.chmod(self._path, 0o600)
            sock.listen(5)
            sock.setblocking(False)
        except OSError:
            sock.close()
            return False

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
    lib.XSetErrorHandler.argtypes = [_XErrorHandler]
    lib.XSetErrorHandler.restype = ctypes.c_void_p
    return lib


_x11 = _load_x11()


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
        try:
            _x11.XSetErrorHandler(_x_err_cb)
            _x11.XSetInputFocus(dpy, ctypes.c_ulong(win_id), _X_REVERT_TO_PARENT, 0)
            _x11.XFlush(dpy)
        finally:
            _x11.XCloseDisplay(dpy)


class HotKeyManager:
    """Global hotkey listener using X11 XGrabKey (no root / no pip deps).

    On Wayland sessions global key grabbing is restricted by the compositor, so
    mode reports 'wayland' and users can bind `totp-codes-tray --toggle`.
    """

    def __init__(self, on_hotkey: Callable[[], None]):
        self._on_hotkey = on_hotkey
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._paused = False
        self._current = ShortcutSpec()
        self._pending_spec: Optional[ShortcutSpec] = None
        self._wake_r, self._wake_w = os.pipe()
        self._thread: Optional[threading.Thread] = None
        self.mode: str = "disabled"  # "x11", "wayland", "unavailable", "disabled"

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

    def apply(self, spec: ShortcutSpec) -> str:
        self._current = spec if spec is not None else ShortcutSpec()
        if not self._current.is_valid:
            self.mode = "disabled"
            with self._lock:
                self._pending_spec = ShortcutSpec()
            self._wake()
            return self.mode

        if is_wayland():
            self.mode = "wayland"
            return self.mode

        if _x11 is None:
            self.mode = "unavailable"
            return self.mode

        with self._lock:
            self._pending_spec = self._current
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run_x11, daemon=True)
            self._thread.start()
        self._wake()
        # Brief wait to let the grab report status
        time.sleep(0.05)
        return self.mode

    def _run_x11(self) -> None:
        global _last_x11_error
        dpy = _x11.XOpenDisplay(None)
        if not dpy:
            self.mode = "unavailable"
            return
        _x11.XSetErrorHandler(_x_err_cb)
        root = _x11.XDefaultRootWindow(dpy)
        xfd = _x11.XConnectionNumber(dpy)
        grabbed: List[Tuple[int, int]] = []

        def ungrab_all() -> None:
            for kc, mod in grabbed:
                _x11.XUngrabKey(dpy, kc, mod, root)
            grabbed.clear()
            _x11.XSync(dpy, 0)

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
            for extra in (0, _MOD2_MASK, _LOCK_MASK, _MOD2_MASK | _LOCK_MASK):
                mod = base_mod | extra
                _x11.XGrabKey(
                    dpy, kc, mod, root, 0, _X_GRAB_MODE_ASYNC, _X_GRAB_MODE_ASYNC
                )
                grabbed.append((kc, mod))
                ok = True
            _x11.XSync(dpy, 0)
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
        self._stop.set()
        self._wake()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        for fd in (self._wake_r, self._wake_w):
            try:
                os.close(fd)
            except OSError:
                pass


# ---------------------------------------------------------------- screen capture


def capture_screen_to_pixbuf():
    """Capture the full screen as a GdkPixbuf.Pixbuf (X11 & Wayland).

    Returns (pixbuf_or_none, error_message_or_none).
    """
    from gi.repository import Gdk, GdkPixbuf

    tmp_fd, tmp_path = tempfile.mkstemp(prefix="totp-snip-", suffix=".png")
    os.close(tmp_fd)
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
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass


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
            desc = (
                f"v4l2src device={device.path} ! videoconvert ! "
                f"videoscale ! video/x-raw,format=RGB,width={self.width},height={self.height} ! "
                "appsink name=sink emit-signals=true max-buffers=1 drop=true sync=false"
            )
            pipe = Gst.parse_launch(desc)
            sink = pipe.get_by_name("sink")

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
