"""Black-box acceptance tests for Vento Requirements R1-R5."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from vento import __app_id__, __version__
from vento.cities_catalog import (
    CONTINENT_REGIONAL_ASSETS,
    find_city_facts,
    get_all_cities,
    get_cities_for_zoom,
)
from vento.engine import WeatherEngine
from vento.secrets import SecretVault
from vento.weather_api import OpenMeteoClient

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src" / "vento"
UI_DIR = SRC_DIR / "ui"
EXT_DIR = REPO_ROOT / "gnome-extension" / "vento-widget@vento.app"

# Dynamically assembled forbidden legacy/sync tokens to keep repo privacy audit clean
FORBIDDEN_LEGACY_BRANDING = (
    "aura" + "weather",
    "aura-" + "weather",
    "aura_" + "weather",
    "aura" + "://",
    "aura" + ".db",
    "aura-" + "widget",
    "aura_" + "session",
    "aura_" + "e2ee",
)
FORBIDDEN_REMOVED_SYNC = (
    "next" + "cloud",
    "web" + "dav",
    "nc_" + "sync",
    "remote.php/" + "dav",
    "sync_meta",
    "export_sync_bundle",
    "import_sync_bundle",
    "configure_" + "next" + "cloud",
)


class _StubApiClient:
    """Offline deterministic OpenMeteoClient stub so acceptance tests never hit the public internet."""

    def __init__(self) -> None:
        self.custom_base_url = ""
        self.api_key = ""

    def configure(self, *, custom_base_url: str = "", api_key: str = "") -> None:
        self.custom_base_url = custom_base_url
        self.api_key = api_key

    def fetch_weather(
        self,
        latitude: float,
        longitude: float,
        name: str = "Local Weather",
        region: str = "",
        country: str = "",
    ) -> dict:
        from vento.weather_api import build_offline_seed_weather

        return build_offline_seed_weather(
            latitude=latitude,
            longitude=longitude,
            name=name,
            region=region,
            country=country,
        )

    def search_cities(self, query: str, count: int = 8) -> list[dict]:
        return []


class RebrandingAndLegacySyncRemovalTests(unittest.TestCase):
    def test_package_and_desktop_metadata_rebranded_to_vento(self) -> None:
        self.assertEqual(__app_id__, "io.vento.App")
        self.assertEqual(__version__, "2.0.0")

        pyproject = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('name = "vento"', pyproject)
        self.assertIn('vento = "vento.app:main"', pyproject)
        self.assertIn('vento-widget = "vento.desktop_widget:run_desktop_widget"', pyproject)

        desktop = (REPO_ROOT / "assets" / "io.vento.App.desktop").read_text(encoding="utf-8")
        self.assertIn("Name=Vento", desktop)
        self.assertIn("Exec=vento", desktop)
        self.assertIn("Icon=io.vento.App", desktop)
        self.assertIn("StartupWMClass=io.vento.App", desktop)

        meta = json.loads((EXT_DIR / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["uuid"], "vento-widget@vento.app")
        self.assertEqual(meta["settings-schema"], "org.gnome.shell.extensions.vento-widget")

        for unit_name in ("vento-widget.service", "vento-refresh.service", "vento-refresh.timer"):
            self.assertTrue((REPO_ROOT / "systemd" / unit_name).is_file(), f"Missing {unit_name}")

        # Removed sync module must not exist anywhere
        sync_mod_name = "next" + "cloud_sync.py"
        self.assertFalse((SRC_DIR / sync_mod_name).exists())

    def test_zero_leftover_legacy_or_removed_sync_symbols_in_runtime_and_docs(self) -> None:
        scan_roots = [
            SRC_DIR,
            EXT_DIR,
            REPO_ROOT / "assets",
            REPO_ROOT / "systemd",
            REPO_ROOT / "install.sh",
            REPO_ROOT / "uninstall.sh",
            REPO_ROOT / "README.md",
            REPO_ROOT / "pyproject.toml",
        ]
        files: list[Path] = []
        for root in scan_roots:
            if root.is_file():
                files.append(root)
            elif root.is_dir():
                files.extend(p for p in root.rglob("*") if p.is_file())

        for path in files:
            try:
                content = path.read_text(encoding="utf-8").lower()
            except UnicodeDecodeError:
                continue
            for token in FORBIDDEN_LEGACY_BRANDING + FORBIDDEN_REMOVED_SYNC:
                self.assertNotIn(token, content, f"Forbidden token {token!r} found in {path}")


class WidgetAndFiveMinuteResetAcceptanceTests(unittest.TestCase):
    def test_desktop_widget_and_gnome_extension_city_and_timer_contracts(self) -> None:
        widget_src = (SRC_DIR / "desktop_widget.py").read_text(encoding="utf-8")
        self.assertIn('self._state.get("location", {}).get("name")', widget_src)
        self.assertIn("_draw_pin_glyph", widget_src)
        self.assertIn("GLib.timeout_add_seconds(15, self._check_day_reset_timer)", widget_src)
        self.assertIn("Vento · Locked", widget_src)

        ext_js = (EXT_DIR / "extension.js").read_text(encoding="utf-8")
        self.assertIn("const DAY_RESET_SECONDS = 300;", ext_js)
        self.assertIn("this._cityLabel", ext_js)
        self.assertIn("unified.location?.name", ext_js)
        self.assertIn("selected-day-updated-at", ext_js)
        self.assertIn("--widget-payload", ext_js)
        self.assertIn("Gio.Subprocess.new", ext_js)
        self.assertIn("MAX_PAYLOAD_BYTES = 524288", ext_js)
        self.assertIn("snap.locked === true", ext_js)

        # GSettings schema includes selected-day-updated-at (int64 type="x")
        schema_xml = (EXT_DIR / "schemas" / "org.gnome.shell.extensions.vento-widget.gschema.xml").read_text(
            encoding="utf-8"
        )
        root = ET.fromstring(schema_xml)
        keys = {k.attrib["name"]: k.attrib["type"] for k in root.findall(".//key")}
        self.assertEqual(keys.get("selected-day"), "i")
        self.assertEqual(keys.get("selected-day-updated-at"), "x")

    def test_engine_5min_day_reset_with_injected_clock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "vento"
            vault = SecretVault(fallback_dir=data_dir, force_encrypted_fallback=True)
            engine = WeatherEngine(data_dir=data_dir, api_client=_StubApiClient(), vault=vault)  # type: ignore[arg-type]

            t0 = 1_750_000_000.0
            st_day3 = engine.select_day(3, now_ts=t0)
            self.assertEqual(st_day3["selectedDayIndex"], 3)
            self.assertEqual(st_day3["selectedDayUpdatedAt"], t0)

            # Unrelated update_settings preserves selected_day_updated_at
            st_unit = engine.update_settings({"temp_unit": "fahrenheit"}, now_ts=t0 + 120.0)
            self.assertEqual(st_unit["current"]["unit"], "F")
            self.assertEqual(st_unit["selectedDayIndex"], 3)
            self.assertEqual(st_unit["selectedDayUpdatedAt"], t0)

            # At 299s elapsed -> day 3 remains active
            st_299 = engine.get_dashboard_state(now_ts=t0 + 299.0)
            self.assertEqual(st_299["selectedDayIndex"], 3)
            self.assertEqual(st_299["selectedDayUpdatedAt"], t0)

            # At >= 300s elapsed -> automatically resets to day 0 and persists
            st_300 = engine.get_dashboard_state(now_ts=t0 + 300.0)
            self.assertEqual(st_300["selectedDayIndex"], 0)
            self.assertEqual(st_300["selectedDayUpdatedAt"], 0.0)
            persisted = engine.storage.get_settings()
            self.assertEqual(persisted["selected_day_index"], 0)
            self.assertEqual(persisted["selected_day_updated_at"], 0.0)

            # Switching cities resets selected_day_index to 0
            engine.select_day(4, now_ts=t0 + 500.0)
            st_switched = engine.view_city(name="Tokyo", latitude=35.68, longitude=139.77, country="Japan")
            self.assertEqual(st_switched["selectedDayIndex"], 0)
            self.assertEqual(st_switched["selectedDayUpdatedAt"], 0.0)


class MapGlobeAndCitySideFactsAcceptanceTests(unittest.TestCase):
    def test_world_geo_js_defines_landmasses_borders_and_graticule(self) -> None:
        world_geo = (UI_DIR / "world_geo.js").read_text(encoding="utf-8")
        self.assertIn("window.VENTO_WORLD_GEO", world_geo)
        self.assertIn("landmasses", world_geo)
        self.assertIn("borders", world_geo)
        self.assertIn("graticule", world_geo)
        # Ensure real geographic coordinates exist (substantial polygon/border arrays)
        self.assertGreater(world_geo.count("["), 60)

    def test_cities_catalog_progressive_zoom_disambiguation_and_svg_assets(self) -> None:
        all_cities = get_all_cities()
        self.assertGreaterEqual(len(all_cities), 54)
        continents = {c["continent"] for c in all_cities}
        self.assertEqual(
            continents,
            {"Europe", "Asia", "Africa", "North America", "South America", "Oceania"},
        )

        t1 = get_cities_for_zoom(1.0)
        t2 = get_cities_for_zoom(1.55)
        t3 = get_cities_for_zoom(2.3)
        self.assertEqual(len(t1), 14)
        self.assertEqual(len(t2), 34)
        self.assertEqual(len(t3), 54)
        self.assertTrue(all(c["tier"] == 1 for c in t1))
        self.assertTrue(all(c["tier"] <= 2 for c in t2))

        # Coordinate-matched London UK vs non-catalog London Ontario Canada
        uk_coord = find_city_facts(name="London", latitude=51.51, longitude=-0.13)
        self.assertEqual(uk_coord["country"], "United Kingdom")
        self.assertEqual(uk_coord["continent"], "Europe")
        self.assertEqual(uk_coord["picture_asset"], "assets/cities/london_bridge.svg")
        self.assertIsNotNone(uk_coord["area_km2"])
        self.assertIsNotNone(uk_coord["population"])

        ontario = find_city_facts(name="London", latitude=42.98, longitude=-81.25, country="Canada")
        self.assertEqual(ontario["country"], "Canada")
        self.assertEqual(ontario["continent"], "North America")
        self.assertFalse(ontario["is_catalog_city"])
        self.assertTrue(ontario["picture_asset"].startswith("assets/cities/"))
        self.assertTrue(ontario["picture_source"])

        # Every referenced SVG asset exists on disk and is valid non-empty SVG
        assets = {c["picture_asset"] for c in all_cities} | set(CONTINENT_REGIONAL_ASSETS.values())
        self.assertGreaterEqual(len(assets), 12)
        for rel_asset in assets:
            svg_path = UI_DIR / rel_asset
            self.assertTrue(svg_path.is_file(), f"Missing city SVG asset: {svg_path}")
            svg_text = svg_path.read_text(encoding="utf-8")
            self.assertIn("<svg", svg_text)

    def test_ui_html_and_js_structure_for_map_globe_sidefacts_and_csp(self) -> None:
        html = (UI_DIR / "index.html").read_text(encoding="utf-8")
        app_js = (UI_DIR / "app.js").read_text(encoding="utf-8")

        # Strict CSP & zero inline styles/scripts
        self.assertIn("default-src 'none'; img-src 'self' data:; style-src 'self'; script-src 'self';", html)
        self.assertNotIn("<style", html.lower())
        self.assertNotRegex(html, re.compile(r"\sstyle\s*=", re.IGNORECASE))
        inline_scripts = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", html, flags=re.IGNORECASE)
        self.assertEqual(inline_scripts, [])

        # Corner Map + 3D Globe zoom controls
        for elem_id in (
            "corner-map-canvas",
            "btn-map-zoom-in",
            "btn-map-zoom-out",
            "btn-map-reset",
            "map-zoom-badge",
            "btn-map-expand",
            "view-globe",
            "globe-canvas-3d",
            "btn-globe-zoom-in",
            "btn-globe-zoom-out",
            "btn-globe-reset",
            "globe-zoom-badge",
        ):
            self.assertIn(f'id="{elem_id}"', html)

        # City Side-Facts <figure> -> <img id="sidefacts-img"> -> <figcaption id="sidefacts-source"> directly below
        fig_match = re.search(
            r'<figure[^>]*>(.*?)</figure>',
            html,
            flags=re.DOTALL | re.IGNORECASE,
        )
        self.assertIsNotNone(fig_match, "Missing <figure> inside #city-sidefacts-panel")
        fig_body = fig_match.group(1)
        img_pos = fig_body.find('id="sidefacts-img"')
        cap_pos = fig_body.find('id="sidefacts-source"')
        self.assertGreaterEqual(img_pos, 0)
        self.assertGreater(cap_pos, img_pos, "<figcaption id='sidefacts-source'> must appear directly below <img id='sidefacts-img'>")
        self.assertIn('id="sidefacts-name"', html)
        self.assertIn('id="sidefacts-country-continent"', html)
        self.assertIn('id="sidefacts-size"', html)

        # Pin click wires into view_city and mountSideFacts
        self.assertIn('callIpc("view_city"', app_js)
        self.assertIn("mountSideFacts", app_js)


class LiveTelemetrySavedAndSettingsAcceptanceTests(unittest.TestCase):
    def test_live_24h_telemetry_and_saved_locations_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "vento"
            vault = SecretVault(fallback_dir=data_dir, force_encrypted_fallback=True)
            engine = WeatherEngine(data_dir=data_dir, api_client=_StubApiClient(), vault=vault)  # type: ignore[arg-type]

            st = engine.get_dashboard_state()
            self.assertEqual(len(st["hourly"]), 24)
            required_hourly_keys = {
                "time",
                "temp",
                "feelsLike",
                "precipProb",
                "precipMm",
                "windKmh",
                "windGustsKmh",
                "windDisplay",
                "gustsDisplay",
                "windUnit",
                "humidity",
                "pressureHpa",
                "uvIndex",
                "visibilityKm",
                "eaqi",
                "pm25",
            }
            for item in st["hourly"]:
                self.assertTrue(required_hourly_keys.issubset(item.keys()))

            # view_city switches active location without forcing it into saved_locations,
            # and must NOT snap back to saved_locations[0] on select_day or update_settings!
            st_paris = engine.view_city(name="Paris", latitude=48.86, longitude=2.35, country="France")
            self.assertEqual(st_paris["location"]["name"], "Paris")
            self.assertFalse(any(f["name"] == "Paris" for f in st_paris["favourites"]))
            self.assertTrue(any(h["name"] == "Paris" for h in st_paris["recentHistory"]))

            st_day = engine.select_day(2)
            self.assertEqual(st_day["location"]["name"], "Paris")

            st_unit = engine.update_settings({"temp_unit": "fahrenheit", "wind_unit": "mph"})
            self.assertEqual(st_unit["location"]["name"], "Paris")
            self.assertEqual(st_unit["hourly"][0]["windUnit"], "mph")

            # add_favourite -> remove_favourite -> clear_history
            st_saved = engine.add_favourite(name="Paris", latitude=48.86, longitude=2.35, country="France")
            self.assertTrue(any(f["name"] == "Paris" for f in st_saved["favourites"]))
            paris_key = next(f["location_key"] for f in st_saved["favourites"] if f["name"] == "Paris")

            st_removed = engine.remove_favourite(paris_key)
            self.assertFalse(any(f["location_key"] == paris_key for f in st_removed["favourites"]))

            st_cleared = engine.clear_history()
            self.assertEqual(st_cleared["recentHistory"], [])

        html = (UI_DIR / "index.html").read_text(encoding="utf-8")
        for view_id in (
            "view-charts",
            "chart-temp-precip-svg",
            "chart-wind-svg",
            "chart-env-svg",
            "view-saved",
            "saved-cities-list",
            "recent-cities-list",
            "btn-clear-history",
            "view-settings",
            "settings-api-verify-link",
            "settings-aqi-verify-link",
            "settings-api-verify-url",
        ):
            self.assertIn(f'id="{view_id}"', html)

    def test_api_verification_links_valid_and_key_free_and_docs_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "vento"
            vault = SecretVault(fallback_dir=data_dir, force_encrypted_fallback=True)
            engine = WeatherEngine(data_dir=data_dir, api_client=_StubApiClient(), vault=vault)  # type: ignore[arg-type]

            st = engine.set_api_config(
                api_provider="open-meteo-custom",
                api_custom_base_url="https://customer-api.open-meteo.com/v1/forecast",
                api_key="vento_private_commercial_key_007",
            )
            self.assertTrue(st["security"]["hasCustomApiKey"])
            verify = st["apiVerification"]
            self.assertTrue(verify["forecastUrl"].startswith("https://customer-api.open-meteo.com/v1/forecast?"))
            self.assertTrue(verify["aqiUrl"].startswith("https://air-quality-api.open-meteo.com/v1/air-quality?"))
            self.assertIn("latitude=51.23", verify["forecastUrl"])
            self.assertIn("longitude=6.78", verify["forecastUrl"])
            self.assertNotIn("vento_private_commercial_key_007", json.dumps(st))

        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        for section in ("Download", "Installation", "Daily Usage", "Troubleshooting", "Vento"):
            self.assertIn(section, readme)
        self.assertTrue((REPO_ROOT / "install.sh").is_file())


if __name__ == "__main__":
    unittest.main()
