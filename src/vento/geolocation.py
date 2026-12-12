"""Privacy-first Geolocation for Fedora GNOME / Linux.

1. Enforces strict 2-decimal coordinate rounding (~1.1 km grid) so exact street/home
   coordinates are never stored or transmitted over the network.
2. Uses FreeDesktop GeoClue2 D-Bus service when explicit user consent is enabled.
3. Optional opt-in coarse HTTPS GeoIP fallback (`https://get.geojs.io/v1/ip/geo.json`).
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import urllib.request
from typing import Any

from .security import (
    SecurityViolationError,
    build_safe_opener,
    read_bounded_response,
    safe_json_loads,
    sanitize_text,
    validate_outbound_url,
)


def round_coordinates(latitude: float, longitude: float, decimals: int = 2) -> tuple[float, float]:
    """Validates and rounds coordinates to `decimals` (default 2 => ~1.1 km privacy grid)."""
    lat = float(latitude)
    lon = float(longitude)
    if math.isnan(lat) or math.isnan(lon) or math.isinf(lat) or math.isinf(lon):
        raise SecurityViolationError("Coordinates cannot be NaN or Infinite")
    if not (-90.0 <= lat <= 90.0):
        raise SecurityViolationError(f"Latitude out of valid range [-90, 90]: {lat}")
    if not (-180.0 <= lon <= 180.0):
        raise SecurityViolationError(f"Longitude out of valid range [-180, 180]: {lon}")
    capped_decimals = min(max(0, int(decimals)), 2)
    return round(lat, capped_decimals), round(lon, capped_decimals)


def _try_geoclue2_dbus() -> dict[str, Any] | None:
    """Queries system GeoClue2 Manager via `gdbus` using strict argv array (no shell)."""
    gdbus_bin = shutil.which("gdbus")
    if not gdbus_bin:
        return None
    try:
        client_res = subprocess.run(
            [
                gdbus_bin,
                "call",
                "--system",
                "--dest",
                "org.freedesktop.GeoClue2",
                "--object-path",
                "/org/freedesktop/GeoClue2/Manager",
                "--method",
                "org.freedesktop.GeoClue2.Manager.GetClient",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
            shell=False,
        )
        if client_res.returncode != 0:
            return None
        match = re.search(r"'(/org/freedesktop/GeoClue2/Client/[0-9]+)'", client_res.stdout.decode("utf-8", "ignore"))
        if not match:
            return None
        client_path = match.group(1)

        # Set DesktopId to io.vento.App (required by GeoClue2 authorization)
        subprocess.run(
            [
                gdbus_bin,
                "call",
                "--system",
                "--dest",
                "org.freedesktop.GeoClue2",
                "--object-path",
                client_path,
                "--method",
                "org.freedesktop.DBus.Properties.Set",
                "org.freedesktop.GeoClue2.Client",
                "DesktopId",
                "<'io.vento.App'>",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2,
            check=False,
            shell=False,
        )
        subprocess.run(
            [
                gdbus_bin,
                "call",
                "--system",
                "--dest",
                "org.freedesktop.GeoClue2",
                "--object-path",
                client_path,
                "--method",
                "org.freedesktop.GeoClue2.Client.Start",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
            shell=False,
        )
        loc_prop = subprocess.run(
            [
                gdbus_bin,
                "call",
                "--system",
                "--dest",
                "org.freedesktop.GeoClue2",
                "--object-path",
                client_path,
                "--method",
                "org.freedesktop.DBus.Properties.Get",
                "org.freedesktop.GeoClue2.Client",
                "Location",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
            shell=False,
        )
        loc_match = re.search(
            r"'(/org/freedesktop/GeoClue2/Client/[0-9]+/Location/[0-9]+)'",
            loc_prop.stdout.decode("utf-8", "ignore"),
        )
        if not loc_match:
            return None
        loc_path = loc_match.group(1)

        all_props = subprocess.run(
            [
                gdbus_bin,
                "call",
                "--system",
                "--dest",
                "org.freedesktop.GeoClue2",
                "--object-path",
                loc_path,
                "--method",
                "org.freedesktop.DBus.Properties.GetAll",
                "org.freedesktop.GeoClue2.Location",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
            shell=False,
        ).stdout.decode("utf-8", "ignore")

        lat_m = re.search(r"'Latitude':\s*<([+-]?[0-9.]+)>", all_props)
        lon_m = re.search(r"'Longitude':\s*<([+-]?[0-9.]+)>", all_props)
        if not lat_m or not lon_m:
            return None
        rlat, rlon = round_coordinates(float(lat_m.group(1)), float(lon_m.group(1)))
        return {
            "name": "Current Location",
            "region": "",
            "country": "",
            "latitude": rlat,
            "longitude": rlon,
            "source": "geoclue2",
        }
    except Exception:
        return None


def _try_coarse_ip_geo() -> dict[str, Any] | None:
    """Opt-in coarse HTTPS GeoIP lookup with immediate 2-decimal coordinate rounding."""
    url = "https://get.geojs.io/v1/ip/geo.json"
    validate_outbound_url(url)
    opener = build_safe_opener()
    req = urllib.request.Request(url, headers={"User-Agent": "Vento/2.0 (+https://github.com)"})
    try:
        with opener.open(req, timeout=5) as resp:
            raw = read_bounded_response(resp, max_bytes=65536)
        data = safe_json_loads(raw)
        if not isinstance(data, dict):
            return None
        rlat, rlon = round_coordinates(float(data["latitude"]), float(data["longitude"]))
        return {
            "name": sanitize_text(data.get("city") or "Current Location", max_len=80),
            "region": sanitize_text(data.get("region") or "", max_len=80),
            "country": sanitize_text(data.get("country") or "", max_len=80),
            "latitude": rlat,
            "longitude": rlon,
            "source": "coarse-geoip",
        }
    except Exception:
        return None


def detect_user_position(*, geo_consent: bool, ip_fallback_consent: bool) -> dict[str, Any] | None:
    """Detects user position only if explicit consent flags are enabled."""
    if not geo_consent:
        return None
    pos = _try_geoclue2_dbus()
    if pos:
        return pos
    if ip_fallback_consent:
        return _try_coarse_ip_geo()
    return None
