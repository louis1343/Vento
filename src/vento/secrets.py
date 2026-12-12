"""Dual-mode Vault & OS Keyring integration for Vento.

Supports:
1. Mode A ('keyring', default): Stores the 32-byte Master DEK in OS Keyring (`libsecret`
   via `gi.repository.Secret` or `secret-tool` stdin) under `io.vento.Credentials`,
   falling back to machine-bound ChaCha20-Poly1305 keywrap in `vault_meta.json` when
   D-Bus Secret Service is unavailable (e.g., headless CI/tests).
2. Mode B ('passphrase'): Wraps the 32-byte Master DEK with scrypt + ChaCha20-Poly1305
   under a user-chosen master passphrase in `vault_meta.json`, deleting any keyring DEK
   so the vault and `credentials.enc` cannot be decrypted without the passphrase.
3. Optional `weather_api_key` is stored exclusively inside `credentials.enc` encrypted
   under the Master DEK (`purpose="credentials"`).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import secrets
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .crypto import (
    KDF_ID,
    CryptoIntegrityError,
    decrypt_json_payload,
    decrypt_json_with_key,
    encrypt_json_payload,
    encrypt_json_with_key,
)
from .security import (
    atomic_write_secure,
    ensure_not_symlink,
    ensure_secure_dir,
    safe_json_loads,
    sanitize_text,
)

SERVICE_SCHEMA_NAME = "io.vento.Credentials"
SERVICE_NAME = "vento"
MASTER_DEK_KEY = "master_dek"

try:
    import gi  # type: ignore

    gi.require_version("Secret", "1")
    from gi.repository import Secret  # type: ignore

    HAS_GI_SECRET = True
except Exception:
    Secret = None
    HAS_GI_SECRET = False


class VaultLockedError(CryptoIntegrityError):
    """Raised when attempting to access an encrypted Vento store while passphrase-locked."""


def default_vault_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".local" / "share")
    return base / "vento"


class SecretVault:
    """Manages Master DEK wrapping (`vault_meta.json` + `libsecret`) and DEK-encrypted `credentials.enc`."""

    def __init__(self, fallback_dir: Path | None = None, force_encrypted_fallback: bool = False) -> None:
        self._base_dir = ensure_secure_dir(fallback_dir or default_vault_dir())
        self._force_fallback = force_encrypted_fallback
        self._secret_tool = shutil.which("secret-tool")

    @property
    def data_dir(self) -> Path:
        return self._base_dir

    @property
    def vault_meta_path(self) -> Path:
        return self._base_dir / "vault_meta.json"

    @property
    def credentials_path(self) -> Path:
        return self._base_dir / "credentials.enc"

    @property
    def backend_name(self) -> str:
        if not self._force_fallback:
            if HAS_GI_SECRET:
                return "libsecret-gi"
            if self._secret_tool:
                return "libsecret-cli"
        return "encrypted-keywrap-vault"

    def _gi_schema(self) -> Any:
        return Secret.Schema.new(
            SERVICE_SCHEMA_NAME,
            Secret.SchemaFlags.NONE,
            {
                "service": Secret.SchemaAttributeType.STRING,
                "key": Secret.SchemaAttributeType.STRING,
            },
        )

    def _machine_keywrap_secret(self) -> str:
        machine_id = ""
        for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
            try:
                machine_id = Path(p).read_text(encoding="utf-8").strip()
                if machine_id:
                    break
            except OSError:
                continue
        seed = f"vento-keywrap-v1:{os.getuid()}:{platform.node()}:{machine_id}"
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()

    def _store_keyring_secret(self, key: str, secret_value: str) -> str | None:
        clean_key = sanitize_text(key, max_len=64)
        if not clean_key or self._force_fallback:
            return None

        if HAS_GI_SECRET and Secret is not None:
            try:
                ok = Secret.password_store_sync(
                    self._gi_schema(),
                    {"service": SERVICE_NAME, "key": clean_key},
                    Secret.COLLECTION_DEFAULT,
                    f"Vento ({clean_key})",
                    secret_value,
                    None,
                )
                if ok:
                    return "libsecret-gi"
            except Exception:
                pass

        if self._secret_tool:
            try:
                res = subprocess.run(
                    [
                        self._secret_tool,
                        "store",
                        f"--label=Vento ({clean_key})",
                        "service",
                        SERVICE_NAME,
                        "key",
                        clean_key,
                    ],
                    input=secret_value.encode("utf-8"),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=5,
                    check=False,
                    shell=False,
                )
                if res.returncode == 0:
                    return "libsecret-cli"
            except Exception:
                pass

        return None

    def _lookup_keyring_secret(self, key: str) -> str | None:
        clean_key = sanitize_text(key, max_len=64)
        if not clean_key or self._force_fallback:
            return None

        if HAS_GI_SECRET and Secret is not None:
            try:
                val = Secret.password_lookup_sync(
                    self._gi_schema(),
                    {"service": SERVICE_NAME, "key": clean_key},
                    None,
                )
                if val:
                    return str(val)
            except Exception:
                pass

        if self._secret_tool:
            try:
                res = subprocess.run(
                    [self._secret_tool, "lookup", "service", SERVICE_NAME, "key", clean_key],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                    shell=False,
                )
                if res.returncode == 0 and res.stdout:
                    return res.stdout.decode("utf-8").rstrip("\r\n")
            except Exception:
                pass

        return None

    def _delete_keyring_secret(self, key: str) -> None:
        clean_key = sanitize_text(key, max_len=64)
        if not clean_key:
            return

        if HAS_GI_SECRET and Secret is not None:
            try:
                Secret.password_clear_sync(
                    self._gi_schema(),
                    {"service": SERVICE_NAME, "key": clean_key},
                    None,
                )
            except Exception:
                pass

        if self._secret_tool:
            try:
                subprocess.run(
                    [self._secret_tool, "clear", "service", SERVICE_NAME, "key", clean_key],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                    shell=False,
                )
            except Exception:
                pass

    def _write_vault_meta(self, meta: dict[str, Any]) -> None:
        raw = json.dumps(meta, indent=2, sort_keys=True).encode("utf-8")
        atomic_write_secure(self.vault_meta_path, raw, mode=0o600)

    def read_vault_meta(self) -> dict[str, Any]:
        meta_path = self.vault_meta_path
        ensure_not_symlink(meta_path)
        if not meta_path.exists():
            raise CryptoIntegrityError("Vault metadata file is missing")
        try:
            raw = meta_path.read_bytes()
            meta = safe_json_loads(raw, max_bytes=65536, max_depth=8)
        except Exception as exc:
            raise CryptoIntegrityError(f"Corrupted vault metadata: {exc}") from exc

        if not isinstance(meta, dict) or meta.get("version") != 1:
            raise CryptoIntegrityError("Unsupported or malformed vault metadata")
        mode = meta.get("mode")
        if mode not in ("keyring", "passphrase"):
            raise CryptoIntegrityError(f"Invalid vault mode: {mode}")
        return meta

    def _write_keyring_meta(self, dek: bytes) -> dict[str, Any]:
        dek_b64 = base64.b64encode(dek).decode("ascii")
        stored_backend = self._store_keyring_secret(MASTER_DEK_KEY, dek_b64)
        if stored_backend:
            meta: dict[str, Any] = {
                "version": 1,
                "mode": "keyring",
                "storage_mechanism": "libsecret",
                "backend": stored_backend,
            }
        else:
            wrapped = encrypt_json_payload(
                {"dek": dek_b64, "mode": "keyring"},
                self._machine_keywrap_secret(),
                purpose="keywrap",
            )
            meta = {
                "version": 1,
                "mode": "keyring",
                "storage_mechanism": "keywrap",
                "kdf": KDF_ID,
                "wrapped_dek": wrapped,
            }
        self._write_vault_meta(meta)
        return meta

    def initialize_new_vault(self) -> bytes:
        """Creates a fresh 32-byte DEK and persists keyring-mode `vault_meta.json`."""
        dek = secrets.token_bytes(32)
        self._write_keyring_meta(dek)
        return dek

    def load_dek_for_keyring_mode(self, meta: dict[str, Any] | None = None) -> bytes:
        """Unwraps or loads the Master DEK in `keyring` mode; fails closed on any mismatch."""
        meta_obj = meta if meta is not None else self.read_vault_meta()
        if meta_obj.get("mode") != "keyring":
            raise VaultLockedError("Vault is passphrase-protected")

        mech = meta_obj.get("storage_mechanism")
        if mech == "keywrap" or "wrapped_dek" in meta_obj:
            wrapped = meta_obj.get("wrapped_dek")
            if not isinstance(wrapped, dict):
                raise CryptoIntegrityError("Missing wrapped_dek in vault metadata")
            payload = decrypt_json_payload(
                wrapped,
                self._machine_keywrap_secret(),
                expected_purpose="keywrap",
            )
            if payload.get("mode") != "keyring":
                raise CryptoIntegrityError("Vault mode mismatch inside wrapped DEK")
            dek_b64 = payload.get("dek")
        elif mech == "libsecret":
            dek_b64 = self._lookup_keyring_secret(MASTER_DEK_KEY)
            if not dek_b64:
                raise CryptoIntegrityError("Master DEK missing or locked in OS Keyring")
        else:
            raise CryptoIntegrityError("Unknown keyring storage mechanism in vault metadata")

        try:
            dek = base64.b64decode(str(dek_b64), validate=True)
        except Exception as exc:
            raise CryptoIntegrityError("Invalid base64 Master DEK") from exc
        if len(dek) != 32:
            raise CryptoIntegrityError("Invalid Master DEK length")
        return dek

    def unlock_with_passphrase(self, passphrase: str) -> bytes:
        """Unwraps the Master DEK using the user's passphrase without modifying disk metadata."""
        meta = self.read_vault_meta()
        if meta.get("mode") != "passphrase":
            raise CryptoIntegrityError("Vault is not configured for passphrase unlock")
        wrapped = meta.get("wrapped_dek")
        if not isinstance(wrapped, dict):
            raise CryptoIntegrityError("Missing wrapped_dek in passphrase vault metadata")
        payload = decrypt_json_payload(wrapped, passphrase, expected_purpose="keywrap")
        if payload.get("mode") != "passphrase":
            raise CryptoIntegrityError("Vault mode mismatch inside wrapped DEK")
        try:
            dek = base64.b64decode(str(payload.get("dek", "")), validate=True)
        except Exception as exc:
            raise CryptoIntegrityError("Invalid base64 Master DEK") from exc
        if len(dek) != 32:
            raise CryptoIntegrityError("Invalid Master DEK length")
        return dek

    def set_passphrase_protection(self, dek: bytes, new_passphrase: str) -> dict[str, Any]:
        """Wraps `dek` under `new_passphrase`, writes `vault_meta.json`, and clears keyring DEK."""
        if len(dek) != 32:
            raise ValueError("DEK must be 32 bytes")
        dek_b64 = base64.b64encode(dek).decode("ascii")
        wrapped = encrypt_json_payload(
            {"dek": dek_b64, "mode": "passphrase"},
            new_passphrase,
            purpose="keywrap",
        )
        meta: dict[str, Any] = {
            "version": 1,
            "mode": "passphrase",
            "kdf": KDF_ID,
            "wrapped_dek": wrapped,
        }
        self._write_vault_meta(meta)
        self._delete_keyring_secret(MASTER_DEK_KEY)
        return meta

    def disable_passphrase_protection(self, current_passphrase: str) -> bytes:
        """Verifies `current_passphrase`, switches `vault_meta.json` back to `keyring` mode, returns DEK."""
        dek = self.unlock_with_passphrase(current_passphrase)
        self._write_keyring_meta(dek)
        return dek

    def load_credentials(self, dek: bytes) -> dict[str, str]:
        """Decrypts DEK-protected `credentials.enc` in memory."""
        cred_path = self.credentials_path
        ensure_not_symlink(cred_path)
        if not cred_path.exists():
            return {}
        raw = cred_path.read_bytes()
        envelope = safe_json_loads(raw, max_bytes=131072, max_depth=8)
        decrypted = decrypt_json_with_key(envelope, dek, expected_purpose="credentials")
        return {str(k): str(v) for k, v in decrypted.items() if isinstance(v, str)}

    def save_credentials(self, dek: bytes, credentials: dict[str, str]) -> None:
        """Encrypts `credentials` directly under the Master DEK to `credentials.enc` (`0600`)."""
        clean = {sanitize_text(k, max_len=64): str(v) for k, v in credentials.items() if isinstance(v, str) and v}
        envelope = encrypt_json_with_key(clean, dek, purpose="credentials")
        raw = json.dumps(envelope, separators=(",", ":"), sort_keys=True).encode("utf-8")
        atomic_write_secure(self.credentials_path, raw, mode=0o600)

    def set_api_key(self, dek: bytes, api_key: str) -> None:
        creds = self.load_credentials(dek)
        cleaned = str(api_key or "").strip()
        if cleaned:
            creds["weather_api_key"] = cleaned
        else:
            creds.pop("weather_api_key", None)
        self.save_credentials(dek, creds)

    def get_api_key(self, dek: bytes) -> str:
        return self.load_credentials(dek).get("weather_api_key", "")
