"""Vento Liquid Glass Desktop Widget.

Exact Form Factor & Interactive Specification:
- Horizontal rounded-rectangle card: `450 × 200 px` base (`2.25:1` aspect ratio),
  `24px` corner radius, `18px 24px` padding, uniform scaling (`0.65×`–`2.2×`),
  and free drag-to-move positioning anywhere on the HomeScreen.
- Upper Grid (2 Columns, `justify-content: space-between`):
  - Left Column:
    - Top: Pin glyph + Active City Name (`13.5px` semibold white, full legibility priority).
    - Middle: Date string (`11.5px` medium white, cleanly ellipsized on compact scales).
    - Bottom: Hero temperature (`60px` bold white) paired on the baseline with a lighter unit glyph (`38px`, `C` or `F`).
  - Right Column (vertical stack, `7px` gap):
    - Minimalist `28px` white `1.5px`-stroke weather icon.
    - `Feels like 26°` in `13px` white text.
    - Two side-by-side dark translucent pills (`rgba(0,0,0,0.30)`, `10px` radius): `↑ 28°` and `↓ 23°`.
- Bottom Strip (7-Day Interactive Selector):
  - Full-width row of 7 uppercase 3-letter day labels: `MON`, `TUE`, `WED`, `THU`, `FRI`, `SAT`, `SUN`.
  - Automatically resets any manual day selection back to Today (`0`) after 5 minutes (`300s`).
  - Renders `"Vento · Locked"` (`"Click to unlock"`) when the encrypted vault is passphrase-locked.
"""

from __future__ import annotations

import fcntl
import math
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

# On Wayland (GNOME/KDE), XWayland allows desktop widgets to position & drag freely at (x, y)
if "WAYLAND_DISPLAY" in os.environ and "GDK_BACKEND" not in os.environ:
    os.environ["GDK_BACKEND"] = "x11"

from .engine import WeatherEngine
from .liquid_glass_gtk import build_liquid_glass_surface, invalidate_wallpaper_cache, rounded_rect_path
from .security import ensure_not_symlink
from .storage import DEFAULT_SETTINGS, WIDGET_BASE_HEIGHT, WIDGET_BASE_WIDTH

CANONICAL_DAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
SHADOW_PAD = 22


def _draw_pin_glyph(cr: Any, x: float, y: float, size: float) -> None:
    """Draws a crisp minimalist location pin glyph."""
    cx = x + size * 0.5
    cy = y + size * 0.40
    r = size * 0.28
    cr.save()
    cr.set_source_rgba(1.0, 1.0, 1.0, 0.96)
    cr.arc(cx, cy, r, math.pi * 0.15, math.pi * 0.85, )
    cr.new_sub_path()
    cr.arc(cx, cy, r, math.pi * 0.85, math.pi * 2.15)
    cr.line_to(cx, y + size * 0.92)
    cr.close_path()
    cr.fill()
    cr.set_source_rgba(0.08, 0.12, 0.16, 0.85)
    cr.arc(cx, cy, r * 0.42, 0.0, math.pi * 2.0)
    cr.fill()
    cr.restore()


def _draw_lock_icon(cr: Any, left_x: float, top_y: float, size: float, scale: float) -> None:
    """Draws a minimalist 1.5px-stroke padlock icon for locked vault state."""
    lw = max(1.1, 1.5 * scale)
    cx = left_x + size * 0.5
    cr.save()
    cr.set_source_rgba(1.0, 1.0, 1.0, 0.95)
    cr.set_line_width(lw)
    cr.set_line_cap(1)
    cr.set_line_join(1)
    bw = size * 0.62
    bh = size * 0.46
    bx = cx - bw * 0.5
    by = top_y + size * 0.44
    rounded_rect_path(cr, bx, by, bw, bh, 3.0 * scale)
    cr.stroke()
    cr.arc(cx, by, bw * 0.28, math.pi, 2.0 * math.pi)
    cr.stroke()
    cr.arc(cx, by + bh * 0.5, max(1.2, 1.5 * scale), 0.0, math.pi * 2.0)
    cr.fill()
    cr.restore()


def _draw_minimalist_icon(cr: Any, icon_key: str, left_x: float, top_y: float, size: float, scale: float) -> None:
    """Draws minimalist `28px` white `1.5px`-stroke weather icons."""
    cx = left_x + size * 0.5
    cy = top_y + size * 0.5
    lw = max(1.1, 1.5 * scale)

    for is_shadow in (True, False):
        cr.save()
        if is_shadow:
            cr.translate(0.0, 1.0 * scale)
            cr.set_source_rgba(0.0, 0.0, 0.0, 0.26)
        else:
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.98)
        cr.set_line_width(lw)
        cr.set_line_cap(1)
        cr.set_line_join(1)

        if icon_key == "sun":
            r = size * 0.23
            cr.arc(cx, cy, r, 0, math.pi * 2.0)
            cr.stroke()
            r_in = size * 0.34
            r_out = size * 0.47
            for i in range(8):
                ang = i * (math.pi / 4.0)
                cr.move_to(cx + math.cos(ang) * r_in, cy + math.sin(ang) * r_in)
                cr.line_to(cx + math.cos(ang) * r_out, cy + math.sin(ang) * r_out)
            cr.stroke()
        else:
            w = size * 0.84
            h = size * 0.46
            lx = cx - w * 0.48
            by = cy + h * 0.34
            if icon_key == "cloud-sun":
                sr = size * 0.17
                sx, sy = cx + w * 0.22, cy - h * 0.30
                cr.arc(sx, sy, sr, -math.pi * 0.85, math.pi * 0.25)
                cr.stroke()
            cr.new_sub_path()
            cr.arc(lx + w * 0.24, by - h * 0.36, h * 0.36, math.pi * 0.5, math.pi * 1.42)
            cr.arc(lx + w * 0.52, by - h * 0.58, h * 0.46, math.pi * 1.08, math.pi * 1.95)
            cr.arc(lx + w * 0.78, by - h * 0.34, h * 0.34, -math.pi * 0.42, math.pi * 0.5)
            cr.close_path()
            cr.stroke()

            if icon_key == "rain":
                for ox in (-0.22, 0.0, 0.22):
                    rx = cx + w * ox
                    cr.move_to(rx, by + size * 0.08)
                    cr.line_to(rx - size * 0.06, by + size * 0.24)
                cr.stroke()
            elif icon_key == "storm":
                cr.move_to(cx + size * 0.04, by + size * 0.02)
                cr.line_to(cx - size * 0.08, by + size * 0.18)
                cr.line_to(cx + size * 0.05, by + size * 0.18)
                cr.line_to(cx - size * 0.04, by + size * 0.33)
                cr.stroke()
            elif icon_key == "snow":
                for ox in (-0.20, 0.0, 0.20):
                    cr.arc(cx + w * ox, by + size * 0.16, lw * 0.85, 0, math.pi * 2.0)
                    cr.fill()
        cr.restore()


def run_desktop_widget() -> int:
    import cairo  # type: ignore
    import gi  # type: ignore

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Gdk, Gio, GLib, Gtk, Pango, PangoCairo  # type: ignore

    engine = WeatherEngine()

    lock_path = engine.storage.data_dir / "widget.lock"
    ensure_not_symlink(lock_path)
    lock_flags = os.O_CREAT | os.O_RDWR
    if hasattr(os, "O_NOFOLLOW"):
        lock_flags |= os.O_NOFOLLOW
    lock_fd = os.open(str(lock_path), lock_flags, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(lock_fd)
        return 0
    os.ftruncate(lock_fd, 0)
    os.write(lock_fd, f"{os.getpid()}\n".encode("ascii"))

    class VentoLiquidDesktopWidget(Gtk.Window):
        def __init__(self) -> None:
            super().__init__(title="VENTO_HOMESCREEN_WIDGET")
            self.set_wmclass("vento-widget", "VentoWidget")
            self.set_decorated(False)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            self.set_type_hint(Gdk.WindowTypeHint.DESKTOP)
            self.set_keep_below(True)
            self.stick()

            settings = (
                dict(DEFAULT_SETTINGS)
                if engine.storage.is_locked()
                else engine.storage.get_settings()
            )
            self.scale = max(0.65, min(2.2, float(settings.get("widget_scale") or 1.0)))
            self.card_w = int(round(WIDGET_BASE_WIDTH * self.scale))
            self.card_h = int(round(WIDGET_BASE_HEIGHT * self.scale))
            self.card_x = int(settings.get("widget_x") or 430)
            self.card_y = int(settings.get("widget_y") or 68)
            self.locked = bool(settings.get("widget_locked", False))

            self._hovered = False
            self._dragging = False
            self._resizing = False
            self._moved = False
            self._press_root_x = 0.0
            self._press_root_y = 0.0
            self._press_local_x = 0.0
            self._press_local_y = 0.0
            self._start_card_x = self.card_x
            self._start_card_y = self.card_y
            self._start_scale = self.scale
            self._ignore_monitor_until = 0.0
            self._reload_pending = False
            self._day_hitboxes: list[tuple[int, float, float, float, float]] = []

            self._state = engine.get_dashboard_state(force_refresh=False, write_snapshot=False)
            self._glass_surface: Any = None

            screen = self.get_screen()
            visual = screen.get_rgba_visual()
            if visual and screen.is_composited():
                self.set_visual(visual)
            self.set_app_paintable(True)

            win_w, win_h = self._window_size()
            self.set_default_size(win_w, win_h)
            self.set_size_request(int(WIDGET_BASE_WIDTH * 0.65), int(WIDGET_BASE_HEIGHT * 0.65))

            self.canvas = Gtk.DrawingArea()
            self.canvas.add_events(
                Gdk.EventMask.BUTTON_PRESS_MASK
                | Gdk.EventMask.BUTTON_RELEASE_MASK
                | Gdk.EventMask.POINTER_MOTION_MASK
                | Gdk.EventMask.BUTTON1_MOTION_MASK
                | Gdk.EventMask.ENTER_NOTIFY_MASK
                | Gdk.EventMask.LEAVE_NOTIFY_MASK
                | Gdk.EventMask.SCROLL_MASK
            )
            self.canvas.connect("draw", self._on_draw)
            self.canvas.connect("button-press-event", self._on_button_press)
            self.canvas.connect("button-release-event", self._on_button_release)
            self.canvas.connect("motion-notify-event", self._on_motion)
            self.canvas.connect("enter-notify-event", self._on_enter)
            self.canvas.connect("leave-notify-event", self._on_leave)
            self.canvas.connect("scroll-event", self._on_scroll)
            self.add(self.canvas)

            self.connect("realize", self._on_realize)
            self._rebuild_glass()
            self.show_all()

            try:
                self._bg_settings = Gio.Settings.new("org.gnome.desktop.background")
                self._bg_settings.connect("changed", self._on_wallpaper_changed)
            except Exception:
                self._bg_settings = None

            self._watch_state_file()
            self._refresh_weather_async()
            GLib.timeout_add_seconds(900, self._refresh_weather_async)
            GLib.timeout_add_seconds(15, self._check_day_reset_timer)

        def _window_size(self) -> tuple[int, int]:
            return self.card_w + 2 * SHADOW_PAD, self.card_h + 2 * SHADOW_PAD

        def _window_pos(self) -> tuple[int, int]:
            return self.card_x - SHADOW_PAD, self.card_y - SHADOW_PAD

        def _screen_dimensions(self) -> tuple[int, int]:
            disp = Gdk.Display.get_default()
            if disp and disp.get_n_monitors() > 0:
                mon = disp.get_primary_monitor() or disp.get_monitor(0)
                if mon:
                    geom = mon.get_geometry()
                    return geom.width, geom.height
            screen = self.get_screen()
            return screen.get_width(), screen.get_height()

        def _rebuild_glass(self) -> None:
            sw, sh = self._screen_dimensions()
            self._glass_surface = build_liquid_glass_surface(
                self.card_x,
                self.card_y,
                self.card_w,
                self.card_h,
                shadow_pad=SHADOW_PAD,
                screen_w=sw,
                screen_h=sh,
                radius=24.0 * self.scale,
            )
            if hasattr(self, "canvas"):
                self.canvas.queue_draw()

        def _sync_window_geometry(self) -> None:
            wx, wy = self._window_pos()
            ww, wh = self._window_size()
            self.resize(ww, wh)
            self.move(wx, wy)
            gdk_win = self.get_window()
            if gdk_win:
                try:
                    gdk_win.move_resize(wx, wy, ww, wh)
                except Exception:
                    pass

        def _on_realize(self, *_args: Any) -> None:
            self._sync_window_geometry()

        def _on_wallpaper_changed(self, *_args: Any) -> None:
            invalidate_wallpaper_cache()
            self._rebuild_glass()

        def _watch_state_file(self) -> None:
            gfile = Gio.File.new_for_path(str(engine.storage.widget_state_path))
            try:
                self._fmon = gfile.monitor_file(Gio.FileMonitorFlags.NONE, None)
                self._fmon.connect("changed", self._on_state_file_changed)
            except Exception:
                self._fmon = None

        def _on_state_file_changed(self, _mon: Any, _f: Any, _other: Any, event_type: Any) -> None:
            if time.monotonic() < self._ignore_monitor_until:
                return
            if event_type in (
                Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                Gio.FileMonitorEvent.CREATED,
                Gio.FileMonitorEvent.CHANGED,
            ):
                if not self._reload_pending:
                    self._reload_pending = True
                    GLib.timeout_add(200, self._reload_state_from_disk)

        def _reload_state_from_disk(self) -> bool:
            self._reload_pending = False
            try:
                self._state = engine.get_dashboard_state(force_refresh=False, write_snapshot=False)
                self.canvas.queue_draw()
            except Exception:
                pass
            return False

        def _check_day_reset_timer(self) -> bool:
            try:
                if not engine.storage.is_locked() and int(self._state.get("selectedDayIndex") or 0) > 0:
                    updated = engine.get_dashboard_state(force_refresh=False, write_snapshot=True)
                    if int(updated.get("selectedDayIndex") or 0) != int(self._state.get("selectedDayIndex") or 0):
                        self._ignore_monitor_until = time.monotonic() + 1.0
                        self._state = updated
                        self.canvas.queue_draw()
            except Exception:
                pass
            return True

        def _refresh_weather_async(self) -> bool:
            if engine.storage.is_locked():
                return True

            def worker() -> None:
                try:
                    self._ignore_monitor_until = time.monotonic() + 2.0
                    fresh = engine.get_dashboard_state(force_refresh=True, write_snapshot=True)
                    self._ignore_monitor_until = time.monotonic() + 1.0
                    GLib.idle_add(self._apply_fresh_state, fresh)
                except Exception:
                    pass

            threading.Thread(target=worker, daemon=True).start()
            return True

        def _apply_fresh_state(self, fresh: dict[str, Any]) -> bool:
            self._state = fresh
            self.canvas.queue_draw()
            return False

        def _in_card(self, lx: float, ly: float) -> bool:
            return (SHADOW_PAD <= lx <= SHADOW_PAD + self.card_w) and (SHADOW_PAD <= ly <= SHADOW_PAD + self.card_h)

        def _in_resize_zone(self, lx: float, ly: float) -> bool:
            rx = SHADOW_PAD + self.card_w
            ry = SHADOW_PAD + self.card_h
            return (not self.locked) and (rx - 28 <= lx <= rx + 6) and (ry - 28 <= ly <= ry + 6)

        def _hit_day_index(self, lx: float, ly: float) -> int | None:
            for day_idx, x0, y0, x1, y1 in self._day_hitboxes:
                if x0 <= lx <= x1 and y0 <= ly <= y1:
                    return day_idx
            return None

        def _on_enter(self, *_args: Any) -> bool:
            self._hovered = True
            self.canvas.queue_draw()
            return False

        def _on_leave(self, *_args: Any) -> bool:
            self._hovered = False
            self._set_cursor(None)
            self.canvas.queue_draw()
            return False

        def _set_cursor(self, name: str | None) -> None:
            gdk_win = self.get_window()
            if not gdk_win:
                return
            if not name:
                gdk_win.set_cursor(None)
                return
            try:
                cur = Gdk.Cursor.new_from_name(gdk_win.get_display(), name)
                gdk_win.set_cursor(cur)
            except Exception:
                pass

        def _persist_geometry(self) -> None:
            if engine.storage.is_locked():
                return
            try:
                engine.storage.update_settings(
                    {
                        "widget_x": self.card_x,
                        "widget_y": self.card_y,
                        "widget_scale": self.scale,
                        "widget_width": self.card_w,
                        "widget_height": self.card_h,
                    }
                )
            except Exception:
                pass

        def _on_button_press(self, _widget: Any, event: Any) -> bool:
            if not self._in_card(event.x, event.y) and not self._in_resize_zone(event.x, event.y):
                return False
            if event.button == 3:
                self._show_context_menu(event)
                return True
            if event.button != 1:
                return False

            self._press_root_x = event.x_root
            self._press_root_y = event.y_root
            self._press_local_x = event.x
            self._press_local_y = event.y
            self._start_card_x = self.card_x
            self._start_card_y = self.card_y
            self._start_scale = self.scale
            self._moved = False

            if self._in_resize_zone(event.x, event.y):
                self._resizing = True
                self._moved = True
            elif not self.locked:
                self._dragging = True
            return True

        def _on_motion(self, _widget: Any, event: Any) -> bool:
            if self._resizing:
                dx = event.x_root - self._press_root_x
                dy = event.y_root - self._press_root_y
                scale_x = (WIDGET_BASE_WIDTH * self._start_scale + dx) / float(WIDGET_BASE_WIDTH)
                scale_y = (WIDGET_BASE_HEIGHT * self._start_scale + dy) / float(WIDGET_BASE_HEIGHT)
                self.scale = round(max(0.65, min(2.2, (scale_x + scale_y) * 0.5)), 3)
                self.card_w = int(round(WIDGET_BASE_WIDTH * self.scale))
                self.card_h = int(round(WIDGET_BASE_HEIGHT * self.scale))
                self._sync_window_geometry()
                self.canvas.queue_draw()
                return True

            if self._dragging:
                dx = event.x_root - self._press_root_x
                dy = event.y_root - self._press_root_y
                if math.hypot(dx, dy) > 16.0:
                    self._moved = True
                if self._moved:
                    sw, sh = self._screen_dimensions()
                    self.card_x = max(0, min(max(80, sw - 80), int(round(self._start_card_x + dx))))
                    self.card_y = max(0, min(max(80, sh - 80), int(round(self._start_card_y + dy))))
                    wx, wy = self._window_pos()
                    self.move(wx, wy)
                    gdk_win = self.get_window()
                    if gdk_win:
                        try:
                            gdk_win.move(wx, wy)
                        except Exception:
                            pass
                    self._set_cursor("grabbing")
                return True

            if self._in_resize_zone(event.x, event.y):
                self._set_cursor("se-resize")
            elif self._in_card(event.x, event.y):
                self._set_cursor("pointer")
            else:
                self._set_cursor(None)
            return False

        def _on_button_release(self, _widget: Any, event: Any) -> bool:
            if event.button != 1:
                return False

            was_dragging = self._dragging
            was_resizing = self._resizing
            moved = self._moved
            self._dragging = False
            self._resizing = False
            self._set_cursor("pointer")

            if was_resizing or (was_dragging and moved):
                self._rebuild_glass()
                self._persist_geometry()
                return True

            if not moved:
                if not self._state.get("locked"):
                    hit_day = self._hit_day_index(event.x, event.y)
                    if hit_day is not None:
                        self._ignore_monitor_until = time.monotonic() + 1.2
                        self._state = engine.select_day(hit_day)
                        self.canvas.queue_draw()
                        return True

                if self._in_card(event.x, event.y):
                    self._launch_weather_app()
            return True

        def _on_scroll(self, _widget: Any, event: Any) -> bool:
            if self.locked or not (event.state & Gdk.ModifierType.CONTROL_MASK):
                return False
            step = 0.0
            if event.direction == Gdk.ScrollDirection.UP:
                step = 0.06
            elif event.direction == Gdk.ScrollDirection.DOWN:
                step = -0.06
            if step != 0.0:
                self._apply_scale(self.scale + step)
                return True
            return False

        def _apply_scale(self, next_scale: float) -> None:
            self.scale = round(max(0.65, min(2.2, next_scale)), 3)
            self.card_w = int(round(WIDGET_BASE_WIDTH * self.scale))
            self.card_h = int(round(WIDGET_BASE_HEIGHT * self.scale))
            self._sync_window_geometry()
            self._rebuild_glass()
            self._persist_geometry()

        def _launch_weather_app(self) -> None:
            local_bin = Path.home() / ".local" / "bin" / "vento"
            cmd = str(local_bin) if local_bin.is_file() else (shutil.which("vento") or "")
            env = dict(os.environ)
            env.pop("GDK_BACKEND", None)

            uid = os.getuid()
            runtime_dir = env.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}"
            if Path(runtime_dir).is_dir():
                env["XDG_RUNTIME_DIR"] = runtime_dir
                if "DBUS_SESSION_BUS_ADDRESS" not in env and (Path(runtime_dir) / "bus").exists():
                    env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={runtime_dir}/bus"
                if "WAYLAND_DISPLAY" not in env:
                    for wl_name in ("wayland-0", "wayland-1"):
                        if (Path(runtime_dir) / wl_name).exists():
                            env["WAYLAND_DISPLAY"] = wl_name
                            break
            if "DISPLAY" not in env and Path("/tmp/.X11-unix/X0").exists():
                env["DISPLAY"] = ":0"
            env.setdefault("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))

            argv = [cmd, "--focus"] if cmd else [sys.executable, "-m", "vento.app", "--focus"]
            subprocess.Popen(
                argv,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                start_new_session=True,
                shell=False,
            )

        def _show_context_menu(self, event: Any) -> None:
            menu = Gtk.Menu()

            item_open = Gtk.MenuItem(label="Unlock / Open Vento" if self._state.get("locked") else "Open Vento App")
            item_open.connect("activate", lambda *_: self._launch_weather_app())
            menu.append(item_open)

            menu.append(Gtk.SeparatorMenuItem())

            if not engine.storage.is_locked():
                favs = engine.storage.list_favourites()
                if favs:
                    city_sub = Gtk.Menu()
                    city_item = Gtk.MenuItem(label="Widget Location")
                    city_item.set_submenu(city_sub)
                    for f in favs:
                        prefix = "● " if f["is_widget_target"] else "   "
                        mi = Gtk.MenuItem(label=f"{prefix}{f['name']}")
                        lkey = f["location_key"]
                        mi.connect("activate", lambda _w, k=lkey: self._switch_widget_city(k))
                        city_sub.append(mi)
                    menu.append(city_item)

            scale_sub = Gtk.Menu()
            scale_item = Gtk.MenuItem(label="Uniform Scale (0.65× – 2.2×)")
            scale_item.set_submenu(scale_sub)
            for lbl, sc in (
                ("Compact · 0.75× (338 × 150)", 0.75),
                ("Default · 1.00× (450 × 200)", 1.00),
                ("Medium · 1.25× (562 × 250)", 1.25),
                ("Large · 1.50× (675 × 300)", 1.50),
                ("Ultrawide · 1.85× (832 × 370)", 1.85),
            ):
                smi = Gtk.MenuItem(label=lbl)
                smi.connect("activate", lambda _w, s=sc: self._apply_scale(s))
                scale_sub.append(smi)
            menu.append(scale_item)

            lock_lbl = "Unlock Free Drag & Scaling" if self.locked else "Lock Position & Scale"
            item_lock = Gtk.MenuItem(label=lock_lbl)
            item_lock.connect("activate", lambda *_: self._toggle_lock())
            menu.append(item_lock)

            if not engine.storage.is_locked():
                item_ref = Gtk.MenuItem(label="Refresh Weather Now")
                item_ref.connect("activate", lambda *_: self._refresh_weather_async())
                menu.append(item_ref)

            menu.show_all()
            menu.popup_at_pointer(event)

        def _switch_widget_city(self, location_key: str) -> None:
            if engine.storage.is_locked():
                return
            self._ignore_monitor_until = time.monotonic() + 1.5
            engine.storage.set_widget_target(location_key)
            engine.storage.update_settings({"active_location_key": location_key, "selected_day_index": 0})
            self._state = engine.get_dashboard_state(force_refresh=True, write_snapshot=True)
            self.canvas.queue_draw()

        def _toggle_lock(self) -> None:
            self.locked = not self.locked
            if not engine.storage.is_locked():
                try:
                    engine.storage.update_settings({"widget_locked": self.locked})
                except Exception:
                    pass
            self.canvas.queue_draw()

        def _make_layout(
            self,
            cr: Any,
            text: str,
            px_size: float,
            weight: int = 500,
            letter_spacing_px: float = 0.0,
            tabular_nums: bool = True,
            max_width_px: float | None = None,
            ellipsize: bool = False,
        ) -> tuple[Any, Any, Any]:
            layout = PangoCairo.create_layout(cr)
            desc = Pango.FontDescription()
            desc.set_family("Inter, Adwaita Sans, Cantarell, Sans")
            desc.set_absolute_size(float(max(6.0, px_size) * Pango.SCALE))
            if weight <= 350:
                p_weight = Pango.Weight.LIGHT
            elif weight <= 450:
                p_weight = Pango.Weight.NORMAL
            elif weight <= 550:
                p_weight = Pango.Weight.MEDIUM
            elif weight <= 650:
                p_weight = Pango.Weight.SEMIBOLD
            else:
                p_weight = Pango.Weight.BOLD
            desc.set_weight(p_weight)
            layout.set_font_description(desc)

            if max_width_px is not None and max_width_px > 0:
                layout.set_width(int(max_width_px * Pango.SCALE))
                if ellipsize:
                    layout.set_ellipsize(Pango.EllipsizeMode.END)

            attrs = Pango.AttrList()
            if tabular_nums and hasattr(Pango, "attr_font_features_new"):
                attrs.insert(Pango.attr_font_features_new("tnum=1"))
            if letter_spacing_px > 0 and hasattr(Pango, "attr_letter_spacing_new"):
                attrs.insert(Pango.attr_letter_spacing_new(int(round(letter_spacing_px * Pango.SCALE))))
            layout.set_attributes(attrs)
            layout.set_text(text, -1)
            ink, logical = layout.get_pixel_extents()
            return layout, ink, logical

        def _draw_layout(
            self,
            cr: Any,
            layout: Any,
            x: float,
            y: float,
            rgba: tuple[float, float, float, float],
            shadow: bool = True,
        ) -> None:
            if shadow:
                cr.save()
                cr.set_source_rgba(0.0, 0.0, 0.0, 0.28)
                cr.move_to(x, y + max(0.8, 1.1 * self.scale))
                PangoCairo.show_layout(cr, layout)
                cr.restore()

            cr.save()
            cr.set_source_rgba(*rgba)
            cr.move_to(x, y)
            PangoCairo.show_layout(cr, layout)
            cr.restore()

        def _on_draw(self, _widget: Any, cr: Any) -> bool:
            s = self.scale
            ox = float(SHADOW_PAD)
            oy = float(SHADOW_PAD)
            W = float(self.card_w)
            H = float(self.card_h)

            cr.save()
            cr.set_operator(cairo.OPERATOR_SOURCE)
            cr.set_source_rgba(0, 0, 0, 0)
            cr.paint()
            cr.restore()

            if self._glass_surface is not None and not self._resizing:
                cr.set_source_surface(self._glass_surface, 0.0, 0.0)
                cr.paint()
            else:
                rounded_rect_path(cr, ox, oy, W, H, 24.0 * s)
                cr.set_source_rgba(14.0 / 255.0, 18.0 / 255.0, 24.0 / 255.0, 0.58)
                cr.fill_preserve()
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.45)
                cr.set_line_width(1.0)
                cr.stroke()

            pad_v = 18.0 * s
            pad_h = 24.0 * s
            left_x = ox + pad_h
            right_edge_x = ox + W - pad_h

            # Handle Passphrase-Locked Vault State cleanly
            if self._state.get("locked"):
                self._day_hitboxes.clear()
                _draw_lock_icon(cr, right_edge_x - 32.0 * s, oy + pad_v + 4.0 * s, 28.0 * s, s)
                title_layout, _, title_log = self._make_layout(cr, "Vento · Locked", 20.0 * s, weight=600, tabular_nums=False)
                self._draw_layout(cr, title_layout, left_x, oy + H * 0.34, (1.0, 1.0, 1.0, 0.98))
                sub_layout, _, _ = self._make_layout(cr, "Click to unlock", 13.5 * s, weight=500, tabular_nums=False)
                self._draw_layout(cr, sub_layout, left_x, oy + H * 0.34 + title_log.height + 8.0 * s, (1.0, 1.0, 1.0, 0.78))
                return False

            # Resolve Unified State for Selected Day (`0..6`)
            loc_name = str(self._state.get("location", {}).get("name") or "Vento")
            cur = self._state.get("current", {})
            daily = self._state.get("daily", [])
            sel_idx = int(self._state.get("selectedDayIndex") or 0)
            sel_day = daily[sel_idx] if (0 <= sel_idx < len(daily)) else None

            unit_glyph = str(cur.get("unit") or "C")
            if sel_idx == 0 or not sel_day:
                disp_date = str(cur.get("formattedDate") or "Monday 30, Nov 2026")
                disp_temp = int(cur.get("temp", 20))
                disp_feels = int(cur.get("feelsLike", 18))
                disp_high = int(cur.get("high", 22))
                disp_low = int(cur.get("low", 14))
                disp_icon = str(cur.get("icon") or "sun")
                active_day_short = str(daily[0].get("dayShort") if daily else "MON")
            else:
                disp_date = str(sel_day.get("formattedDate") or cur.get("formattedDate") or "")
                disp_temp = int(sel_day.get("temp", 20))
                disp_feels = int(sel_day.get("feelsLike", 19))
                disp_high = int(sel_day.get("high", 22))
                disp_low = int(sel_day.get("low", 14))
                disp_icon = str(sel_day.get("icon") or "sun")
                active_day_short = str(sel_day.get("dayShort") or "MON")

            # Compute right column width first so date can ellipsize cleanly without colliding
            pill_gap = 8.0 * s
            hi_layout, _, hi_log = self._make_layout(cr, f"↑ {disp_high}°", 12.5 * s, weight=600)
            lo_layout, _, lo_log = self._make_layout(cr, f"↓ {disp_low}°", 12.5 * s, weight=600)
            pill_pad_x = 11.0 * s
            pill_h = 26.0 * s
            hi_w = max(58.0 * s, hi_log.width + 2.0 * pill_pad_x)
            lo_w = max(58.0 * s, lo_log.width + 2.0 * pill_pad_x)
            right_col_w = hi_w + pill_gap + lo_w
            right_col_x = right_edge_x - right_col_w
            left_col_max_w = max(90.0 * s, right_col_x - left_x - 10.0 * s)

            # -----------------------------------------------------------------
            # UPPER GRID — LEFT COLUMN:
            # 1) City Name Priority Header (13.5px semibold, never truncated)
            # 2) Date (11.5px medium, ellipsized cleanly if narrow)
            # 3) Hero Temp (60px bold) + Unit (38px light) on baseline
            # -----------------------------------------------------------------
            pin_size = 12.0 * s
            _draw_pin_glyph(cr, left_x, oy + pad_v + 2.0 * s, pin_size)
            city_layout, _, city_log = self._make_layout(
                cr,
                loc_name,
                13.5 * s,
                weight=600,
                tabular_nums=False,
            )
            self._draw_layout(cr, city_layout, left_x + pin_size + 5.0 * s, oy + pad_v, (1.0, 1.0, 1.0, 0.98))

            date_y = oy + pad_v + city_log.height + 2.0 * s
            date_layout, _, date_log = self._make_layout(
                cr,
                disp_date,
                11.5 * s,
                weight=500,
                tabular_nums=False,
                max_width_px=left_col_max_w,
                ellipsize=True,
            )
            self._draw_layout(cr, date_layout, left_x, date_y, (1.0, 1.0, 1.0, 0.84))

            temp_layout, _, temp_log = self._make_layout(cr, f"{disp_temp}°", 60.0 * s, weight=700)
            unit_layout, _, unit_log = self._make_layout(cr, unit_glyph, 38.0 * s, weight=300, tabular_nums=False)

            temp_y = date_y + date_log.height + 4.0 * s
            self._draw_layout(cr, temp_layout, left_x - 2.0 * s, temp_y, (1.0, 1.0, 1.0, 1.0))

            temp_baseline = temp_layout.get_baseline() / float(Pango.SCALE)
            unit_baseline = unit_layout.get_baseline() / float(Pango.SCALE)
            unit_x = left_x + temp_log.width - 4.0 * s
            unit_y = temp_y + (temp_baseline - unit_baseline)
            self._draw_layout(cr, unit_layout, unit_x, unit_y, (1.0, 1.0, 1.0, 0.92))

            # -----------------------------------------------------------------
            # UPPER GRID — RIGHT COLUMN: 28px Icon, Feels Like, High/Low Pills
            # -----------------------------------------------------------------
            icon_size = 28.0 * s
            icon_y = oy + pad_v - 1.0 * s
            _draw_minimalist_icon(cr, disp_icon, right_col_x, icon_y, icon_size, s)

            feels_y = icon_y + icon_size + 7.0 * s
            feels_layout, _, feels_log = self._make_layout(cr, f"Feels like {disp_feels}°", 13.0 * s, weight=500)
            self._draw_layout(cr, feels_layout, right_col_x, feels_y, (1.0, 1.0, 1.0, 0.95))

            pills_y = feels_y + feels_log.height + 7.0 * s
            for px, pw, p_layout, p_log in (
                (right_col_x, hi_w, hi_layout, hi_log),
                (right_col_x + hi_w + pill_gap, lo_w, lo_layout, lo_log),
            ):
                cr.save()
                rounded_rect_path(cr, px, pills_y, pw, pill_h, 10.0 * s)
                cr.set_source_rgba(0.0, 0.0, 0.0, 0.30)
                cr.fill_preserve()
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.14)
                cr.set_line_width(1.0)
                cr.stroke()
                cr.restore()

                tx = px + (pw - p_log.width) * 0.5
                ty = pills_y + (pill_h - p_log.height) * 0.5
                self._draw_layout(cr, p_layout, tx, ty, (1.0, 1.0, 1.0, 0.97))

            # -----------------------------------------------------------------
            # BOTTOM STRIP — 7-DAY INTERACTIVE SELECTOR
            # -----------------------------------------------------------------
            day_short_to_idx: dict[str, int] = {}
            for d_entry in daily:
                ds = str(d_entry.get("dayShort") or "")
                if ds and ds not in day_short_to_idx:
                    day_short_to_idx[ds] = int(d_entry.get("index", 0))

            strip_h = 26.0 * s
            strip_y = oy + H - pad_v - strip_h + 2.0 * s
            inner_w = W - 2.0 * pad_h
            slot_w = inner_w / 7.0

            self._day_hitboxes.clear()
            for i, d_lbl in enumerate(CANONICAL_DAYS):
                slot_x = left_x + i * slot_w
                cx_slot = slot_x + slot_w * 0.5
                mapped_idx = day_short_to_idx.get(d_lbl, i % max(1, len(daily)))
                is_active = d_lbl == active_day_short

                pill_w = min(slot_w * 0.92, 52.0 * s)
                pill_x = cx_slot - pill_w * 0.5
                self._day_hitboxes.append((mapped_idx, pill_x, strip_y - 3.0 * s, pill_x + pill_w, strip_y + strip_h + 3.0 * s))

                if is_active:
                    cr.save()
                    rounded_rect_path(cr, pill_x, strip_y, pill_w, strip_h, 10.0 * s)
                    cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
                    cr.fill()
                    cr.restore()

                d_layout, _, d_log = self._make_layout(
                    cr,
                    d_lbl,
                    12.0 * s,
                    weight=700 if is_active else 600,
                    letter_spacing_px=0.72 * s,
                    tabular_nums=False,
                )
                d_tx = cx_slot - d_log.width * 0.5
                d_ty = strip_y + (strip_h - d_log.height) * 0.5
                if is_active:
                    self._draw_layout(
                        cr,
                        d_layout,
                        d_tx,
                        d_ty,
                        (20.0 / 255.0, 23.0 / 255.0, 28.0 / 255.0, 1.0),
                        shadow=False,
                    )
                else:
                    self._draw_layout(cr, d_layout, d_tx, d_ty, (1.0, 1.0, 1.0, 0.90), shadow=True)

            if self._hovered and not self.locked:
                cr.save()
                cr.set_source_rgba(1.0, 1.0, 1.0, 0.52)
                cr.set_line_width(1.8)
                cr.set_line_cap(1)
                r_arc = 16.0 * s
                cr.arc(ox + W - r_arc - 4.0, oy + H - r_arc - 4.0, r_arc, 0.10 * math.pi, 0.40 * math.pi)
                cr.stroke()
                cr.restore()

            return False

    GLib.set_prgname("vento-widget")
    win = VentoLiquidDesktopWidget()
    win.connect("destroy", Gtk.main_quit)
    Gtk.main()
    return 0


if __name__ == "__main__":
    sys.exit(run_desktop_widget())
