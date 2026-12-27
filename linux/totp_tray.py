#!/usr/bin/env python3
"""TOTP Codes Tray — Linux GTK 3 system tray app.

Feature-complete Linux counterpart to TotpTray.cs:
- StatusNotifierItem (AyatanaAppIndicator3 / AppIndicator3) with Gtk.StatusIcon fallback
- Light/dark theme + matching monochrome "2FA" square-font tray icon
- 278px owner-drawn popup with live 30s horizontal countdown bar & firework sparkles
- Fast keyboard workflow (Up/Down wrap-around, Home/End, Enter copy+close+restore, Esc)
- Encrypted local storage (Secret Service keyring or 0600 keyfile fallback)
- Manual add, bulk import (otpauth://, otpauth-migration://), QR scanner
  (screen snip, live webcam, image file, clipboard paste), and export dialog
- Customizable global shortcut (X11 direct grab, Wayland --toggle IPC)
- Start at login (.desktop autostart) and GitHub auto-updater
"""

from __future__ import annotations

import math
import os
import random
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

# Ensure sibling modules resolve even when invoked via symlink
_HERE = os.path.dirname(os.path.realpath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from art import render_badge_rgba, render_clipboard_rgba, render_tray_fade_rgba, render_tray_rgba, write_icons, write_png
from qr_decoder import decode_pixbuf, decode_rgba, try_zbarimg_file
from totp_core import (
    APP_ID,
    APP_NAME,
    DEFAULT_SHORTCUT,
    Account,
    ImportBatch,
    KeyringProvider,
    OtpExport,
    OtpImport,
    Paths,
    Settings,
    ShortcutSpec,
    Startup,
    Store,
    Totp,
    UpdateInfo,
    Updater,
)

# Handle non-GUI CLI flags before importing GTK so --write-icons / --autostart work headless
def _handle_cli_early(argv: List[str]) -> Tuple[Optional[str], bool]:
    import_dir: Optional[str] = None
    open_on_start = False
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--write-icons" and i + 1 < len(argv):
            write_icons(argv[i + 1])
            sys.exit(0)
        if arg == "--autostart" and i + 1 < len(argv):
            Startup.set(argv[i + 1].lower() == "on")
            sys.exit(0)
        if arg == "--import" and i + 1 < len(argv):
            import_dir = argv[i + 1]
            i += 1
        elif arg == "--show":
            from platform_linux import send_instance_command

            if send_instance_command("SHOW"):
                sys.exit(0)
            open_on_start = True
        elif arg == "--toggle":
            from platform_linux import send_instance_command

            if send_instance_command("TOGGLE"):
                sys.exit(0)
            open_on_start = True
        i += 1
    return import_dir, open_on_start


_IMPORT_DIR, _OPEN_ON_START = _handle_cli_early(sys.argv[1:])

try:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango
    import cairo
except ImportError as exc:
    sys.stderr.write(
        "GTK 3 / PyGObject is required to run TOTP Codes Tray on Linux.\n"
        "Install on Ubuntu/Debian:\n"
        "  sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1\n"
        "Install on Fedora:\n"
        "  sudo dnf install python3-gobject gtk3 libayatana-appindicator-gtk3\n"
        "Install on Arch:\n"
        "  sudo pacman -S python-gobject gtk3 libayatana-appindicator\n"
        f"\nDetails: {exc}\n"
    )
    sys.exit(1)

# Optional modern tray indicator (required on GNOME/KDE/Wayland)
AppIndicator3 = None
for _ns in ("AyatanaAppIndicator3", "AppIndicator3"):
    try:
        gi.require_version(_ns, "0.1")
        AppIndicator3 = __import__(f"gi.repository.{_ns}", fromlist=[_ns])
        break
    except (ValueError, ImportError):
        continue

from platform_linux import (
    CameraCapture,
    CameraDevice,
    HotKeyManager,
    SingleInstanceServer,
    StatusNotifierTray,
    TrayMenuItem,
    X11Focus,
    capture_screen_to_pixbuf,
    is_wayland,
    list_camera_devices,
    panel_is_light,
)


# ---------------------------------------------------------------- look: palette & helpers


@dataclass(frozen=True)
class Palette:
    border: Tuple[float, float, float]
    bg: Tuple[float, float, float]
    row_alt: Tuple[float, float, float]
    input_bg: Tuple[float, float, float]
    name: Tuple[float, float, float]
    muted: Tuple[float, float, float]
    text: Tuple[float, float, float]
    blue: Tuple[float, float, float]
    red: Tuple[float, float, float]
    green: Tuple[float, float, float]
    sel: Tuple[float, float, float]


def _rgb(r: int, g: int, b: int) -> Tuple[float, float, float]:
    return (r / 255.0, g / 255.0, b / 255.0)


def _hex(c: Tuple[float, float, float]) -> str:
    return f"#{int(round(c[0]*255)):02x}{int(round(c[1]*255)):02x}{int(round(c[2]*255)):02x}"


PALETTE_LIGHT = Palette(
    border=_rgb(190, 196, 208),
    bg=_rgb(255, 255, 255),
    row_alt=_rgb(243, 246, 251),
    input_bg=_rgb(255, 255, 255),
    name=_rgb(45, 50, 66),
    muted=_rgb(95, 102, 120),
    text=_rgb(15, 20, 35),
    blue=_rgb(30, 100, 220),
    red=_rgb(210, 40, 40),
    green=_rgb(15, 140, 65),
    sel=_rgb(214, 228, 255),
)

PALETTE_DARK = Palette(
    border=_rgb(72, 75, 88),
    bg=_rgb(30, 31, 38),
    row_alt=_rgb(38, 40, 49),
    input_bg=_rgb(48, 50, 60),
    name=_rgb(232, 234, 242),
    muted=_rgb(150, 157, 175),
    text=_rgb(255, 255, 255),
    blue=_rgb(90, 150, 255),
    red=_rgb(255, 105, 105),
    green=_rgb(90, 205, 130),
    sel=_rgb(55, 70, 105),
)


def current_palette() -> Palette:
    return PALETTE_DARK if Settings.dark else PALETTE_LIGHT


def _build_css(pal: Palette) -> bytes:
    css = f"""
    window.totp-popup {{
        background-color: {_hex(pal.border)};
    }}
    window.totp-dialog {{
        background-color: {_hex(pal.bg)};
        color: {_hex(pal.name)};
    }}
    box.totp-footer {{
        background-color: {_hex(pal.row_alt)};
    }}
    box.totp-header {{
        background-color: {_hex(pal.row_alt)};
        border-bottom: 1px solid {_hex(pal.border)};
    }}
    button.totp-header-btn {{
        background-image: none;
        background-color: transparent;
        border: none;
        border-radius: 2px;
        padding: 0 7px;
        min-height: 26px;
        box-shadow: none;
    }}
    button.totp-header-btn:hover {{
        background-color: {_hex(pal.sel)};
    }}
    button.totp-header-btn:focus,
    button.totp-icon-btn:focus,
    button.totp-secondary:focus {{
        outline: 1.5px dotted {_hex(pal.blue)};
        outline-offset: -2px;
    }}
    button.totp-primary:focus,
    button.totp-update:focus,
    button.totp-undo-btn:focus {{
        outline: 1.5px dotted #ffffff;
        outline-offset: -2px;
    }}
    label.totp-header-btn-lbl {{
        color: {_hex(pal.blue)};
        font-weight: 600;
        font-size: 12px;
    }}
    entry.totp-input, textview.totp-textarea, textview.totp-textarea text {{
        background-color: {_hex(pal.input_bg)};
        color: {_hex(pal.text)};
        border: 1px solid {_hex(pal.border)};
        border-radius: 2px;
        padding: 3px 6px;
        font-size: 13px;
        min-height: 22px;
        box-shadow: none;
    }}
    textview.totp-mono, textview.totp-mono text {{
        font-family: monospace;
        font-size: 12px;
    }}
    button.totp-primary {{
        background-image: none;
        background-color: {_hex(pal.blue)};
        color: #ffffff;
        border: none;
        border-radius: 2px;
        padding: 4px 10px;
        font-weight: 600;
        font-size: 13px;
        min-height: 24px;
        box-shadow: none;
    }}
    button.totp-primary:disabled {{
        opacity: 0.45;
    }}
    button.totp-update {{
        background-image: none;
        background-color: {_hex(pal.blue)};
        color: #ffffff;
        border: none;
        border-radius: 2px;
        padding: 2px 10px;
        font-weight: 600;
        font-size: 12px;
        min-height: 20px;
        box-shadow: none;
    }}
    button.totp-secondary {{
        background-image: none;
        background-color: {_hex(pal.row_alt)};
        color: {_hex(pal.name)};
        border: 1px solid {_hex(pal.border)};
        border-radius: 2px;
        padding: 3px 8px;
        font-weight: 600;
        font-size: 12px;
        min-height: 22px;
        box-shadow: none;
    }}
    button.totp-secondary:hover {{
        background-color: {_hex(pal.sel)};
    }}
    button.totp-icon-btn {{
        background-image: none;
        background-color: transparent;
        border: none;
        border-radius: 2px;
        padding: 0;
        min-width: 24px;
        min-height: 22px;
        box-shadow: none;
    }}
    button.totp-icon-btn:hover {{
        background-color: {_hex(pal.sel)};
    }}
    button.totp-undo-btn {{
        background-image: none;
        background-color: {_hex(pal.blue)};
        color: #ffffff;
        border: none;
        border-radius: 2px;
        padding: 2px 10px;
        font-weight: 600;
        font-size: 12px;
        min-width: 56px;
        min-height: 22px;
        box-shadow: none;
    }}
    button.totp-undo-btn:hover {{
        opacity: 0.9;
    }}
    label.totp-name {{
        color: {_hex(pal.name)};
        font-size: 13px;
    }}
    label.totp-muted {{
        color: {_hex(pal.muted)};
        font-size: 12px;
    }}
    label.totp-ok {{
        color: {_hex(pal.green)};
        font-size: 12px;
    }}
    label.totp-err {{
        color: {_hex(pal.red)};
        font-size: 12px;
    }}
    label.totp-title {{
        color: {_hex(pal.name)};
        font-weight: 600;
        font-size: 14px;
    }}
    radiobutton, checkbutton {{
        color: {_hex(pal.name)};
        font-size: 12px;
    }}
    """
    return css.encode("utf-8")


_css_provider = Gtk.CssProvider()
Gtk.StyleContext.add_provider_for_screen(
    Gdk.Screen.get_default(),
    _css_provider,
    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
)


def apply_global_css(pal: Palette) -> None:
    _css_provider.load_from_data(_build_css(pal))


def make_badge_pixbuf(size: int = 64) -> GdkPixbuf.Pixbuf:
    rgba = render_badge_rgba(size)
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(rgba), GdkPixbuf.Colorspace.RGB, True, 8, size, size, size * 4
    )


def make_tray_pixbuf(light_panel: bool, size: int = 24) -> GdkPixbuf.Pixbuf:
    rgba = render_tray_rgba(size, light_panel=light_panel)
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(rgba), GdkPixbuf.Colorspace.RGB, True, 8, size, size, size * 4
    )


def pixbuf_from_rgba(rgba: bytes, size: int = 24) -> GdkPixbuf.Pixbuf:
    return GdkPixbuf.Pixbuf.new_from_bytes(
        GLib.Bytes.new(rgba), GdkPixbuf.Colorspace.RGB, True, 8, size, size, size * 4
    )


_clip_clear_timer_id = 0
_clip_last_secret: Optional[str] = None


def _clear_clipboard_if_matching() -> bool:
    global _clip_clear_timer_id, _clip_last_secret
    _clip_clear_timer_id = 0
    expected = _clip_last_secret
    _clip_last_secret = None
    if not expected:
        return False
    cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    if cb.wait_for_text() == expected:
        cb.clear()
        cb.store()
    return False


def copy_text_to_clipboard(text: str, clear_after_seconds: int = 30) -> None:
    """Copy sensitive text with password-manager exclusion hint and auto-clear timer."""
    global _clip_clear_timer_id, _clip_last_secret
    cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    try:
        targets = [
            Gtk.TargetEntry.new("UTF8_STRING", 0, 0),
            Gtk.TargetEntry.new("TEXT", 0, 0),
            Gtk.TargetEntry.new("STRING", 0, 0),
            Gtk.TargetEntry.new("x-kde-passwordManagerHint", 0, 1),
        ]

        def get_cb(_clipboard, sel_data, info, _user_data):
            if info == 1:
                sel_data.set(Gdk.Atom.intern("x-kde-passwordManagerHint", False), 8, b"secret")
            else:
                sel_data.set_text(text, -1)

        def clear_cb(_clipboard, _user_data):
            pass

        if cb.set_with_data(targets, get_cb, clear_cb, None):
            cb.store()
        else:
            cb.set_text(text, -1)
            cb.store()
    except Exception:
        cb.set_text(text, -1)
        cb.store()

    _clip_last_secret = text
    if _clip_clear_timer_id != 0:
        GLib.source_remove(_clip_clear_timer_id)
        _clip_clear_timer_id = 0
    if clear_after_seconds > 0:
        _clip_clear_timer_id = GLib.timeout_add_seconds(
            clear_after_seconds, _clear_clipboard_if_matching
        )


def set_status_class(label: Gtk.Label, kind: str) -> None:
    ctx = label.get_style_context()
    for c in ("totp-muted", "totp-ok", "totp-err"):
        ctx.remove_class(c)
    ctx.add_class(kind)


# ---------------------------------------------------------------- owner-drawn code list + countdown strip


class CodeListArea(Gtk.DrawingArea):
    ROW_W = 278
    ROW_H = 62
    COPIED_ICON_DURATION = 5.0
    COPIED_ICON_SIZE = 20
    DELETE_ICON_SIZE = 20
    ICON_GAP = 6
    ICON_RIGHT_MARGIN = 14
    HOVER_ANIM_SEC = 0.18

    def __init__(
        self,
        accounts: List[Account],
        on_activate: Callable[[Account], None],
        on_user_click: Optional[Callable[[], None]] = None,
        on_delete: Optional[Callable[[Account], None]] = None,
        on_context_menu: Optional[Callable[[Account, Gdk.EventButton], None]] = None,
    ):
        super().__init__()
        self.accounts = accounts
        self.on_activate = on_activate
        self.on_user_click = on_user_click
        self.on_delete = on_delete
        self.on_context_menu = on_context_menu
        self.selected = 0 if accounts else -1
        self.scroll_offset = 0
        self.pal = PALETTE_LIGHT
        self._copied_account: Optional[Account] = None
        self._copied_until = 0.0
        self._hovered_account: Optional[Account] = None
        self._hover_on_delete = False
        self._reveal: Dict[int, float] = {}
        self._last_anim_time = time.monotonic()
        self._last_pointer: Optional[Tuple[float, float]] = None
        self._clip_pixbuf_dark: Optional[GdkPixbuf.Pixbuf] = None
        self._clip_pixbuf_light: Optional[GdkPixbuf.Pixbuf] = None

        self.set_can_focus(True)
        self.set_has_tooltip(True)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
        )
        self.connect("draw", self._on_draw)
        self.connect("button-press-event", self._on_button_press)
        self.connect("motion-notify-event", self._on_motion)
        self.connect("leave-notify-event", self._on_leave)
        self.connect("query-tooltip", self._on_query_tooltip)
        self.connect("scroll-event", self._on_scroll)

    def _height(self) -> int:
        return self.get_allocated_height()

    def _max_scroll(self, viewport_h: Optional[int] = None) -> int:
        h = self._height() if viewport_h is None else viewport_h
        return max(0, len(self.accounts) * self.ROW_H - h)

    def _clamp_scroll(self, viewport_h: Optional[int] = None) -> None:
        m = self._max_scroll(viewport_h)
        if self.scroll_offset < 0:
            self.scroll_offset = 0
        elif self.scroll_offset > m:
            self.scroll_offset = m

    def _ensure_visible(self, idx: int, viewport_h: Optional[int] = None) -> None:
        if idx < 0 or idx >= len(self.accounts):
            return
        top = idx * self.ROW_H
        bottom = top + self.ROW_H
        h = self._height() if viewport_h is None else viewport_h
        if top < self.scroll_offset:
            self.scroll_offset = top
        elif h > 0 and bottom > self.scroll_offset + h:
            self.scroll_offset = bottom - h
        self._clamp_scroll(viewport_h)

    def select_row(self, idx: int, viewport_h: Optional[int] = None) -> None:
        if not self.accounts:
            self.selected = -1
            self.scroll_offset = 0
            self.queue_draw()
            return
        idx = max(0, min(len(self.accounts) - 1, idx))
        self.selected = idx
        self._ensure_visible(idx, viewport_h)
        self.queue_draw()

    def activate_selected(self) -> None:
        if 0 <= self.selected < len(self.accounts):
            self.on_activate(self.accounts[self.selected])

    @staticmethod
    def _ease_out_cubic(t: float) -> float:
        inv = 1.0 - t
        return 1.0 - inv * inv * inv

    def _trash_base_x(self) -> float:
        w = self.get_allocated_width()
        if w <= 0:
            w = self.ROW_W
        return w - self.ICON_RIGHT_MARGIN - self.DELETE_ICON_SIZE

    def _trash_hit_contains(self, x: float, y: float, row_y: float) -> bool:
        hx0 = self._trash_base_x() - 6.0
        hy0 = row_y + (self.ROW_H - 32.0) / 2.0
        return hx0 <= x <= hx0 + self.DELETE_ICON_SIZE + 12.0 and hy0 <= y <= hy0 + 32.0

    def _update_hover_at(self, x: float, y: float) -> None:
        self._last_pointer = (x, y)
        idx = int(y + self.scroll_offset) // self.ROW_H
        if 0 <= idx < len(self.accounts):
            next_acc: Optional[Account] = self.accounts[idx]
            next_del = self._trash_hit_contains(x, y, idx * self.ROW_H - self.scroll_offset)
        else:
            next_acc = None
            next_del = False
        changed = (next_acc is not self._hovered_account) or (next_del != self._hover_on_delete)
        self._hovered_account = next_acc
        self._hover_on_delete = next_del
        win = self.get_window()
        if win is not None:
            ctype = Gdk.CursorType.HAND2 if next_acc is not None else Gdk.CursorType.ARROW
            win.set_cursor(Gdk.Cursor.new_for_display(self.get_display(), ctype))
        if changed:
            self.trigger_tooltip_query()
            self.queue_draw()

    def clear_copied_if_same(self, acc: Account) -> None:
        if self._copied_account is acc:
            self._copied_account = None
            self._copied_until = 0.0
            self.queue_draw()

    def remove_reveal_state(self, acc: Account) -> None:
        changed = self._reveal.pop(id(acc), None) is not None
        if self._hovered_account is acc:
            self._hovered_account = None
            self._hover_on_delete = False
            changed = True
        if changed:
            self.trigger_tooltip_query()
            self.queue_draw()

    def reset_hover(self) -> None:
        if self._hovered_account is None and not self._hover_on_delete:
            return
        self._hovered_account = None
        self._hover_on_delete = False
        self._last_pointer = None
        win = self.get_window()
        if win is not None:
            win.set_cursor(Gdk.Cursor.new_for_display(self.get_display(), Gdk.CursorType.ARROW))
        self.trigger_tooltip_query()
        self.queue_draw()

    def tick_animation(self) -> None:
        now = time.monotonic()
        dt = now - self._last_anim_time
        self._last_anim_time = now
        if dt <= 0.0 or dt > 0.25:
            dt = 0.045
        step = dt / self.HOVER_ANIM_SEC
        changed = False
        target_id = id(self._hovered_account) if self._hovered_account is not None else None
        if target_id is not None and target_id not in self._reveal:
            self._reveal[target_id] = 0.0

        if self._reveal:
            live_ids = {id(a) for a in self.accounts}
            for key in list(self._reveal.keys()):
                if key not in live_ids:
                    del self._reveal[key]
                    changed = True
                    continue
                cur = self._reveal[key]
                if key == target_id:
                    if cur < 1.0:
                        self._reveal[key] = min(1.0, cur + step)
                        changed = True
                else:
                    nxt = cur - step
                    if nxt <= 0.0:
                        del self._reveal[key]
                    else:
                        self._reveal[key] = nxt
                    changed = True
        if changed:
            self.queue_draw()

    def _on_query_tooltip(self, _widget, x: int, y: int, keyboard_mode: bool, tooltip: Gtk.Tooltip) -> bool:
        if keyboard_mode:
            return False
        idx = int(y + self.scroll_offset) // self.ROW_H
        if 0 <= idx < len(self.accounts) and self._trash_hit_contains(x, y, idx * self.ROW_H - self.scroll_offset):
            tooltip.set_text("Delete account")
            return True
        return False

    def _on_scroll(self, _widget, event: Gdk.EventScroll) -> bool:
        if self._max_scroll() <= 0:
            return False
        if event.direction == Gdk.ScrollDirection.UP:
            self.scroll_offset -= self.ROW_H
        elif event.direction == Gdk.ScrollDirection.DOWN:
            self.scroll_offset += self.ROW_H
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            ok, _dx, dy = event.get_scroll_deltas()
            if ok:
                self.scroll_offset += int(dy * self.ROW_H * 0.6)
        self._clamp_scroll()
        if self._last_pointer is not None:
            self._update_hover_at(self._last_pointer[0], self._last_pointer[1])
        self.queue_draw()
        return True

    def _on_button_press(self, _widget, event: Gdk.EventButton) -> bool:
        if event.type != Gdk.EventType.BUTTON_PRESS:
            return True
        idx = int(event.y + self.scroll_offset) // self.ROW_H
        if not (0 <= idx < len(self.accounts)):
            return False
        acc = self.accounts[idx]
        if event.button == 3:
            if self.on_user_click is not None:
                self.on_user_click()
            self.grab_focus()
            self.select_row(idx)
            if self.on_context_menu is not None:
                self.on_context_menu(acc, event)
            return True
        if event.button != 1:
            return False
        if self._trash_hit_contains(event.x, event.y, idx * self.ROW_H - self.scroll_offset):
            if self.on_user_click is not None:
                self.on_user_click()
            if self.on_delete is not None:
                self.on_delete(acc)
            return True
        if self.on_user_click is not None:
            self.on_user_click()
        self.grab_focus()
        self.select_row(idx)
        self.activate_selected()
        return True

    def _on_motion(self, _widget, event: Gdk.EventMotion) -> bool:
        self._update_hover_at(event.x, event.y)
        return False

    def _on_leave(self, _widget, _event: Gdk.EventCrossing) -> bool:
        self.reset_hover()
        return False

    @staticmethod
    def _draw_trash_icon(
        cr: cairo.Context,
        x: float,
        y: float,
        size: float,
        color: Tuple[float, float, float],
        alpha: float,
    ) -> None:
        cx = x + size / 2.0
        cy = y + size / 2.0
        cr.save()
        cr.set_source_rgba(color[0], color[1], color[2], alpha)
        cr.set_line_width(1.6)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        # Lid handle
        cr.move_to(cx - 2.5, cy - 4.0)
        cr.line_to(cx - 2.5, cy - 6.5)
        cr.line_to(cx + 2.5, cy - 6.5)
        cr.line_to(cx + 2.5, cy - 4.0)
        cr.stroke()
        # Lid line
        cr.move_to(cx - 6.0, cy - 4.0)
        cr.line_to(cx + 6.0, cy - 4.0)
        cr.stroke()
        # Tapered bin body
        cr.move_to(cx - 4.5, cy - 4.0)
        cr.line_to(cx - 3.8, cy + 6.0)
        cr.line_to(cx + 3.8, cy + 6.0)
        cr.line_to(cx + 4.5, cy - 4.0)
        cr.stroke()
        # Inner ribs
        cr.move_to(cx - 1.6, cy - 1.2)
        cr.line_to(cx - 1.6, cy + 3.6)
        cr.move_to(cx + 1.6, cy - 1.2)
        cr.line_to(cx + 1.6, cy + 3.6)
        cr.stroke()
        cr.restore()

    @staticmethod
    def _fill_rounded_rect(
        cr: cairo.Context,
        x: float,
        y: float,
        w: float,
        h: float,
        radius: float,
        color: Tuple[float, float, float],
        alpha: float,
    ) -> None:
        cr.save()
        cr.new_sub_path()
        cr.arc(x + w - radius, y + radius, radius, -math.pi / 2.0, 0)
        cr.arc(x + w - radius, y + h - radius, radius, 0, math.pi / 2.0)
        cr.arc(x + radius, y + h - radius, radius, math.pi / 2.0, math.pi)
        cr.arc(x + radius, y + radius, radius, math.pi, 1.5 * math.pi)
        cr.close_path()
        cr.set_source_rgba(color[0], color[1], color[2], alpha)
        cr.fill()
        cr.restore()

    def mark_copied(self, acc: Account) -> None:
        self._copied_account = acc
        self._copied_until = time.monotonic() + self.COPIED_ICON_DURATION
        self.queue_draw()

    def check_copy_expired(self) -> None:
        if self._copied_account is not None and time.monotonic() >= self._copied_until:
            self._copied_account = None
            self._copied_until = 0.0
            self.queue_draw()

    def _get_copied_pixbuf(self, dark_bg: bool) -> GdkPixbuf.Pixbuf:
        if dark_bg:
            if self._clip_pixbuf_light is None:
                rgba = render_clipboard_rgba(self.COPIED_ICON_SIZE, light_panel=False)
                self._clip_pixbuf_light = pixbuf_from_rgba(rgba, self.COPIED_ICON_SIZE)
            return self._clip_pixbuf_light
        if self._clip_pixbuf_dark is None:
            rgba = render_clipboard_rgba(self.COPIED_ICON_SIZE, light_panel=True)
            self._clip_pixbuf_dark = pixbuf_from_rgba(rgba, self.COPIED_ICON_SIZE)
        return self._clip_pixbuf_dark

    @staticmethod
    def _group(code: str) -> str:
        return f"{code[:3]} {code[3:]}" if len(code) == 6 else code

    def _on_draw(self, _widget, cr: cairo.Context) -> bool:
        w = self.get_allocated_width()
        h = self.get_allocated_height()
        pal = self.pal

        cr.set_source_rgb(*pal.bg)
        cr.rectangle(0, 0, w, h)
        cr.fill()

        if not self.accounts:
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(14.0)
            cr.set_source_rgb(*pal.muted)
            lines = ("No accounts yet.", "Add one below.")
            lh = 19.0
            y0 = (h - lh * len(lines)) / 2.0 + 13.0
            for i, line in enumerate(lines):
                ext = cr.text_extents(line)
                cr.move_to((w - ext.width) / 2.0 - ext.x_bearing, y0 + i * lh)
                cr.show_text(line)
            return True

        self._clamp_scroll()
        now = time.monotonic()
        if self._copied_account is not None and now >= self._copied_until:
            self._copied_account = None
            self._copied_until = 0.0
        dark_bg = (0.299 * pal.bg[0] + 0.587 * pal.bg[1] + 0.114 * pal.bg[2]) < 0.5
        trash_base_x = self._trash_base_x()

        for i, acc in enumerate(self.accounts):
            y = i * self.ROW_H - self.scroll_offset
            if y + self.ROW_H <= 0 or y >= h:
                continue

            is_copied = (
                self._copied_account is not None
                and acc is self._copied_account
                and now < self._copied_until
            )
            raw_r = self._reveal.get(id(acc), 0.0)
            r = self._ease_out_cubic(raw_r)
            is_hovered_row = self._hovered_account is acc

            bg = pal.sel if i == self.selected else (pal.bg if i % 2 == 0 else pal.row_alt)
            cr.set_source_rgb(*bg)
            cr.rectangle(0, y, w, self.ROW_H)
            cr.fill()

            # Account name (with ellipsis clipping via Pango)
            layout = self.create_pango_layout(acc.name)
            name_pad = 30 + (26 if is_copied else 0) + int(round(26 * r))
            layout.set_width((w - name_pad) * Pango.SCALE)
            layout.set_ellipsize(Pango.EllipsizeMode.END)
            desc = Pango.FontDescription("Sans Semi-Bold 10")
            layout.set_font_description(desc)
            cr.set_source_rgb(*pal.name)
            cr.move_to(16, y + 7)
            from gi.repository import PangoCairo

            PangoCairo.show_layout(cr, layout)

            # 6-digit grouped code
            code_text = "invalid key" if acc.secret is None else self._group(acc.code)
            cr.select_font_face("Monospace", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
            cr.set_font_size(25.0)
            cr.set_source_rgb(*pal.text)
            cr.move_to(14, y + 48)
            cr.show_text(code_text)

            if is_copied:
                pb = self._get_copied_pixbuf(dark_bg)
                clip_x = trash_base_x - (self.DELETE_ICON_SIZE + self.ICON_GAP) * r
                clip_y = y + (self.ROW_H - self.COPIED_ICON_SIZE) / 2.0
                Gdk.cairo_set_source_pixbuf(cr, pb, clip_x, clip_y)
                cr.paint()

            if r > 0.01:
                trash_x = trash_base_x + (1.0 - r) * 6.0
                trash_y = y + (self.ROW_H - self.DELETE_ICON_SIZE) / 2.0
                if is_hovered_row and self._hover_on_delete:
                    self._fill_rounded_rect(
                        cr,
                        trash_x - 4.0,
                        trash_y - 4.0,
                        self.DELETE_ICON_SIZE + 8.0,
                        self.DELETE_ICON_SIZE + 8.0,
                        4.0,
                        pal.red,
                        0.14 * r,
                    )
                icon_col = pal.red if (is_hovered_row and self._hover_on_delete) else pal.muted
                self._draw_trash_icon(cr, trash_x, trash_y, self.DELETE_ICON_SIZE, icon_col, r)

            if i < len(self.accounts) - 1:
                cr.set_source_rgb(*pal.border)
                cr.set_line_width(1.0)
                cr.move_to(0, y + self.ROW_H - 0.5)
                cr.line_to(w, y + self.ROW_H - 0.5)
                cr.stroke()

        total_h = len(self.accounts) * self.ROW_H
        if total_h > h > 0:
            thumb_h = max(18, h * h // total_h)
            max_off = total_h - h
            thumb_y = (self.scroll_offset * (h - thumb_h) // max_off) if max_off > 0 else 0
            cr.set_source_rgb(*pal.border)
            cr.rectangle(w - 3, thumb_y, 3, thumb_h)
            cr.fill()
        return True


class CountdownStrip(Gtk.DrawingArea):
    """Seamless 3px horizontal countdown bar + firework sparkles + centered bold seconds."""

    STRIP_H = 30

    def __init__(self):
        super().__init__()
        self.set_size_request(CodeListArea.ROW_W, self.STRIP_H)
        self.pal = PALETTE_LIGHT
        self._sparks: List[List[float]] = []  # x, y, vx, vy, life, max_life, size, r, g, b, star
        self._last_tick = time.monotonic()
        self._last_sec = -1
        self._rng = random.Random()
        self.connect("draw", self._on_draw)

    def reset(self) -> None:
        self._last_tick = time.monotonic()
        self._last_sec = -1
        self._sparks.clear()
        self.queue_draw()

    def _emit_burst(
        self, cx: float, cy: float, count: int, accent: Tuple[float, float, float], scale: float
    ) -> None:
        colors = (
            (1.0, 1.0, 1.0),
            (1.0, 232 / 255.0, 120 / 255.0),
            (1.0, 168 / 255.0, 55 / 255.0),
            accent,
        )
        for _ in range(count):
            ang = self._rng.random() * math.pi * 0.9 + math.pi * 0.05
            spd = (18.0 + self._rng.random() * 44.0) * scale
            max_life = 0.28 + self._rng.random() * 0.42
            c = colors[self._rng.randrange(len(colors))]
            star = 1.0 if self._rng.randrange(3) == 0 else 0.0
            self._sparks.append([
                cx + (self._rng.random() - 0.5) * 3.0,
                cy + self._rng.random() * 2.5,
                math.cos(ang) * spd * 0.75,
                math.sin(ang) * spd * 0.55,
                max_life,
                max_life,
                1.4 + self._rng.random() * 1.8,
                c[0], c[1], c[2],
                star,
            ])
        if len(self._sparks) > 56:
            del self._sparks[:-56]

    def tick(self) -> None:
        w = self.get_allocated_width()
        if w <= 0 or not self.get_visible():
            return
        now_m = time.monotonic()
        dt = now_m - self._last_tick
        self._last_tick = now_m
        if dt <= 0.0 or dt > 0.2:
            dt = 0.045

        left = 30.0 - (time.time() % 30.0)
        secs = max(1, min(30, math.ceil(left)))
        accent = self.pal.red if left <= 5.0 else self.pal.blue
        tip_x = w * left / 30.0

        alive = []
        for sp in self._sparks:
            sp[4] -= dt
            if sp[4] > 0.0 and sp[1] <= self.STRIP_H + 8:
                sp[3] += 48.0 * dt
                sp[0] += sp[2] * dt
                sp[1] += sp[3] * dt
                alive.append(sp)
        self._sparks = alive

        if self._rng.randrange(100) < 70:
            self._emit_burst(tip_x, 1.5, 1, accent, 0.6)
        if secs != self._last_sec:
            burst = 12 if secs == 30 else (8 if secs <= 5 else 4)
            self._emit_burst(tip_x, 1.5, burst, accent, 1.1 if secs == 30 else 0.85)
            self._last_sec = secs

        self.queue_draw()

    def _on_draw(self, _widget, cr: cairo.Context) -> bool:
        w = self.get_allocated_width()
        h = self.get_allocated_height()
        pal = self.pal

        cr.set_source_rgb(*pal.row_alt)
        cr.rectangle(0, 0, w, h)
        cr.fill()

        # Top divider
        cr.set_source_rgb(*pal.border)
        cr.set_line_width(1.0)
        cr.move_to(0, 0.5)
        cr.line_to(w, 0.5)
        cr.stroke()

        left = 30.0 - (time.time() % 30.0)
        secs = max(1, min(30, math.ceil(left)))
        accent = pal.red if left <= 5.0 else pal.blue

        # Horizontal 3px bar
        bar_w = w * left / 30.0
        if bar_w >= 1.0:
            cr.set_source_rgb(*accent)
            cr.rectangle(0, 0, bar_w, 3.0)
            cr.fill()

        # Centered bold seconds counter
        txt = f"{secs}s"
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(19.0)
        ext = cr.text_extents(txt)
        cr.set_source_rgb(*accent)
        cr.move_to((w - ext.width) / 2.0 - ext.x_bearing, 23.0)
        cr.show_text(txt)

        # Firework sparkles clipped to strip
        cr.save()
        cr.rectangle(0, 0, w, h)
        cr.clip()
        for sp in self._sparks:
            frac = max(0.0, min(1.0, sp[4] / sp[5]))
            cr.set_source_rgba(sp[7], sp[8], sp[9], frac)
            if sp[10] > 0.5:
                r = sp[6] * (0.7 + 0.6 * frac)
                cr.set_line_width(1.3)
                cr.move_to(sp[0] - r, sp[1])
                cr.line_to(sp[0] + r, sp[1])
                cr.move_to(sp[0], sp[1] - r)
                cr.line_to(sp[0], sp[1] + r)
                cr.stroke()
            else:
                rad = sp[6] * (0.5 + 0.7 * frac) * 0.5
                cr.arc(sp[0], sp[1], rad, 0, 2.0 * math.pi)
                cr.fill()
        cr.restore()
        return True


def _draw_import_glyph(cr: cairo.Context, cx: float, cy: float, color: Tuple[float, float, float]) -> None:
    cr.set_source_rgb(*color)
    cr.set_line_width(1.5)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.move_to(cx, cy - 5)
    cr.line_to(cx, cy + 2)
    cr.move_to(cx - 3, cy - 1)
    cr.line_to(cx, cy + 2)
    cr.line_to(cx + 3, cy - 1)
    cr.move_to(cx - 5, cy + 2)
    cr.line_to(cx - 5, cy + 5)
    cr.line_to(cx + 5, cy + 5)
    cr.line_to(cx + 5, cy + 2)
    cr.stroke()


def _draw_export_glyph(cr: cairo.Context, cx: float, cy: float, color: Tuple[float, float, float]) -> None:
    cr.set_source_rgb(*color)
    cr.set_line_width(1.5)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.move_to(cx - 1, cy - 4)
    cr.line_to(cx - 5, cy - 4)
    cr.line_to(cx - 5, cy + 5)
    cr.line_to(cx + 4, cy + 5)
    cr.line_to(cx + 4, cy + 1)
    cr.move_to(cx - 1, cy + 1)
    cr.line_to(cx + 5, cy - 5)
    cr.move_to(cx + 1, cy - 5)
    cr.line_to(cx + 5, cy - 5)
    cr.line_to(cx + 5, cy - 1)
    cr.stroke()


def _make_header_action_button(
    pal_getter: Callable[[], Palette],
    label: str,
    draw_glyph: Callable[[cairo.Context, float, float, Tuple[float, float, float]], None],
    tooltip: str,
    on_click,
) -> Tuple[Gtk.Button, Gtk.DrawingArea]:
    btn = Gtk.Button()
    btn.get_style_context().add_class("totp-header-btn")
    btn.set_tooltip_text(tooltip)
    btn.set_can_focus(True)
    btn.set_valign(Gtk.Align.CENTER)
    btn.set_size_request(74, 26)

    inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
    inner.set_halign(Gtk.Align.CENTER)
    inner.set_valign(Gtk.Align.CENTER)

    da = Gtk.DrawingArea()
    da.set_size_request(14, 14)

    def draw(_w, cr: cairo.Context) -> bool:
        cx = da.get_allocated_width() / 2.0
        cy = da.get_allocated_height() / 2.0
        draw_glyph(cr, cx, cy, pal_getter().blue)
        return True

    da.connect("draw", draw)
    inner.pack_start(da, False, False, 0)

    lbl = Gtk.Label(label=label)
    lbl.get_style_context().add_class("totp-header-btn-lbl")
    inner.pack_start(lbl, False, False, 0)

    btn.add(inner)
    btn.connect("clicked", lambda _b: on_click())
    return btn, da


def _make_qr_scan_icon_button(pal_getter: Callable[[], Palette], tooltip: str, on_click) -> Gtk.Button:
    btn = Gtk.Button()
    btn.get_style_context().add_class("totp-icon-btn")
    btn.set_tooltip_text(tooltip)
    btn.set_can_focus(True)
    btn.set_size_request(26, 26)
    da = Gtk.DrawingArea()
    da.set_size_request(26, 26)

    def draw(_w, cr: cairo.Context) -> bool:
        cx = da.get_allocated_width() / 2.0
        cy = da.get_allocated_height() / 2.0
        color = pal_getter().blue
        cr.set_source_rgb(*color)
        cr.set_line_width(1.6)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        o = 8.0
        arm = 4.0
        # Corner viewfinder brackets
        cr.move_to(cx - o, cy - o + arm)
        cr.line_to(cx - o, cy - o)
        cr.line_to(cx - o + arm, cy - o)
        cr.move_to(cx + o - arm, cy - o)
        cr.line_to(cx + o, cy - o)
        cr.line_to(cx + o, cy - o + arm)
        cr.move_to(cx - o, cy + o - arm)
        cr.line_to(cx - o, cy + o)
        cr.line_to(cx - o + arm, cy + o)
        cr.move_to(cx + o - arm, cy + o)
        cr.line_to(cx + o, cy + o)
        cr.line_to(cx + o, cy + o - arm)
        cr.stroke()
        # Mini QR finder squares + data modules
        cr.rectangle(cx - 5, cy - 5, 4, 4)
        cr.rectangle(cx + 1, cy - 5, 4, 4)
        cr.rectangle(cx - 5, cy + 1, 4, 4)
        cr.rectangle(cx + 1, cy + 1, 2, 2)
        cr.rectangle(cx + 3, cy + 3, 2, 2)
        cr.fill()
        return True

    da.connect("draw", draw)
    btn.add(da)
    btn.connect("clicked", lambda _b: on_click())
    return btn


# ---------------------------------------------------------------- popup window


class PopupWindow(Gtk.Window):
    HEADER_H = 37
    EMPTY_H = 70
    UNDO_DURATION = 10.0
    RESTORED_DURATION = 3.0
    RESTORED_FADE = 0.8
    HEIGHT_ANIM_SEC = 0.22

    def __init__(
        self,
        accounts: List[Account],
        on_import: Callable[[], None],
        on_export: Callable[[], None],
        on_camera_scan: Callable[[], None],
        on_update: Callable[[], None],
        on_copied: Optional[Callable[[str], None]] = None,
    ):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.accounts = accounts
        self.on_import = on_import
        self.on_export = on_export
        self.on_camera_scan = on_camera_scan
        self.on_update = on_update
        self.on_copied = on_copied
        self.pal = current_palette()
        self.last_hide_time = 0.0
        self._prev_x11_window = 0
        self._timer_id = 0
        self._focus_out_timer_id = 0
        self._has_update = False
        self._context_menu_open = False
        self._context_menu_account: Optional[Account] = None
        self._pending_undo: Optional[Tuple[Account, int, float]] = None
        self._showing_undo_status = False
        self._showing_restored_status = False
        self._restored_until = 0.0
        self._height_anim_id = 0
        self._height_anim_start = 0.0
        self._height_anim_from = 0
        self._height_anim_to = 0
        self._last_popup_size: Optional[Tuple[int, int]] = None
        self._last_popup_pos: Optional[Tuple[int, int]] = None
        self._last_undo_opacity = 1.0
        self._last_status_opacity = 1.0
        self._type_ahead = ""
        self._type_ahead_time = 0.0

        self.set_title(APP_NAME)
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.set_icon(make_badge_pixbuf(64))
        self.get_style_context().add_class("totp-popup")
        geom = Gdk.Geometry()
        geom.min_width = CodeListArea.ROW_W + 2
        geom.max_width = CodeListArea.ROW_W + 2
        geom.min_height = 1
        geom.max_height = 10000
        self.set_geometry_hints(
            None, geom, Gdk.WindowHints.MIN_SIZE | Gdk.WindowHints.MAX_SIZE
        )

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.set_margin_top(1)
        outer.set_margin_bottom(1)
        outer.set_margin_start(1)
        outer.set_margin_end(1)
        self.add(outer)

        # Persistent top header bar: right-aligned Import & Export, with Update prepended to their left
        self.header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.header.get_style_context().add_class("totp-header")
        self.header.set_size_request(CodeListArea.ROW_W, self.HEADER_H)

        self.btn_export, self._da_export = _make_header_action_button(
            lambda: self.pal,
            "Export",
            _draw_export_glyph,
            "Export accounts...",
            lambda: (self.hide_popup(False), self.on_export()),
        )
        self.btn_export.set_margin_end(8)
        self.btn_export.set_margin_top(5)
        self.btn_export.set_margin_bottom(5)
        self.header.pack_end(self.btn_export, False, False, 0)

        self.btn_import, self._da_import = _make_header_action_button(
            lambda: self.pal,
            "Import",
            _draw_import_glyph,
            "Import accounts (URL or QR code)...",
            lambda: (self.hide_popup(False), self.on_import()),
        )
        self.btn_import.set_margin_top(5)
        self.btn_import.set_margin_bottom(5)
        self.header.pack_end(self.btn_import, False, False, 0)

        self.btn_update = Gtk.Button(label="Update")
        self.btn_update.get_style_context().add_class("totp-update")
        self.btn_update.set_can_focus(True)
        self.btn_update.set_valign(Gtk.Align.CENTER)
        self.btn_update.set_size_request(68, 24)
        self.btn_update.set_margin_top(6)
        self.btn_update.set_margin_bottom(6)
        self.btn_update.set_tooltip_text("Install available update...")
        self.btn_update.set_no_show_all(True)
        self.btn_update.connect("clicked", lambda _b: (self.hide_popup(False), self.on_update()))
        self.header.pack_end(self.btn_update, False, False, 0)

        outer.pack_start(self.header, False, False, 0)

        self._row_menu = Gtk.Menu()
        item_del = Gtk.MenuItem(label="Delete")
        item_del.connect("activate", self._on_context_delete)
        self._row_menu.append(item_del)
        self._row_menu.show_all()
        self._row_menu.connect("deactivate", self._on_context_menu_closed)

        self.code_list = CodeListArea(
            accounts,
            self._copy_and_close,
            self._reset_type_ahead,
            on_delete=self._delete_account,
            on_context_menu=self._show_row_context_menu,
        )
        outer.pack_start(self.code_list, True, True, 0)

        self.footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.footer.get_style_context().add_class("totp-footer")
        self.footer.set_size_request(CodeListArea.ROW_W, -1)
        outer.pack_start(self.footer, False, False, 0)

        self.countdown = CountdownStrip()
        self.footer.pack_start(self.countdown, False, False, 0)

        # Status + Undo + quick QR camera scan button row
        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        top_row.set_margin_top(6)
        top_row.set_margin_bottom(4)
        top_row.set_margin_start(10)
        top_row.set_margin_end(10)
        self.footer.pack_start(top_row, False, False, 0)

        self.lbl_status = Gtk.Label(label="Add account")
        self.lbl_status.set_xalign(0.0)
        self.lbl_status.set_single_line_mode(True)
        self.lbl_status.set_ellipsize(Pango.EllipsizeMode.END)
        self.lbl_status.set_width_chars(1)
        self.lbl_status.set_max_width_chars(1)
        self.lbl_status.set_hexpand(True)
        set_status_class(self.lbl_status, "totp-muted")
        top_row.pack_start(self.lbl_status, True, True, 0)

        self.btn_qr_scan = _make_qr_scan_icon_button(
            lambda: self.pal,
            "Scan QR code with camera",
            lambda: (self.hide_popup(False), self.on_camera_scan()),
        )
        top_row.pack_start(self.btn_qr_scan, False, False, 0)

        self.btn_undo = Gtk.Button(label="Undo")
        self.btn_undo.get_style_context().add_class("totp-undo-btn")
        self.btn_undo.set_tooltip_text("Restore deleted account")
        self.btn_undo.set_can_focus(True)
        self.btn_undo.set_valign(Gtk.Align.CENTER)
        self.btn_undo.set_size_request(56, 24)
        self.btn_undo.set_no_show_all(True)
        self.btn_undo.connect("clicked", lambda _b: self._undo_delete())
        top_row.pack_start(self.btn_undo, False, False, 0)

        # Inline Add account row
        add_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        add_row.set_margin_top(2)
        add_row.set_margin_bottom(10)
        add_row.set_margin_start(10)
        add_row.set_margin_end(10)
        self.footer.pack_start(add_row, False, False, 0)

        self.tb_name = Gtk.Entry()
        self.tb_name.set_placeholder_text("Name")
        self.tb_name.set_width_chars(10)
        self.tb_name.set_size_request(86, 26)
        self.tb_name.get_style_context().add_class("totp-input")
        add_row.pack_start(self.tb_name, False, False, 0)

        self.tb_key = Gtk.Entry()
        self.tb_key.set_placeholder_text("Key")
        self.tb_key.set_size_request(110, 26)
        self.tb_key.get_style_context().add_class("totp-input")
        add_row.pack_start(self.tb_key, True, True, 0)

        self.btn_add = Gtk.Button(label="Add")
        self.btn_add.get_style_context().add_class("totp-primary")
        self.btn_add.set_size_request(48, 26)
        self.btn_add.connect("clicked", lambda _b: self._add_account())
        add_row.pack_start(self.btn_add, False, False, 0)

        self.connect("key-press-event", self._on_key_press)
        self.connect("focus-out-event", self._on_focus_out)
        self.connect("delete-event", lambda _w, _e: (self.hide_popup(False), True)[1])

        saved_undo = Store.load_undo()
        if saved_undo is not None and not Store.has(accounts, saved_undo[0].name):
            self._pending_undo = saved_undo
        elif saved_undo is not None:
            Store.clear_undo()

        self.apply_theme()
        self._layout_popup()

    def apply_theme(self) -> None:
        self.pal = current_palette()
        apply_global_css(self.pal)
        self.code_list.pal = self.pal
        self.countdown.pal = self.pal
        if self._showing_undo_status and self._pending_undo is not None:
            self._set_status(f"Deleted {self._pending_undo[0].name}", "totp-err")
        elif self._showing_restored_status:
            self._tick_restored_status()
        else:
            self._set_status("Add account", "totp-muted")
        self._da_import.queue_draw()
        self._da_export.queue_draw()
        self.btn_qr_scan.queue_draw()
        self.code_list.queue_draw()
        self.countdown.queue_draw()

    def _set_status(self, text: str, kind: str = "totp-muted") -> None:
        if self._last_status_opacity != 1.0:
            self.lbl_status.set_opacity(1.0)
            self._last_status_opacity = 1.0
        self.lbl_status.set_text(text)
        self.lbl_status.set_tooltip_text(
            text if text.startswith(("Deleted ", "Restored ", "Added ", "'")) else None
        )
        set_status_class(self.lbl_status, kind)

    def _clear_restored_status(self) -> None:
        self._showing_restored_status = False
        self._restored_until = 0.0
        if self._last_status_opacity != 1.0:
            self.lbl_status.set_opacity(1.0)
            self._last_status_opacity = 1.0

    def _tick_restored_status(self) -> None:
        if not self._showing_restored_status:
            return
        remaining = self._restored_until - time.monotonic()
        if remaining <= 0.0:
            self._clear_restored_status()
            if not self._showing_undo_status:
                self._set_status("Add account", "totp-muted")
            return
        if remaining >= self.RESTORED_FADE:
            target = 1.0
        else:
            target = max(0.0, min(1.0, remaining / self.RESTORED_FADE))
        if abs(target - self._last_status_opacity) >= 0.01:
            self.lbl_status.set_opacity(target)
            self._last_status_opacity = target

    def _monitor_workarea(self) -> Gdk.Rectangle:
        display = Gdk.Display.get_default()
        seat = display.get_default_seat()
        pointer = seat.get_pointer() if seat else None
        if pointer:
            _screen, px, py = pointer.get_position()
            mon = display.get_monitor_at_point(px, py)
        else:
            mon = display.get_primary_monitor() or display.get_monitor(0)
        if mon:
            return mon.get_workarea()
        wa = Gdk.Rectangle()
        wa.x, wa.y, wa.width, wa.height = 0, 0, 1280, 720
        return wa

    def _natural_content_h(self) -> int:
        has_acc = bool(self.accounts)
        header_h = self.HEADER_H
        wa = self._monitor_workarea()
        top_off = CountdownStrip.STRIP_H if has_acc else 0
        footer_h = 84 + top_off
        raw_h = len(self.accounts) * CodeListArea.ROW_H if has_acc else self.EMPTY_H
        max_h = max(CodeListArea.ROW_H * 2, wa.height - footer_h - header_h - 24)
        return min(raw_h, max_h) + top_off

    def _apply_content_h(self, content_h: int) -> None:
        has_acc = bool(self.accounts)
        self.countdown.set_visible(has_acc)
        top_off = CountdownStrip.STRIP_H if has_acc else 0
        list_h = max(0, content_h - top_off)
        footer_h = 84 + top_off
        self.code_list.set_size_request(CodeListArea.ROW_W, list_h)
        total_w = CodeListArea.ROW_W + 2
        total_h = self.HEADER_H + list_h + footer_h + 2
        if self._last_popup_size != (total_w, total_h):
            self.resize(total_w, total_h)
            self._last_popup_size = (total_w, total_h)
        if self.get_visible() and not is_wayland():
            wa = self._monitor_workarea()
            pos = (wa.x + wa.width - total_w - 8, wa.y + wa.height - total_h - 8)
            if self._last_popup_pos != pos:
                self.move(pos[0], pos[1])
                self._last_popup_pos = pos
        self.code_list.queue_draw()

    def _stop_height_anim(self) -> None:
        if self._height_anim_id != 0:
            GLib.source_remove(self._height_anim_id)
            self._height_anim_id = 0

    def _start_height_anim(self, from_content_h: int) -> None:
        target = self._natural_content_h()
        self._stop_height_anim()
        # Avoid rapid resize/move configure loops on Wayland (can trigger Mutter/GTK3 bugs).
        if is_wayland() or not self.get_visible() or abs(target - from_content_h) < 1:
            self._apply_content_h(target)
            return
        self._height_anim_from = from_content_h
        self._height_anim_to = target
        self._height_anim_start = time.monotonic()
        self._height_anim_id = GLib.timeout_add(33, self._tick_height_anim)

    def _tick_height_anim(self) -> bool:
        if not self.get_visible():
            self._height_anim_id = 0
            return False
        p = (time.monotonic() - self._height_anim_start) / self.HEIGHT_ANIM_SEC
        if p >= 1.0:
            self._height_anim_id = 0
            self._apply_content_h(self._height_anim_to)
            return False
        p = max(0.0, p)
        eased = 1.0 - (1.0 - p) ** 3
        cur = int(round(self._height_anim_from + (self._height_anim_to - self._height_anim_from) * eased))
        self._apply_content_h(cur)
        return True

    def _layout_popup(self) -> None:
        self._stop_height_anim()
        self._apply_content_h(self._natural_content_h())

    def _position_popup(self) -> None:
        if is_wayland():
            return
        wa = self._monitor_workarea()
        w, h = self.get_size()
        pos = (wa.x + wa.width - w - 8, wa.y + wa.height - h - 8)
        self.move(pos[0], pos[1])
        self._last_popup_pos = pos

    def _update_codes(self) -> None:
        counter = int(math.floor(time.time() / 30.0))
        changed = False
        for a in self.accounts:
            if a.counter == counter:
                continue
            a.counter = counter
            a.code = Totp.code(a.secret, counter) if a.secret is not None else ""
            changed = True
        if changed:
            self.code_list.queue_draw()

    def _copy_account(self, acc: Account) -> bool:
        if not acc or not acc.code:
            return False
        copy_text_to_clipboard(acc.code, clear_after_seconds=30)
        return True

    def _copy_and_close(self, acc: Account) -> None:
        if not self._copy_account(acc):
            return
        self.code_list.mark_copied(acc)
        name = acc.name
        self.hide_popup(True)
        if self.on_copied is not None:
            self.on_copied(name)

    def _show_row_context_menu(self, acc: Account, event: Gdk.EventButton) -> None:
        self._context_menu_account = acc
        self._context_menu_open = True
        self._row_menu.popup_at_pointer(event)

    def _on_context_delete(self, _item) -> None:
        target = self._context_menu_account
        self._context_menu_account = None
        if target is not None:
            self._delete_account(target)

    def _on_context_menu_closed(self, _menu) -> None:
        # Leave _context_menu_account intact here because GTK fires deactivate
        # before the MenuItem activate callback.
        self._context_menu_open = False

    def _delete_account(self, acc: Account) -> None:
        try:
            idx = self.accounts.index(acc)
        except ValueError:
            return
        prev_content_h = self.code_list.get_allocated_height() + (
            CountdownStrip.STRIP_H if self.accounts else 0
        )
        self.accounts.pop(idx)
        try:
            Store.save(self.accounts)
        except OSError:
            self.accounts.insert(idx, acc)
            self._set_status("Could not save", "totp-err")
            return

        self._reset_type_ahead()
        self._clear_restored_status()
        self.code_list.clear_copied_if_same(acc)
        self.code_list.remove_reveal_state(acc)
        exp = time.time() + self.UNDO_DURATION
        self._pending_undo = (acc, idx, exp)
        Store.save_undo(acc, idx, exp)
        self._showing_undo_status = True

        if not self.accounts:
            self.code_list.select_row(-1)
        else:
            target_list_h = max(0, self._natural_content_h() - CountdownStrip.STRIP_H)
            self.code_list.select_row(min(idx, len(self.accounts) - 1), target_list_h)
        self._update_undo_ui()
        self._start_height_anim(prev_content_h)
        self.code_list.queue_draw()
        self.btn_undo.grab_focus()

    def _undo_delete(self) -> None:
        if self._pending_undo is None:
            return
        acc, insert_at, _exp = self._pending_undo
        if Store.has(self.accounts, acc.name):
            self._clear_undo_state(False)
            self._set_status(f"'{acc.name}' already exists", "totp-err")
            return
        prev_content_h = self.code_list.get_allocated_height() + (
            CountdownStrip.STRIP_H if self.accounts else 0
        )
        insert_at = max(0, min(insert_at, len(self.accounts)))
        self.accounts.insert(insert_at, acc)
        try:
            Store.save(self.accounts)
        except OSError:
            self.accounts.pop(insert_at)
            self._set_status("Could not save", "totp-err")
            return

        self._reset_type_ahead()
        self._clear_undo_state(False)
        self._update_codes()
        if len(self.accounts) == 1:
            self.countdown.reset()
        target_list_h = max(0, self._natural_content_h() - (CountdownStrip.STRIP_H if self.accounts else 0))
        self.code_list.select_row(insert_at, target_list_h)
        self.code_list.grab_focus()
        self._showing_restored_status = True
        self._restored_until = time.monotonic() + self.RESTORED_DURATION
        self._set_status(f"Restored {acc.name}", "totp-ok")
        self._start_height_anim(prev_content_h)

    def _apply_undo_fade(self) -> None:
        if self._pending_undo is None or not self.btn_undo.get_visible():
            return
        remaining = max(0.0, self._pending_undo[2] - time.time())
        progress = max(0.0, min(1.0, 1.0 - remaining / self.UNDO_DURATION))
        target = 1.0 - 0.5 * progress
        if abs(target - self._last_undo_opacity) >= 0.01:
            self.btn_undo.set_opacity(target)
            self._last_undo_opacity = target

    def _clear_undo_state(self, reset_status: bool) -> None:
        self._pending_undo = None
        Store.clear_undo()
        if self._last_undo_opacity != 1.0:
            self.btn_undo.set_opacity(1.0)
            self._last_undo_opacity = 1.0
        self.btn_undo.hide()
        self.btn_qr_scan.show()
        if reset_status or self._showing_undo_status:
            self._showing_undo_status = False
            if reset_status:
                self._set_status("Add account", "totp-muted")

    def _update_undo_ui(self) -> None:
        if self._pending_undo is not None and time.time() < self._pending_undo[2]:
            acc = self._pending_undo[0]
            self.btn_qr_scan.hide()
            self.btn_undo.show()
            self._apply_undo_fade()
            self._showing_undo_status = True
            self._set_status(f"Deleted {acc.name}", "totp-err")
        else:
            self._clear_undo_state(self._showing_undo_status)

    def _check_undo_expired(self) -> None:
        if self._pending_undo is not None and time.time() >= self._pending_undo[2]:
            self._clear_undo_state(self._showing_undo_status)

    def _add_account(self) -> None:
        name = self.tb_name.get_text().strip()
        key = Totp.normalize(self.tb_key.get_text())
        if not re.match(r"^[A-Za-z0-9 ._-]+$", name):
            self._set_status("Name: letters, digits, spaces, . _ - only", "totp-err")
            return
        if not Totp.is_valid(key):
            self._set_status("Key must be base32 (A-Z, 2-7)", "totp-err")
            return
        if Store.has(self.accounts, name):
            self._set_status(f"'{name}' already exists", "totp-err")
            return

        prev_content_h = self.code_list.get_allocated_height() + (
            CountdownStrip.STRIP_H if self.accounts else 0
        )
        acc = Store.make(name, key)
        self.accounts.append(acc)
        try:
            Store.save(self.accounts)
        except OSError:
            self.accounts.remove(acc)
            self._set_status("Could not save", "totp-err")
            return

        self._clear_undo_state(False)
        self._clear_restored_status()
        self.tb_name.set_text("")
        self.tb_key.set_text("")
        self._update_codes()
        if len(self.accounts) == 1:
            self.countdown.reset()
        target_list_h = max(0, self._natural_content_h() - (CountdownStrip.STRIP_H if self.accounts else 0))
        self.code_list.select_row(len(self.accounts) - 1, target_list_h)
        self.code_list.grab_focus()
        self._set_status(f"Added {name}", "totp-ok")
        self._start_height_anim(prev_content_h)

    def set_update_available(self, version: Optional[Tuple[int, ...]]) -> None:
        if version:
            ver = Updater.format_version(version)
            self._has_update = True
            self.btn_update.set_tooltip_text(f"Install update {ver}...")
            self.btn_update.show()
        else:
            self._has_update = False
            self.btn_update.hide()
        self._layout_popup()
        if self.get_visible():
            self._position_popup()

    def _on_tick(self) -> bool:
        if not self.get_visible():
            self._timer_id = 0
            return False
        self._update_codes()
        self.code_list.check_copy_expired()
        self.code_list.tick_animation()
        self._check_undo_expired()
        self._apply_undo_fade()
        self._tick_restored_status()
        if self.accounts:
            self.countdown.tick()
        return True

    def show_popup(self) -> None:
        if not self.get_visible():
            self._prev_x11_window = X11Focus.get_active_window()
        self._reset_type_ahead()
        self._check_undo_expired()
        self._clear_restored_status()
        self._showing_undo_status = False
        self._set_status("Add account", "totp-muted")
        self._layout_popup()
        self._update_codes()
        self.code_list.check_copy_expired()
        self.code_list.queue_draw()
        self.countdown.reset()
        self.show_all()
        if not self.accounts:
            self.countdown.hide()
        self._update_undo_ui()
        self._position_popup()
        self.present()
        undo_active = self._pending_undo is not None and time.time() < self._pending_undo[2]
        if undo_active:
            if self.accounts and self.code_list.selected < 0:
                self.code_list.select_row(0)
            self.btn_undo.grab_focus()
        elif not self.accounts:
            self.tb_key.grab_focus()
        else:
            if self.code_list.selected < 0:
                self.code_list.select_row(0)
            self.code_list.grab_focus()
        if self._timer_id == 0:
            self._timer_id = GLib.timeout_add(45, self._on_tick)

    def hide_popup(self, restore_focus: bool = False) -> None:
        self._reset_type_ahead()
        self._stop_height_anim()
        self.code_list.reset_hover()
        if self._context_menu_open:
            self._row_menu.popdown()
            self._context_menu_open = False
        self._context_menu_account = None
        if self._timer_id != 0:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        self.hide()
        self.last_hide_time = time.monotonic()
        target = self._prev_x11_window
        self._prev_x11_window = 0
        if restore_focus and target:
            X11Focus.restore_window(target)

    def toggle_popup(self) -> None:
        if self.get_visible():
            self.hide_popup(True)
        else:
            self.show_popup()

    def refresh_after_import(self, added: int) -> None:
        self.show_popup()
        if added > 0 and len(self.accounts) >= added:
            self.code_list.select_row(len(self.accounts) - added)
        self._set_status(f"Imported {added} account(s)", "totp-ok")

    def refresh_after_quick_scan(self, added: int, single_name: Optional[str] = None) -> None:
        self.show_popup()
        if added > 0 and len(self.accounts) >= added:
            self.code_list.select_row(len(self.accounts) - added)
        msg = f"Added {single_name}" if (added == 1 and single_name) else f"Imported {added} account(s)"
        self._set_status(msg, "totp-ok")

    def show_status_message(self, msg: str, is_error: bool = False) -> None:
        self.show_popup()
        self._set_status(msg, "totp-err" if is_error else "totp-ok")

    def _on_focus_out(self, _widget, _event) -> bool:
        # Defer slightly so focus moving between child widgets doesn't hide the popup
        if self._focus_out_timer_id != 0:
            GLib.source_remove(self._focus_out_timer_id)
            self._focus_out_timer_id = 0

        def check() -> bool:
            self._focus_out_timer_id = 0
            if not self._context_menu_open and self.get_visible() and not self.is_active():
                self.hide_popup(False)
            return False

        self._focus_out_timer_id = GLib.timeout_add(80, check)
        return False

    TYPE_AHEAD_TIMEOUT = 1.0

    def _reset_type_ahead(self) -> None:
        self._type_ahead = ""
        self._type_ahead_time = 0.0

    def _find_first_prefix_match(self, prefix: str) -> int:
        for i, acc in enumerate(self.accounts):
            if acc.name.lower().startswith(prefix):
                return i
        return -1

    def _handle_type_ahead_char(self, ch: str) -> bool:
        n = len(self.accounts)
        if n == 0:
            return False
        now = time.monotonic()
        if self._type_ahead and (now - self._type_ahead_time) > self.TYPE_AHEAD_TIMEOUT:
            self._type_ahead = ""
        c = ch.lower()
        if c == " " and not self._type_ahead:
            return False
        self._type_ahead_time = now
        nxt = self._type_ahead + c
        match = self._find_first_prefix_match(nxt)
        if match >= 0:
            self._type_ahead = nxt
            self.code_list.select_row(match)
            return True
        if len(nxt) >= 2 and all(x == c for x in nxt):
            start = (self.code_list.selected + 1 if self.code_list.selected >= 0 else 0) % n
            for off in range(n):
                idx = (start + off) % n
                if self.accounts[idx].name.lower().startswith(c):
                    self._type_ahead = c
                    self.code_list.select_row(idx)
                    return True
        self._type_ahead = nxt
        return True

    def _handle_type_ahead_backspace(self) -> bool:
        if not self._type_ahead:
            return False
        now = time.monotonic()
        if (now - self._type_ahead_time) > self.TYPE_AHEAD_TIMEOUT:
            self._reset_type_ahead()
            return False
        self._type_ahead = self._type_ahead[:-1]
        self._type_ahead_time = now
        if self._type_ahead:
            match = self._find_first_prefix_match(self._type_ahead)
            if match >= 0:
                self.code_list.select_row(match)
        return True

    def _on_key_press(self, _widget, event: Gdk.EventKey) -> bool:
        key = event.keyval
        focus = self.get_focus()
        in_list = focus is self.code_list
        in_input = focus in (self.tb_name, self.tb_key)

        if key == Gdk.KEY_Escape:
            self._reset_type_ahead()
            self.hide_popup(True)
            return True

        if in_list:
            n = len(self.accounts)
            if key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
                self._reset_type_ahead()
                return False
            if key == Gdk.KEY_BackSpace:
                if self._handle_type_ahead_backspace():
                    return True
                return False
            if key == Gdk.KEY_Down and n > 0:
                self._reset_type_ahead()
                self.code_list.select_row((self.code_list.selected + 1) % n)
                return True
            if key == Gdk.KEY_Up and n > 0:
                self._reset_type_ahead()
                self.code_list.select_row(
                    n - 1 if self.code_list.selected <= 0 else self.code_list.selected - 1
                )
                return True
            if key == Gdk.KEY_Home and n > 0:
                self._reset_type_ahead()
                self.code_list.select_row(0)
                return True
            if key == Gdk.KEY_End and n > 0:
                self._reset_type_ahead()
                self.code_list.select_row(n - 1)
                return True
            if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self._reset_type_ahead()
                if 0 <= self.code_list.selected < n:
                    self._copy_and_close(self.accounts[self.code_list.selected])
                return True
            disallowed_mods = (
                Gdk.ModifierType.CONTROL_MASK
                | Gdk.ModifierType.MOD1_MASK
                | Gdk.ModifierType.SUPER_MASK
                | Gdk.ModifierType.META_MASK
            )
            if key in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete) and n > 0:
                if not (event.state & disallowed_mods) and 0 <= self.code_list.selected < n:
                    self._reset_type_ahead()
                    self._delete_account(self.accounts[self.code_list.selected])
                    return True
            if n > 0 and not (event.state & disallowed_mods):
                cp = Gdk.keyval_to_unicode(key)
                if cp >= 0x20:
                    ch = chr(cp)
                    if ch.isprintable() and self._handle_type_ahead_char(ch):
                        return True
        elif in_input:
            if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                if focus is self.tb_name:
                    self.tb_key.grab_focus()
                else:
                    self._add_account()
                return True
            if key == Gdk.KEY_Up:
                self.code_list.grab_focus()
                return True
        return False


# ---------------------------------------------------------------- screen QR snip overlay


class ScreenSnipWindow(Gtk.Window):
    def __init__(self, pixbuf: GdkPixbuf.Pixbuf):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self._pixbuf = pixbuf
        self._w = pixbuf.get_width()
        self._h = pixbuf.get_height()
        self._dragging = False
        self._start = (0.0, 0.0)
        self._sel: Optional[Tuple[int, int, int, int]] = None
        self.captured: Optional[GdkPixbuf.Pixbuf] = None
        self._surface = Gdk.cairo_surface_create_from_pixbuf(pixbuf, 1, None)

        self.set_decorated(False)
        self.set_skip_taskbar_hint(True)
        self.set_keep_above(True)
        self.fullscreen()

        da = Gtk.DrawingArea()
        da.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        da.connect("draw", self._on_draw)
        da.connect("button-press-event", self._on_press)
        da.connect("motion-notify-event", self._on_motion)
        da.connect("button-release-event", self._on_release)
        self.add(da)
        self._da = da

        self.connect("key-press-event", self._on_key)
        self.connect("realize", lambda _w: self._set_crosshair())

    def _set_crosshair(self) -> None:
        win = self.get_window()
        if win:
            win.set_cursor(
                Gdk.Cursor.new_for_display(self.get_display(), Gdk.CursorType.CROSSHAIR)
            )

    def _on_draw(self, _widget, cr: cairo.Context) -> bool:
        aw = self._da.get_allocated_width()
        ah = self._da.get_allocated_height()
        sx = aw / max(1, self._w)
        sy = ah / max(1, self._h)

        cr.save()
        cr.scale(sx, sy)
        cr.set_source_surface(self._surface, 0, 0)
        cr.paint()
        cr.restore()

        cr.set_source_rgba(10 / 255.0, 14 / 255.0, 24 / 255.0, 0.45)
        cr.rectangle(0, 0, aw, ah)
        cr.fill()

        if self._sel:
            x, y, rw, rh = self._sel
            if rw > 0 and rh > 0:
                cr.save()
                cr.rectangle(x, y, rw, rh)
                cr.clip()
                cr.scale(sx, sy)
                cr.set_source_surface(self._surface, 0, 0)
                cr.paint()
                cr.restore()
                cr.set_source_rgb(90 / 255.0, 150 / 255.0, 1.0)
                cr.set_line_width(2.0)
                cr.rectangle(x, y, rw, rh)
                cr.stroke()

        hint = "Drag around the QR code to extract its link  (Esc to cancel)"
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(14.0)
        ext = cr.text_extents(hint)
        pw = ext.width + 28
        ph = 32
        px = (aw - pw) / 2.0
        py = 24.0
        cr.set_source_rgba(22 / 255.0, 26 / 255.0, 36 / 255.0, 0.88)
        cr.rectangle(px, py, pw, ph)
        cr.fill()
        cr.set_source_rgb(90 / 255.0, 150 / 255.0, 1.0)
        cr.set_line_width(1.0)
        cr.rectangle(px, py, pw, ph)
        cr.stroke()
        cr.set_source_rgb(1.0, 1.0, 1.0)
        cr.move_to(px + 14 - ext.x_bearing, py + 21)
        cr.show_text(hint)
        return True

    def _on_press(self, _w, e: Gdk.EventButton) -> bool:
        if e.button == 3:
            self.captured = None
            self.close()
            return True
        if e.button != 1:
            return False
        self._dragging = True
        self._start = (e.x, e.y)
        self._sel = None
        return True

    def _on_motion(self, _w, e: Gdk.EventMotion) -> bool:
        if not self._dragging:
            return False
        x = int(min(self._start[0], e.x))
        y = int(min(self._start[1], e.y))
        w = int(abs(e.x - self._start[0]))
        h = int(abs(e.y - self._start[1]))
        self._sel = (x, y, w, h)
        self._da.queue_draw()
        return True

    def _on_release(self, _w, e: Gdk.EventButton) -> bool:
        if not self._dragging or e.button != 1:
            return False
        self._dragging = False
        if self._sel:
            aw = max(1, self._da.get_allocated_width())
            ah = max(1, self._da.get_allocated_height())
            x, y, rw, rh = self._sel
            # Map display coords to pixbuf coords (handles HiDPI scaling)
            rx = max(0, int(x * self._w / aw))
            ry = max(0, int(y * self._h / ah))
            cw = min(self._w - rx, int(rw * self._w / aw))
            ch = min(self._h - ry, int(rh * self._h / ah))
            if cw >= 16 and ch >= 16:
                self.captured = self._pixbuf.new_subpixbuf(rx, ry, cw, ch).copy()
        self.close()
        return True

    def _on_key(self, _w, e: Gdk.EventKey) -> bool:
        if e.keyval == Gdk.KEY_Escape:
            self.captured = None
            self.close()
            return True
        return False


def run_screen_snip_modal() -> Tuple[Optional[GdkPixbuf.Pixbuf], Optional[str]]:
    pb, err = capture_screen_to_pixbuf()
    if pb is None:
        return None, err
    win = ScreenSnipWindow(pb)
    loop = GLib.MainLoop()
    win.connect("destroy", lambda _w: loop.quit())
    win.show_all()
    win.present()
    loop.run()
    return win.captured, None


# ---------------------------------------------------------------- camera QR scanner dialog


class AntiGlareWindow(Gtk.Window):
    def __init__(self, on_cancel: Callable[[], None]):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.set_decorated(False)
        self.set_skip_taskbar_hint(True)
        self.override_background_color(Gtk.StateFlags.NORMAL, Gdk.RGBA(0, 0, 0, 1))
        self.fullscreen()
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.connect("button-press-event", lambda _w, _e: (on_cancel(), True)[1])
        self.connect(
            "key-press-event",
            lambda _w, e: (on_cancel(), True)[1] if e.keyval == Gdk.KEY_Escape else False,
        )


class CameraQrDialog(Gtk.Dialog):
    def __init__(self, parent: Optional[Gtk.Window]):
        super().__init__(
            title="Scan QR Code with Camera",
            transient_for=parent,
            modal=True,
        )
        self.scanned_text: Optional[str] = None
        self._capture = CameraCapture()
        self._devices: List[CameraDevice] = []
        self._frame: Optional[Tuple[bytes, int, int]] = None
        self._error: Optional[str] = None
        self._decoding = False
        self._closing = False
        self._found = False
        self._loading = False
        self._last_scan = 0.0
        self._timer_id = 0
        self._backdrop: Optional[AntiGlareWindow] = None

        self.set_resizable(False)
        self.set_keep_above(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        # Always dark low-glare background
        self.override_background_color(
            Gtk.StateFlags.NORMAL, Gdk.RGBA(10 / 255.0, 11 / 255.0, 14 / 255.0, 1.0)
        )

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_margin_top(12)
        area.set_margin_bottom(12)
        area.set_margin_start(14)
        area.set_margin_end(14)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        area.pack_start(top, False, False, 0)

        self.cb_cam = Gtk.ComboBoxText()
        self.cb_cam.connect("changed", self._on_cam_changed)
        top.pack_start(self.cb_cam, True, True, 0)

        self.chk_dim = Gtk.CheckButton(label="Anti-glare")
        self.chk_dim.set_active(True)
        self.chk_dim.connect("toggled", lambda _c: self._update_backdrop())
        top.pack_start(self.chk_dim, False, False, 0)

        self.chk_mirror = Gtk.CheckButton(label="Mirror")
        self.chk_mirror.set_active(True)
        top.pack_start(self.chk_mirror, False, False, 0)

        self.preview = Gtk.DrawingArea()
        self.preview.set_size_request(720, 405)
        self.preview.connect("draw", self._on_draw_preview)
        area.pack_start(self.preview, False, False, 0)

        bottom = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        area.pack_start(bottom, False, False, 0)

        self.lbl_status = Gtk.Label(label="Starting camera...")
        self.lbl_status.set_xalign(0.0)
        set_status_class(self.lbl_status, "totp-muted")
        bottom.pack_start(self.lbl_status, True, True, 0)

        btn_retry = Gtk.Button(label="Retry")
        btn_retry.get_style_context().add_class("totp-secondary")
        btn_retry.connect("clicked", lambda _b: self._load_cameras())
        bottom.pack_start(btn_retry, False, False, 0)

        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.get_style_context().add_class("totp-secondary")
        btn_cancel.connect("clicked", lambda _b: self.response(Gtk.ResponseType.CANCEL))
        bottom.pack_start(btn_cancel, False, False, 0)

        self.connect("show", self._on_shown)
        self.connect("destroy", lambda _w: self._shutdown())
        self.show_all()

    def _on_shown(self, _w) -> None:
        self._update_backdrop()
        self._load_cameras()

    def _update_backdrop(self) -> None:
        if self._closing:
            self._close_backdrop()
            return
        if self.chk_dim.get_active():
            if self._backdrop is None:
                self._backdrop = AntiGlareWindow(
                    lambda: self.response(Gtk.ResponseType.CANCEL)
                )
                self._backdrop.show_all()
            self.present()
        else:
            self._close_backdrop()

    def _close_backdrop(self) -> None:
        if self._backdrop is not None:
            try:
                self._backdrop.destroy()
            except Exception:
                pass
            self._backdrop = None

    def _load_cameras(self) -> None:
        self._stop_camera()
        self.cb_cam.remove_all()
        self._devices = list_camera_devices()
        if not self._devices:
            self.cb_cam.set_sensitive(False)
            self._error = "No camera detected.\nConnect a webcam and click Retry."
            self.lbl_status.set_text("No camera found.")
            set_status_class(self.lbl_status, "totp-err")
            self.preview.queue_draw()
            return
        self.cb_cam.set_sensitive(True)
        self._loading = True
        try:
            for d in self._devices:
                self.cb_cam.append_text(str(d))
            self.cb_cam.set_active(0)
        finally:
            self._loading = False
        self._start_selected()

    def _on_cam_changed(self, _cb) -> None:
        if not self._loading and not self._closing:
            self._start_selected()

    def _start_selected(self) -> None:
        self._stop_camera()
        idx = self.cb_cam.get_active()
        if idx < 0 or idx >= len(self._devices):
            return
        self._error = None
        self.lbl_status.set_text("Opening camera...")
        set_status_class(self.lbl_status, "totp-muted")
        self.preview.queue_draw()
        try:
            self._capture.start(self._devices[idx])
            self.lbl_status.set_text("Hold QR in frame (tilt slightly to avoid glare).")
            self._last_scan = time.monotonic()
            self._timer_id = GLib.timeout_add(40, self._on_frame_tick)
        except Exception as exc:
            self._error = f"Could not open camera.\n{exc}"
            self.lbl_status.set_text("Failed to open camera.")
            set_status_class(self.lbl_status, "totp-err")
            self.preview.queue_draw()

    def _on_frame_tick(self) -> bool:
        if self._closing or self._found:
            self._timer_id = 0
            return False
        frame = self._capture.grab_frame()
        if frame is None:
            return True
        self._frame = frame
        self.preview.queue_draw()

        now = time.monotonic()
        if not self._decoding and (now - self._last_scan) >= 0.16:
            self._last_scan = now
            self._decoding = True
            data, fw, fh = frame

            def worker() -> None:
                decoded = None
                try:
                    decoded = decode_rgba(data, fw, fh, channels=3, rowstride=fw * 3)
                except Exception:
                    pass

                def done() -> bool:
                    self._decoding = False
                    if self._closing or self._found or not decoded:
                        return False
                    self._found = True
                    self.scanned_text = decoded
                    self.lbl_status.set_text("QR code detected!")
                    set_status_class(self.lbl_status, "totp-ok")
                    self.preview.queue_draw()
                    GLib.timeout_add(220, lambda: (self.response(Gtk.ResponseType.OK), False)[1])
                    return False

                GLib.idle_add(done)

            threading.Thread(target=worker, daemon=True).start()
        return True

    def _on_draw_preview(self, _w, cr: cairo.Context) -> bool:
        pw = self.preview.get_allocated_width()
        ph = self.preview.get_allocated_height()
        cr.set_source_rgb(8 / 255.0, 9 / 255.0, 12 / 255.0)
        cr.rectangle(0, 0, pw, ph)
        cr.fill()

        if self._frame is not None:
            data, fw, fh = self._frame
            pb = GdkPixbuf.Pixbuf.new_from_bytes(
                GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, False, 8, fw, fh, fw * 3
            )
            scale = min(pw / max(1, fw), ph / max(1, fh))
            dw = fw * scale
            dh = fh * scale
            dx = (pw - dw) / 2.0
            dy = (ph - dh) / 2.0
            cr.save()
            if self.chk_mirror.get_active():
                cr.translate(dx + dw, dy)
                cr.scale(-scale, scale)
            else:
                cr.translate(dx, dy)
                cr.scale(scale, scale)
            Gdk.cairo_set_source_pixbuf(cr, pb, 0, 0)
            cr.paint()
            cr.restore()

            # Viewfinder reticle
            box = min(dw, dh) * 0.78
            rx = (pw - box) / 2.0
            ry = (ph - box) / 2.0
            arm = max(22.0, box / 6.0)
            if self._found:
                cr.set_source_rgba(70 / 255.0, 190 / 255.0, 115 / 255.0, 0.9)
            else:
                cr.set_source_rgba(75 / 255.0, 130 / 255.0, 220 / 255.0, 0.55)
            cr.set_line_width(2.0)
            for cx, cy, sx, sy in (
                (rx, ry, 1, 1),
                (rx + box, ry, -1, 1),
                (rx, ry + box, 1, -1),
                (rx + box, ry + box, -1, -1),
            ):
                cr.move_to(cx + sx * arm, cy)
                cr.line_to(cx, cy)
                cr.line_to(cx, cy + sy * arm)
            cr.stroke()
        else:
            msg = self._error or "Starting camera..."
            cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(14.0)
            cr.set_source_rgb(190 / 255.0, 195 / 255.0, 206 / 255.0)
            lines = msg.split("\n")
            y0 = (ph - len(lines) * 20.0) / 2.0 + 14.0
            for i, line in enumerate(lines):
                ext = cr.text_extents(line)
                cr.move_to((pw - ext.width) / 2.0 - ext.x_bearing, y0 + i * 20.0)
                cr.show_text(line)

        cr.set_source_rgb(34 / 255.0, 36 / 255.0, 44 / 255.0)
        cr.set_line_width(1.0)
        cr.rectangle(0.5, 0.5, pw - 1, ph - 1)
        cr.stroke()
        return True

    def _stop_camera(self) -> None:
        if self._timer_id != 0:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        self._capture.stop()
        self._frame = None

    def _shutdown(self) -> None:
        self._closing = True
        self._close_backdrop()
        self._stop_camera()


# ---------------------------------------------------------------- bulk import dialog


class ImportDialog(Gtk.Dialog):
    def __init__(self, accounts: List[Account]):
        super().__init__(title="Import from Google Authenticator")
        self.accounts = accounts
        self.added_count = 0
        self._batch = ImportBatch()

        self.set_resizable(False)
        self.set_keep_above(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon(make_badge_pixbuf(64))
        self.get_style_context().add_class("totp-dialog")
        self.set_default_size(460, 300)

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_margin_top(12)
        area.set_margin_bottom(12)
        area.set_margin_start(16)
        area.set_margin_end(16)

        help_lbl = Gtk.Label(
            label="Scan a QR code to extract its link, or paste otpauth-migration:// / otpauth:// URL(s) below:"
        )
        help_lbl.set_line_wrap(True)
        help_lbl.set_xalign(0.0)
        help_lbl.set_max_width_chars(60)
        help_lbl.get_style_context().add_class("totp-name")
        area.pack_start(help_lbl, False, False, 0)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_row.set_homogeneous(True)
        area.pack_start(btn_row, False, False, 0)

        for label, handler in (
            ("Scan screen", self._scan_screen),
            ("Open camera", self._scan_camera),
            ("Image file...", self._scan_file),
            ("Paste image", self._scan_clipboard),
        ):
            b = Gtk.Button(label=label)
            b.get_style_context().add_class("totp-secondary")
            b.connect("clicked", lambda _b, fn=handler: fn())
            btn_row.pack_start(b, True, True, 0)

        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.set_size_request(428, 130)
        area.pack_start(sc, True, True, 0)

        self.tv = Gtk.TextView()
        self.tv.set_wrap_mode(Gtk.WrapMode.CHAR)
        self.tv.get_style_context().add_class("totp-textarea")
        self.buf = self.tv.get_buffer()
        self.buf.connect("changed", lambda _b: self._update_preview())
        self.tv.connect("key-press-event", self._on_tv_key)
        sc.add(self.tv)

        self.lbl_preview = Gtk.Label(label="")
        self.lbl_preview.set_xalign(0.0)
        self.lbl_preview.set_ellipsize(Pango.EllipsizeMode.END)
        set_status_class(self.lbl_preview, "totp-muted")
        area.pack_start(self.lbl_preview, False, False, 0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_halign(Gtk.Align.END)
        area.pack_start(actions, False, False, 0)

        self.btn_import = Gtk.Button(label="Import")
        self.btn_import.get_style_context().add_class("totp-primary")
        self.btn_import.set_size_request(82, 30)
        self.btn_import.set_sensitive(False)
        self.btn_import.connect("clicked", lambda _b: self._do_import())
        actions.pack_start(self.btn_import, False, False, 0)

        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.get_style_context().add_class("totp-secondary")
        btn_cancel.set_size_request(80, 30)
        btn_cancel.connect("clicked", lambda _b: self.response(Gtk.ResponseType.CANCEL))
        actions.pack_start(btn_cancel, False, False, 0)

        self._update_preview()
        self.show_all()

    def _get_text(self) -> str:
        s, e = self.buf.get_bounds()
        return self.buf.get_text(s, e, True)

    def _on_tv_key(self, _w, event: Gdk.EventKey) -> bool:
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if ctrl and event.keyval in (Gdk.KEY_v, Gdk.KEY_V):
            cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
            if not cb.wait_for_text() and cb.wait_is_image_available():
                self._scan_clipboard()
                return True
        return False

    def _set_error(self, msg: str) -> None:
        self.lbl_preview.set_text(msg)
        set_status_class(self.lbl_preview, "totp-err")

    def _insert_decoded(self, decoded: str) -> None:
        clean = decoded.strip()
        cur = self._get_text()
        existing_lines = {line.strip() for line in cur.splitlines() if line.strip()}
        if not cur.strip():
            self.buf.set_text(clean)
        elif clean not in existing_lines:
            self.buf.set_text(cur.rstrip() + "\n" + clean)
        self._update_preview()
        if self._batch.urls_found == 0:
            self._set_error("QR extracted, but it is not an otpauth link.")

    def _scan_screen(self) -> None:
        self.hide()

        def do_capture() -> bool:
            pb, err = run_screen_snip_modal()
            self.show_all()
            self.present()
            if err:
                self._set_error(err.replace("\n", " "))
                return False
            if pb is None:
                return False
            decoded = decode_pixbuf(pb)
            if not decoded:
                self._set_error("No QR code found in screen region. Try a tighter crop.")
                return False
            self._insert_decoded(decoded)
            return False

        GLib.timeout_add(180, do_capture)

    def _scan_camera(self) -> None:
        dlg = CameraQrDialog(self)
        res = dlg.run()
        text = dlg.scanned_text
        dlg.destroy()
        if res == Gtk.ResponseType.OK and text:
            self._insert_decoded(text)

    def _scan_file(self) -> None:
        fc = Gtk.FileChooserDialog(
            title="Select QR code image",
            parent=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        fc.add_buttons(
            "Cancel", Gtk.ResponseType.CANCEL, "Open", Gtk.ResponseType.OK
        )
        flt = Gtk.FileFilter()
        flt.set_name("Images (PNG, JPG, BMP, GIF, WebP)")
        for pat in ("*.png", "*.jpg", "*.jpeg", "*.bmp", "*.gif", "*.webp"):
            flt.add_pattern(pat)
            flt.add_pattern(pat.upper())
        fc.add_filter(flt)
        all_flt = Gtk.FileFilter()
        all_flt.set_name("All files")
        all_flt.add_pattern("*")
        fc.add_filter(all_flt)

        res = fc.run()
        path = fc.get_filename()
        fc.destroy()
        if res != Gtk.ResponseType.OK or not path:
            return

        decoded = try_zbarimg_file(path)
        if not decoded:
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file(path)
                decoded = decode_pixbuf(pb)
            except Exception:
                self._set_error("Could not read that image file.")
                return
        if not decoded:
            self._set_error(f"No QR code found in {os.path.basename(path)}. Try a tighter crop.")
            return
        self._insert_decoded(decoded)

    def _scan_clipboard(self) -> None:
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        pb = cb.wait_for_image()
        if pb is None:
            self._set_error("No image found on the clipboard.")
            return
        decoded = decode_pixbuf(pb)
        if not decoded:
            self._set_error("No QR code found in clipboard image. Try a tighter crop.")
            return
        self._insert_decoded(decoded)

    def _update_preview(self) -> None:
        text = self._get_text()
        self._batch = OtpImport.parse_text(text, self.accounts)
        if not text.strip():
            self.lbl_preview.set_text("Scan a QR code or paste one or more URLs above.")
            set_status_class(self.lbl_preview, "totp-muted")
            self.btn_import.set_sensitive(False)
            return
        if self._batch.urls_found == 0:
            self._set_error("No otpauth-migration:// or otpauth:// URLs found.")
            self.btn_import.set_sensitive(False)
            return
        notes = []
        if self._batch.duplicates:
            notes.append(f"{self._batch.duplicates} duplicate")
        if self._batch.unsupported:
            notes.append(f"{self._batch.unsupported} unsupported")
        if self._batch.invalid_urls:
            notes.append(f"{self._batch.invalid_urls} invalid")
        extra = f" ({', '.join(notes)} skipped)" if notes else ""
        if self._batch.ready:
            self.lbl_preview.set_text(
                f"Ready to import {len(self._batch.ready)} account(s){extra}."
            )
            set_status_class(self.lbl_preview, "totp-ok")
            self.btn_import.set_sensitive(True)
        else:
            self._set_error(f"No new accounts to import{extra}.")
            self.btn_import.set_sensitive(False)

    def _do_import(self) -> None:
        if not self._batch.ready:
            return
        added = len(self._batch.ready)
        self.accounts.extend(self._batch.ready)
        try:
            Store.save(self.accounts)
        except OSError:
            del self.accounts[-added:]
            self._set_error("Could not save accounts to disk.")
            return
        self.added_count = added
        self.response(Gtk.ResponseType.OK)


# ---------------------------------------------------------------- export dialog


class ExportDialog(Gtk.Dialog):
    def __init__(self, accounts: List[Account]):
        super().__init__(title="Export Accounts")
        self.accounts = accounts

        self.set_resizable(False)
        self.set_keep_above(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon(make_badge_pixbuf(64))
        self.get_style_context().add_class("totp-dialog")
        self.set_default_size(460, 310)

        area = self.get_content_area()
        area.set_spacing(6)
        area.set_margin_top(12)
        area.set_margin_bottom(12)
        area.set_margin_start(16)
        area.set_margin_end(16)

        self.rb_migration = Gtk.RadioButton.new_with_label(
            None, "Google Authenticator link (otpauth-migration://)"
        )
        self.rb_migration.connect("toggled", lambda _r: self._refresh())
        area.pack_start(self.rb_migration, False, False, 0)

        self.rb_otpauth = Gtk.RadioButton.new_with_label_from_widget(
            self.rb_migration, "Standard links (otpauth://totp/..., one per line)"
        )
        self.rb_otpauth.connect("toggled", lambda _r: self._refresh())
        area.pack_start(self.rb_otpauth, False, False, 0)

        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.set_size_request(428, 152)
        area.pack_start(sc, True, True, 0)

        self.tv = Gtk.TextView()
        self.tv.set_editable(False)
        self.tv.set_wrap_mode(Gtk.WrapMode.CHAR)
        self.tv.get_style_context().add_class("totp-textarea")
        self.tv.get_style_context().add_class("totp-mono")
        self.buf = self.tv.get_buffer()
        sc.add(self.tv)

        self.lbl_status = Gtk.Label(label="")
        self.lbl_status.set_xalign(0.0)
        set_status_class(self.lbl_status, "totp-muted")
        area.pack_start(self.lbl_status, False, False, 0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_halign(Gtk.Align.END)
        area.pack_start(actions, False, False, 0)

        self.btn_copy = Gtk.Button(label="Copy")
        self.btn_copy.get_style_context().add_class("totp-primary")
        self.btn_copy.set_size_request(82, 30)
        self.btn_copy.connect("clicked", lambda _b: self._copy())
        actions.pack_start(self.btn_copy, False, False, 0)

        self.btn_save = Gtk.Button(label="Save file...")
        self.btn_save.get_style_context().add_class("totp-secondary")
        self.btn_save.set_size_request(100, 30)
        self.btn_save.connect("clicked", lambda _b: self._save())
        actions.pack_start(self.btn_save, False, False, 0)

        btn_close = Gtk.Button(label="Close")
        btn_close.get_style_context().add_class("totp-secondary")
        btn_close.set_size_request(80, 30)
        btn_close.connect("clicked", lambda _b: self.response(Gtk.ResponseType.CLOSE))
        actions.pack_start(btn_close, False, False, 0)

        self._refresh()
        self.show_all()

    def _get_output(self) -> str:
        s, e = self.buf.get_bounds()
        return self.buf.get_text(s, e, True)

    def _refresh(self) -> None:
        n = OtpExport.count_exportable(self.accounts)
        if n == 0:
            self.buf.set_text("")
            self.btn_copy.set_sensitive(False)
            self.btn_save.set_sensitive(False)
            self.lbl_status.set_text("No valid accounts to export.")
            set_status_class(self.lbl_status, "totp-muted")
            return
        text = (
            OtpExport.to_migration_url(self.accounts)
            if self.rb_migration.get_active()
            else OtpExport.to_otpauth_urls(self.accounts)
        )
        self.buf.set_text(text)
        self.btn_copy.set_sensitive(True)
        self.btn_save.set_sensitive(True)
        self.lbl_status.set_text(
            f"Exporting {n} account(s). Contains unencrypted secrets — keep private."
        )
        set_status_class(self.lbl_status, "totp-muted")

    def _copy(self) -> None:
        txt = self._get_output()
        if not txt:
            return
        copy_text_to_clipboard(txt, clear_after_seconds=60)
        self.lbl_status.set_text("Copied export link(s) to clipboard (auto-clears in 60s).")
        set_status_class(self.lbl_status, "totp-ok")

    def _save(self) -> None:
        txt = self._get_output()
        if not txt:
            return
        fc = Gtk.FileChooserDialog(
            title="Save exported 2FA links",
            parent=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        fc.set_do_overwrite_confirmation(True)
        fc.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Save", Gtk.ResponseType.OK)
        fc.set_current_name(
            "totp-migration-link.txt"
            if self.rb_migration.get_active()
            else "totp-otpauth-links.txt"
        )
        res = fc.run()
        path = fc.get_filename()
        fc.destroy()
        if res != Gtk.ResponseType.OK or not path:
            return
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(txt)
            self.lbl_status.set_text(f"Saved to {os.path.basename(path)}")
            set_status_class(self.lbl_status, "totp-ok")
        except OSError:
            self.lbl_status.set_text("Could not save file.")
            set_status_class(self.lbl_status, "totp-err")


# ---------------------------------------------------------------- shortcut dialog


class ShortcutDialog(Gtk.Dialog):
    def __init__(self, current: ShortcutSpec, mode: str = ""):
        super().__init__(title="Open Shortcut")
        self.result_spec = ShortcutSpec(
            super_key=current.super_key,
            ctrl=current.ctrl,
            alt=current.alt,
            shift=current.shift,
            key=current.key,
        )
        self._mode = mode
        self._capturing = False

        self.set_resizable(False)
        self.set_keep_above(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon(make_badge_pixbuf(64))
        self.get_style_context().add_class("totp-dialog")
        self.set_default_size(370, 180)

        area = self.get_content_area()
        area.set_spacing(8)
        area.set_margin_top(14)
        area.set_margin_bottom(12)
        area.set_margin_start(16)
        area.set_margin_end(16)

        if mode == "gnome":
            msg = (
                "Registered automatically in GNOME Keyboard Shortcuts.\n"
                "Click the box and press a new shortcut (e.g. Super+T, Ctrl+Alt+2):"
            )
        elif mode == "portal":
            msg = (
                "Registered via desktop Global Shortcuts portal.\n"
                "Click the box and press a new shortcut (e.g. Super+T, Ctrl+Alt+2):"
            )
        elif mode == "portal_pending":
            msg = (
                "Waiting for desktop Global Shortcuts portal confirmation.\n"
                f"If prompted, approve the shortcut (fallback command: {Paths.app_exec_command()} --toggle):"
            )
        elif mode == "conflict":
            msg = (
                "That shortcut is already in use by another app or desktop shortcut.\n"
                "Click the box and pick a different combination:"
            )
        elif is_wayland():
            msg = (
                "On this Wayland desktop, bind this command in Keyboard Shortcuts:\n"
                f"  {Paths.app_exec_command()} --toggle"
            )
        else:
            msg = "Click the box and press your shortcut (e.g. Super+T, Ctrl+Alt+2):"
        lbl = Gtk.Label(label=msg)
        lbl.set_line_wrap(True)
        lbl.set_xalign(0.0)
        lbl.get_style_context().add_class("totp-name")
        area.pack_start(lbl, False, False, 0)

        self.entry = Gtk.Entry()
        self.entry.set_editable(False)
        self.entry.set_alignment(0.5)
        self.entry.get_style_context().add_class("totp-input")
        self.entry.connect("focus-in-event", self._on_focus_in)
        self.entry.connect("focus-out-event", self._on_focus_out)
        self.entry.connect("key-press-event", self._on_key_press)
        area.pack_start(self.entry, False, False, 0)

        self.lbl_hint = Gtk.Label(label="")
        self.lbl_hint.set_xalign(0.0)
        set_status_class(self.lbl_hint, "totp-muted")
        area.pack_start(self.lbl_hint, False, False, 0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        area.pack_start(actions, False, False, 0)

        btn_def = Gtk.Button(label="Default")
        btn_def.get_style_context().add_class("totp-secondary")
        btn_def.connect("clicked", lambda _b: self._reset_default())
        actions.pack_start(btn_def, False, False, 0)

        btn_clear = Gtk.Button(label="Disable")
        btn_clear.get_style_context().add_class("totp-secondary")
        btn_clear.connect("clicked", lambda _b: self._disable())
        actions.pack_start(btn_clear, False, False, 0)

        spacer = Gtk.Box()
        actions.pack_start(spacer, True, True, 0)

        btn_save = Gtk.Button(label="Save")
        btn_save.get_style_context().add_class("totp-primary")
        btn_save.connect("clicked", lambda _b: self.response(Gtk.ResponseType.OK))
        actions.pack_start(btn_save, False, False, 0)

        btn_cancel = Gtk.Button(label="Cancel")
        btn_cancel.get_style_context().add_class("totp-secondary")
        btn_cancel.connect("clicked", lambda _b: self.response(Gtk.ResponseType.CANCEL))
        actions.pack_start(btn_cancel, False, False, 0)

        self._update_display()
        self.show_all()

    def _reset_default(self) -> None:
        self.result_spec = ShortcutSpec.parse(DEFAULT_SHORTCUT)
        self._update_display()

    def _disable(self) -> None:
        self.result_spec = ShortcutSpec()
        self._update_display()

    def _on_focus_in(self, _w, _e) -> bool:
        self._capturing = True
        self._update_display()
        return False

    def _on_focus_out(self, _w, _e) -> bool:
        self._capturing = False
        self._update_display()
        return False

    def _on_key_press(self, _w, event: Gdk.EventKey) -> bool:
        if not self._capturing:
            return False
        name = Gdk.keyval_name(event.keyval) or ""
        if ShortcutSpec.is_modifier_name(name):
            return True
        state = event.state
        sup = bool(state & (Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.MOD4_MASK))
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(state & Gdk.ModifierType.MOD1_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)

        if event.keyval == Gdk.KEY_Escape and not (sup or ctrl or alt or shift):
            self.child_focus(Gtk.DirectionType.TAB_FORWARD)
            return True

        cand = ShortcutSpec(
            super_key=sup,
            ctrl=ctrl,
            alt=alt,
            shift=shift,
            key=name.upper() if len(name) == 1 and name.isalpha() else name,
        )
        if cand.is_valid:
            self.result_spec = cand
            self._update_display()
        else:
            self.lbl_hint.set_text("Include Super, Ctrl, Alt, or Shift (or use F1-F24).")
            set_status_class(self.lbl_hint, "totp-err")
        return True

    def _update_display(self) -> None:
        if self.result_spec.is_valid:
            self.entry.set_text(self.result_spec.display())
            self.lbl_hint.set_text(
                "Listening... press a new combination."
                if self._capturing
                else "Click the box to change it."
            )
        else:
            self.entry.set_text("(disabled)")
            self.lbl_hint.set_text(
                "Listening... press a key combination."
                if self._capturing
                else "No global shortcut active."
            )
        set_status_class(self.lbl_hint, "totp-muted")


# ---------------------------------------------------------------- update dialog


class UpdateDialog(Gtk.Dialog):
    def __init__(self, info: UpdateInfo, on_before_restart: Callable[[], None]):
        super().__init__(title="Update Available")
        self.info = info
        self.on_before_restart = on_before_restart
        self._cancel = False
        self._downloading = False

        self.set_resizable(False)
        self.set_keep_above(True)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon(make_badge_pixbuf(64))
        self.get_style_context().add_class("totp-dialog")
        self.set_default_size(440, 268)

        area = self.get_content_area()
        area.set_spacing(6)
        area.set_margin_top(14)
        area.set_margin_bottom(12)
        area.set_margin_start(16)
        area.set_margin_end(16)

        cur_t = Updater.format_version(Updater.current_version())
        new_t = Updater.format_version(info.remote_version)
        lbl_title = Gtk.Label(label=f"A new version is available: {cur_t} -> {new_t}")
        lbl_title.set_xalign(0.0)
        lbl_title.get_style_context().add_class("totp-title")
        area.pack_start(lbl_title, False, False, 0)

        size_s = (
            f"  •  {info.size_bytes / 1048576.0:.1f} MB" if info.size_bytes > 0 else ""
        )
        lbl_meta = Gtk.Label(
            label=f"Source: {info.source_label}  •  {info.file_name}{size_s}"
        )
        lbl_meta.set_xalign(0.0)
        set_status_class(lbl_meta, "totp-muted")
        area.pack_start(lbl_meta, False, False, 0)

        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.set_size_request(408, 108)
        area.pack_start(sc, True, True, 0)

        tv = Gtk.TextView()
        tv.set_editable(False)
        tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        tv.get_style_context().add_class("totp-textarea")
        tv.get_buffer().set_text(
            info.release_notes or "Release notes were not provided for this update."
        )
        sc.add(tv)

        self.progress = Gtk.ProgressBar()
        self.progress.set_no_show_all(True)
        area.pack_start(self.progress, False, False, 0)

        self._is_system = Updater.is_system_install(_HERE)
        self._can_deb_install = (
            self._is_system and bool(info.is_deb) and Updater.can_pkexec_install()
        )
        self._copy_only_mode = self._is_system and not self._can_deb_install

        if self._can_deb_install:
            initial_status = "Click Download & Install to verify, install (.deb), and restart."
        elif self._is_system:
            initial_status = f"Installed via apt/dpkg — copy command to run: {Updater.apt_upgrade_command()}"
        else:
            initial_status = "Click Download & Install to upgrade and restart automatically."

        self.lbl_status = Gtk.Label(label=initial_status)
        self.lbl_status.set_xalign(0.0)
        self.lbl_status.set_ellipsize(Pango.EllipsizeMode.END)
        set_status_class(self.lbl_status, "totp-muted")
        area.pack_start(self.lbl_status, False, False, 0)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        actions.set_halign(Gtk.Align.END)
        area.pack_start(actions, False, False, 0)

        btn_label = "Copy apt Command" if self._copy_only_mode else "Download & Install"
        self.btn_install = Gtk.Button(label=btn_label)
        self.btn_install.get_style_context().add_class("totp-primary")
        self.btn_install.set_sensitive(True)
        self.btn_install.connect("clicked", self._on_primary_click)
        actions.pack_start(self.btn_install, False, False, 0)

        self.btn_close = Gtk.Button(label="Later")
        self.btn_close.get_style_context().add_class("totp-secondary")
        self.btn_close.connect("clicked", self._on_close_click)
        actions.pack_start(self.btn_close, False, False, 0)

        self.connect("destroy", lambda _w: setattr(self, "_cancel", True))
        self.show_all()
        self.btn_install.grab_focus()

    def _on_primary_click(self, _b) -> None:
        if self._copy_only_mode:
            cmd = Updater.apt_upgrade_command()
            copy_text_to_clipboard(cmd, clear_after_seconds=0)
            self.lbl_status.set_text("Copied apt upgrade command to clipboard.")
            set_status_class(self.lbl_status, "totp-ok")
            return
        self._start_download()

    def _on_close_click(self, _b) -> None:
        if self._downloading:
            self._cancel = True
        else:
            self.response(Gtk.ResponseType.CLOSE)

    def _start_download(self) -> None:
        if self._downloading:
            return
        self._downloading = True
        self._cancel = False
        self.btn_install.set_sensitive(False)
        self.btn_close.set_label("Cancel")
        self.progress.set_fraction(0.0)
        self.progress.show()
        self.lbl_status.set_text(f"Downloading {self.info.file_name}...")
        set_status_class(self.lbl_status, "totp-muted")

        tmp_dir = tempfile.mkdtemp(prefix="totp-update-")
        dl_name = os.path.basename(self.info.file_name) if self.info.is_deb else "update.tar.gz"
        tmp_path = os.path.join(tmp_dir, dl_name)

        def on_prog(got: int, total: int) -> None:
            def ui() -> bool:
                if total > 0:
                    frac = min(1.0, max(0.0, got / total))
                    self.progress.set_fraction(frac)
                    self.lbl_status.set_text(
                        f"Downloading... {int(frac*100)}% ({got/1048576:.1f} / {total/1048576:.1f} MB)"
                    )
                else:
                    self.progress.pulse()
                    self.lbl_status.set_text(f"Downloading... {got/1048576:.1f} MB")
                return False

            GLib.idle_add(ui)

        def worker() -> None:
            err: Optional[Exception] = None
            deb_rc: Optional[int] = None
            deb_msg = ""
            try:
                Updater.download_file(
                    self.info, tmp_path, on_progress=on_prog, is_cancelled=lambda: self._cancel
                )
                if self._can_deb_install and not self._cancel:
                    def show_auth() -> bool:
                        self.progress.set_fraction(1.0)
                        self.lbl_status.set_text("Waiting for administrator authentication...")
                        set_status_class(self.lbl_status, "totp-muted")
                        return False

                    GLib.idle_add(show_auth)
                    deb_rc, deb_msg = Updater.install_deb_with_pkexec(tmp_path)
            except Exception as exc:
                err = exc

            def finish() -> bool:
                self._downloading = False
                if self._cancel or isinstance(err, InterruptedError):
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    self.progress.hide()
                    self.btn_install.set_sensitive(True)
                    self.btn_close.set_label("Later")
                    self.lbl_status.set_text("Download cancelled.")
                    set_status_class(self.lbl_status, "totp-muted")
                    return False
                if err is not None:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    self.progress.hide()
                    self.btn_install.set_sensitive(True)
                    self.btn_close.set_label("Later")
                    self.lbl_status.set_text(f"Update failed: {err}")
                    set_status_class(self.lbl_status, "totp-err")
                    return False
                if self._can_deb_install:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    if deb_rc == 0:
                        self.progress.set_fraction(1.0)
                        self.lbl_status.set_text("Update installed. Restarting...")
                        set_status_class(self.lbl_status, "totp-ok")
                        self.response(Gtk.ResponseType.OK)
                        # debian/postinst already restarts running user instances;
                        # avoid spawning a duplicate process here.
                        if self.on_before_restart:
                            self.on_before_restart()
                        return False
                    self.progress.hide()
                    self.btn_close.set_label("Later")
                    if deb_rc == 126:
                        self.btn_install.set_sensitive(True)
                        self.lbl_status.set_text("Update cancelled (authentication dismissed).")
                        set_status_class(self.lbl_status, "totp-muted")
                    else:
                        self._copy_only_mode = True
                        self.btn_install.set_label("Copy apt Command")
                        self.btn_install.set_sensitive(True)
                        detail = deb_msg.splitlines()[-1] if deb_msg else f"exit code {deb_rc}"
                        self.lbl_status.set_text(f"Install failed: {detail}")
                        set_status_class(self.lbl_status, "totp-err")
                    return False
                self.progress.set_fraction(1.0)
                self.lbl_status.set_text("Installing update and restarting...")
                set_status_class(self.lbl_status, "totp-ok")
                try:
                    Updater.apply_tarball_update(tmp_path, _HERE)
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    self.response(Gtk.ResponseType.OK)
                    Updater.restart_app(self.on_before_restart)
                except Exception as exc:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    self.progress.hide()
                    self.btn_install.set_sensitive(True)
                    self.btn_close.set_label("Later")
                    self.lbl_status.set_text(f"Install failed: {exc}")
                    set_status_class(self.lbl_status, "totp-err")
                return False

            GLib.idle_add(finish)

        threading.Thread(target=worker, daemon=True).start()


# ---------------------------------------------------------------- tray application


class TrayApp:
    _MENU_SHORTCUT_ID = 4
    _MENU_DARK_ID = 5
    _MENU_AUTO_ID = 6
    _MENU_UPDATE_ID = 7

    def __init__(
        self,
        import_dir: Optional[str],
        ipc: SingleInstanceServer,
        open_on_start: bool = False,
    ):
        self.ipc = ipc
        Settings.load()
        first_run = not Settings.exists
        if first_run:
            Settings.save()

        first_store = not os.path.isfile(Paths.store_file())
        self.accounts: List[Account] = Store.load()
        imported = 0
        if first_store:
            imported += Store.import_legacy_dir(self.accounts, Paths.legacy_dir())
        if import_dir:
            imported += Store.import_legacy_dir(self.accounts, import_dir)
        if imported > 0:
            Store.save(self.accounts)

        self.available_update: Optional[UpdateInfo] = None
        self._checking_update = False
        self._syncing_menu = False
        self._quitting = False
        self._active_import: Optional[ImportDialog] = None
        self._active_camera: Optional[CameraQrDialog] = None
        self._active_export: Optional[ExportDialog] = None
        self._active_shortcut: Optional[ShortcutDialog] = None
        self._active_update: Optional[UpdateDialog] = None
        self._light_panel = panel_is_light()
        self._sni: Optional[StatusNotifierTray] = None
        self._indicator = None
        self._status_icon = None
        self._copy_icon_timer_id = 0
        self._copy_anim_start = 0.0
        self._last_copy_step = -1
        self._tray_icon_frames: List[Tuple[str, bytes, GdkPixbuf.Pixbuf]] = []

        self.popup = PopupWindow(
            self.accounts,
            on_import=self.open_import_dialog,
            on_export=self.open_export_dialog,
            on_camera_scan=self.open_quick_camera_scan,
            on_update=lambda: self.available_update
            and self.open_update_dialog(self.available_update),
            on_copied=self._show_copied_feedback,
        )

        self.hotkey = HotKeyManager(lambda: GLib.idle_add(self._on_hotkey))
        self.hotkey.apply(ShortcutSpec.parse(Settings.shortcut))

        self.menu = self._build_menu()
        self._tray_icon_dir = os.path.join(Paths.data_dir(), "icons")
        self._setup_tray()
        self._update_shortcut_labels()

        if Store.locked or Store.load_error:
            msg = Store.load_error or "Store locked; saving paused."
            GLib.idle_add(lambda: (self.popup.show_status_message(msg, is_error=True), False)[1])
        elif Store.unreadable_lines:
            n = len(Store.unreadable_lines)
            GLib.idle_add(
                lambda: (
                    self.popup.show_status_message(
                        f"{n} entry(ies) unreadable; preserved on disk.", is_error=True
                    ),
                    False,
                )[1]
            )
        elif open_on_start:
            GLib.idle_add(lambda: (self.popup.show_popup(), False)[1])

        # Check for updates 15s after startup, then every 12h
        GLib.timeout_add_seconds(15, self._periodic_update_check)

    _COPY_ICON_DURATION = 3.0
    _COPY_ICON_HOLD_FRAC = 0.35
    _COPY_ICON_FRAMES = 24

    @classmethod
    def _copy_clip_alpha(cls, t: float) -> float:
        if t <= cls._COPY_ICON_HOLD_FRAC:
            return 1.0
        p = max(
            0.0,
            min(1.0, (t - cls._COPY_ICON_HOLD_FRAC) / (1.0 - cls._COPY_ICON_HOLD_FRAC)),
        )
        return 1.0 - p * p * (3.0 - 2.0 * p)

    def _ensure_tray_icon_file(self) -> Tuple[str, str, bytes]:
        os.makedirs(self._tray_icon_dir, exist_ok=True)
        prefix = "totp-tray-dark" if self._light_panel else "totp-tray-light"
        frames: List[Tuple[str, bytes, GdkPixbuf.Pixbuf]] = []
        for step in range(self._COPY_ICON_FRAMES + 1):
            if step == 0:
                name = f"{prefix}-glyph"
                rgba = render_tray_rgba(24, light_panel=self._light_panel)
            else:
                t = (step - 1) / float(self._COPY_ICON_FRAMES)
                name = f"{prefix}-clip-{step}"
                rgba = render_tray_fade_rgba(
                    24,
                    light_panel=self._light_panel,
                    clip_alpha=self._copy_clip_alpha(t),
                    pulse_t=t,
                )
            path = os.path.join(self._tray_icon_dir, name + ".png")
            write_png(path, rgba, 24)
            frames.append((name, rgba, pixbuf_from_rgba(rgba, 24)))
        self._tray_icon_frames = frames
        return self._tray_icon_dir, frames[0][0], frames[0][1]

    def _apply_tray_icon_step(self, step: int) -> None:
        if not self._tray_icon_frames:
            return
        idx = max(0, min(self._COPY_ICON_FRAMES, step))
        name, rgba, pixbuf = self._tray_icon_frames[idx]
        if self._sni is not None:
            self._sni.set_icon(name, rgba)
        elif self._indicator is not None:
            if hasattr(self._indicator, "set_icon_full"):
                self._indicator.set_icon_full(
                    os.path.join(self._tray_icon_dir, name + ".png"), APP_NAME
                )
            elif hasattr(self._indicator, "set_icon"):
                self._indicator.set_icon(name)
        elif self._status_icon is not None:
            self._status_icon.set_from_pixbuf(pixbuf)

    def _set_tray_tooltip(self, tip: str) -> None:
        if self._sni is not None:
            self._sni.set_tooltip(tip)
        if self._status_icon is not None:
            self._status_icon.set_tooltip_text(tip)

    def _cancel_copy_icon_timer(self) -> None:
        if self._copy_icon_timer_id != 0:
            GLib.source_remove(self._copy_icon_timer_id)
            self._copy_icon_timer_id = 0

    def _show_copied_feedback(self, account_name: str) -> None:
        if len(self._tray_icon_frames) < 2:
            return
        self._cancel_copy_icon_timer()
        self._copy_anim_start = time.monotonic()
        self._last_copy_step = 1
        self._apply_tray_icon_step(1)
        self._set_tray_tooltip(f"Copied {account_name}")
        self._copy_icon_timer_id = GLib.timeout_add(80, self._tick_copy_icon)

    def _tick_copy_icon(self) -> bool:
        t = (time.monotonic() - self._copy_anim_start) / self._COPY_ICON_DURATION
        if t >= 1.0:
            self._copy_icon_timer_id = 0
            self._last_copy_step = -1
            self._apply_tray_icon_step(0)
            self._update_shortcut_labels()
            return False
        step = max(1, min(self._COPY_ICON_FRAMES, 1 + int(t * self._COPY_ICON_FRAMES)))
        if step != self._last_copy_step:
            self._last_copy_step = step
            self._apply_tray_icon_step(step)
        return True

    def _build_sni_menu_items(self) -> List[TrayMenuItem]:
        return [
            TrayMenuItem(
                1,
                label="Open codes",
                on_activate=lambda _c: self.popup.show_popup(),
            ),
            TrayMenuItem(
                2,
                label="Import accounts (URL / QR)...",
                on_activate=lambda _c: self.open_import_dialog(),
            ),
            TrayMenuItem(
                3,
                label="Export accounts...",
                on_activate=lambda _c: self.open_export_dialog(),
            ),
            TrayMenuItem(
                self._MENU_SHORTCUT_ID,
                label="Shortcut...",
                on_activate=lambda _c: self.open_shortcut_dialog(),
            ),
            TrayMenuItem(
                self._MENU_DARK_ID,
                label="Dark theme",
                is_check=True,
                checked=Settings.dark,
                on_activate=self._on_sni_toggle_dark,
            ),
            TrayMenuItem(
                self._MENU_AUTO_ID,
                label="Start at login",
                is_check=True,
                checked=Startup.is_on(),
                on_activate=self._on_sni_toggle_auto,
            ),
            TrayMenuItem(
                self._MENU_UPDATE_ID,
                label="Check for updates...",
                on_activate=lambda _c: self._on_update_menu(None),
            ),
            TrayMenuItem(8, is_separator=True),
            TrayMenuItem(
                9,
                label="Exit",
                on_activate=lambda _c: self.exit_app(),
            ),
        ]

    def _setup_tray(self) -> None:
        icon_dir, icon_name, icon_rgba = self._ensure_tray_icon_file()
        # Prefer direct StatusNotifierItem (ItemIsMenu=False + Activate) so clicking
        # the tray icon opens the popup directly on compliant panels while preserving
        # the full right-click dbusmenu context menu.
        sni = StatusNotifierTray(
            app_id=APP_ID,
            title=APP_NAME,
            icon_name=icon_name,
            icon_theme_path=icon_dir,
            icon_rgba=icon_rgba,
            icon_size=24,
            menu_items=self._build_sni_menu_items(),
            on_activate=self._on_tray_activate,
            on_context_menu=self._on_sni_context_menu,
        )
        if sni.start():
            self._sni = sni
            self._indicator = None
            self._status_icon = None
            return

        if AppIndicator3 is not None:
            ind = AppIndicator3.Indicator.new(
                APP_ID,
                icon_name,
                AppIndicator3.IndicatorCategory.APPLICATION_STATUS,
            )
            if hasattr(ind, "set_icon_theme_path"):
                ind.set_icon_theme_path(icon_dir)
            else:
                ind.set_icon_full(os.path.join(icon_dir, icon_name + ".png"), APP_NAME)
            ind.set_title(APP_NAME)
            ind.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
            ind.set_menu(self.menu)
            self._indicator = ind
            self._status_icon = None
        else:
            self._indicator = None
            si = Gtk.StatusIcon.new_from_pixbuf(
                make_tray_pixbuf(self._light_panel, 24)
            )
            si.set_tooltip_text(APP_NAME)
            si.connect("activate", self._on_status_icon_activate)
            si.connect("popup-menu", self._on_status_icon_popup)
            si.set_visible(True)
            self._status_icon = si

    def _on_tray_activate(self) -> None:
        if self.popup.get_visible():
            self.popup.hide_popup(True)
        elif (time.monotonic() - self.popup.last_hide_time) > 0.3:
            self.popup.show_popup()

    def _on_sni_context_menu(self, _x: int, _y: int) -> None:
        self.menu.popup_at_pointer(None)

    def _on_status_icon_activate(self, _si) -> None:
        self._on_tray_activate()

    def _on_status_icon_popup(self, si, button: int, activate_time: int) -> None:
        self.menu.popup(
            None, None, Gtk.StatusIcon.position_menu, si, button, activate_time
        )

    def _on_hotkey(self) -> bool:
        self.popup.toggle_popup()
        return False

    def handle_ipc(self, cmd: str) -> None:
        if cmd == "TOGGLE":
            GLib.idle_add(lambda: (self.popup.toggle_popup(), False)[1])
        else:
            GLib.idle_add(lambda: (self.popup.show_popup(), False)[1])

    def _build_menu(self) -> Gtk.Menu:
        m = Gtk.Menu()

        item_open = Gtk.MenuItem(label="Open codes")
        item_open.connect("activate", lambda _i: self.popup.show_popup())
        m.append(item_open)

        item_import = Gtk.MenuItem(label="Import accounts (URL / QR)...")
        item_import.connect("activate", lambda _i: self.open_import_dialog())
        m.append(item_import)

        item_export = Gtk.MenuItem(label="Export accounts...")
        item_export.connect("activate", lambda _i: self.open_export_dialog())
        m.append(item_export)

        self.item_shortcut = Gtk.MenuItem(label="Shortcut...")
        self.item_shortcut.connect("activate", lambda _i: self.open_shortcut_dialog())
        m.append(self.item_shortcut)

        self.item_dark = Gtk.CheckMenuItem(label="Dark theme")
        self.item_dark.set_active(Settings.dark)
        self.item_dark.connect("toggled", self._on_toggle_dark)
        m.append(self.item_dark)

        self.item_auto = Gtk.CheckMenuItem(label="Start at login")
        self.item_auto.set_active(Startup.is_on())
        self.item_auto.connect("toggled", self._on_toggle_auto)
        m.append(self.item_auto)

        self.item_update = Gtk.MenuItem(label="Check for updates...")
        self.item_update.connect("activate", self._on_update_menu)
        m.append(self.item_update)

        m.append(Gtk.SeparatorMenuItem())

        item_exit = Gtk.MenuItem(label="Exit")
        item_exit.connect("activate", lambda _i: self.exit_app())
        m.append(item_exit)

        m.show_all()
        return m

    def _apply_dark(self, dark: bool) -> None:
        Settings.dark = dark
        Settings.save()
        self.popup.apply_theme()
        if self._sni is not None:
            self._sni.update_item(self._MENU_DARK_ID, checked=dark)

    def _on_toggle_dark(self, item: Gtk.CheckMenuItem) -> None:
        if self._syncing_menu:
            return
        self._apply_dark(item.get_active())

    def _on_sni_toggle_dark(self, checked: bool) -> None:
        self._syncing_menu = True
        try:
            self.item_dark.set_active(checked)
        finally:
            self._syncing_menu = False
        self._apply_dark(checked)

    def _on_toggle_auto(self, item: Gtk.CheckMenuItem) -> None:
        if self._syncing_menu:
            return
        on = item.get_active()
        Startup.set(on)
        if self._sni is not None:
            self._sni.update_item(self._MENU_AUTO_ID, checked=on)

    def _on_sni_toggle_auto(self, checked: bool) -> None:
        self._syncing_menu = True
        try:
            self.item_auto.set_active(checked)
        finally:
            self._syncing_menu = False
        Startup.set(checked)

    def _on_update_menu(self, _item) -> None:
        if self.available_update is not None:
            self.open_update_dialog(self.available_update)
        else:
            self.check_for_updates_async(manual=True)

    def _update_shortcut_labels(self) -> None:
        sc = self.hotkey.current.to_string() if self.hotkey.current.is_valid else "Disabled"
        label = f"Shortcut ({sc})..."
        self.item_shortcut.set_label(label)
        tip = f"{APP_NAME} ({sc})" if self.hotkey.current.is_valid else APP_NAME
        if KeyringProvider._backend == "keyfile":
            tip += " [local keyfile]"
        if self._sni is not None:
            self._sni.update_item(self._MENU_SHORTCUT_ID, label=label)
            self._sni.set_tooltip(tip)
        if self._status_icon is not None:
            self._status_icon.set_tooltip_text(tip)

    def _set_update_label(self, label: str) -> None:
        self.item_update.set_label(label)
        if self._sni is not None:
            self._sni.update_item(self._MENU_UPDATE_ID, label=label)

    def _update_menu_label(self) -> None:
        if self.available_update is not None:
            ver = Updater.format_version(self.available_update.remote_version)
            self._set_update_label(f"Install update ({ver})...")
        else:
            self._set_update_label("Check for updates...")

    def _periodic_update_check(self) -> bool:
        self.check_for_updates_async(manual=False)
        GLib.timeout_add_seconds(12 * 60 * 60, self._periodic_update_check)
        return False

    def check_for_updates_async(self, manual: bool = False) -> None:
        if self._checking_update:
            return
        self._checking_update = True
        if manual:
            self._set_update_label("Checking for updates...")

        def worker() -> None:
            info = None
            err = None
            try:
                info = Updater.check_for_update()
            except Exception as exc:
                err = exc

            def finish() -> bool:
                self._checking_update = False
                if info is not None:
                    self.available_update = info
                    self._update_menu_label()
                    self.popup.set_update_available(info.remote_version)
                    if manual:
                        self.open_update_dialog(info)
                else:
                    self._update_menu_label()
                    if manual:
                        cur = Updater.format_version(Updater.current_version())
                        if err is not None:
                            msg = f"Could not check for updates right now.\n\n{err}"
                            mtype = Gtk.MessageType.WARNING
                        else:
                            msg = f"You are up to date ({cur})."
                            mtype = Gtk.MessageType.INFO
                        md = Gtk.MessageDialog(
                            message_type=mtype,
                            buttons=Gtk.ButtonsType.OK,
                            text=APP_NAME,
                        )
                        md.format_secondary_text(msg)
                        md.run()
                        md.destroy()
                return False

            GLib.idle_add(finish)

        threading.Thread(target=worker, daemon=True).start()

    def open_import_dialog(self) -> None:
        if self._active_import is not None:
            self._active_import.present()
            return
        dlg = ImportDialog(self.accounts)
        self._active_import = dlg
        res = dlg.run()
        added = dlg.added_count
        dlg.destroy()
        self._active_import = None
        if res == Gtk.ResponseType.OK and added > 0:
            self.popup.refresh_after_import(added)

    def open_quick_camera_scan(self) -> None:
        if self._active_camera is not None:
            self._active_camera.present()
            return
        dlg = CameraQrDialog(None)
        self._active_camera = dlg
        res = dlg.run()
        scanned = dlg.scanned_text
        dlg.destroy()
        self._active_camera = None
        if self._quitting or res != Gtk.ResponseType.OK or not scanned:
            if not self._quitting:
                self.popup.show_popup()
            return
        batch = OtpImport.parse_text(scanned, self.accounts)
        if batch.ready:
            added = len(batch.ready)
            self.accounts.extend(batch.ready)
            try:
                Store.save(self.accounts)
            except OSError:
                del self.accounts[-added:]
                self.popup.show_status_message("Could not save account", is_error=True)
                return
            single_name = batch.ready[0].name if added == 1 else None
            self.popup.refresh_after_quick_scan(added, single_name)
        elif batch.urls_found == 0:
            self.popup.show_status_message("QR is not an otpauth link", is_error=True)
        elif batch.duplicates > 0:
            self.popup.show_status_message("Account already exists", is_error=True)
        else:
            self.popup.show_status_message("Invalid or unsupported QR code", is_error=True)

    def open_export_dialog(self) -> None:
        if self._active_export is not None:
            self._active_export.present()
            return
        dlg = ExportDialog(self.accounts)
        self._active_export = dlg
        dlg.run()
        dlg.destroy()
        self._active_export = None

    def open_shortcut_dialog(self) -> None:
        if self._active_shortcut is not None:
            self._active_shortcut.present()
            return
        self.hotkey.pause()
        try:
            dlg = ShortcutDialog(self.hotkey.current, mode=self.hotkey.mode)
            self._active_shortcut = dlg
            res = dlg.run()
            spec = dlg.result_spec
            dlg.destroy()
            self._active_shortcut = None
            if res == Gtk.ResponseType.OK:
                Settings.shortcut = spec.to_string()
                Settings.save()
                self.hotkey.apply(spec)
                self._update_shortcut_labels()
        finally:
            self.hotkey.resume()

    def open_update_dialog(self, info: UpdateInfo) -> None:
        if self._active_update is not None:
            self._active_update.present()
            return
        dlg = UpdateDialog(info, self.exit_app)
        self._active_update = dlg
        dlg.run()
        dlg.destroy()
        self._active_update = None

    def exit_app(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._cancel_copy_icon_timer()
        for dlg in (
            self._active_import,
            self._active_camera,
            self._active_export,
            self._active_shortcut,
            self._active_update,
        ):
            if dlg is not None:
                try:
                    dlg.response(Gtk.ResponseType.CANCEL)
                except Exception:
                    pass
        if self._sni is not None:
            self._sni.dispose()
            self._sni = None
        self.hotkey.dispose()
        self.ipc.close()

        def _quit_loop() -> bool:
            if Gtk.main_level() > 0:
                Gtk.main_quit()
                return Gtk.main_level() > 1
            return False

        if Gtk.main_level() > 1:
            Gtk.main_quit()
            GLib.idle_add(_quit_loop)
        elif Gtk.main_level() > 0:
            Gtk.main_quit()


def main() -> None:
    app_ref: List[TrayApp] = []

    def on_ipc(cmd: str) -> None:
        if app_ref:
            app_ref[0].handle_ipc(cmd)

    ipc = SingleInstanceServer(on_ipc)
    if not ipc.try_acquire():
        from platform_linux import send_instance_command

        send_instance_command("TOGGLE" if "--toggle" in sys.argv[1:] else "SHOW")
        return

    app = TrayApp(_IMPORT_DIR, ipc, open_on_start=_OPEN_ON_START)
    app_ref.append(app)

    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: (app.exit_app(), False)[1])
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, lambda: (app.exit_app(), False)[1])

    Gtk.main()


if __name__ == "__main__":
    main()
