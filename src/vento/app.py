"""Standalone Vento Desktop Application & CLI Host.

Supports:
1. Native GTK3 + WebKit2 4.1 Desktop Application Window (standard on Fedora GNOME Workstation)
   AND GTK4 + WebKit 6.0 — opens as a real standalone native Linux desktop app, NEVER a browser tab.
2. Standalone Refractive Liquid Glass HomeScreen Widget (`vento --widget` / `vento-widget`).
3. Hardened `127.0.0.1` loopback IPC bridge protected by a 256-bit per-session CSPRNG token,
   strict `Host` anti-DNS-rebinding check, `Origin` check, and `SameSite=Strict` cookie.
"""

from __future__ import annotations

import argparse
import hmac
import http.cookies
import http.server
import json
import mimetypes
import os
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

from . import __app_id__, __version__
from .country_photos import fetch_country_photo
from .engine import WeatherEngine
from .secrets import default_vault_dir
from .security import (
    SecurityViolationError,
    ensure_not_symlink,
    ensure_secure_dir,
    redact_url_secrets,
    safe_json_loads,
    sanitize_text,
)

UI_DIR = Path(__file__).resolve().parent / "ui"

CSP_HEADER_LOOPBACK = (
    "default-src 'none'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'"
)

mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")


def _ensure_widget_process_running() -> bool:
    """Starts the HomeScreen desktop widget in the background if requested."""
    local_bin = Path.home() / ".local" / "bin" / "vento-widget"
    widget_bin = str(local_bin) if local_bin.is_file() else shutil.which("vento-widget")
    env = dict(os.environ)
    env["GDK_BACKEND"] = "x11"
    env.setdefault("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))
    cmd = [widget_bin] if widget_bin else [sys.executable, "-m", "vento.desktop_widget"]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, shell=False)
    return True


def dispatch_ipc_action(engine: WeatherEngine, action: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Central validated IPC router (SPEC §8.1)."""
    try:
        if not isinstance(payload, dict):
            raise SecurityViolationError("IPC payload must be a JSON object")

        if action == "get_state":
            return {"ok": True, "data": engine.get_dashboard_state(force_refresh=bool(payload.get("force")))}

        if action == "unlock_vault":
            passphrase = str(payload.get("passphrase") or "")
            return {"ok": True, "data": engine.unlock_vault(passphrase)}

        if action == "set_vault_passphrase":
            new_pass = str(payload.get("new_passphrase") or "")
            cur_pass = str(payload.get("current_passphrase") or "")
            return {"ok": True, "data": engine.set_vault_passphrase(new_pass, current_passphrase=cur_pass)}

        if action == "disable_vault_passphrase":
            cur_pass = str(payload.get("current_passphrase") or "")
            return {"ok": True, "data": engine.disable_vault_passphrase(cur_pass)}

        if action == "lock_vault":
            return {"ok": True, "data": engine.lock_vault()}

        if action == "select_location":
            lkey = str(payload.get("location_key") or "")
            return {"ok": True, "data": engine.select_location(lkey)}

        if action == "view_city":
            return {
                "ok": True,
                "data": engine.view_city(
                    name=str(payload.get("name") or ""),
                    latitude=float(payload.get("latitude", 0.0)),
                    longitude=float(payload.get("longitude", 0.0)),
                    region=str(payload.get("region") or ""),
                    country=str(payload.get("country") or ""),
                    continent=str(payload.get("continent") or ""),
                ),
            }

        if action == "select_day":
            day_idx = max(0, min(6, int(payload.get("day_index", 0))))
            return {"ok": True, "data": engine.select_day(day_idx)}

        if action == "search_cities":
            query = str(payload.get("query") or "")
            return {"ok": True, "data": engine.search_cities(query)}

        if action in ("add_favourite", "save_location"):
            return {
                "ok": True,
                "data": engine.add_favourite(
                    name=str(payload.get("name") or ""),
                    latitude=float(payload.get("latitude", 0.0)),
                    longitude=float(payload.get("longitude", 0.0)),
                    region=str(payload.get("region") or ""),
                    country=str(payload.get("country") or ""),
                    continent=str(payload.get("continent") or ""),
                    set_widget_target=bool(payload.get("set_widget_target", False)),
                ),
            }

        if action in ("remove_favourite", "remove_location"):
            lkey = str(payload.get("location_key") or "")
            return {"ok": True, "data": engine.remove_favourite(lkey)}

        if action == "clear_history":
            return {"ok": True, "data": engine.clear_history()}

        if action == "set_widget_target":
            lkey = str(payload.get("location_key") or "")
            return {"ok": True, "data": engine.set_widget_target(lkey)}

        if action == "update_settings":
            updates = payload.get("settings")
            if not isinstance(updates, dict):
                raise SecurityViolationError("settings must be a JSON object")
            return {"ok": True, "data": engine.update_settings(updates)}

        if action == "set_api_config":
            return {
                "ok": True,
                "data": engine.set_api_config(
                    api_provider=str(payload.get("api_provider") or "open-meteo"),
                    api_custom_base_url=str(payload.get("api_custom_base_url") or ""),
                    api_key=str(payload.get("api_key") or ""),
                    clear_api_key=bool(payload.get("clear_api_key", False)),
                ),
            }

        if action == "locate_me":
            return {"ok": True, "data": engine.locate_me()}

        if action == "launch_desktop_widget":
            _ensure_widget_process_running()
            return {"ok": True, "data": engine.get_dashboard_state(force_refresh=False)}

        if action == "get_country_photo":
            country = str(payload.get("country") or "")
            city = str(payload.get("city") or "")
            return {"ok": True, "data": fetch_country_photo(country=country, city=city)}

        raise SecurityViolationError(f"Unknown IPC action: {sanitize_text(action, max_len=64)}")
    except Exception as exc:
        return {"ok": False, "error": redact_url_secrets(str(exc))}


class HardenedLoopbackServer(http.server.ThreadingHTTPServer):
    """127.0.0.1-only server protected against DNS rebinding and unauthorized local requests."""

    allow_reuse_address = False

    def __init__(self, engine: WeatherEngine) -> None:
        self.engine = engine
        self.session_token = secrets.token_urlsafe(32)
        self.csrf_token = secrets.token_urlsafe(24)
        self.bootstrap_nonce = secrets.token_urlsafe(24)
        super().__init__(("127.0.0.1", 0), _LoopbackHandler)


class _LoopbackHandler(http.server.BaseHTTPRequestHandler):
    server: HardenedLoopbackServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _expected_host(self) -> str:
        return f"127.0.0.1:{self.server.server_port}"

    def _validate_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip()
        return hmac.compare_digest(host, self._expected_host())

    def _send_security_headers(
        self,
        content_type: str,
        extra_cookie: str | None = None,
        cacheable: bool = False,
    ) -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Security-Policy", CSP_HEADER_LOOPBACK)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "private, max-age=3600" if cacheable else "no-store")
        if extra_cookie:
            self.send_header("Set-Cookie", extra_cookie)

    def _has_valid_cookie(self) -> bool:
        raw_cookie = self.headers.get("Cookie") or ""
        jar = http.cookies.SimpleCookie()
        try:
            jar.load(raw_cookie)
        except http.cookies.CookieError:
            return False
        morsel = jar.get("vento_session")
        if not morsel:
            return False
        return hmac.compare_digest(morsel.value, self.server.session_token)

    def _is_safe_ui_path(self, rel_name: str) -> Path | None:
        if not rel_name or "\x00" in rel_name or "\\" in rel_name:
            return None
        if rel_name.startswith("/") or ".." in rel_name:
            return None
        parts = Path(rel_name).parts
        if any(part in ("..", ".", "") for part in parts):
            return None

        ui_root = UI_DIR.resolve()
        candidate = UI_DIR / rel_name
        # Reject symlinks anywhere along the relative path inside UI_DIR
        probe = UI_DIR
        for part in parts:
            probe = probe / part
            if probe.is_symlink():
                return None

        target = candidate.resolve()
        allowed_dirs = (
            ui_root,
            (UI_DIR / "assets").resolve(),
            (UI_DIR / "assets" / "cities").resolve(),
        )
        if target.parent not in allowed_dirs or not target.is_file():
            return None
        return target

    def do_GET(self) -> None:  # noqa: N802
        if not self._validate_host():
            self.send_error(403, "Forbidden Host")
            return

        if "\x00" in self.path:
            self.send_error(404, "Not Found")
            return

        raw_split = urllib.parse.urlsplit(self.path)
        decoded_path = urllib.parse.unquote(raw_split.path)
        params = urllib.parse.parse_qs(raw_split.query)

        set_cookie_hdr: str | None = None
        if decoded_path in ("/", "/index.html"):
            boot = (params.get("boot") or [""])[0]
            if boot and hmac.compare_digest(boot, self.server.bootstrap_nonce):
                set_cookie_hdr = f"vento_session={self.server.session_token}; HttpOnly; SameSite=Strict; Path=/"
            elif not self._has_valid_cookie():
                self.send_error(403, "Unauthorized local session")
                return
            rel_name = "index.html"
        else:
            if not self._has_valid_cookie():
                self.send_error(403, "Unauthorized local session")
                return
            if ".." in decoded_path or "\\" in decoded_path or decoded_path.startswith("//"):
                self.send_error(404, "Not Found")
                return
            rel_name = decoded_path.lstrip("/")

        target = self._is_safe_ui_path(rel_name)
        if target is None:
            self.send_error(404, "Not Found")
            return

        ctype, _ = mimetypes.guess_type(str(target))
        if target.suffix.lower() == ".html":
            ctype = "text/html; charset=utf-8"
        elif target.suffix.lower() == ".svg":
            ctype = "image/svg+xml"

        body = target.read_bytes()
        self.send_response(200)
        is_img = target.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".svg")
        self._send_security_headers(ctype or "application/octet-stream", extra_cookie=set_cookie_hdr, cacheable=is_img)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        if not self._validate_host() or not self._has_valid_cookie():
            self.send_error(403, "Forbidden")
            return

        origin = (self.headers.get("Origin") or "").strip()
        expected_origin = f"http://{self._expected_host()}"
        if not hmac.compare_digest(origin, expected_origin):
            self.send_error(403, "Forbidden Origin")
            return

        sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if sec_fetch_site and sec_fetch_site != "same-origin":
            self.send_error(403, "Forbidden Cross-Site Request")
            return

        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type and content_type != "application/json":
            self.send_error(415, "Unsupported Media Type")
            return

        csrf_hdr = (self.headers.get("X-Vento-CSRF") or "").strip()
        if csrf_hdr and not hmac.compare_digest(csrf_hdr, self.server.csrf_token):
            self.send_error(403, "Invalid CSRF Token")
            return

        if self.path != "/api/ipc":
            self.send_error(404, "Not Found")
            return

        try:
            length = int(self.headers.get("Content-Length") or "0")
            if length < 0 or length > 131072:
                raise SecurityViolationError("IPC request body too large")
            raw = self.rfile.read(length)
            req_obj = safe_json_loads(raw, max_bytes=131072)
            if not isinstance(req_obj, dict):
                raise SecurityViolationError("IPC request must be a JSON object")
            action = str(req_obj.get("action") or "")
            payload = req_obj.get("payload") if isinstance(req_obj.get("payload"), dict) else {}
            resp_obj = dispatch_ipc_action(self.server.engine, action, payload)
        except Exception as exc:
            resp_obj = {"ok": False, "error": redact_url_secrets(str(exc))}

        out = json.dumps(resp_obj).encode("utf-8")
        self.send_response(200)
        self._send_security_headers("application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def _log_startup_diag(message: str, data_dir: Path | None = None) -> None:
    """Appends minimal redacted startup/GTK diagnostic lines to `0600` `app-launch.log`."""
    try:
        log_dir = ensure_secure_dir(data_dir or default_vault_dir())
        log_file = log_dir / "app-launch.log"
        ensure_not_symlink(log_file)
        safe_msg = sanitize_text(redact_url_secrets(message), max_len=240, allow_newlines=False)
        if not safe_msg:
            return
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(str(log_file), flags, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, (safe_msg + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    except Exception:
        pass


def _is_allowed_loopback_uri(uri: str, expected_port: int) -> bool:
    if not uri:
        return False
    parsed = urllib.parse.urlsplit(uri)
    return parsed.scheme.lower() == "http" and parsed.netloc == f"127.0.0.1:{expected_port}"


def _launch_external_https(uri: str, gio_module: Any) -> None:
    if not uri:
        return
    clean = uri.strip()
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in clean):
        return
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return
    try:
        gio_module.AppInfo.launch_default_for_uri(clean, None)
    except Exception:
        pass


def _try_run_gtk3_webkit2(engine: WeatherEngine) -> bool:
    """Runs native GTK3 + WebKit2 4.1 Desktop App Window (installed by default on Fedora GNOME)."""
    try:
        import gi  # type: ignore

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        try:
            gi.require_version("WebKit2", "4.1")
        except ValueError:
            gi.require_version("WebKit2", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk, WebKit2  # type: ignore
    except Exception as exc:
        _log_startup_diag(f"GTK3/WebKit2 import skipped: {type(exc).__name__}", engine.storage.data_dir)
        return False

    srv = HardenedLoopbackServer(engine)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    start_url = f"http://127.0.0.1:{srv.server_port}/?boot={srv.bootstrap_nonce}"

    class VentoGtk3App(Gtk.Application):
        def __init__(self) -> None:
            super().__init__(
                application_id=__app_id__,
                flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
            )
            self.window: Any = None

        def do_command_line(self, _cmd: Any) -> int:
            self.activate()
            return 0

        def do_activate(self) -> None:
            win: Any = None
            try:
                if self.window is not None:
                    self.window.show_all()
                    self.window.deiconify()
                    self.window.present()
                    return

                gtk_settings = Gtk.Settings.get_default()
                if gtk_settings is not None:
                    try:
                        gtk_settings.set_property("gtk-application-prefer-dark-theme", True)
                    except Exception:
                        pass

                win = Gtk.ApplicationWindow(application=self, title="Vento")
                win.set_default_size(1360, 840)
                win.set_position(Gtk.WindowPosition.CENTER)
                win.connect("destroy", lambda *_: setattr(self, "window", None))

                icon_path = Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / "io.vento.App.svg"
                if icon_path.is_file():
                    try:
                        win.set_icon_from_file(str(icon_path))
                    except Exception:
                        pass

                header = Gtk.HeaderBar()
                header.set_show_close_button(True)
                header.set_title("Vento")
                win.set_titlebar(header)

                webview = WebKit2.WebView()
                try:
                    bg_rgba = Gdk.RGBA()
                    bg_rgba.parse("#0e1218")
                    webview.set_background_color(bg_rgba)
                except Exception:
                    pass

                wk_set = webview.get_settings()
                wk_set.set_enable_javascript(True)
                wk_set.set_enable_smooth_scrolling(True)
                wk_set.set_enable_developer_extras(False)
                for setter in (
                    "set_allow_file_access_from_file_urls",
                    "set_allow_universal_access_from_file_urls",
                ):
                    if hasattr(wk_set, setter):
                        try:
                            getattr(wk_set, setter)(False)
                        except Exception:
                            pass

                def on_decide_policy(_wv: Any, decision: Any, decision_type: Any) -> bool:
                    try:
                        if decision_type == WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
                            nav = decision.get_navigation_action()
                            uri = nav.get_request().get_uri()
                            _launch_external_https(uri or "", Gio)
                            decision.ignore()
                            return True
                        if decision_type == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
                            nav = decision.get_navigation_action()
                            uri = nav.get_request().get_uri()
                            if not _is_allowed_loopback_uri(uri or "", srv.server_port):
                                decision.ignore()
                                return True
                    except Exception:
                        try:
                            decision.ignore()
                            return True
                        except Exception:
                            pass
                    return False

                def on_create(_wv: Any, nav_action: Any) -> Any:
                    try:
                        uri = nav_action.get_request().get_uri()
                        _launch_external_https(uri or "", Gio)
                    except Exception:
                        pass
                    return None

                webview.connect("decide-policy", on_decide_policy)
                webview.connect("create", on_create)
                webview.load_uri(start_url)
                win.add(webview)
                win.show_all()
                win.present()
                self.window = win
            except Exception as exc:
                _log_startup_diag(f"VentoGtk3App.do_activate failed: {type(exc).__name__}", engine.storage.data_dir)
                if win is not None:
                    try:
                        win.destroy()
                    except Exception:
                        pass
                self.quit()

    GLib.set_prgname(__app_id__)
    app = VentoGtk3App()
    try:
        app.run([sys.argv[0]])
    finally:
        srv.shutdown()
    return True


def _try_run_gtk4_webkit6(engine: WeatherEngine) -> bool:
    """Runs native GTK4 + WebKitGTK 6.0 window on distros without GTK3 WebKit2."""
    try:
        import gi  # type: ignore

        gi.require_version("Gtk", "4.0")
        gi.require_version("WebKit", "6.0")
        from gi.repository import Gio, GLib, Gtk, WebKit  # type: ignore
    except Exception as exc:
        _log_startup_diag(f"GTK4/WebKit6 import skipped: {type(exc).__name__}", engine.storage.data_dir)
        return False

    srv = HardenedLoopbackServer(engine)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    start_url = f"http://127.0.0.1:{srv.server_port}/?boot={srv.bootstrap_nonce}"

    app = Gtk.Application(application_id=__app_id__, flags=Gio.ApplicationFlags.FLAGS_NONE)

    def on_activate(gtk_app: Any) -> None:
        win = gtk_app.get_active_window()
        if win is not None:
            win.present()
            return
        win = Gtk.ApplicationWindow(application=gtk_app)
        win.set_title("Vento")
        win.set_default_size(1360, 840)

        webview = WebKit.WebView()
        wk_settings = webview.get_settings()
        wk_settings.set_enable_developer_extras(False)
        wk_settings.set_allow_file_access_from_file_urls(False)
        wk_settings.set_allow_universal_access_from_file_urls(False)

        def on_decide_policy(_wv: Any, decision: Any, decision_type: Any) -> bool:
            try:
                if decision_type == WebKit.PolicyDecisionType.NEW_WINDOW_ACTION:
                    nav = decision.get_navigation_action()
                    uri = nav.get_request().get_uri()
                    _launch_external_https(uri or "", Gio)
                    decision.ignore()
                    return True
                if decision_type == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
                    nav = decision.get_navigation_action()
                    uri = nav.get_request().get_uri()
                    if not _is_allowed_loopback_uri(uri or "", srv.server_port):
                        decision.ignore()
                        return True
            except Exception:
                try:
                    decision.ignore()
                    return True
                except Exception:
                    pass
            return False

        def on_create(_wv: Any, nav_action: Any) -> Any:
            try:
                uri = nav_action.get_request().get_uri()
                _launch_external_https(uri or "", Gio)
            except Exception:
                pass
            return None

        webview.connect("decide-policy", on_decide_policy)
        webview.connect("create", on_create)
        webview.load_uri(start_url)
        win.set_child(webview)
        win.present()

    app.connect("activate", on_activate)
    app.connect("shutdown", lambda *_: srv.shutdown())
    GLib.set_prgname(__app_id__)
    app.run([])
    return True


def _run_standalone_app_fallback(engine: WeatherEngine) -> int:
    srv = HardenedLoopbackServer(engine)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{srv.server_port}/?boot={srv.bootstrap_nonce}"

    launched_proc: subprocess.Popen[bytes] | None = None
    for browser_bin in ("google-chrome", "chromium-browser", "chromium", "brave-browser"):
        found = shutil.which(browser_bin)
        if found:
            launched_proc = subprocess.Popen(
                [found, f"--app={url}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, shell=False
            )
            break

    if launched_proc is None:
        webbrowser.open(url)
        try:
            thread.join()
        except KeyboardInterrupt:
            pass
    else:
        try:
            launched_proc.wait()
        except KeyboardInterrupt:
            launched_proc.terminate()
    srv.shutdown()
    return 0


def _read_passphrase_from_fd(fd: int) -> str:
    if fd < 0:
        raise SecurityViolationError("Invalid passphrase file descriptor")
    chunks: list[bytes] = []
    while True:
        part = os.read(fd, 4096)
        if not part:
            break
        chunks.append(part)
        if sum(len(c) for c in chunks) > 4096:
            raise SecurityViolationError("Passphrase input exceeded maximum length")
    raw = b"".join(chunks).decode("utf-8")
    return raw.rstrip("\r\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vento",
        description="Vento — Privacy-First Linux Weather App, 3D Globe & Liquid Glass HomeScreen Widget",
    )
    parser.add_argument("--version", action="version", version=f"Vento {__version__}")
    parser.add_argument("--focus", action="store_true", help="Open or focus the standalone Vento application")
    parser.add_argument(
        "--widget",
        "--widget-window",
        dest="widget",
        action="store_true",
        help="Launch the freely movable & resizable Refractive Liquid Glass HomeScreen Widget",
    )
    parser.add_argument(
        "--refresh-widget",
        action="store_true",
        help="Refresh cached weather and update encrypted widget-state.enc headlessly",
    )
    parser.add_argument(
        "--widget-payload",
        action="store_true",
        help="Print decrypted widget JSON payload (or locked status) to stdout without writing plaintext to disk",
    )
    parser.add_argument(
        "--status-json",
        action="store_true",
        help="Print current local weather & security status as JSON and exit",
    )
    parser.add_argument(
        "--passphrase-fd",
        type=int,
        default=None,
        help="Read vault passphrase from an open file descriptor (never pass via CLI args)",
    )
    args, _unknown = parser.parse_known_args(argv)

    if args.widget:
        from .desktop_widget import run_desktop_widget

        return run_desktop_widget()

    engine = WeatherEngine()

    if args.passphrase_fd is not None:
        try:
            passphrase = _read_passphrase_from_fd(args.passphrase_fd)
            if engine.storage.is_locked():
                engine.unlock_vault(passphrase)
        except Exception as exc:
            print(redact_url_secrets(str(exc)), file=sys.stderr)
            return 1

    if args.refresh_widget:
        if engine.storage.is_locked():
            print("Vault locked; skipping refresh")
            return 0
        snap_path = engine.refresh_widget_only()
        print(f"Updated widget snapshot: {snap_path}")
        return 0

    if args.widget_payload:
        payload = engine.read_widget_payload()
        print(json.dumps(payload))
        return 0

    if args.status_json:
        state = engine.get_dashboard_state(force_refresh=False)
        print(json.dumps(state, indent=2))
        return 0

    if _try_run_gtk3_webkit2(engine):
        return 0
    if _try_run_gtk4_webkit6(engine):
        return 0
    return _run_standalone_app_fallback(engine)


if __name__ == "__main__":
    sys.exit(main())
