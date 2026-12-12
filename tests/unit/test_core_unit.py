"""Core unit tests for Vento crypto, security, geolocation, storage, and Open-Meteo telemetry."""

from __future__ import annotations

import json
import os
import secrets
import stat
import tempfile
import unittest
from pathlib import Path

from vento.crypto import (
    DEFAULT_CIPHER,
    KDF_ID,
    CryptoIntegrityError,
    chacha20_poly1305_decrypt,
    chacha20_poly1305_encrypt,
    decrypt_bytes_with_key,
    decrypt_json_payload,
    decrypt_json_with_key,
    derive_key_scrypt,
    encrypt_bytes_with_key,
    encrypt_json_payload,
    encrypt_json_with_key,
)
from vento.geolocation import detect_user_position, round_coordinates
from vento.secrets import SecretVault, VaultLockedError
from vento.security import (
    MAX_JSON_DEPTH,
    SecurityViolationError,
    atomic_write_secure,
    ensure_secure_dir,
    redact_url_secrets,
    safe_json_loads,
    sanitize_text,
    validate_outbound_url,
)
from vento.storage import (
    DAY_SELECTION_RESET_SECONDS,
    RECENT_HISTORY_MAX,
    LocalStorage,
    make_location_key,
    resolve_effective_day,
)
from vento.weather_api import (
    OpenMeteoClient,
    RedactedRequestError,
    build_offline_seed_weather,
    build_verification_links,
    classify_aqi,
    normalize_open_meteo_payload,
)


class CryptoUnitTests(unittest.TestCase):
    def test_rfc8439_chacha20_poly1305_vector(self) -> None:
        key = bytes.fromhex(
            "808182838485868788898a8b8c8d8e8f909192939495969798999a9b9c9d9e9f"
        )
        nonce = bytes.fromhex("070000004041424344454647")
        aad = bytes.fromhex("50515253c0c1c2c3c4c5c6c7")
        pt = (
            b"Ladies and Gentlemen of the class of '99: "
            b"If I could offer you only one tip for the future, sunscreen would be it."
        )
        expected_ct = bytes.fromhex(
            "d31a8d34648e60db7b86afbc53ef7ec2a4aded51296e08fea9e2b5a736ee62d6"
            "3dbea45e8ca9671282fafb69da92728b1a71de0a9e060b2905d6a5b67ecd3b36"
            "92ddbd7f2d778b8c9803aee328091b58fab324e4fad675945585808b4831d7bc"
            "3ff4def08e4b7a9de576d26586cec64b6116"
        )
        expected_tag = bytes.fromhex("1ae10b594f09e26a7e902ecbd0600691")

        out = chacha20_poly1305_encrypt(key, nonce, pt, aad)
        self.assertEqual(out[:-16], expected_ct)
        self.assertEqual(out[-16:], expected_tag)
        self.assertEqual(chacha20_poly1305_decrypt(key, nonce, out, aad), pt)

    def test_raw_key_envelope_aad_domain_and_tamper_detection(self) -> None:
        key = secrets.token_bytes(32)
        env = encrypt_bytes_with_key(b"secret-weather-state", key, purpose="store")
        self.assertTrue(env["vento_enc"])
        self.assertEqual(env["version"], 1)
        self.assertEqual(env["purpose"], "store")
        self.assertEqual(env["alg"], DEFAULT_CIPHER)

        self.assertEqual(decrypt_bytes_with_key(env, key, expected_purpose="store"), b"secret-weather-state")

        # Cross-purpose substitution must fail
        with self.assertRaises(CryptoIntegrityError):
            decrypt_bytes_with_key(env, key, expected_purpose="widget")

        tampered = dict(env)
        tampered["purpose"] = "widget"
        with self.assertRaises(CryptoIntegrityError):
            decrypt_bytes_with_key(tampered, key, expected_purpose="widget")

        # Wrong key must fail
        with self.assertRaises(CryptoIntegrityError):
            decrypt_bytes_with_key(env, secrets.token_bytes(32), expected_purpose="store")

        # Ciphertext bit-flip must fail
        ct_bytes = bytearray(env["ciphertext"].encode("ascii"))
        ct_bytes[0] = ord("A") if ct_bytes[0] != ord("A") else ord("B")
        bad_ct = dict(env, ciphertext=ct_bytes.decode("ascii"))
        with self.assertRaises(CryptoIntegrityError):
            decrypt_bytes_with_key(bad_ct, key, expected_purpose="store")

    def test_passphrase_scrypt_and_json_envelope(self) -> None:
        salt = secrets.token_bytes(16)
        k1 = derive_key_scrypt("correct-horse-battery", salt)
        k2 = derive_key_scrypt("correct-horse-battery", salt)
        self.assertEqual(len(k1), 32)
        self.assertEqual(k1, k2)

        with self.assertRaises(ValueError):
            derive_key_scrypt("short", salt)
        with self.assertRaises(ValueError):
            derive_key_scrypt("valid-passphrase", b"short")

        payload = {"dek": "abc123", "mode": "passphrase"}
        env = encrypt_json_payload(payload, "correct-horse-battery", purpose="keywrap")
        self.assertEqual(env["kdf"], KDF_ID)
        self.assertEqual(decrypt_json_payload(env, "correct-horse-battery", expected_purpose="keywrap"), payload)

        with self.assertRaises(CryptoIntegrityError):
            decrypt_json_payload(env, "wrong-passphrase-123", expected_purpose="keywrap")

        key = secrets.token_bytes(32)
        jenv = encrypt_json_with_key({"city": "Zurich"}, key, purpose="credentials")
        self.assertEqual(decrypt_json_with_key(jenv, key, expected_purpose="credentials"), {"city": "Zurich"})


class SecurityUnitTests(unittest.TestCase):
    def test_sanitize_text_and_redact_url_secrets(self) -> None:
        self.assertEqual(sanitize_text("  <b>Düsseldorf</b>\x00\n ", max_len=20), "bDüsseldorf/b")
        self.assertEqual(len(sanitize_text("a" * 200, max_len=30)), 30)

        leaked = (
            "HTTP Error 401 for https://user:topsecret@api.example.com/v1/forecast"
            "?latitude=51.23&apikey=demo_key_998877&token=tok_554433 with Bearer abcdef123456"
        )
        redacted = redact_url_secrets(leaked)
        self.assertNotIn("topsecret", redacted)
        self.assertNotIn("demo_key_998877", redacted)
        self.assertNotIn("tok_554433", redacted)
        self.assertNotIn("abcdef123456", redacted)
        self.assertIn("[REDACTED]", redacted)

    def test_validate_outbound_url_ssrf_and_protocol_blocks(self) -> None:
        parsed = validate_outbound_url("https://api.open-meteo.com/v1/forecast", resolve_dns=False)
        self.assertEqual(parsed.scheme, "https")
        self.assertEqual(parsed.hostname, "api.open-meteo.com")

        # SSRF / protocol / credential / query / fragment rejections
        blocked_urls = [
            "http://api.open-meteo.com/v1/forecast",
            "file:///etc/passwd",
            "ftp://example.com/file",
            "https://user:pass@api.example.com/v1/forecast",
            "https://api.open-meteo.com/v1/forecast?apikey=123",
            "https://api.open-meteo.com/v1/forecast#frag",
            "https://localhost/v1/forecast",
            "https://metadata.google.internal/computeMetadata/v1/",
            "https://127.0.0.1/v1/forecast",
            "https://169.254.169.254/latest/meta-data/",  # SSRF metadata IP blocked
            "https://10.0.0.1/internal",  # SSRF RFC1918 private IP blocked
            "https://172.16.0.5/internal",  # SSRF RFC1918 private IP blocked
            "https://192.168.1.1/internal",  # SSRF RFC1918 private IP blocked
            "https://100.64.0.1/cgnat",  # SSRF CGNAT IP blocked
        ]
        for bad in blocked_urls:
            with self.subTest(url=bad):
                with self.assertRaises(SecurityViolationError):
                    validate_outbound_url(bad, resolve_dns=False)

    def test_safe_json_loads_defenses(self) -> None:
        nested: dict[str, object] = {}
        cur = nested
        for _ in range(MAX_JSON_DEPTH + 2):
            nxt: dict[str, object] = {}
            cur["a"] = nxt
            cur = nxt
        with self.assertRaises(SecurityViolationError):
            safe_json_loads(json.dumps(nested))

        with self.assertRaises(SecurityViolationError):
            safe_json_loads('{"__proto__": {"admin": true}}')

        with self.assertRaises(SecurityViolationError):
            safe_json_loads('{"ok": true}', max_bytes=4)

    def test_atomic_write_secure_permissions_and_symlink_refusal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = ensure_secure_dir(Path(tmp) / "vento_data")
            self.assertEqual(stat.S_IMODE(os.stat(sdir).st_mode), 0o700)

            target = sdir / "secret.enc"
            atomic_write_secure(target, b'{"vento_enc":true}', mode=0o600)
            self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o600)

            sym = sdir / "sym.enc"
            sym.symlink_to(target)
            with self.assertRaises(SecurityViolationError):
                atomic_write_secure(sym, b"overwrite", mode=0o600)


class GeolocationUnitTests(unittest.TestCase):
    def test_round_coordinates_and_consent_gate(self) -> None:
        self.assertEqual(round_coordinates(51.227741, 6.773456), (51.23, 6.77))
        self.assertEqual(round_coordinates(48.8566, 2.3522, decimals=5), (48.86, 2.35))
        with self.assertRaises(SecurityViolationError):
            round_coordinates(91.0, 0.0)
        with self.assertRaises(SecurityViolationError):
            round_coordinates(0.0, 181.0)
        with self.assertRaises(SecurityViolationError):
            round_coordinates(float("nan"), 0.0)

        self.assertIsNone(detect_user_position(geo_consent=False, ip_fallback_consent=True))


class StorageAndVaultUnitTests(unittest.TestCase):
    def test_resolve_effective_day_5min_contract(self) -> None:
        base = 1_700_000_000.0
        self.assertEqual(resolve_effective_day({"selected_day_index": 0}, now_ts=base), (0, False))
        self.assertEqual(
            resolve_effective_day({"selected_day_index": 3, "selected_day_updated_at": 0.0}, now_ts=base),
            (0, True),
        )
        self.assertEqual(
            resolve_effective_day(
                {"selected_day_index": 3, "selected_day_updated_at": base},
                now_ts=base + DAY_SELECTION_RESET_SECONDS - 1,
            ),
            (3, False),
        )
        self.assertEqual(
            resolve_effective_day(
                {"selected_day_index": 3, "selected_day_updated_at": base},
                now_ts=base + DAY_SELECTION_RESET_SECONDS,
            ),
            (0, True),
        )

    def test_local_storage_zero_plaintext_permissions_and_settings_clock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "vento"
            vault = SecretVault(fallback_dir=data_dir, force_encrypted_fallback=True)
            store = LocalStorage(data_dir=data_dir, vault=vault)

            self.assertFalse(store.is_locked())
            self.assertEqual(store.lock_mode, "keyring")
            self.assertEqual(stat.S_IMODE(os.stat(data_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(store.store_path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(vault.vault_meta_path).st_mode), 0o600)

            # No plaintext SQLite or JSON user data files
            self.assertEqual(list(data_dir.glob("*.db*")), [])
            self.assertFalse((data_dir / "widget-state.json").exists())

            # Raw store bytes must not expose starter city names or coordinates
            raw_store = store.store_path.read_bytes()
            for needle in (b"D\xc3\xbcsseldorf", b"Berlin", b"Zurich", b"51.23", b"6.78", b"open-meteo"):
                self.assertNotIn(needle, raw_store)

            # Clock-injected selected_day_updated_at behavior
            s1 = store.update_settings({"selected_day_index": 3}, now_ts=1000.0)
            self.assertEqual(s1["selected_day_index"], 3)
            self.assertEqual(s1["selected_day_updated_at"], 1000.0)

            s2 = store.update_settings({"temp_unit": "fahrenheit"}, now_ts=1120.0)
            self.assertEqual(s2["temp_unit"], "fahrenheit")
            self.assertEqual(s2["selected_day_index"], 3)
            self.assertEqual(s2["selected_day_updated_at"], 1000.0)

            s3 = store.update_settings({"selected_day_index": 0}, now_ts=1305.0)
            self.assertEqual(s3["selected_day_index"], 0)
            self.assertEqual(s3["selected_day_updated_at"], 0.0)

    def test_fail_closed_and_passphrase_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "vento"
            vault = SecretVault(fallback_dir=data_dir, force_encrypted_fallback=True)
            store = LocalStorage(data_dir=data_dir, vault=vault)
            store.add_favourite("Tokyo", 35.68, 139.77, country="Japan", continent="Asia")
            store.set_api_key("vento_test_secret_key_9988")
            original_store_bytes = store.store_path.read_bytes()

            # Credentials must also be encrypted with zero plaintext API key on disk
            self.assertTrue(vault.credentials_path.exists())
            self.assertEqual(stat.S_IMODE(os.stat(vault.credentials_path).st_mode), 0o600)
            self.assertNotIn(b"vento_test_secret_key_9988", vault.credentials_path.read_bytes())

            # Enable passphrase mode -> lock -> cold restart stays locked
            store.set_vault_passphrase("Vento-Pass-2026!")
            self.assertEqual(store.lock_mode, "passphrase")
            store.lock()
            self.assertTrue(store.is_locked())

            cold_vault = SecretVault(fallback_dir=data_dir, force_encrypted_fallback=True)
            cold_store = LocalStorage(data_dir=data_dir, vault=cold_vault)
            self.assertTrue(cold_store.is_locked())
            self.assertEqual(cold_store.lock_mode, "passphrase")
            with self.assertRaises(VaultLockedError):
                cold_store.get_settings()

            # Wrong passphrase fails closed and never modifies store
            with self.assertRaises(CryptoIntegrityError):
                cold_store.unlock("wrong-passphrase-999")
            self.assertTrue(cold_store.is_locked())
            self.assertEqual(cold_store.store_path.read_bytes(), original_store_bytes)

            # Correct passphrase unlocks both store & credentials
            cold_store.unlock("Vento-Pass-2026!")
            self.assertFalse(cold_store.is_locked())
            self.assertEqual(cold_store.get_api_key(), "vento_test_secret_key_9988")
            self.assertTrue(any(f["name"] == "Tokyo" for f in cold_store.list_favourites()))

            # Revert back to keyring mode
            cold_store.disable_vault_passphrase("Vento-Pass-2026!")
            self.assertEqual(cold_store.lock_mode, "keyring")

            # Missing vault_meta.json with existing store must fail closed
            meta_backup = vault.vault_meta_path.read_bytes()
            vault.vault_meta_path.unlink()
            with self.assertRaises(CryptoIntegrityError):
                LocalStorage(data_dir=data_dir, vault=SecretVault(fallback_dir=data_dir, force_encrypted_fallback=True))
            vault.vault_meta_path.write_bytes(meta_backup)

            # Corrupted vault_meta.json must fail closed without overwriting store
            vault.vault_meta_path.write_text("{corrupt", encoding="utf-8")
            with self.assertRaises(CryptoIntegrityError):
                LocalStorage(data_dir=data_dir, vault=SecretVault(fallback_dir=data_dir, force_encrypted_fallback=True))
            self.assertEqual(store.store_path.read_bytes(), original_store_bytes)

    def test_recent_history_cap_and_deduplication(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "vento"
            vault = SecretVault(fallback_dir=data_dir, force_encrypted_fallback=True)
            store = LocalStorage(data_dir=data_dir, vault=vault)

            for i in range(RECENT_HISTORY_MAX + 5):
                store.record_recent_history(f"City-{i}", 10.0 + i * 0.1, 20.0 + i * 0.1, now_ts=1000 + i)
            hist = store.list_recent_history()
            self.assertEqual(len(hist), RECENT_HISTORY_MAX)
            self.assertEqual(hist[0]["name"], f"City-{RECENT_HISTORY_MAX + 4}")

            # Re-viewing an existing key moves it to front without duplicating
            key_check = make_location_key(10.0 + 10 * 0.1, 20.0 + 10 * 0.1)
            store.record_recent_history("City-10", 11.0, 21.0, now_ts=9999)
            hist2 = store.list_recent_history()
            self.assertEqual(hist2[0]["location_key"], key_check)
            self.assertEqual(sum(1 for h in hist2 if h["location_key"] == key_check), 1)


class WeatherApiUnitTests(unittest.TestCase):
    def test_hourly_aqi_aligned_by_iso_hour_prefix_not_index(self) -> None:
        # Forecast begins at 14:00, while AQI array begins at 00:00 (14-hour offset!)
        forecast_hours = [f"2026-12-12T{h:02d}:00" for h in range(14, 24)] + [
            f"2026-12-13T{h:02d}:00" for h in range(0, 14)
        ]
        aqi_hours = [f"2026-12-12T{h:02d}:00" for h in range(0, 24)] + [
            f"2026-12-13T{h:02d}:00" for h in range(0, 24)
        ]

        raw_forecast = {
            "current": {
                "time": "2026-12-12T14:00",
                "temperature_2m": 15.5,
                "apparent_temperature": 14.0,
                "is_day": 1,
                "relative_humidity_2m": 62,
                "weather_code": 2,
                "wind_speed_10m": 16.0,
                "wind_direction_10m": 225,
                "surface_pressure": 1015.2,
            },
            "hourly": {
                "time": forecast_hours,
                "temperature_2m": [15.5 + i * 0.2 for i in range(24)],
                "apparent_temperature": [14.0 + i * 0.2 for i in range(24)],
                "precipitation_probability": [20 + i for i in range(24)],
                "precipitation": [0.2 for _ in range(24)],
                "weather_code": [2 for _ in range(24)],
                "wind_speed_10m": [16.0 + i * 0.5 for i in range(24)],
                "wind_gusts_10m": [26.0 + i * 0.5 for i in range(24)],
                "relative_humidity_2m": [60 + (i % 10) for i in range(24)],
                "surface_pressure": [1015.0 for _ in range(24)],
                "uv_index": [3.2 for _ in range(24)],
                "visibility": [15000.0 for _ in range(24)],
            },
            "daily": {
                "time": [f"2026-12-{12 + d:02d}" for d in range(7)],
                "weather_code": [2, 61, 1, 0, 3, 80, 2],
                "temperature_2m_max": [18.0] * 7,
                "temperature_2m_min": [9.0] * 7,
                "apparent_temperature_max": [17.0] * 7,
                "uv_index_max": [4.0] * 7,
                "precipitation_probability_max": [30] * 7,
            },
        }
        aqi_data = {
            "current": {"european_aqi": 99, "pm2_5": 33.3},
            "hourly": {
                "time": aqi_hours,
                # Index 14 is 2026-12-12T14:00 -> eaqi = 44, pm2_5 = 14.4
                "european_aqi": [30 + idx for idx in range(len(aqi_hours))],
                "pm2_5": [round(10.0 + idx * 0.1, 1) for idx in range(len(aqi_hours))],
            },
        }

        norm = normalize_open_meteo_payload(
            raw_forecast,
            latitude=51.228,
            longitude=6.774,
            name="Düsseldorf",
            country="Germany",
            aqi_data=aqi_data,
        )
        self.assertEqual(len(norm["hourly"]), 24)
        self.assertEqual(norm["hourly"][0]["time"], "14:00")
        self.assertEqual(norm["hourly"][0]["eaqi"], 44)
        self.assertEqual(norm["hourly"][0]["pm25"], 11.4)
        self.assertEqual(norm["hourly"][10]["iso_time"], "2026-12-13T00:00")
        self.assertEqual(norm["hourly"][10]["eaqi"], 54)
        self.assertEqual(norm["hourly"][10]["pm25"], 12.4)

    def test_offline_seed_and_verification_links_and_error_redaction(self) -> None:
        seed = build_offline_seed_weather(51.23, 6.78, "Düsseldorf", "NRW", "Germany")
        self.assertEqual(len(seed["hourly"]), 24)
        self.assertEqual(len(seed["daily"]), 7)
        for h in seed["hourly"]:
            for field in (
                "time",
                "temp_c",
                "feels_like_c",
                "precip_prob",
                "precip_mm",
                "wind_kmh",
                "wind_gusts_kmh",
                "humidity",
                "pressure_hpa",
                "uv_index",
                "visibility_km",
                "eaqi",
                "pm25",
                "icon",
            ):
                self.assertIn(field, h)

        links = build_verification_links(51.2299, 6.7799)
        self.assertTrue(links["forecastUrl"].startswith("https://api.open-meteo.com/v1/forecast?"))
        self.assertTrue(links["aqiUrl"].startswith("https://air-quality-api.open-meteo.com/v1/air-quality?"))
        self.assertIn("latitude=51.23", links["forecastUrl"])
        self.assertIn("longitude=6.78", links["forecastUrl"])
        self.assertNotIn("apikey", links["forecastUrl"].lower())

        # Unsafe custom URL falls back safely to default public Open-Meteo endpoint
        safe_links = build_verification_links(51.23, 6.78, custom_base_url="http://127.0.0.1/bad")
        self.assertTrue(safe_links["forecastUrl"].startswith("https://api.open-meteo.com/v1/forecast?"))

        # RedactedRequestError masks apikey on failure
        class FailingOpener:
            def open(self, req: object, timeout: float = 5.0) -> object:
                full = getattr(req, "full_url", "")
                raise RuntimeError(f"Failed request to {full}")

        client = OpenMeteoClient(
            opener=FailingOpener(),  # type: ignore[arg-type]
            api_key="vento_super_secret_api_key_42",
        )
        with self.assertRaises(RedactedRequestError) as ctx:
            client.fetch_weather(51.23, 6.78)
        self.assertNotIn("vento_super_secret_api_key_42", str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))

        self.assertEqual(classify_aqi(15)["label"], "Safe")
        self.assertEqual(classify_aqi(90)["label"], "Dangerous")


if __name__ == "__main__":
    unittest.main()
