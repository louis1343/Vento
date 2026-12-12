"""Encrypted local-only storage (`0700` dir / `0600` files) for Vento.

Zero plaintext SQLite or JSON user data on disk:
- `vento.store.enc`: Settings, saved locations, recent history, weather cache (ChaCha20-Poly1305)
- `widget-state.enc`: Encrypted widget snapshot watched by `vento-widget` and GNOME extension
- `credentials.enc`: DEK-encrypted optional `weather_api_key`
- `vault_meta.json`: Keyring or passphrase keywrap metadata (zero user data)
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from .crypto import (
    DEFAULT_CIPHER,
    KDF_ID,
    CryptoIntegrityError,
    decrypt_json_with_key,
    encrypt_json_with_key,
)
from .geolocation import round_coordinates
from .secrets import SecretVault, VaultLockedError, default_vault_dir
from .security import (
    SecurityViolationError,
    atomic_write_secure,
    ensure_not_symlink,
    ensure_secure_dir,
    safe_json_loads,
    sanitize_text,
    validate_outbound_url,
)

WIDGET_BASE_WIDTH = 450
WIDGET_BASE_HEIGHT = 200
DAY_SELECTION_RESET_SECONDS = 300
RECENT_HISTORY_MAX = 12
STORE_SCHEMA = "vento-store-v1"
WIDGET_SCHEMA = "vento-widget-v1"

DEFAULT_SETTINGS: dict[str, Any] = {
    "temp_unit": "celsius",          # "celsius" | "fahrenheit"
    "wind_unit": "kmh",              # "kmh" | "mph"
    "geo_consent": False,
    "ip_geo_fallback": False,
    "condensation_fx": True,
    "active_location_key": "loc:51.23,6.78",
    "selected_day_index": 0,         # 0..6
    "selected_day_updated_at": 0.0,  # UTC epoch seconds when day > 0 was selected; 0.0 when day == 0
    "widget_x": 430,
    "widget_y": 68,
    "widget_width": WIDGET_BASE_WIDTH,
    "widget_height": WIDGET_BASE_HEIGHT,
    "widget_scale": 1.0,
    "widget_locked": False,
    "api_provider": "open-meteo",    # "open-meteo" | "open-meteo-custom"
    "api_custom_base_url": "",       # Optional HTTPS endpoint for commercial Open-Meteo plans
}

STARTER_LOCATIONS: tuple[tuple[str, str, str, str, float, float, bool], ...] = (
    ("Düsseldorf", "North Rhine-Westphalia", "Germany", "Europe", 51.23, 6.78, True),
    ("Berlin", "Berlin", "Germany", "Europe", 52.52, 13.41, False),
    ("Zurich", "Zurich", "Switzerland", "Europe", 47.38, 8.54, False),
)


def default_data_dir() -> Path:
    return default_vault_dir()


def make_location_key(lat: float, lon: float) -> str:
    rlat, rlon = round_coordinates(lat, lon)
    return f"loc:{rlat:.2f},{rlon:.2f}"


def resolve_effective_day(
    settings: dict[str, Any],
    now_ts: float | None = None,
    reset_seconds: int = DAY_SELECTION_RESET_SECONDS,
) -> tuple[int, bool]:
    """Returns `(effective_day_index, was_reset)` enforcing the 5-minute forecast day auto-reset."""
    now = float(now_ts if now_ts is not None else time.time())
    day_idx = max(0, min(6, int(settings.get("selected_day_index") or 0)))
    if day_idx > 0:
        updated_at = float(settings.get("selected_day_updated_at") or 0.0)
        if updated_at <= 0.0 or (now - updated_at) >= reset_seconds:
            return (0, True)
    return (day_idx, False)


class LocalStorage:
    """Manages encrypted `vento.store.enc`, `widget-state.enc`, and `SecretVault` DEK unlock lifecycle."""

    def __init__(self, data_dir: Path | None = None, vault: SecretVault | None = None) -> None:
        self.data_dir = ensure_secure_dir(data_dir or default_data_dir())
        self.store_path = self.data_dir / "vento.store.enc"
        self.widget_state_path = self.data_dir / "widget-state.enc"
        self.vault = vault or SecretVault(fallback_dir=self.data_dir)
        self._dek: bytes | None = None
        self._lock_mode: str = "keyring"
        self._state: dict[str, Any] | None = None

        ensure_not_symlink(self.store_path)
        ensure_not_symlink(self.widget_state_path)
        ensure_not_symlink(self.vault.vault_meta_path)
        ensure_not_symlink(self.vault.credentials_path)
        self._init_or_unlock()

    def _default_state(self) -> dict[str, Any]:
        saved: list[dict[str, Any]] = []
        for idx, (name, region, country, continent, lat, lon, is_target) in enumerate(STARTER_LOCATIONS):
            rlat, rlon = round_coordinates(lat, lon)
            saved.append(
                {
                    "location_key": make_location_key(rlat, rlon),
                    "name": name,
                    "region": region,
                    "country": country,
                    "continent": continent,
                    "latitude": rlat,
                    "longitude": rlon,
                    "sort_order": idx,
                    "is_widget_target": is_target,
                }
            )
        return {
            "schema": STORE_SCHEMA,
            "settings": dict(DEFAULT_SETTINGS),
            "saved_locations": saved,
            "recent_history": [],
            "weather_cache": {},
        }

    def _validate_loaded_state(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict) or data.get("schema") != STORE_SCHEMA:
            raise CryptoIntegrityError("Invalid Vento store schema")
        settings_in = data.get("settings")
        settings = dict(DEFAULT_SETTINGS)
        if isinstance(settings_in, dict):
            for k in DEFAULT_SETTINGS:
                if k in settings_in:
                    settings[k] = settings_in[k]

        saved_in = data.get("saved_locations")
        saved: list[dict[str, Any]] = []
        if isinstance(saved_in, list):
            for idx, item in enumerate(saved_in):
                if not isinstance(item, dict):
                    continue
                name = sanitize_text(item.get("name", ""), max_len=80)
                if not name:
                    continue
                rlat, rlon = round_coordinates(float(item.get("latitude", 0.0)), float(item.get("longitude", 0.0)))
                saved.append(
                    {
                        "location_key": make_location_key(rlat, rlon),
                        "name": name,
                        "region": sanitize_text(item.get("region", ""), max_len=80),
                        "country": sanitize_text(item.get("country", ""), max_len=80),
                        "continent": sanitize_text(item.get("continent", ""), max_len=40),
                        "latitude": rlat,
                        "longitude": rlon,
                        "sort_order": int(item.get("sort_order", idx)),
                        "is_widget_target": bool(item.get("is_widget_target", False)),
                    }
                )

        history_in = data.get("recent_history")
        history: list[dict[str, Any]] = []
        if isinstance(history_in, list):
            for item in history_in[:RECENT_HISTORY_MAX]:
                if not isinstance(item, dict):
                    continue
                name = sanitize_text(item.get("name", ""), max_len=80)
                if not name:
                    continue
                rlat, rlon = round_coordinates(float(item.get("latitude", 0.0)), float(item.get("longitude", 0.0)))
                history.append(
                    {
                        "location_key": make_location_key(rlat, rlon),
                        "name": name,
                        "region": sanitize_text(item.get("region", ""), max_len=80),
                        "country": sanitize_text(item.get("country", ""), max_len=80),
                        "continent": sanitize_text(item.get("continent", ""), max_len=40),
                        "latitude": rlat,
                        "longitude": rlon,
                        "viewed_at": int(item.get("viewed_at", 0)),
                    }
                )

        cache_in = data.get("weather_cache")
        cache: dict[str, Any] = cache_in if isinstance(cache_in, dict) else {}

        return {
            "schema": STORE_SCHEMA,
            "settings": settings,
            "saved_locations": saved,
            "recent_history": history,
            "weather_cache": cache,
        }

    def _load_store_from_disk(self, dek: bytes) -> dict[str, Any]:
        ensure_not_symlink(self.store_path)
        raw = self.store_path.read_bytes()
        envelope = safe_json_loads(raw, max_bytes=4_194_304, max_depth=14)
        decrypted = decrypt_json_with_key(envelope, dek, expected_purpose="store")
        return self._validate_loaded_state(decrypted)

    def _persist_store(self) -> None:
        dek = self._require_dek()
        state = self._require_state()
        envelope = encrypt_json_with_key(state, dek, purpose="store")
        raw = json.dumps(envelope, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
        atomic_write_secure(self.store_path, raw, mode=0o600)

    def _init_or_unlock(self) -> None:
        store_exists = self.store_path.exists()
        meta_exists = self.vault.vault_meta_path.exists()

        if not store_exists and not meta_exists:
            self._dek = self.vault.initialize_new_vault()
            self._lock_mode = "keyring"
            self._state = self._default_state()
            self._persist_store()
            return

        # Fail-closed invariant: encrypted store exists without vault metadata
        if store_exists and not meta_exists:
            raise CryptoIntegrityError(
                "Encrypted store vento.store.enc exists without vault_meta.json; failing closed"
            )

        meta = self.vault.read_vault_meta()
        self._lock_mode = str(meta["mode"])

        if self._lock_mode == "passphrase":
            # Cold start in passphrase mode stays locked until unlock(passphrase)
            self._dek = None
            self._state = None
            return

        # Keyring mode: load/unwrap DEK; fail closed if unavailable or tampered
        dek = self.vault.load_dek_for_keyring_mode(meta)
        if store_exists:
            loaded = self._load_store_from_disk(dek)
            self._dek = dek
            self._state = loaded
        else:
            self._dek = dek
            self._state = self._default_state()
            self._persist_store()

    def is_locked(self) -> bool:
        return self._dek is None or self._state is None

    @property
    def lock_mode(self) -> str:
        return self._lock_mode

    def _require_dek(self) -> bytes:
        if self._dek is None:
            raise VaultLockedError("Vento vault is locked; unlock with passphrase first")
        return self._dek

    def _require_state(self) -> dict[str, Any]:
        if self._state is None:
            raise VaultLockedError("Vento vault is locked; unlock with passphrase first")
        return self._state

    def unlock(self, passphrase: str) -> None:
        """Unlocks a passphrase-protected vault in memory without overwriting disk if invalid."""
        meta = self.vault.read_vault_meta()
        if meta.get("mode") == "keyring":
            dek = self.vault.load_dek_for_keyring_mode(meta)
            self._lock_mode = "keyring"
        else:
            dek = self.vault.unlock_with_passphrase(passphrase)
            self._lock_mode = "passphrase"

        if self.store_path.exists():
            loaded = self._load_store_from_disk(dek)
            self._dek = dek
            self._state = loaded
        else:
            self._dek = dek
            self._state = self._default_state()
            self._persist_store()

    def lock(self) -> None:
        """Clears the in-memory DEK and decrypted state when passphrase protection is enabled."""
        if self._lock_mode != "passphrase":
            raise SecurityViolationError("Locking requires passphrase protection mode to be enabled")
        self._dek = None
        self._state = None

    def set_vault_passphrase(self, new_passphrase: str, current_passphrase: str = "") -> None:
        """Enables passphrase protection or rotates the existing master passphrase."""
        if self._lock_mode == "passphrase":
            if self.is_locked():
                self.unlock(current_passphrase)
            else:
                # Verify current passphrase before rotating
                self.vault.unlock_with_passphrase(current_passphrase)
        dek = self._require_dek()
        self.vault.set_passphrase_protection(dek, new_passphrase)
        self._lock_mode = "passphrase"

    def disable_vault_passphrase(self, current_passphrase: str) -> None:
        """Verifies current passphrase and reverts vault to keyring auto-unlock mode."""
        dek = self.vault.disable_passphrase_protection(current_passphrase)
        self._lock_mode = "keyring"
        if self._state is None and self.store_path.exists():
            self._state = self._load_store_from_disk(dek)
        self._dek = dek

    def get_security_metadata(self) -> dict[str, Any]:
        locked = self.is_locked()
        has_api_key = False
        if not locked:
            try:
                has_api_key = bool(self.vault.get_api_key(self._require_dek()))
            except Exception:
                has_api_key = False
        return {
            "locked": locked,
            "lockMode": self._lock_mode,
            "cipher": DEFAULT_CIPHER,
            "kdf": KDF_ID,
            "keyringBackend": self.vault.backend_name,
            "hasCustomApiKey": has_api_key,
            "dataDir": str(self.data_dir),
        }

    def get_api_key(self) -> str:
        dek = self._require_dek()
        return self.vault.get_api_key(dek)

    def set_api_key(self, api_key: str) -> None:
        dek = self._require_dek()
        self.vault.set_api_key(dek, api_key)

    def get_settings(self) -> dict[str, Any]:
        state = self._require_state()
        out = dict(DEFAULT_SETTINGS)
        out.update(state["settings"])
        return out

    def update_settings(self, updates: dict[str, Any], now_ts: float | None = None) -> dict[str, Any]:
        state = self._require_state()
        current = dict(state["settings"])
        clean: dict[str, Any] = {}

        for k, v in updates.items():
            if k not in DEFAULT_SETTINGS:
                continue
            if k == "temp_unit" and v in ("celsius", "fahrenheit"):
                clean[k] = v
            elif k == "wind_unit" and v in ("kmh", "mph"):
                clean[k] = v
            elif k in ("geo_consent", "ip_geo_fallback", "condensation_fx", "widget_locked"):
                clean[k] = bool(v)
            elif k == "active_location_key":
                clean[k] = sanitize_text(v, max_len=128)
            elif k == "selected_day_index":
                idx = max(0, min(6, int(v)))
                clean["selected_day_index"] = idx
                clean["selected_day_updated_at"] = (
                    float(now_ts if now_ts is not None else time.time()) if idx > 0 else 0.0
                )
            elif k == "selected_day_updated_at":
                # Managed internally via selected_day_index transitions
                continue
            elif k in ("widget_x", "widget_y"):
                clean[k] = max(0, min(10000, int(v)))
            elif k == "widget_scale":
                s = round(max(0.65, min(2.2, float(v))), 3)
                clean["widget_scale"] = s
                clean.setdefault("widget_width", int(round(WIDGET_BASE_WIDTH * s)))
                clean.setdefault("widget_height", int(round(WIDGET_BASE_HEIGHT * s)))
            elif k == "widget_width":
                clean[k] = max(
                    int(round(WIDGET_BASE_WIDTH * 0.65)),
                    min(int(round(WIDGET_BASE_WIDTH * 2.2)), int(v)),
                )
            elif k == "widget_height":
                clean[k] = max(
                    int(round(WIDGET_BASE_HEIGHT * 0.65)),
                    min(int(round(WIDGET_BASE_HEIGHT * 2.2)), int(v)),
                )
            elif k == "api_provider" and v in ("open-meteo", "open-meteo-custom"):
                clean[k] = v
            elif k == "api_custom_base_url":
                url_str = str(v or "").strip()
                if url_str:
                    validate_outbound_url(url_str, resolve_dns=False)
                clean[k] = url_str

        if clean:
            current.update(clean)
            state["settings"] = current
            self._persist_store()
        return self.get_settings()

    def list_favourites(self) -> list[dict[str, Any]]:
        state = self._require_state()
        favs = list(state["saved_locations"])
        favs.sort(key=lambda item: (int(item.get("sort_order", 0)), item.get("location_key", "")))
        return [dict(item) for item in favs]

    def add_favourite(
        self,
        name: str,
        latitude: float,
        longitude: float,
        region: str = "",
        country: str = "",
        continent: str = "",
        set_widget_target: bool = False,
    ) -> dict[str, Any]:
        state = self._require_state()
        clean_name = sanitize_text(name, max_len=80)
        if not clean_name:
            raise SecurityViolationError("Saved city name cannot be empty")
        clean_region = sanitize_text(region, max_len=80)
        clean_country = sanitize_text(country, max_len=80)
        clean_continent = sanitize_text(continent, max_len=40)
        rlat, rlon = round_coordinates(latitude, longitude)
        lkey = make_location_key(rlat, rlon)

        favs: list[dict[str, Any]] = state["saved_locations"]
        if set_widget_target:
            for item in favs:
                item["is_widget_target"] = False

        existing = next((f for f in favs if f["location_key"] == lkey), None)
        if existing is not None:
            existing["name"] = clean_name
            existing["region"] = clean_region
            existing["country"] = clean_country
            if clean_continent:
                existing["continent"] = clean_continent
            if set_widget_target:
                existing["is_widget_target"] = True
            target = existing
        else:
            max_order = max((int(f.get("sort_order", 0)) for f in favs), default=-1)
            target = {
                "location_key": lkey,
                "name": clean_name,
                "region": clean_region,
                "country": clean_country,
                "continent": clean_continent,
                "latitude": rlat,
                "longitude": rlon,
                "sort_order": max_order + 1,
                "is_widget_target": bool(set_widget_target or not favs),
            }
            favs.append(target)

        self._persist_store()
        return dict(target)

    def remove_favourite(self, location_key: str) -> list[dict[str, Any]]:
        state = self._require_state()
        clean_key = sanitize_text(location_key, max_len=64)
        favs = [f for f in state["saved_locations"] if f["location_key"] != clean_key]
        if favs and not any(f.get("is_widget_target") for f in favs):
            favs[0]["is_widget_target"] = True
        state["saved_locations"] = favs
        self._persist_store()
        return self.list_favourites()

    def set_widget_target(self, location_key: str) -> list[dict[str, Any]]:
        state = self._require_state()
        clean_key = sanitize_text(location_key, max_len=64)
        favs = state["saved_locations"]
        if any(f["location_key"] == clean_key for f in favs):
            for f in favs:
                f["is_widget_target"] = f["location_key"] == clean_key
            self._persist_store()
        return self.list_favourites()

    def list_recent_history(self) -> list[dict[str, Any]]:
        state = self._require_state()
        return [dict(item) for item in state["recent_history"][:RECENT_HISTORY_MAX]]

    def record_recent_history(
        self,
        name: str,
        latitude: float,
        longitude: float,
        region: str = "",
        country: str = "",
        continent: str = "",
        now_ts: float | None = None,
    ) -> dict[str, Any]:
        state = self._require_state()
        clean_name = sanitize_text(name, max_len=80)
        if not clean_name:
            raise SecurityViolationError("City name cannot be empty")
        rlat, rlon = round_coordinates(latitude, longitude)
        lkey = make_location_key(rlat, rlon)
        entry = {
            "location_key": lkey,
            "name": clean_name,
            "region": sanitize_text(region, max_len=80),
            "country": sanitize_text(country, max_len=80),
            "continent": sanitize_text(continent, max_len=40),
            "latitude": rlat,
            "longitude": rlon,
            "viewed_at": int(now_ts if now_ts is not None else time.time()),
        }
        filtered = [h for h in state["recent_history"] if h.get("location_key") != lkey]
        state["recent_history"] = [entry, *filtered][:RECENT_HISTORY_MAX]
        self._persist_store()
        return dict(entry)

    def clear_recent_history(self) -> list[dict[str, Any]]:
        state = self._require_state()
        state["recent_history"] = []
        self._persist_store()
        return []

    def save_weather_cache(self, location_key: str, payload: dict[str, Any], ttl_seconds: int = 1200) -> None:
        state = self._require_state()
        now = int(time.time())
        clean_key = sanitize_text(location_key, max_len=64)
        state["weather_cache"][clean_key] = {
            "payload": payload,
            "fetched_at": now,
            "expires_at": now + max(60, int(ttl_seconds)),
        }
        # Bound cache size to 48 entries so encrypted store stays compact
        if len(state["weather_cache"]) > 48:
            sorted_keys = sorted(
                state["weather_cache"].keys(),
                key=lambda k: int(state["weather_cache"][k].get("fetched_at", 0)),
            )
            for old_k in sorted_keys[: len(state["weather_cache"]) - 48]:
                state["weather_cache"].pop(old_k, None)
        self._persist_store()

    def get_weather_cache(self, location_key: str, allow_expired: bool = False) -> dict[str, Any] | None:
        state = self._require_state()
        clean_key = sanitize_text(location_key, max_len=64)
        entry = state["weather_cache"].get(clean_key)
        if not isinstance(entry, dict):
            return None
        now = int(time.time())
        expires_at = int(entry.get("expires_at", 0))
        if not allow_expired and expires_at < now:
            return None
        payload = entry.get("payload")
        if not isinstance(payload, dict):
            return None
        out = dict(payload)
        out["_cached_at"] = int(entry.get("fetched_at", now))
        out["_stale"] = expires_at < now
        return out

    def write_widget_snapshot(self, weather_payload: dict[str, Any], unified_state: dict[str, Any] | None = None) -> Path:
        """Writes an atomic 0600 AEAD-encrypted widget snapshot (`widget-state.enc`)."""
        dek = self._require_dek()
        settings = self.get_settings()
        snapshot: dict[str, Any] = {
            "schema": WIDGET_SCHEMA,
            "updated_at": int(time.time()),
            "temp_unit": settings["temp_unit"],
            "wind_unit": settings["wind_unit"],
            "selectedDayIndex": settings["selected_day_index"],
            "selectedDayUpdatedAt": settings["selected_day_updated_at"],
            "geometry": {
                "x": settings["widget_x"],
                "y": settings["widget_y"],
                "width": settings["widget_width"],
                "height": settings["widget_height"],
                "scale": settings["widget_scale"],
                "locked": settings["widget_locked"],
            },
            "weather": weather_payload,
        }
        if unified_state is not None:
            snapshot["unified"] = unified_state
        envelope = encrypt_json_with_key(snapshot, dek, purpose="widget")
        raw = json.dumps(envelope, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
        atomic_write_secure(self.widget_state_path, raw, mode=0o600)
        return self.widget_state_path

    def read_widget_snapshot(self) -> dict[str, Any] | None:
        """Decrypts `widget-state.enc` in memory; raises VaultLockedError if locked."""
        dek = self._require_dek()
        ensure_not_symlink(self.widget_state_path)
        if not self.widget_state_path.exists():
            return None
        raw = self.widget_state_path.read_bytes()
        envelope = safe_json_loads(raw, max_bytes=4_194_304, max_depth=14)
        return decrypt_json_with_key(envelope, dek, expected_purpose="widget")
