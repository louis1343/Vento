"""Integration tests for HardenedLoopbackServer, Vault Lifecycle, City SVGs, and Isolated CLI Modes."""

from __future__ import annotations

import http.client
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from vento.app import HardenedLoopbackServer
from vento.cities_catalog import CONTINENT_REGIONAL_ASSETS, get_all_cities
from vento.engine import WeatherEngine
from vento.secrets import SecretVault
from vento.weather_api import build_offline_seed_weather

REPO_ROOT = Path(__file__).resolve().parents[2]


class _OfflineTestApiClient:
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
        return build_offline_seed_weather(
            latitude=latitude,
            longitude=longitude,
            name=name,
            region=region,
            country=country,
        )

    def search_cities(self, query: str, count: int = 8) -> list[dict]:
        return []


class LoopbackServerAndVaultIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "vento"
        self.vault = SecretVault(fallback_dir=self.data_dir, force_encrypted_fallback=True)
        self.engine = WeatherEngine(
            data_dir=self.data_dir,
            api_client=_OfflineTestApiClient(),  # type: ignore[arg-type]
            vault=self.vault,
        )
        self.server = HardenedLoopbackServer(self.engine)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.cookie = self._bootstrap_session()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self._tmp.cleanup()

    def _bootstrap_session(self) -> str:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(
                "GET",
                f"/?boot={self.server.bootstrap_nonce}",
                headers={"Host": f"127.0.0.1:{self.port}"},
            )
            resp = conn.getresponse()
            body = resp.read()
            self.assertEqual(resp.status, 200)
            self.assertIn(b"Vento", body)
            self.assertIn("default-src 'none'", resp.getheader("Content-Security-Policy", ""))
            set_cookie = resp.getheader("Set-Cookie", "")
            self.assertIn("vento_session=", set_cookie)
            self.assertIn("SameSite=Strict", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            return set_cookie.split(";", 1)[0]
        finally:
            conn.close()

    def _get(self, path: str, *, host: str | None = None, cookie: str | None = None) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            hdrs = {"Host": host or f"127.0.0.1:{self.port}"}
            if cookie is not None:
                hdrs["Cookie"] = cookie
            conn.request("GET", path, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, headers, data
        finally:
            conn.close()

    def _ipc(
        self,
        action: str,
        payload: dict | None = None,
        *,
        origin: str | None = None,
        sec_fetch_site: str = "same-origin",
        csrf: str | None = None,
        cookie: str | None = None,
    ) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            body = json.dumps({"action": action, "payload": payload or {}}).encode("utf-8")
            hdrs = {
                "Host": f"127.0.0.1:{self.port}",
                "Cookie": self.cookie if cookie is None else cookie,
                "Origin": origin if origin is not None else f"http://127.0.0.1:{self.port}",
                "Sec-Fetch-Site": sec_fetch_site,
                "Content-Type": "application/json",
                "Content-Length": str(len(body)),
                "X-Vento-CSRF": self.server.csrf_token if csrf is None else csrf,
            }
            conn.request("POST", "/api/ipc", body=body, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            if resp.status != 200:
                return resp.status, {"raw": raw.decode("utf-8", "replace")}
            return resp.status, json.loads(raw.decode("utf-8"))
        finally:
            conn.close()

    def test_loopback_hardening_and_all_city_svgs_served_200_ok(self) -> None:
        # Wrong Host rejected (DNS rebinding protection)
        st, _, _ = self._get("/", host="evil.example.com:8080", cookie=self.cookie)
        self.assertEqual(st, 403)

        # Unauthenticated GET rejected
        st, _, _ = self._get("/app.js", cookie=None)
        self.assertEqual(st, 403)

        # Path traversal rejected
        st, _, _ = self._get("/../engine.py", cookie=self.cookie)
        self.assertIn(st, (403, 404))

        # Wrong Origin / Sec-Fetch-Site / CSRF rejected on IPC
        st_orig, _ = self._ipc("get_state", origin="https://attacker.example.com")
        self.assertEqual(st_orig, 403)
        st_sfs, _ = self._ipc("get_state", sec_fetch_site="cross-site")
        self.assertEqual(st_sfs, 403)
        st_csrf, _ = self._ipc("get_state", csrf="bad-csrf-token")
        self.assertEqual(st_csrf, 403)

        # Core UI assets served 200 OK
        for rel in ("index.html", "styles.css", "app.js", "world_geo.js"):
            code, _, body = self._get(f"/{rel}", cookie=self.cookie)
            self.assertEqual(code, 200, f"Failed serving {rel}")
            self.assertGreater(len(body), 100)

        # Every catalog & regional picture_asset SVG is served 200 OK as image/svg+xml
        assets = sorted({c["picture_asset"] for c in get_all_cities()} | set(CONTINENT_REGIONAL_ASSETS.values()))
        for asset in assets:
            code, hdrs, body = self._get(f"/{asset}", cookie=self.cookie)
            self.assertEqual(code, 200, f"SVG not served 200 OK: {asset}")
            self.assertIn("image/svg+xml", hdrs.get("content-type", ""))
            self.assertIn(b"<svg", body)

    def test_full_vault_lifecycle_and_ipc_flows(self) -> None:
        # 1. Keyring auto-unlock initial state
        code, res = self._ipc("get_state")
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        state = res["data"]
        self.assertFalse(state["locked"])
        self.assertEqual(state["lock_mode"], "keyring")
        self.assertEqual(len(state["hourly"]), 24)
        self.assertTrue(state["apiVerification"]["forecastUrl"].startswith("https://api.open-meteo.com/v1/forecast?"))

        # 2. City view + day selection + favourites + history over IPC
        _, res_view = self._ipc(
            "view_city",
            {"name": "Sydney", "latitude": -33.87, "longitude": 151.21, "country": "Australia"},
        )
        self.assertTrue(res_view["ok"])
        self.assertEqual(res_view["data"]["location"]["name"], "Sydney")
        self.assertEqual(res_view["data"]["cityFacts"]["continent"], "Oceania")

        _, res_day = self._ipc("select_day", {"day_index": 2})
        self.assertTrue(res_day["ok"])
        self.assertEqual(res_day["data"]["selectedDayIndex"], 2)
        self.assertEqual(res_day["data"]["location"]["name"], "Sydney")

        _, res_save = self._ipc(
            "add_favourite",
            {"name": "Sydney", "latitude": -33.87, "longitude": 151.21, "country": "Australia"},
        )
        self.assertTrue(res_save["ok"])
        sydney_key = next(f["location_key"] for f in res_save["data"]["favourites"] if f["name"] == "Sydney")

        _, res_rm = self._ipc("remove_favourite", {"location_key": sydney_key})
        self.assertFalse(any(f["location_key"] == sydney_key for f in res_rm["data"]["favourites"]))

        _, res_clr = self._ipc("clear_history", {})
        self.assertEqual(res_clr["data"]["recentHistory"], [])

        # 3. Set vault passphrase -> lock -> locked get_state -> wrong pass fails -> unlock succeeds
        _, res_setp = self._ipc("set_vault_passphrase", {"new_passphrase": "Vento-Vault-Pass-123"})
        self.assertTrue(res_setp["ok"])
        self.assertEqual(res_setp["data"]["lock_mode"], "passphrase")

        _, res_lock = self._ipc("lock_vault", {})
        self.assertTrue(res_lock["ok"])
        self.assertTrue(res_lock["data"]["locked"])

        _, res_locked_state = self._ipc("get_state", {})
        self.assertTrue(res_locked_state["ok"])
        self.assertTrue(res_locked_state["data"]["locked"])
        self.assertEqual(res_locked_state["data"]["lock_mode"], "passphrase")

        _, res_bad_unlock = self._ipc("unlock_vault", {"passphrase": "wrong-passphrase-000"})
        self.assertFalse(res_bad_unlock["ok"])

        _, res_unlock = self._ipc("unlock_vault", {"passphrase": "Vento-Vault-Pass-123"})
        self.assertTrue(res_unlock["ok"])
        self.assertFalse(res_unlock["data"]["locked"])

        # 4. Set custom API config + secret API key -> encrypted in credentials.enc, never leaked in state or disk
        _, res_api = self._ipc(
            "set_api_config",
            {
                "api_provider": "open-meteo-custom",
                "api_custom_base_url": "https://customer-api.open-meteo.com/v1/forecast",
                "api_key": "vento_secret_key_integration_999",
            },
        )
        self.assertTrue(res_api["ok"])
        api_state = res_api["data"]
        self.assertTrue(api_state["security"]["hasCustomApiKey"])
        self.assertNotIn("vento_secret_key_integration_999", json.dumps(api_state))
        self.assertTrue(api_state["apiVerification"]["forecastUrl"].startswith("https://customer-api.open-meteo.com/v1/forecast?"))

        # Verify raw disk files contain zero plaintext secrets, city names, or coordinates
        for fpath in self.data_dir.rglob("*"):
            if fpath.is_file():
                self.assertEqual(stat.S_IMODE(os.stat(fpath).st_mode), 0o600)
                raw = fpath.read_bytes()
                for secret in (b"vento_secret_key_integration_999", b"D\xc3\xbcsseldorf", b"Zurich", b"51.23"):
                    self.assertNotIn(secret, raw, f"Plaintext leaked in {fpath}")

        # 5. Disable passphrase lock -> wrong passphrase rejected, correct reverts to keyring
        _, res_bad_dis = self._ipc("disable_vault_passphrase", {"current_passphrase": "wrong-passphrase-000"})
        self.assertFalse(res_bad_dis["ok"])

        _, res_dis = self._ipc("disable_vault_passphrase", {"current_passphrase": "Vento-Vault-Pass-123"})
        self.assertTrue(res_dis["ok"])
        self.assertEqual(res_dis["data"]["lock_mode"], "keyring")


class IsolatedCliIntegrationTests(unittest.TestCase):
    def _run_cli(
        self,
        args: list[str],
        env: dict[str, str],
        pass_fds: tuple[int, ...] = (),
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "vento.app", *args],
            cwd=str(REPO_ROOT),
            env=env,
            pass_fds=pass_fds,
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )

    def test_clean_isolated_home_cli_and_passphrase_fd_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            home_dir = tmp_path / "home"
            xdg_data = tmp_path / "xdg_data"
            home_dir.mkdir(parents=True)
            xdg_data.mkdir(parents=True)

            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(home_dir),
                "XDG_DATA_HOME": str(xdg_data),
                "PYTHONPATH": str(REPO_ROOT / "src"),
                # Isolate from host desktop D-Bus keyring so tests never touch user keyring
                "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent",
            }

            # 1. --version
            ver = self._run_cli(["--version"], env)
            self.assertEqual(ver.returncode, 0)
            self.assertIn("Vento 2.0.0", ver.stdout)

            # 2. --status-json (initializes encrypted local store cleanly)
            st_proc = self._run_cli(["--status-json"], env)
            self.assertEqual(st_proc.returncode, 0, st_proc.stderr)
            status_obj = json.loads(st_proc.stdout)
            self.assertFalse(status_obj["locked"])
            self.assertEqual(len(status_obj["hourly"]), 24)
            self.assertTrue(status_obj["apiVerification"]["forecastUrl"].startswith("https://"))

            # 3. --refresh-widget & --widget-payload
            ref_proc = self._run_cli(["--refresh-widget"], env)
            self.assertEqual(ref_proc.returncode, 0, ref_proc.stderr)
            self.assertTrue((xdg_data / "vento" / "widget-state.enc").is_file())

            wp_proc = self._run_cli(["--widget-payload"], env)
            self.assertEqual(wp_proc.returncode, 0, wp_proc.stderr)
            wp_obj = json.loads(wp_proc.stdout)
            self.assertFalse(wp_obj.get("locked", False))
            self.assertIn("unified", wp_obj)
            self.assertTrue(wp_obj["unified"]["location"]["name"])

            # 4. Enable passphrase protection on that isolated vault, then test locked CLI behavior
            data_dir = xdg_data / "vento"
            vault = SecretVault(fallback_dir=data_dir, force_encrypted_fallback=True)
            engine = WeatherEngine(
                data_dir=data_dir,
                api_client=_OfflineTestApiClient(),  # type: ignore[arg-type]
                vault=vault,
            )
            engine.set_vault_passphrase("CLI-Passphrase-2026!")

            # Locked --refresh-widget MUST return 0 and NOT fail systemd timer or overwrite store
            store_before = (data_dir / "vento.store.enc").read_bytes()
            locked_ref = self._run_cli(["--refresh-widget"], env)
            self.assertEqual(locked_ref.returncode, 0)
            self.assertIn("Vault locked", locked_ref.stdout)
            self.assertEqual((data_dir / "vento.store.enc").read_bytes(), store_before)

            # Locked --status-json and --widget-payload report locked: true cleanly
            locked_st = self._run_cli(["--status-json"], env)
            self.assertEqual(locked_st.returncode, 0)
            self.assertTrue(json.loads(locked_st.stdout)["locked"])

            locked_wp = self._run_cli(["--widget-payload"], env)
            self.assertEqual(locked_wp.returncode, 0)
            self.assertTrue(json.loads(locked_wp.stdout)["locked"])

            # --passphrase-fd unlocks cleanly via pipe without exposing secret on argv
            r_fd, w_fd = os.pipe()
            try:
                os.write(w_fd, b"CLI-Passphrase-2026!\n")
                os.close(w_fd)
                w_fd = -1
                unlocked_st = self._run_cli(["--passphrase-fd", str(r_fd), "--status-json"], env, pass_fds=(r_fd,))
            finally:
                if w_fd >= 0:
                    os.close(w_fd)
                os.close(r_fd)

            self.assertEqual(unlocked_st.returncode, 0, unlocked_st.stderr)
            unlocked_obj = json.loads(unlocked_st.stdout)
            self.assertFalse(unlocked_obj["locked"])
            self.assertIn("location", unlocked_obj)

            # Wrong passphrase via --passphrase-fd exits non-zero cleanly
            r_fd2, w_fd2 = os.pipe()
            try:
                os.write(w_fd2, b"Wrong-Pass-999\n")
                os.close(w_fd2)
                w_fd2 = -1
                bad_unlock = self._run_cli(["--passphrase-fd", str(r_fd2), "--status-json"], env, pass_fds=(r_fd2,))
            finally:
                if w_fd2 >= 0:
                    os.close(w_fd2)
                os.close(r_fd2)
            self.assertNotEqual(bad_unlock.returncode, 0)
            self.assertEqual((data_dir / "vento.store.enc").read_bytes(), store_before)


if __name__ == "__main__":
    unittest.main()
