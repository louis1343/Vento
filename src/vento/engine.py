"""High-level Vento coordinator implementing the Unified State, Vault Lock,
24h Telemetry, Cities Catalog, and Safe API Verification Contracts.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import Any

from .cities_catalog import find_city_facts, get_all_cities
from .geolocation import detect_user_position, round_coordinates
from .secrets import SecretVault
from .security import SecurityViolationError, sanitize_text, validate_outbound_url
from .storage import LocalStorage, make_location_key, resolve_effective_day
from .weather_api import OpenMeteoClient, build_offline_seed_weather, build_verification_links


def _conv_temp(c_val: float, temp_unit: str) -> int:
    return int(round(c_val * 1.8 + 32.0 if temp_unit == "fahrenheit" else c_val))


def _conv_wind_val(kmh: float, wind_unit: str) -> int:
    if wind_unit == "mph":
        return int(round(kmh * 0.621371))
    return int(round(kmh))


def _fmt_wind_str(kmh: float, wind_dir: str, wind_unit: str) -> str:
    if wind_unit == "mph":
        return f"{int(round(kmh * 0.621371))} mph {wind_dir}".strip()
    return f"{int(round(kmh))} km/h {wind_dir}".strip()


def _fold(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).strip().casefold()


def build_unified_state(
    *,
    active_weather: dict[str, Any],
    favourites_cards: list[dict[str, Any]],
    recent_history_cards: list[dict[str, Any]],
    settings: dict[str, Any],
    security_info: dict[str, Any],
    api_verification: dict[str, Any],
    city_facts: dict[str, Any],
    catalog_cities: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Produces the Unified State Model shared by both Desktop/GNOME Widget and Standalone App."""
    t_unit = settings.get("temp_unit", "celsius")
    w_unit = settings.get("wind_unit", "kmh")
    unit_glyph = "F" if t_unit == "fahrenheit" else "C"
    wind_unit_label = "mph" if w_unit == "mph" else "km/h"
    sel_idx = max(0, min(6, int(settings.get("selected_day_index") or 0)))
    sel_updated_at = float(settings.get("selected_day_updated_at") or 0.0)

    loc = active_weather.get("location", {})
    cur = active_weather.get("current", {})
    aqi = active_weather.get("aqi", {})
    raw_daily = active_weather.get("daily", [])
    raw_hourly = active_weather.get("hourly", [])

    daily_norm: list[dict[str, Any]] = []
    for idx, d in enumerate(raw_daily[:7]):
        daily_norm.append(
            {
                "index": idx,
                "date": d.get("date", ""),
                "formattedDate": d.get("formatted_date", cur.get("formatted_date", "")),
                "dayShort": d.get("day_short", "MON"),
                "dayName": d.get("day_name", "Monday"),
                "temp": _conv_temp(float(d.get("high_c", 20.0)), t_unit),
                "feelsLike": _conv_temp(float(d.get("feels_like_c", d.get("high_c", 19.0))), t_unit),
                "high": _conv_temp(float(d.get("high_c", 20.0)), t_unit),
                "low": _conv_temp(float(d.get("low_c", 12.0)), t_unit),
                "high_c": float(d.get("high_c", 20.0)),
                "low_c": float(d.get("low_c", 12.0)),
                "conditionCode": int(d.get("condition_code", cur.get("wmo_code", 2))),
                "conditionLabel": d.get("condition", "Partly Cloudy"),
                "summary": d.get("summary", cur.get("description", "")),
                "icon": d.get("icon", "cloud-sun"),
                "scene": d.get("scene", cur.get("scene", "storm")),
                "isLightScene": bool(d.get("is_light_scene", False)),
                "precipProb": int(d.get("precip_prob", 10)),
                "uvMax": float(d.get("uv_max", 3.0)),
                "isToday": idx == 0,
            }
        )

    hourly_norm: list[dict[str, Any]] = []
    for h in raw_hourly[:24]:
        temp_c = float(h.get("temp_c", 18.0))
        feels_c = float(h.get("feels_like_c", temp_c))
        wind_kmh = float(h.get("wind_kmh", 12.0))
        gusts_kmh = float(h.get("wind_gusts_kmh", wind_kmh * 1.45))
        hourly_norm.append(
            {
                "time": h.get("time", "00:00"),
                "temp": _conv_temp(temp_c, t_unit),
                "temp_c": temp_c,
                "feelsLike": _conv_temp(feels_c, t_unit),
                "feels_like_c": feels_c,
                "precipProb": int(h.get("precip_prob", 0)),
                "precipMm": float(h.get("precip_mm", 0.0)),
                "windKmh": wind_kmh,
                "windGustsKmh": gusts_kmh,
                "windDisplay": _conv_wind_val(wind_kmh, w_unit),
                "gustsDisplay": _conv_wind_val(gusts_kmh, w_unit),
                "windUnit": wind_unit_label,
                "humidity": int(h.get("humidity", 55)),
                "pressureHpa": float(h.get("pressure_hpa", 1013.0)),
                "uvIndex": float(h.get("uv_index", 2.5)),
                "visibilityKm": float(h.get("visibility_km", 12.0)),
                "eaqi": int(h.get("eaqi", aqi.get("value", 20))),
                "pm25": float(h.get("pm25", aqi.get("pm2_5", 6.5))),
                "icon": h.get("icon", "cloud-sun"),
            }
        )

    current_norm = {
        "temp": _conv_temp(float(cur.get("temp_c", 20.0)), t_unit),
        "feelsLike": _conv_temp(float(cur.get("feels_like_c", 18.5)), t_unit),
        "high": _conv_temp(float(cur.get("high_c", 22.0)), t_unit),
        "low": _conv_temp(float(cur.get("low_c", 14.0)), t_unit),
        "unit": unit_glyph,
        "conditionCode": int(cur.get("wmo_code", 2)),
        "conditionLabel": cur.get("headline", "Partly Cloudy"),
        "summary": cur.get("description", ""),
        "icon": cur.get("icon", "cloud-sun"),
        "scene": cur.get("scene", "storm"),
        "isDay": bool(cur.get("is_day", True)),
        "isLightScene": bool(cur.get("is_light_scene", False)),
        "formattedDate": cur.get("formatted_date", ""),
        "wind": _fmt_wind_str(float(cur.get("wind_kmh", 12.0)), str(cur.get("wind_dir", "")), w_unit),
        "windKmh": float(cur.get("wind_kmh", 12.0)),
        "windDir": str(cur.get("wind_dir", "")),
        "humidity": int(cur.get("humidity", 55)),
        "visibility": float(cur.get("visibility_km", 12.0)),
        "pressureHpa": float(cur.get("pressure_hpa", 1013.0)),
        "uvIndex": float(cur.get("uv_index", 3.0)),
        "precipProb": int(cur.get("precip_prob", 15)),
        "aqiScore": int(aqi.get("value", 18)),
        "aqiLevel": str(aqi.get("label", "Safe")),
        "aqiStep": int(aqi.get("level", 0)),
        "aqiDeltaPct": float(aqi.get("delta_pct", 23.8)),
        "aqiSummary": str(aqi.get("summary", "")),
        "pm25": float(aqi.get("pm2_5", 6.5)),
    }

    return {
        "locked": False,
        "lock_mode": security_info.get("lockMode", "keyring"),
        "location": {
            "key": settings.get("active_location_key", ""),
            "name": loc.get("name", "Local Weather"),
            "region": loc.get("region", ""),
            "country": loc.get("country", ""),
            "continent": city_facts.get("continent", ""),
            "latitude": float(loc.get("latitude", 51.23)),
            "longitude": float(loc.get("longitude", 6.78)),
        },
        "current": current_norm,
        "daily": daily_norm,
        "hourly": hourly_norm,
        "favourites": favourites_cards,
        "recentHistory": recent_history_cards,
        "catalogCities": catalog_cities if catalog_cities is not None else get_all_cities(),
        "cityFacts": city_facts,
        "selectedDayIndex": min(sel_idx, max(0, len(daily_norm) - 1)),
        "selectedDayUpdatedAt": sel_updated_at if sel_idx > 0 else 0.0,
        "settings": settings,
        "active_weather": active_weather,
        "apiVerification": api_verification,
        "security": security_info,
    }


class WeatherEngine:
    """Coordinates encrypted local storage, Open-Meteo API, Geolocation, Cities Catalog & Vault."""

    def __init__(
        self,
        data_dir: Path | None = None,
        api_client: OpenMeteoClient | None = None,
        vault: SecretVault | None = None,
    ) -> None:
        self.storage = LocalStorage(data_dir=data_dir, vault=vault)
        self.vault = self.storage.vault
        self.api = api_client or OpenMeteoClient()
        self._sync_api_client_config()

    def _sync_api_client_config(self) -> None:
        if self.storage.is_locked() or not hasattr(self.api, "configure"):
            return
        try:
            settings = self.storage.get_settings()
            provider = settings.get("api_provider", "open-meteo")
            custom_url = str(settings.get("api_custom_base_url") or "").strip()
            api_key = self.storage.get_api_key()
            self.api.configure(
                custom_base_url=custom_url if provider == "open-meteo-custom" else "",
                api_key=api_key,
            )
        except Exception:
            pass

    def get_vault_status(self) -> dict[str, Any]:
        sec = self.storage.get_security_metadata()
        return {
            "locked": sec["locked"],
            "lock_mode": sec["lockMode"],
            "security": sec,
        }

    def unlock_vault(self, passphrase: str) -> dict[str, Any]:
        self.storage.unlock(passphrase)
        self._sync_api_client_config()
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True)

    def lock_vault(self) -> dict[str, Any]:
        self.storage.lock()
        if hasattr(self.api, "configure"):
            self.api.configure(custom_base_url="", api_key="")
        return self.get_vault_status()

    def set_vault_passphrase(self, new_passphrase: str, current_passphrase: str = "") -> dict[str, Any]:
        self.storage.set_vault_passphrase(new_passphrase, current_passphrase=current_passphrase)
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True)

    def disable_vault_passphrase(self, current_passphrase: str) -> dict[str, Any]:
        self.storage.disable_vault_passphrase(current_passphrase)
        self._sync_api_client_config()
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True)

    def get_dashboard_state(
        self,
        force_refresh: bool = False,
        write_snapshot: bool = True,
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        """Returns the Unified State Model (or locked payload if vault is passphrase-locked)."""
        if self.storage.is_locked():
            return self.get_vault_status()

        settings = self.storage.get_settings()
        _, was_reset = resolve_effective_day(settings, now_ts=now_ts)
        if was_reset:
            settings = self.storage.update_settings({"selected_day_index": 0}, now_ts=now_ts)

        t_unit = settings.get("temp_unit", "celsius")
        favourites = self.storage.list_favourites()
        history = self.storage.list_recent_history()
        active_key = settings.get("active_location_key") or ""

        # Resolve active location across BOTH saved_locations and recent_history
        active_loc = next((f for f in favourites if f["location_key"] == active_key), None)
        if not active_loc:
            active_loc = next((h for h in history if h["location_key"] == active_key), None)
        if not active_loc and favourites:
            active_loc = favourites[0]
            active_key = active_loc["location_key"]
            settings = self.storage.update_settings({"active_location_key": active_key}, now_ts=now_ts)

        if active_loc:
            active_weather = self.get_weather_for_location(active_loc, force_refresh=force_refresh)
        else:
            active_weather = build_offline_seed_weather()

        fav_cards: list[dict[str, Any]] = []
        for fav in favourites:
            w = (
                active_weather
                if (active_loc and fav["location_key"] == active_loc["location_key"])
                else self.get_weather_for_location(fav, force_refresh=False)
            )
            fav_cards.append(
                {
                    **fav,
                    "temp_c": w["current"]["temp_c"],
                    "high_c": w["current"]["high_c"],
                    "low_c": w["current"]["low_c"],
                    "temp": _conv_temp(float(w["current"]["temp_c"]), t_unit),
                    "high": _conv_temp(float(w["current"]["high_c"]), t_unit),
                    "low": _conv_temp(float(w["current"]["low_c"]), t_unit),
                    "headline": w["current"]["headline"],
                    "conditionLabel": w["current"]["headline"],
                    "icon": w["current"]["icon"],
                }
            )

        saved_keys = {f["location_key"] for f in favourites}
        history_cards: list[dict[str, Any]] = []
        for item in history:
            if active_loc and item["location_key"] == active_loc["location_key"]:
                hw = active_weather
            else:
                hw = self.storage.get_weather_cache(item["location_key"], allow_expired=True) or build_offline_seed_weather(
                    latitude=item["latitude"],
                    longitude=item["longitude"],
                    name=item["name"],
                    region=item.get("region", ""),
                    country=item.get("country", ""),
                )
            history_cards.append(
                {
                    **item,
                    "is_saved": item["location_key"] in saved_keys,
                    "temp_c": hw["current"]["temp_c"],
                    "temp": _conv_temp(float(hw["current"]["temp_c"]), t_unit),
                    "headline": hw["current"]["headline"],
                    "icon": hw["current"]["icon"],
                }
            )

        loc_ref = active_loc or active_weather.get("location", {})
        city_facts = find_city_facts(
            name=str(loc_ref.get("name", "")),
            latitude=float(loc_ref.get("latitude", 51.23)),
            longitude=float(loc_ref.get("longitude", 6.78)),
            country=str(loc_ref.get("country", "")),
            region=str(loc_ref.get("region", "")),
        )
        custom_url = (
            str(settings.get("api_custom_base_url") or "").strip()
            if settings.get("api_provider") == "open-meteo-custom"
            else ""
        )
        api_verification = build_verification_links(
            float(loc_ref.get("latitude", 51.23)),
            float(loc_ref.get("longitude", 6.78)),
            custom_base_url=custom_url,
        )
        security_info = self.storage.get_security_metadata()

        unified = build_unified_state(
            active_weather=active_weather,
            favourites_cards=fav_cards,
            recent_history_cards=history_cards,
            settings=settings,
            security_info=security_info,
            api_verification=api_verification,
            city_facts=city_facts,
        )

        # Write encrypted widget snapshot ONLY when requested (prevents Gio.FileMonitor feedback loops)
        if write_snapshot:
            widget_fav = next((f for f in favourites if f["is_widget_target"]), active_loc)
            if widget_fav:
                if active_loc and widget_fav["location_key"] == active_loc["location_key"]:
                    widget_weather = active_weather
                    widget_unified = unified
                else:
                    widget_weather = self.get_weather_for_location(widget_fav, force_refresh=False)
                    w_facts = find_city_facts(
                        name=str(widget_fav.get("name", "")),
                        latitude=float(widget_fav.get("latitude", 51.23)),
                        longitude=float(widget_fav.get("longitude", 6.78)),
                        country=str(widget_fav.get("country", "")),
                        region=str(widget_fav.get("region", "")),
                    )
                    w_verify = build_verification_links(
                        float(widget_fav.get("latitude", 51.23)),
                        float(widget_fav.get("longitude", 6.78)),
                        custom_base_url=custom_url,
                    )
                    w_settings = dict(settings, active_location_key=widget_fav["location_key"])
                    widget_unified = build_unified_state(
                        active_weather=widget_weather,
                        favourites_cards=fav_cards,
                        recent_history_cards=history_cards,
                        settings=w_settings,
                        security_info=security_info,
                        api_verification=w_verify,
                        city_facts=w_facts,
                    )
                self.storage.write_widget_snapshot(widget_weather, unified_state=widget_unified)

        return unified

    def get_weather_for_location(self, loc: dict[str, Any], force_refresh: bool = False) -> dict[str, Any]:
        lkey = loc["location_key"]
        if not force_refresh:
            cached = self.storage.get_weather_cache(lkey, allow_expired=False)
            if cached:
                return cached
        try:
            fresh = self.api.fetch_weather(
                loc["latitude"],
                loc["longitude"],
                name=loc["name"],
                region=loc.get("region", ""),
                country=loc.get("country", ""),
            )
            self.storage.save_weather_cache(lkey, fresh)
            return fresh
        except Exception:
            stale = self.storage.get_weather_cache(lkey, allow_expired=True)
            if stale:
                return stale
            return build_offline_seed_weather(
                latitude=loc["latitude"],
                longitude=loc["longitude"],
                name=loc["name"],
                region=loc.get("region", ""),
                country=loc.get("country", ""),
            )

    def get_weather_for_favourite(self, fav: dict[str, Any], force_refresh: bool = False) -> dict[str, Any]:
        return self.get_weather_for_location(fav, force_refresh=force_refresh)

    def select_location(self, location_key: str) -> dict[str, Any]:
        clean_key = sanitize_text(location_key, max_len=64)
        target = next((f for f in self.storage.list_favourites() if f["location_key"] == clean_key), None)
        if target is None:
            target = next((h for h in self.storage.list_recent_history() if h["location_key"] == clean_key), None)
        if target is None:
            raise SecurityViolationError(f"Location '{clean_key}' not found")

        self.storage.record_recent_history(
            target["name"],
            target["latitude"],
            target["longitude"],
            region=target.get("region", ""),
            country=target.get("country", ""),
            continent=target.get("continent", ""),
        )
        self.storage.update_settings({"active_location_key": clean_key, "selected_day_index": 0})
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True)

    def view_city(
        self,
        *,
        name: str,
        latitude: float,
        longitude: float,
        region: str = "",
        country: str = "",
        continent: str = "",
    ) -> dict[str, Any]:
        """Switches active location to any map/globe/searched city and records in recent_history."""
        rlat, rlon = round_coordinates(latitude, longitude)
        facts = find_city_facts(
            name=name,
            latitude=rlat,
            longitude=rlon,
            country=country,
            region=region,
        )
        clean_name = sanitize_text(name, max_len=80) or facts["name"]
        clean_region = sanitize_text(region, max_len=80) or facts.get("region", "")
        clean_country = sanitize_text(country, max_len=80) or facts.get("country", "")
        clean_continent = sanitize_text(continent, max_len=40) or facts.get("continent", "")

        entry = self.storage.record_recent_history(
            clean_name,
            rlat,
            rlon,
            region=clean_region,
            country=clean_country,
            continent=clean_continent,
        )
        self.storage.update_settings({"active_location_key": entry["location_key"], "selected_day_index": 0})
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True)

    def select_day(self, day_index: int, now_ts: float | None = None) -> dict[str, Any]:
        self.storage.update_settings({"selected_day_index": int(day_index)}, now_ts=now_ts)
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True, now_ts=now_ts)

    def search_cities(self, query: str) -> list[dict[str, Any]]:
        clean_q = sanitize_text(query, max_len=80)
        if len(clean_q) < 2:
            return []
        try:
            remote = self.api.search_cities(clean_q)
            if remote:
                return remote
        except Exception:
            pass

        folded_q = _fold(clean_q)
        matches: list[dict[str, Any]] = []
        for city in get_all_cities():
            haystack = f"{city['name']} {city['region']} {city['country']} {city['continent']}"
            if folded_q in _fold(haystack):
                matches.append(
                    {
                        "name": city["name"],
                        "region": city["region"],
                        "country": city["country"],
                        "continent": city["continent"],
                        "latitude": city["latitude"],
                        "longitude": city["longitude"],
                    }
                )
        return matches[:10]

    def add_favourite(
        self,
        *,
        name: str,
        latitude: float,
        longitude: float,
        region: str = "",
        country: str = "",
        continent: str = "",
        set_widget_target: bool = False,
    ) -> dict[str, Any]:
        rlat, rlon = round_coordinates(latitude, longitude)
        facts = find_city_facts(name=name, latitude=rlat, longitude=rlon, country=country, region=region)
        clean_continent = sanitize_text(continent, max_len=40) or facts.get("continent", "")
        fav = self.storage.add_favourite(
            name=name,
            latitude=rlat,
            longitude=rlon,
            region=region or facts.get("region", ""),
            country=country or facts.get("country", ""),
            continent=clean_continent,
            set_widget_target=set_widget_target,
        )
        self.storage.record_recent_history(
            fav["name"],
            fav["latitude"],
            fav["longitude"],
            region=fav.get("region", ""),
            country=fav.get("country", ""),
            continent=fav.get("continent", ""),
        )
        self.storage.update_settings({"active_location_key": fav["location_key"], "selected_day_index": 0})
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True)

    def save_location(self, **kwargs: Any) -> dict[str, Any]:
        return self.add_favourite(**kwargs)

    def remove_favourite(self, location_key: str) -> dict[str, Any]:
        self.storage.remove_favourite(location_key)
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True)

    def remove_location(self, location_key: str) -> dict[str, Any]:
        return self.remove_favourite(location_key)

    def clear_history(self) -> dict[str, Any]:
        self.storage.clear_recent_history()
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True)

    def set_widget_target(self, location_key: str) -> dict[str, Any]:
        self.storage.set_widget_target(location_key)
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True)

    def update_settings(self, updates: dict[str, Any], now_ts: float | None = None) -> dict[str, Any]:
        self.storage.update_settings(updates, now_ts=now_ts)
        self._sync_api_client_config()
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True, now_ts=now_ts)

    def set_api_config(
        self,
        *,
        api_provider: str = "open-meteo",
        api_custom_base_url: str = "",
        api_key: str = "",
        clear_api_key: bool = False,
    ) -> dict[str, Any]:
        if api_provider not in ("open-meteo", "open-meteo-custom"):
            raise SecurityViolationError(f"Unsupported API provider: {api_provider}")
        clean_url = str(api_custom_base_url or "").strip()
        if clean_url:
            validate_outbound_url(clean_url, resolve_dns=False)
        elif api_provider == "open-meteo-custom":
            raise SecurityViolationError("Custom HTTPS endpoint URL is required for custom Open-Meteo provider")

        self.storage.update_settings(
            {
                "api_provider": api_provider,
                "api_custom_base_url": clean_url,
            }
        )
        if clear_api_key:
            self.storage.set_api_key("")
        elif str(api_key or "").strip():
            self.storage.set_api_key(str(api_key).strip())
        self._sync_api_client_config()
        return self.get_dashboard_state(force_refresh=False, write_snapshot=True)

    def locate_me(self) -> dict[str, Any]:
        settings = self.storage.get_settings()
        pos = detect_user_position(
            geo_consent=bool(settings.get("geo_consent")),
            ip_fallback_consent=bool(settings.get("ip_geo_fallback")),
        )
        if not pos:
            raise SecurityViolationError(
                "Location unavailable. Enable Geolocation Consent (and optional Coarse IP Fallback if GeoClue2 is inactive) in Settings."
            )
        rlat, rlon = round_coordinates(pos["latitude"], pos["longitude"])
        facts = find_city_facts(
            name=pos["name"],
            latitude=rlat,
            longitude=rlon,
            country=pos.get("country", ""),
            region=pos.get("region", ""),
        )
        fav = self.storage.add_favourite(
            pos["name"],
            rlat,
            rlon,
            region=pos.get("region", ""),
            country=pos.get("country", ""),
            continent=facts.get("continent", ""),
            set_widget_target=True,
        )
        self.storage.record_recent_history(
            fav["name"],
            fav["latitude"],
            fav["longitude"],
            region=fav.get("region", ""),
            country=fav.get("country", ""),
            continent=fav.get("continent", ""),
        )
        self.storage.update_settings({"active_location_key": fav["location_key"], "selected_day_index": 0})
        return self.get_dashboard_state(force_refresh=True, write_snapshot=True)

    def refresh_widget_only(self) -> Path:
        """Headlessly refreshes widget weather & updates `widget-state.enc` (skips cleanly if locked)."""
        if self.storage.is_locked():
            return self.storage.widget_state_path
        self.get_dashboard_state(force_refresh=True, write_snapshot=True)
        return self.storage.widget_state_path

    def read_widget_payload(self, now_ts: float | None = None) -> dict[str, Any]:
        """Returns decrypted widget snapshot in RAM (or `{"locked": True}` if vault locked)."""
        if self.storage.is_locked():
            return {"locked": True, "lock_mode": self.storage.lock_mode}
        snap = self.storage.read_widget_snapshot()
        if snap is None:
            self.get_dashboard_state(force_refresh=False, write_snapshot=True, now_ts=now_ts)
            snap = self.storage.read_widget_snapshot()
        if snap is not None:
            _, expired = resolve_effective_day(
                {
                    "selected_day_index": snap.get("selectedDayIndex", 0),
                    "selected_day_updated_at": snap.get("selectedDayUpdatedAt", 0.0),
                },
                now_ts=now_ts,
            )
            if expired:
                self.get_dashboard_state(force_refresh=False, write_snapshot=True, now_ts=now_ts)
                snap = self.storage.read_widget_snapshot()
        return snap or {"locked": False}
