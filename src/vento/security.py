"""Security primitives: SSRF protection, secret redaction, TLS hardening, safe file permissions,
anti-symlink atomic writes, JSON bomb defenses, and string sanitization.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import socket
import ssl
import stat
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

MAX_HTTP_BYTES = 1_048_576  # 1 MiB strict cap on API responses
MAX_JSON_DEPTH = 14

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TAG_RE = re.compile(r"[<>]")

_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:api[_-]?key|token|key|secret|pass(?:word|wd)?|auth|access_token|client_secret|x[_-]api[_-]key)=)([^&\s#]+)"
)
_URL_CREDS_RE = re.compile(r"(https?://)([^/@\s]+)@")
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)([A-Za-z0-9._~+/=-]{6,})")

_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata",
        "metadata.google.internal",
        "metadata.google",
        "instance-data",
    }
)


class SecurityViolationError(ValueError):
    """Raised when an input, path, URL, or network peer violates security policy."""


def sanitize_text(value: Any, max_len: int = 120, allow_newlines: bool = False) -> str:
    """Normalizes Unicode, strips control characters and HTML angle brackets, and caps length."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = _CTRL_RE.sub("", text)
    if not allow_newlines:
        text = text.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    text = _TAG_RE.sub("", text).strip()
    if len(text) > max_len:
        text = text[:max_len].rstrip()
    return text


def redact_url_secrets(text: str) -> str:
    """Masks sensitive query parameters, embedded URL credentials, and Bearer tokens in strings."""
    if not text:
        return ""
    out = _QUERY_SECRET_RE.sub(r"\1[REDACTED]", str(text))
    out = _URL_CREDS_RE.sub(r"\1[REDACTED]@", out)
    out = _BEARER_RE.sub(r"\1[REDACTED]", out)
    return out


def _check_ip_allowed(ip_str: str, *, allow_loopback_test: bool = False) -> None:
    ip = ipaddress.ip_address(ip_str)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    if ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        raise SecurityViolationError(f"Blocked reserved/unspecified IP target: {ip}")
    if ip.is_link_local:
        # Blocks 169.254.169.254 cloud metadata SSRF & fe80:: link-local
        raise SecurityViolationError(f"Blocked link-local / metadata IP target: {ip}")
    if ip.is_loopback:
        if not allow_loopback_test:
            raise SecurityViolationError(f"Blocked loopback SSRF target: {ip}")
        return
    if ip.is_private:
        raise SecurityViolationError(f"Blocked private network IP target: {ip}")
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        raise SecurityViolationError(f"Blocked carrier-grade NAT IP target: {ip}")


def validate_outbound_url(
    url: str,
    *,
    allow_query: bool = False,
    allow_fragment: bool = False,
    allow_loopback_test: bool = False,
    resolve_dns: bool = True,
) -> urllib.parse.SplitResult:
    """Validates an outbound URL against SSRF, protocol smuggling, query/fragment injection, and credential spoofing."""
    if not isinstance(url, str) or not url.strip():
        raise SecurityViolationError("URL must not be empty")
    raw = url.strip()
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise SecurityViolationError("URL contains control characters")

    parsed = urllib.parse.urlsplit(raw)
    scheme = parsed.scheme.lower()
    if scheme not in ("https", "http"):
        raise SecurityViolationError(f"Disallowed URL scheme '{scheme}': only https is permitted")
    if scheme == "http" and not allow_loopback_test:
        raise SecurityViolationError("Insecure HTTP URL rejected: HTTPS is required")
    if parsed.username or parsed.password or "@" in parsed.netloc:
        raise SecurityViolationError("Embedded URL credentials (user:pass@host) are forbidden")
    if not allow_query and (parsed.query or "?" in raw):
        raise SecurityViolationError("Query string is not permitted in endpoint URL")
    if not allow_fragment and (parsed.fragment or "#" in raw):
        raise SecurityViolationError("URL fragment is not permitted")
    if not parsed.hostname:
        raise SecurityViolationError("URL is missing a hostname")

    host = parsed.hostname.strip().lower().rstrip(".")
    if (
        host in _BLOCKED_HOSTNAMES
        or host.endswith(".localhost")
        or host.endswith(".local")
        or host.endswith(".internal")
    ) and not allow_loopback_test:
        raise SecurityViolationError(f"Blocked internal/metadata SSRF hostname: {host}")

    # Direct IP literal check
    try:
        _check_ip_allowed(host, allow_loopback_test=allow_loopback_test)
        is_ip_literal = True
    except ValueError as exc:
        if isinstance(exc, SecurityViolationError):
            raise
        is_ip_literal = False

    # Optional DNS resolution check against DNS rebinding to loopback / private / metadata IPs
    if resolve_dns and not is_ip_literal:
        port = parsed.port or (443 if scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
        except socket.gaierror as exc:
            raise SecurityViolationError(f"DNS lookup failed for {host}: {exc}") from exc
        for info in infos:
            addr = info[4][0]
            _check_ip_allowed(addr, allow_loopback_test=allow_loopback_test)

    return parsed


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Blocks HTTPS -> HTTP downgrade redirects and validates redirect targets against SSRF."""

    def __init__(self, *, allow_loopback_test: bool = False) -> None:
        super().__init__()
        self.allow_loopback_test = allow_loopback_test

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        orig_scheme = urllib.parse.urlsplit(req.full_url).scheme.lower()
        joined = urllib.parse.urljoin(req.full_url, newurl)
        target = validate_outbound_url(
            joined,
            allow_query=True,
            allow_fragment=False,
            allow_loopback_test=self.allow_loopback_test,
        )
        if orig_scheme == "https" and target.scheme.lower() != "https":
            raise SecurityViolationError("Blocked TLS downgrade redirect from HTTPS to HTTP")
        return super().redirect_request(req, fp, code, msg, headers, joined)


def create_hardened_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    if hasattr(ssl, "TLSVersion"):
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def build_safe_opener(
    *,
    allow_loopback_test: bool = False,
    ssl_context: ssl.SSLContext | None = None,
) -> urllib.request.OpenerDirector:
    ctx = ssl_context or create_hardened_ssl_context()
    redirect_handler = SafeRedirectHandler(allow_loopback_test=allow_loopback_test)
    handlers: list[Any] = [redirect_handler, urllib.request.HTTPSHandler(context=ctx)]
    if allow_loopback_test:
        handlers.append(urllib.request.HTTPHandler())
    return urllib.request.build_opener(*handlers)


def read_bounded_response(resp: Any, max_bytes: int = MAX_HTTP_BYTES) -> bytes:
    """Reads at most `max_bytes` from an HTTP response, raising SecurityViolationError if exceeded."""
    data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise SecurityViolationError(f"Response exceeded safety cap of {max_bytes} bytes")
    return data


def _verify_depth(obj: Any, depth: int, max_depth: int) -> None:
    if depth > max_depth:
        raise SecurityViolationError(f"JSON nesting exceeded maximum depth of {max_depth}")
    if isinstance(obj, dict):
        if "__proto__" in obj or "constructor" in obj or "prototype" in obj:
            raise SecurityViolationError("Blocked prototype-pollution key in JSON")
        for v in obj.values():
            _verify_depth(v, depth + 1, max_depth)
    elif isinstance(obj, list):
        for item in obj:
            _verify_depth(item, depth + 1, max_depth)


def safe_json_loads(raw: bytes | str, max_bytes: int = MAX_HTTP_BYTES, max_depth: int = MAX_JSON_DEPTH) -> Any:
    """Safely parses JSON while blocking oversized payloads, deep recursion, and prototype pollution."""
    raw_bytes = raw.encode("utf-8") if isinstance(raw, str) else raw
    if len(raw_bytes) > max_bytes:
        raise SecurityViolationError(f"JSON payload size ({len(raw_bytes)} B) exceeds limit ({max_bytes} B)")
    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SecurityViolationError(f"Malformed JSON payload: {exc}") from exc
    _verify_depth(parsed, 0, max_depth)
    return parsed


def ensure_secure_dir(path: Path) -> Path:
    """Ensures target directory exists, is not itself a symlink, and has strict 0700 permissions."""
    p = Path(path)
    if p.is_symlink():
        raise SecurityViolationError(f"Refusing symlinked storage directory: {p}")
    p.mkdir(parents=True, exist_ok=True, mode=0o700)
    if p.is_symlink() or stat.S_ISLNK(os.lstat(p).st_mode):
        raise SecurityViolationError(f"Storage directory is a symlink: {p}")
    os.chmod(p, 0o700)
    return p


def ensure_not_symlink(path: Path) -> None:
    p = Path(path)
    if p.is_symlink():
        raise SecurityViolationError(f"Refusing to access symlink file: {p}")
    if p.exists():
        st = os.lstat(p)
        if stat.S_ISLNK(st.st_mode):
            raise SecurityViolationError(f"Refusing symlink target: {p}")


def atomic_write_secure(path: Path, content: bytes, mode: int = 0o600) -> None:
    """Atomically writes `content` to `path` with strict `0600` permissions, refusing symlinks."""
    target = Path(path)
    ensure_secure_dir(target.parent)
    ensure_not_symlink(target)

    rand_suffix = os.urandom(6).hex()
    tmp_path = target.parent / f".{target.name}.tmp.{os.getpid()}.{rand_suffix}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW

    fd = os.open(str(tmp_path), flags, mode)
    try:
        os.fchmod(fd, mode)
        os.write(fd, content)
        os.fsync(fd)
    except Exception:
        os.close(fd)
        try:
            os.unlink(str(tmp_path))
        except OSError:
            pass
        raise
    else:
        os.close(fd)

    try:
        ensure_not_symlink(target)
        os.replace(str(tmp_path), str(target))
        os.chmod(target, mode)
    except Exception:
        try:
            os.unlink(str(tmp_path))
        except OSError:
            pass
        raise
