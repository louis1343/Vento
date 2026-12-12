"""Open-Meteo HTTPS Weather, Air Quality, and City Geocoding Client for Vento.

- Key-free public Open-Meteo HTTPS API by default.
- Optional user-supplied commercial HTTPS endpoint & DEK-encrypted API key.
- Enforces HTTPS/TLS verification, SSRF checks, response byte caps, secret redaction,
  2-decimal coordinate rounding, and ISO hour (`time[:13]`) AQI alignment.
"""

from __future__ import annotations

import datetime as dt
import math
import urllib.parse
import urllib.request
from typing import Any

from .geolocation import round_coordinates
from .security import (
    SecurityViolationError,
    build_safe_opener,
    read_bounded_response,
    redact_url_secrets,
    safe_json_loads,
    sanitize_text,
    validate_outbound_url,
)

WMO_MAP: dict[int, tuple[str, str, str, str]] = {
    0: ("Clear Sky", "Crisp clear atmosphere with abundant sunshine and calm visibility.", "sun", "clear"),
    1: ("Mainly Clear", "Mostly clear skies with light high-altitude wisps.", "sun", "clear"),
    2: ("Partly Cloudy", "Partly cloudy skies with pleasant breaks of filtered light.", "cloud-sun", "partly"),
    3: ("Overcast", "Dense overcast cloud deck blanketing the horizon.", "cloud", "cloudy"),
    45: ("Atmospheric Fog", "Low-lying mist and fog reducing horizon visibility.", "fog", "cloudy"),
    48: ("Depositing Rime Fog", "Chilled freezing fog forming frost crystals on surfaces.", "fog", "snow"),
    51: ("Light Drizzle", "Fine misty drizzle carried on a gentle breeze.", "rain", "rain"),
    53: ("Moderate Drizzle", "Steady light rain mist dampening streets and foliage.", "rain", "rain"),
    55: ("Dense Drizzle", "Persistent heavy drizzle under low slate clouds.", "rain", "rain"),
    61: ("Slight Rain", "Light passing rain showers across the area.", "rain", "rain"),
    63: ("Moderate Rain", "Steady rain showers; umbrella recommended outdoors.", "rain", "rain"),
    65: ("Heavy Rain", "Intense downpours with gusty winds and wet roads.", "rain", "storm"),
    71: ("Slight Snowfall", "Light flurries drifting gently through cold air.", "snow", "snow"),
    73: ("Moderate Snowfall", "Steady snow showers accumulating on cool surfaces.", "snow", "snow"),
    75: ("Heavy Snowfall", "Dense winter snowfall with low visibility.", "snow", "snow"),
    77: ("Snow Grains", "Fine frozen snow grains under brisk winter clouds.", "snow", "snow"),
    80: ("Light Rain Showers", "Scattered rain showers moving across partly dark skies.", "rain", "rain"),
    81: ("Rain Showers", "Frequent convective showers with brisk gusts.", "rain", "rain"),
    82: ("Violent Rain Showers", "Stormy cloudbursts with heavy rainfall rates.", "storm", "storm"),
    85: ("Light Snow Showers", "Passing snow flurries in crisp air.", "snow", "snow"),
    86: ("Heavy Snow Showers", "Squally snow showers with rapid accumulation.", "snow", "snow"),
    95: ("Storm with Heavy Rain", "Active thunderstorm cells bringing lightning and heavy rain.", "storm", "storm"),
    96: ("Thunderstorm & Hail", "Severe convective storm with thunder, rain, and small hail.", "storm", "storm"),
    99: ("Severe Storm & Hail", "Intense thunderstorm system with heavy hail and strong gusts.", "storm", "storm"),
}

COMPASS_DIRS = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")

CURRENT_FIELDS = (
    "temperature_2m,relative_humidity_2m,apparent_temperature,is_day,"
    "precipitation,weather_code,wind_speed_10m,wind_direction_10m,surface_pressure"
)
HOURLY_FIELDS = (
    "temperature_2m,apparent_temperature,precipitation_probability,precipitation,"
    "weather_code,wind_speed_10m,wind_gusts_10m,relative_humidity_2m,"
    "surface_pressure,uv_index,visibility"
)
DAILY_FIELDS = (
    "weather_code,temperature_2m_max,temperature_2m_min,"
    "apparent_temperature_max,uv_index_max,precipitation_probability_max"
)


def degrees_to_compass(deg: float) -> str:
    idx = int(round((deg % 360.0) / 22.5)) % 16
    return COMPASS_DIRS[idx]


def classify_aqi(eaqi: float) -> dict[str, Any]:
    """Classifies European AQI (0-100+) into the 5-step Safe..Dangerous scale."""
    val = max(0, min(500, int(round(eaqi))))
    if val <= 20:
        step, label, summary = 0, "Safe", "Air quality is clean and ideal for outdoor activities."
    elif val <= 40:
        step, label, summary = 1, "Good", "Air quality is generally acceptable with minimal particulate matter."
    elif val <= 60:
        step, label, summary = 2, "Moderate", "Air quality is acceptable; sensitive groups may experience mild effects."
    elif val <= 80:
        step, label, summary = 3, "Unhealthy", "Elevated particulate matter; consider limiting prolonged outdoor exertion."
    else:
        step, label, summary = 4, "Dangerous", "High atmospheric pollution levels; avoid extended outdoor exposure."
    delta_pct = round(min(99.9, max(1.2, (val / 100.0) * 85.0 + 4.2)), 1)
    return {"value": val, "level": step, "label": label, "delta_pct": delta_pct, "summary": summary}


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        f = float(v)
        return default if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return default


def resolve_scene_variant(base_scene: str, is_day: bool) -> tuple[str, bool]:
    """Maps weather scene + day/night into backdrop key and `isLightScene` flag."""
    if base_scene in ("clear", "partly"):
        if is_day:
            return "clear_day", True
        return "clear_night", False
    if base_scene == "snow":
        return "snow", False
    if base_scene in ("rain", "cloudy"):
        return "rain", False
    return "storm", False


def resolve_forecast_endpoint(custom_base_url: str = "") -> str:
    """Validates and normalizes an optional custom HTTPS Open-Meteo endpoint."""
    raw = str(custom_base_url or "").strip()
    if not raw:
        return OpenMeteoClient.FORECAST_URL
    parsed = validate_outbound_url(raw, resolve_dns=False)
    path = parsed.path.rstrip("/")
    if not path:
        return f"{parsed.scheme}://{parsed.netloc}/v1/forecast"
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def build_verification_links(
    latitude: float,
    longitude: float,
    *,
    custom_base_url: str = "",
) -> dict[str, str]:
    """Builds direct Open-Meteo HTTPS inspection URLs for the active location (never embeds API keys)."""
    rlat, rlon = round_coordinates(latitude, longitude)
    try:
        forecast_base = resolve_forecast_endpoint(custom_base_url)
        provider = "open-meteo-custom" if str(custom_base_url or "").strip() else "open-meteo"
    except SecurityViolationError:
        forecast_base = OpenMeteoClient.FORECAST_URL
        provider = "open-meteo"

    forecast_qs = urllib.parse.urlencode(
        {
            "latitude": f"{rlat:.2f}",
            "longitude": f"{rlon:.2f}",
            "current": CURRENT_FIELDS,
            "hourly": HOURLY_FIELDS,
            "daily": DAILY_FIELDS,
            "timezone": "auto",
            "forecast_days": 7,
        }
    )
    aqi_qs = urllib.parse.urlencode(
        {
            "latitude": f"{rlat:.2f}",
            "longitude": f"{rlon:.2f}",
            "current": "european_aqi,pm2_5",
            "hourly": "european_aqi,pm2_5",
            "timezone": "auto",
        }
    )
    return {
        "forecastUrl": f"{forecast_base}?{forecast_qs}",
        "aqiUrl": f"{OpenMeteoClient.AQI_URL}?{aqi_qs}",
        "provider": provider,
        "customBaseUrl": str(custom_base_url or "").strip(),
    }


class RedactedRequestError(RuntimeError):
    """Error raised when an outbound weather API call fails, with URL secrets masked."""


class OpenMeteoClient:
    """HTTPS client for Open-Meteo Forecast, Air Quality, and Geocoding endpoints."""

    FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
    AQI_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
    GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"

    def __init__(
        self,
        opener: urllib.request.OpenerDirector | None = None,
        timeout: float = 8.0,
        custom_base_url: str = "",
        api_key: str = "",
    ) -> None:
        self.opener = opener or build_safe_opener()
        self.timeout = timeout
        self.custom_base_url = ""
        self.api_key = ""
        self.configure(custom_base_url=custom_base_url, api_key=api_key)

    def configure(self, *, custom_base_url: str = "", api_key: str = "") -> None:
        clean_url = str(custom_base_url or "").strip()
        if clean_url:
            validate_outbound_url(clean_url, resolve_dns=False)
        self.custom_base_url = clean_url
        self.api_key = str(api_key or "").strip()

    def _get_json(self, base_url: str, params: dict[str, Any], *, include_api_key: bool = False) -> dict[str, Any]:
        validate_outbound_url(base_url)
        req_params = dict(params)
        if include_api_key and self.api_key:
            req_params["apikey"] = self.api_key
        query = urllib.parse.urlencode(req_params)
        full_url = f"{base_url}?{query}"
        validate_outbound_url(full_url, allow_query=True)
        req = urllib.request.Request(
            full_url,
            headers={
                "Accept": "application/json",
                "User-Agent": "Vento/2.0 (Linux; Privacy-First Weather Suite)",
            },
        )
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                raw = read_bounded_response(resp)
            parsed = safe_json_loads(raw)
        except SecurityViolationError:
            raise
        except Exception as exc:
            raise RedactedRequestError(redact_url_secrets(str(exc))) from None

        if not isinstance(parsed, dict):
            raise RedactedRequestError("Expected JSON object from Open-Meteo")
        return parsed

    def search_cities(self, query: str, count: int = 8) -> list[dict[str, Any]]:
        clean_q = sanitize_text(query, max_len=80)
        if len(clean_q) < 2:
            return []
        data = self._get_json(
            self.GEOCODE_URL,
            {"name": clean_q, "count": max(1, min(15, int(count))), "language": "en", "format": "json"},
        )
        results = data.get("results")
        if not isinstance(results, list):
            return []
        out: list[dict[str, Any]] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            try:
                rlat, rlon = round_coordinates(float(item["latitude"]), float(item["longitude"]))
            except Exception:
                continue
            name = sanitize_text(item.get("name", ""), max_len=80)
            if not name:
                continue
            out.append(
                {
                    "name": name,
                    "region": sanitize_text(item.get("admin1", ""), max_len=80),
                    "country": sanitize_text(item.get("country", ""), max_len=80),
                    "country_code": sanitize_text(item.get("country_code", ""), max_len=4),
                    "latitude": rlat,
                    "longitude": rlon,
                }
            )
        return out

    def fetch_weather(
        self,
        latitude: float,
        longitude: float,
        name: str = "Local Weather",
        region: str = "",
        country: str = "",
    ) -> dict[str, Any]:
        rlat, rlon = round_coordinates(latitude, longitude)
        forecast_endpoint = resolve_forecast_endpoint(self.custom_base_url)
        forecast = self._get_json(
            forecast_endpoint,
            {
                "latitude": f"{rlat:.2f}",
                "longitude": f"{rlon:.2f}",
                "current": CURRENT_FIELDS,
                "hourly": HOURLY_FIELDS,
                "daily": DAILY_FIELDS,
                "timezone": "auto",
                "forecast_days": 7,
            },
            include_api_key=bool(self.api_key),
        )

        eaqi_val = 22.0
        pm25_val = 7.5
        aqi_data: dict[str, Any] | None = None
        try:
            aqi_data = self._get_json(
                self.AQI_URL,
                {
                    "latitude": f"{rlat:.2f}",
                    "longitude": f"{rlon:.2f}",
                    "current": "european_aqi,pm2_5",
                    "hourly": "european_aqi,pm2_5",
                    "timezone": "auto",
                },
            )
            cur_aqi = aqi_data.get("current") or {}
            if isinstance(cur_aqi, dict):
                eaqi_val = _safe_float(cur_aqi.get("european_aqi"), 22.0)
                pm25_val = _safe_float(cur_aqi.get("pm2_5"), 7.5)
        except Exception:
            aqi_data = None

        return normalize_open_meteo_payload(
            forecast,
            latitude=rlat,
            longitude=rlon,
            name=name,
            region=region,
            country=country,
            eaqi=eaqi_val,
            pm25=pm25_val,
            aqi_data=aqi_data,
        )


def normalize_open_meteo_payload(
    raw: dict[str, Any],
    *,
    latitude: float,
    longitude: float,
    name: str,
    region: str = "",
    country: str = "",
    eaqi: float = 22.0,
    pm25: float = 7.5,
    aqi_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Transforms and sanitizes raw Open-Meteo JSON into Vento's canonical Celsius cache schema."""
    rlat, rlon = round_coordinates(latitude, longitude)
    cur = raw.get("current") if isinstance(raw.get("current"), dict) else {}
    hourly = raw.get("hourly") if isinstance(raw.get("hourly"), dict) else {}
    daily = raw.get("daily") if isinstance(raw.get("daily"), dict) else {}

    wmo = int(_safe_float(cur.get("weather_code"), 2))
    headline, description, icon, base_scene = WMO_MAP.get(
        wmo, ("Partly Cloudy", "Variable cloud cover with mild conditions.", "cloud-sun", "partly")
    )

    now_local = dt.datetime.now()
    default_is_day = 1 if 7 <= now_local.hour <= 19 else 0
    is_day = bool(int(_safe_float(cur.get("is_day"), default_is_day)))
    scene_key, is_light_scene = resolve_scene_variant(base_scene, is_day)

    temp_c = round(_safe_float(cur.get("temperature_2m"), 18.0), 1)
    feels_c = round(_safe_float(cur.get("apparent_temperature"), temp_c), 1)
    humidity = int(round(_safe_float(cur.get("relative_humidity_2m"), 55.0)))
    wind_kmh = round(_safe_float(cur.get("wind_speed_10m"), 12.0), 1)
    wind_deg = _safe_float(cur.get("wind_direction_10m"), 240.0)
    wind_dir = degrees_to_compass(wind_deg)
    pressure_hpa = round(_safe_float(cur.get("surface_pressure"), 1013.0), 1)

    h_times = hourly.get("time") if isinstance(hourly.get("time"), list) else []
    h_temps = hourly.get("temperature_2m") if isinstance(hourly.get("temperature_2m"), list) else []
    h_feels = hourly.get("apparent_temperature") if isinstance(hourly.get("apparent_temperature"), list) else []
    h_probs = (
        hourly.get("precipitation_probability") if isinstance(hourly.get("precipitation_probability"), list) else []
    )
    h_precip_mm = hourly.get("precipitation") if isinstance(hourly.get("precipitation"), list) else []
    h_codes = hourly.get("weather_code") if isinstance(hourly.get("weather_code"), list) else []
    h_winds = hourly.get("wind_speed_10m") if isinstance(hourly.get("wind_speed_10m"), list) else []
    h_gusts = hourly.get("wind_gusts_10m") if isinstance(hourly.get("wind_gusts_10m"), list) else []
    h_humidity = hourly.get("relative_humidity_2m") if isinstance(hourly.get("relative_humidity_2m"), list) else []
    h_pressure = hourly.get("surface_pressure") if isinstance(hourly.get("surface_pressure"), list) else []
    h_uv = hourly.get("uv_index") if isinstance(hourly.get("uv_index"), list) else []
    h_vis = hourly.get("visibility") if isinstance(hourly.get("visibility"), list) else []

    # Build ISO hour prefix (`YYYY-MM-DDTHH`) AQI lookup map — NEVER align by positional array index
    aqi_hourly_map: dict[str, tuple[int, float]] = {}
    if isinstance(aqi_data, dict):
        aqi_cur = aqi_data.get("current") if isinstance(aqi_data.get("current"), dict) else {}
        if aqi_cur:
            eaqi = _safe_float(aqi_cur.get("european_aqi"), eaqi)
            pm25 = _safe_float(aqi_cur.get("pm2_5"), pm25)
        aqi_h = aqi_data.get("hourly") if isinstance(aqi_data.get("hourly"), dict) else {}
        aqi_times = aqi_h.get("time") if isinstance(aqi_h.get("time"), list) else []
        aqi_eaqi = aqi_h.get("european_aqi") if isinstance(aqi_h.get("european_aqi"), list) else []
        aqi_pm25 = aqi_h.get("pm2_5") if isinstance(aqi_h.get("pm2_5"), list) else []
        for idx, ts in enumerate(aqi_times):
            key = str(ts)[:13]
            if len(key) == 13:
                e_val = int(round(_safe_float(aqi_eaqi[idx] if idx < len(aqi_eaqi) else eaqi, eaqi)))
                p_val = round(_safe_float(aqi_pm25[idx] if idx < len(aqi_pm25) else pm25, pm25), 1)
                aqi_hourly_map[key] = (e_val, p_val)

    cur_time_str = str(cur.get("time") or "")
    start_idx = 0
    if cur_time_str and h_times:
        prefix = cur_time_str[:13]
        for idx, ts in enumerate(h_times):
            if str(ts).startswith(prefix):
                start_idx = idx
                break

    visibility_km = round(_safe_float(h_vis[start_idx] if start_idx < len(h_vis) else 12000.0, 12000.0) / 1000.0, 1)

    hourly_points: list[dict[str, Any]] = []
    for i in range(start_idx, min(start_idx + 24, len(h_times))):
        t_raw = str(h_times[i])
        label = t_raw[11:16] if len(t_raw) >= 16 else f"{i % 24:02d}:00"
        hc = int(_safe_float(h_codes[i] if i < len(h_codes) else wmo, wmo))
        _, _, h_icon, _ = WMO_MAP.get(hc, ("", "", "cloud-sun", "partly"))
        htemp_c = round(_safe_float(h_temps[i] if i < len(h_temps) else temp_c, temp_c), 1)
        hfeels_c = round(_safe_float(h_feels[i] if i < len(h_feels) else htemp_c, htemp_c), 1)
        hwind_kmh = round(_safe_float(h_winds[i] if i < len(h_winds) else wind_kmh, wind_kmh), 1)
        hgusts_kmh = round(
            _safe_float(h_gusts[i] if i < len(h_gusts) else hwind_kmh * 1.45, hwind_kmh * 1.45), 1
        )
        hhum = max(0, min(100, int(round(_safe_float(h_humidity[i] if i < len(h_humidity) else humidity, humidity)))))
        hpress = round(_safe_float(h_pressure[i] if i < len(h_pressure) else pressure_hpa, pressure_hpa), 1)
        huv = max(0.0, round(_safe_float(h_uv[i] if i < len(h_uv) else 2.5, 2.5), 1))
        hvis_km = round(_safe_float(h_vis[i] if i < len(h_vis) else visibility_km * 1000.0, visibility_km * 1000.0) / 1000.0, 1)
        hprecip_mm = max(0.0, round(_safe_float(h_precip_mm[i] if i < len(h_precip_mm) else 0.0, 0.0), 2))
        hprecip_prob = max(0, min(100, int(round(_safe_float(h_probs[i] if i < len(h_probs) else 0, 0)))))

        hour_key = t_raw[:13]
        h_eaqi, h_pm25 = aqi_hourly_map.get(hour_key, (int(round(eaqi)), round(pm25, 1)))

        hourly_points.append(
            {
                "time": sanitize_text(label, max_len=10),
                "iso_time": sanitize_text(t_raw[:16], max_len=20),
                "temp_c": htemp_c,
                "feels_like_c": hfeels_c,
                "precip_prob": hprecip_prob,
                "precip_mm": hprecip_mm,
                "wind_kmh": hwind_kmh,
                "wind_gusts_kmh": hgusts_kmh,
                "humidity": hhum,
                "pressure_hpa": hpress,
                "uv_index": huv,
                "visibility_km": hvis_km,
                "eaqi": h_eaqi,
                "pm25": h_pm25,
                "icon": h_icon,
            }
        )

    d_dates = daily.get("time") if isinstance(daily.get("time"), list) else []
    d_max = daily.get("temperature_2m_max") if isinstance(daily.get("temperature_2m_max"), list) else []
    d_min = daily.get("temperature_2m_min") if isinstance(daily.get("temperature_2m_min"), list) else []
    d_feels = daily.get("apparent_temperature_max") if isinstance(daily.get("apparent_temperature_max"), list) else []
    d_codes = daily.get("weather_code") if isinstance(daily.get("weather_code"), list) else []
    d_uv = daily.get("uv_index_max") if isinstance(daily.get("uv_index_max"), list) else []
    d_prob = (
        daily.get("precipitation_probability_max")
        if isinstance(daily.get("precipitation_probability_max"), list)
        else []
    )

    daily_points: list[dict[str, Any]] = []
    for i in range(min(7, len(d_dates))):
        d_str = str(d_dates[i])
        try:
            parsed_date = dt.date.fromisoformat(d_str[:10])
            day_short = parsed_date.strftime("%a").upper()
            day_full = parsed_date.strftime("%A")
            day_formatted = parsed_date.strftime("%A %d, %b %Y")
        except ValueError:
            day_short = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")[i % 7]
            day_full = day_short.title()
            day_formatted = now_local.strftime("%A %d, %b %Y")

        dc = int(_safe_float(d_codes[i] if i < len(d_codes) else wmo, wmo))
        d_title, d_desc, d_icon, d_base_scene = WMO_MAP.get(
            dc, ("Partly Cloudy", "Variable clouds and mild breeze.", "cloud-sun", "partly")
        )
        hi_c = round(_safe_float(d_max[i] if i < len(d_max) else temp_c + 3, temp_c + 3), 1)
        lo_c = round(_safe_float(d_min[i] if i < len(d_min) else temp_c - 3, temp_c - 3), 1)
        fl_c = round(_safe_float(d_feels[i] if i < len(d_feels) else hi_c - 1.5, hi_c - 1.5), 1)
        d_scene, d_light = resolve_scene_variant(d_base_scene, True if i > 0 else is_day)

        daily_points.append(
            {
                "index": i,
                "date": sanitize_text(d_str[:10], max_len=12),
                "formatted_date": day_formatted,
                "day_short": day_short,
                "day_name": day_full,
                "high_c": hi_c,
                "low_c": lo_c,
                "feels_like_c": fl_c,
                "uv_max": round(_safe_float(d_uv[i] if i < len(d_uv) else 3.0, 3.0), 1),
                "precip_prob": int(round(_safe_float(d_prob[i] if i < len(d_prob) else 10, 10))),
                "condition_code": dc,
                "condition": d_title,
                "summary": d_desc,
                "icon": d_icon,
                "scene": d_scene,
                "is_light_scene": d_light,
                "is_today": i == 0,
            }
        )

    today_high = daily_points[0]["high_c"] if daily_points else round(temp_c + 3.0, 1)
    today_low = daily_points[0]["low_c"] if daily_points else round(temp_c - 3.0, 1)
    today_precip = daily_points[0]["precip_prob"] if daily_points else 15
    today_uv = daily_points[0]["uv_max"] if daily_points else 3.0

    formatted_date = now_local.strftime("%A %d, %b %Y")
    aqi_info = classify_aqi(eaqi)
    aqi_info["pm2_5"] = round(pm25, 1)

    return {
        "location": {
            "name": sanitize_text(name, max_len=80) or "Local Weather",
            "region": sanitize_text(region, max_len=80),
            "country": sanitize_text(country, max_len=80),
            "latitude": rlat,
            "longitude": rlon,
        },
        "current": {
            "temp_c": temp_c,
            "feels_like_c": feels_c,
            "high_c": today_high,
            "low_c": today_low,
            "humidity": humidity,
            "wind_kmh": wind_kmh,
            "wind_dir": wind_dir,
            "visibility_km": visibility_km,
            "pressure_hpa": pressure_hpa,
            "precip_prob": today_precip,
            "uv_index": today_uv,
            "wmo_code": wmo,
            "headline": headline,
            "description": description,
            "icon": icon,
            "scene": scene_key,
            "is_day": is_day,
            "is_light_scene": is_light_scene,
            "formatted_date": formatted_date,
        },
        "aqi": aqi_info,
        "hourly": hourly_points,
        "daily": daily_points,
    }


def build_offline_seed_weather(
    latitude: float = 51.23,
    longitude: float = 6.78,
    name: str = "Düsseldorf",
    region: str = "North Rhine-Westphalia",
    country: str = "Germany",
) -> dict[str, Any]:
    """Provides a deterministic complete 24h+7d local seed payload when offline with empty cache."""
    today = dt.date.today()
    d_times = [(today + dt.timedelta(days=i)).isoformat() for i in range(7)]
    now_hr = dt.datetime.now().replace(minute=0, second=0, microsecond=0)
    h_times = [(now_hr + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(24)]

    # Deterministic latitude-aware baseline temperature so cities vary realistically offline
    lat_offset = round((45.0 - abs(float(latitude))) * 0.25, 1)
    h_temps = [round(16.0 + lat_offset + 4.5 * math.sin((i - 5) * math.pi / 12.0), 1) for i in range(24)]
    h_feels = [round(t - 1.2 + 0.3 * math.cos(i * math.pi / 8.0), 1) for i, t in enumerate(h_temps)]
    h_probs = [25 + (i * 5) % 55 for i in range(24)]
    h_precip_mm = [round(0.4 if p > 55 else 0.1 if p > 35 else 0.0, 2) for p in h_probs]
    h_winds = [round(13.0 + 4.0 * math.sin(i * math.pi / 6.0), 1) for i in range(24)]
    h_gusts = [round(w * 1.55 + 2.0, 1) for w in h_winds]
    h_humidity = [int(round(64 + 12 * math.cos(i * math.pi / 10.0))) for i in range(24)]
    h_pressure = [round(1013.5 + 2.4 * math.sin(i * math.pi / 12.0), 1) for i in range(24)]
    h_uv = [round(max(0.0, 5.6 * math.sin((i - 4) * math.pi / 12.0)), 1) for i in range(24)]
    h_vis = [14000 - (i % 4) * 800 for i in range(24)]
    h_eaqi = [18 + (i * 2) % 24 for i in range(24)]
    h_pm25 = [round(5.4 + (i % 7) * 0.9, 1) for i in range(24)]

    raw_seed = {
        "current": {
            "time": h_times[0],
            "temperature_2m": h_temps[0],
            "apparent_temperature": h_feels[0],
            "is_day": 1 if 6 <= now_hr.hour <= 19 else 0,
            "relative_humidity_2m": h_humidity[0],
            "weather_code": 2,
            "wind_speed_10m": h_winds[0],
            "wind_direction_10m": 248,
            "surface_pressure": h_pressure[0],
        },
        "hourly": {
            "time": h_times,
            "temperature_2m": h_temps,
            "apparent_temperature": h_feels,
            "precipitation_probability": h_probs,
            "precipitation": h_precip_mm,
            "weather_code": [95 if i < 4 else 80 if i < 10 else 2 if i < 18 else 1 for i in range(24)],
            "wind_speed_10m": h_winds,
            "wind_gusts_10m": h_gusts,
            "relative_humidity_2m": h_humidity,
            "surface_pressure": h_pressure,
            "uv_index": h_uv,
            "visibility": h_vis,
        },
        "daily": {
            "time": d_times,
            "weather_code": [2, 80, 1, 0, 2, 61, 3],
            "temperature_2m_max": [round(max(h_temps) + d, 1) for d in (1.0, -1.0, 2.0, 3.5, 2.5, -0.5, -2.0)],
            "temperature_2m_min": [round(min(h_temps) + d, 1) for d in (-1.0, -2.0, -0.5, 1.0, 0.5, -1.5, -2.5)],
            "apparent_temperature_max": [round(max(h_temps) - 0.5 + d, 1) for d in (1.0, -1.0, 2.0, 3.5, 2.5, -0.5, -2.0)],
            "uv_index_max": [4.6, 3.8, 5.8, 6.8, 6.2, 4.1, 3.2],
            "precipitation_probability_max": [45, 68, 20, 5, 15, 58, 35],
        },
    }
    aqi_seed = {
        "current": {"european_aqi": h_eaqi[0], "pm2_5": h_pm25[0]},
        "hourly": {"time": h_times, "european_aqi": h_eaqi, "pm2_5": h_pm25},
    }
    payload = normalize_open_meteo_payload(
        raw_seed,
        latitude=latitude,
        longitude=longitude,
        name=name,
        region=region,
        country=country,
        eaqi=float(h_eaqi[0]),
        pm25=float(h_pm25[0]),
        aqi_data=aqi_seed,
    )
    payload["_offline_seed"] = True
    return payload
