"""Authenticated Encryption (AEAD) for Vento Local Encrypted Storage & Vaults.

Standardizes on pure-Python RFC 8439 ChaCha20-Poly1305 AEAD with explicit AAD
domain binding (`vento-store-v1:<purpose>:<alg>`) so encrypted stores are 100%
portable across Python 3.10+ stdlib-only and desktop `cryptography` environments.
Optional AES-256-GCM support is retained via `prefer_aesgcm=True` when `HAS_AESGCM`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import struct
from typing import Any

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # type: ignore

    HAS_AESGCM = True
except Exception:
    AESGCM = None
    HAS_AESGCM = False

DEFAULT_CIPHER = "chacha20-poly1305"
KDF_ID = "scrypt-16384-8-1"
_PURPOSE_RE = re.compile(r"^[a-z0-9_-]{1,32}$")


class CryptoIntegrityError(ValueError):
    """Raised when ciphertext authentication fails, AAD mismatches, or envelope is malformed."""


def _validate_purpose(purpose: str) -> str:
    if not isinstance(purpose, str) or not _PURPOSE_RE.match(purpose):
        raise CryptoIntegrityError("Invalid encryption purpose domain")
    return purpose


def _build_aad(purpose: str, alg: str) -> bytes:
    return f"vento-store-v1:{_validate_purpose(purpose)}:{alg}".encode("ascii")


def _rotl32(v: int, c: int) -> int:
    return ((v << c) & 0xFFFFFFFF) | (v >> (32 - c))


def _quarter_round(state: list[int], a: int, b: int, c: int, d: int) -> None:
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rotl32(state[d] ^ state[a], 16)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotl32(state[b] ^ state[c], 12)
    state[a] = (state[a] + state[b]) & 0xFFFFFFFF
    state[d] = _rotl32(state[d] ^ state[a], 8)
    state[c] = (state[c] + state[d]) & 0xFFFFFFFF
    state[b] = _rotl32(state[b] ^ state[c], 7)


def _chacha20_block(key: bytes, counter: int, nonce: bytes) -> bytes:
    constants = (0x61707865, 0x3320646E, 0x79622D32, 0x6B206574)
    key_words = struct.unpack("<8I", key)
    nonce_words = struct.unpack("<3I", nonce)
    initial = list(constants) + list(key_words) + [counter & 0xFFFFFFFF] + list(nonce_words)
    working = list(initial)
    for _ in range(10):
        _quarter_round(working, 0, 4, 8, 12)
        _quarter_round(working, 1, 5, 9, 13)
        _quarter_round(working, 2, 6, 10, 14)
        _quarter_round(working, 3, 7, 11, 15)
        _quarter_round(working, 0, 5, 10, 15)
        _quarter_round(working, 1, 6, 11, 12)
        _quarter_round(working, 2, 7, 8, 13)
        _quarter_round(working, 3, 4, 9, 14)
    out = [(working[i] + initial[i]) & 0xFFFFFFFF for i in range(16)]
    return struct.pack("<16I", *out)


def _chacha20_xor(key: bytes, counter: int, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    for block_idx in range(0, len(data), 64):
        keystream = _chacha20_block(key, counter + (block_idx // 64), nonce)
        chunk = data[block_idx : block_idx + 64]
        for i, b in enumerate(chunk):
            out[block_idx + i] = b ^ keystream[i]
    return bytes(out)


def _poly1305_mac(msg: bytes, otk: bytes) -> bytes:
    r = int.from_bytes(otk[:16], "little") & 0x0FFFFFFC0FFFFFFC0FFFFFFC0FFFFFFF
    s = int.from_bytes(otk[16:32], "little")
    p = (1 << 130) - 5
    acc = 0
    for i in range(0, len(msg), 16):
        chunk = msg[i : i + 16]
        n = int.from_bytes(chunk + b"\x01", "little")
        acc = ((acc + n) * r) % p
    tag = (acc + s) & ((1 << 128) - 1)
    return tag.to_bytes(16, "little")


def _pad16(data: bytes) -> bytes:
    rem = len(data) % 16
    return b"" if rem == 0 else b"\x00" * (16 - rem)


def chacha20_poly1305_encrypt(key: bytes, nonce: bytes, plaintext: bytes, aad: bytes = b"") -> bytes:
    """RFC 8439 ChaCha20-Poly1305 AEAD encryption."""
    if len(key) != 32 or len(nonce) != 12:
        raise ValueError("Invalid key or nonce size for ChaCha20-Poly1305")
    otk = _chacha20_block(key, 0, nonce)[:32]
    ciphertext = _chacha20_xor(key, 1, nonce, plaintext)
    mac_data = (
        aad
        + _pad16(aad)
        + ciphertext
        + _pad16(ciphertext)
        + struct.pack("<QQ", len(aad), len(ciphertext))
    )
    tag = _poly1305_mac(mac_data, otk)
    return ciphertext + tag


def chacha20_poly1305_decrypt(key: bytes, nonce: bytes, data: bytes, aad: bytes = b"") -> bytes:
    """RFC 8439 ChaCha20-Poly1305 AEAD decryption with constant-time tag verification."""
    if len(key) != 32 or len(nonce) != 12 or len(data) < 16:
        raise CryptoIntegrityError("Invalid key, nonce, or truncated ciphertext")
    ciphertext, tag = data[:-16], data[-16:]
    otk = _chacha20_block(key, 0, nonce)[:32]
    mac_data = (
        aad
        + _pad16(aad)
        + ciphertext
        + _pad16(ciphertext)
        + struct.pack("<QQ", len(aad), len(ciphertext))
    )
    expected_tag = _poly1305_mac(mac_data, otk)
    if not hmac.compare_digest(tag, expected_tag):
        raise CryptoIntegrityError("Ciphertext authentication tag mismatch (tampered or wrong key/passphrase)")
    return _chacha20_xor(key, 1, nonce, ciphertext)


def derive_key_scrypt(passphrase: str, salt: bytes, n: int = 16384, r: int = 8, p: int = 1) -> bytes:
    """Derives a 32-byte key from a passphrase using hashlib.scrypt."""
    if not isinstance(passphrase, str) or len(passphrase) < 8:
        raise ValueError("Vault passphrase must be at least 8 characters long")
    if not isinstance(salt, (bytes, bytearray)) or len(salt) < 16:
        raise ValueError("Salt must be at least 16 bytes")
    return hashlib.scrypt(
        passphrase.encode("utf-8"),
        salt=bytes(salt),
        n=n,
        r=r,
        p=p,
        dklen=32,
    )


def encrypt_bytes_with_key(
    plaintext: bytes,
    key: bytes,
    *,
    purpose: str = "store",
    prefer_aesgcm: bool = False,
) -> dict[str, Any]:
    """Encrypts raw bytes using a 32-byte key and domain-bound AAD."""
    if not isinstance(key, (bytes, bytearray)) or len(key) != 32:
        raise ValueError("Encryption key must be exactly 32 bytes")
    clean_purpose = _validate_purpose(purpose)
    nonce = secrets.token_bytes(12)
    alg = "aes-256-gcm" if (prefer_aesgcm and HAS_AESGCM and AESGCM is not None) else DEFAULT_CIPHER
    aad = _build_aad(clean_purpose, alg)

    if alg == "aes-256-gcm" and AESGCM is not None:
        ct = AESGCM(bytes(key)).encrypt(nonce, plaintext, aad)
    else:
        alg = DEFAULT_CIPHER
        aad = _build_aad(clean_purpose, alg)
        ct = chacha20_poly1305_encrypt(bytes(key), nonce, plaintext, aad)

    return {
        "vento_enc": True,
        "version": 1,
        "purpose": clean_purpose,
        "alg": alg,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ct).decode("ascii"),
    }


def decrypt_bytes_with_key(
    envelope: dict[str, Any],
    key: bytes,
    *,
    expected_purpose: str | None = None,
) -> bytes:
    """Verifies and decrypts a Vento raw-key AEAD envelope."""
    if not isinstance(key, (bytes, bytearray)) or len(key) != 32:
        raise CryptoIntegrityError("Decryption key must be exactly 32 bytes")
    if not isinstance(envelope, dict) or envelope.get("vento_enc") is not True:
        raise CryptoIntegrityError("Not a valid Vento encrypted envelope")
    if envelope.get("version") != 1:
        raise CryptoIntegrityError("Unsupported Vento envelope version")

    purpose = _validate_purpose(str(envelope.get("purpose", "")))
    if expected_purpose is not None and purpose != _validate_purpose(expected_purpose):
        raise CryptoIntegrityError(f"Envelope purpose mismatch: expected '{expected_purpose}', got '{purpose}'")

    alg = envelope.get("alg")
    if alg not in ("chacha20-poly1305", "aes-256-gcm"):
        raise CryptoIntegrityError(f"Unsupported AEAD algorithm: {alg}")

    try:
        nonce = base64.b64decode(str(envelope["nonce"]), validate=True)
        ct = base64.b64decode(str(envelope["ciphertext"]), validate=True)
    except Exception as exc:
        raise CryptoIntegrityError("Invalid base64 encoding in encrypted envelope") from exc

    if len(nonce) != 12 or len(ct) < 16:
        raise CryptoIntegrityError("Malformed nonce or ciphertext length")

    aad = _build_aad(purpose, alg)
    if alg == "aes-256-gcm":
        if not HAS_AESGCM or AESGCM is None:
            raise CryptoIntegrityError("AES-256-GCM envelope requires python3-cryptography")
        try:
            return AESGCM(bytes(key)).decrypt(nonce, ct, aad)
        except Exception as exc:
            raise CryptoIntegrityError("AES-256-GCM authentication failed") from exc
    return chacha20_poly1305_decrypt(bytes(key), nonce, ct, aad)


def encrypt_json_with_key(
    payload: dict[str, Any],
    key: bytes,
    *,
    purpose: str = "store",
    prefer_aesgcm: bool = False,
) -> dict[str, Any]:
    """Serializes a dictionary as canonical JSON and encrypts it under a 32-byte key."""
    plaintext = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
    return encrypt_bytes_with_key(plaintext, key, purpose=purpose, prefer_aesgcm=prefer_aesgcm)


def decrypt_json_with_key(
    envelope: dict[str, Any],
    key: bytes,
    *,
    expected_purpose: str | None = None,
) -> dict[str, Any]:
    """Decrypts and parses a JSON dictionary envelope encrypted with a 32-byte key."""
    pt = decrypt_bytes_with_key(envelope, key, expected_purpose=expected_purpose)
    try:
        parsed = json.loads(pt.decode("utf-8"))
    except Exception as exc:
        raise CryptoIntegrityError("Decrypted payload is not valid UTF-8 JSON") from exc
    if not isinstance(parsed, dict):
        raise CryptoIntegrityError("Decrypted root must be a JSON object")
    return parsed


def encrypt_json_payload(
    payload: dict[str, Any],
    passphrase: str,
    *,
    purpose: str = "keywrap",
    prefer_aesgcm: bool = False,
) -> dict[str, Any]:
    """Encrypts a dictionary into a passphrase-derived AEAD JSON envelope."""
    salt = secrets.token_bytes(16)
    key = derive_key_scrypt(passphrase, salt)
    envelope = encrypt_json_with_key(payload, key, purpose=purpose, prefer_aesgcm=prefer_aesgcm)
    envelope["kdf"] = KDF_ID
    envelope["salt"] = base64.b64encode(salt).decode("ascii")
    return envelope


def decrypt_json_payload(
    envelope: dict[str, Any],
    passphrase: str,
    *,
    expected_purpose: str | None = None,
) -> dict[str, Any]:
    """Verifies and decrypts a passphrase-derived Vento AEAD JSON envelope."""
    if not isinstance(envelope, dict) or envelope.get("vento_enc") is not True:
        raise CryptoIntegrityError("Not a valid Vento encrypted envelope")
    if envelope.get("version") != 1 or envelope.get("kdf") != KDF_ID:
        raise CryptoIntegrityError("Unsupported Vento envelope version or KDF")
    try:
        salt = base64.b64decode(str(envelope["salt"]), validate=True)
    except Exception as exc:
        raise CryptoIntegrityError("Invalid salt encoding in encrypted envelope") from exc
    if len(salt) != 16:
        raise CryptoIntegrityError("Malformed salt length")
    try:
        key = derive_key_scrypt(passphrase, salt)
    except ValueError as exc:
        raise CryptoIntegrityError(str(exc)) from exc
    return decrypt_json_with_key(envelope, key, expected_purpose=expected_purpose)
