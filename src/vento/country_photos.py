"""Real Country Photograph Fetcher for Vento City Side-Facts.

Fetches real, landscape-oriented public Wikimedia Commons photographs for any
country over hardened HTTPS (SSRF-checked, TLS 1.2+, strict size & MIME caps),
caches them in memory, and returns CSP-safe `data:` URIs so the UI never needs
to loosen `img-src 'self' data:`.
"""

from __future__ import annotations

import base64
import json
import re
import ssl
import threading
import urllib.parse
import urllib.request
from typing import Any

from .security import SafeRedirectHandler, SecurityViolationError, sanitize_text, validate_outbound_url

WIKIPEDIA_API_URL = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "VentoWeatherApp/2.0 (Linux Desktop; https://github.com/louis1343/Vento)"
MAX_IMAGE_BYTES = 650_000
MAX_API_BYTES = 512_000

_BAD_TITLE_RE = re.compile(
    r"flag|map|karte|locator|coat|seal|emblem|chart|graph|logo|icon|symbol|"
    r"stub|stamp|coin|currency|banknote|passport|portrait|president|minister|"
    r"chancellor|king|queen|emperor|pm_|diagram|scheme|location|regions|blank|"
    r"outline|adm|munic|arms|crest|shield|insignia|banner|collage|montage",
    re.IGNORECASE,
)

_ALLOWED_IMAGE_HOSTS = (
    "upload.wikimedia.org",
    "thumb.wikimedia.org",
    "commons.wikimedia.org",
    "en.wikipedia.org",
)

_ALLOWED_MIMES = frozenset({"image/jpeg", "image/png", "image/webp"})

_CACHE_LOCK = threading.Lock()
_PHOTO_CACHE: dict[str, dict[str, str] | None] = {}


def _build_opener() -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context()
    if hasattr(ssl, "TLSVersion"):
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx),
        SafeRedirectHandler(allow_loopback_test=False),
    )


def _https_get(url: str, *, max_bytes: int, timeout: float = 8.0) -> tuple[bytes, str]:
    validate_outbound_url(url, allow_query=True, allow_fragment=False, allow_loopback_test=False)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    opener = _build_opener()
    with opener.open(req, timeout=timeout) as resp:
        ctype = str(resp.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = resp.read(32768)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise SecurityViolationError(f"Remote asset exceeded {max_bytes} byte limit")
            chunks.append(chunk)
        return b"".join(chunks), ctype


def _clean_photo_caption(file_title: str, country: str) -> str:
    label = file_title
    if label.lower().startswith("file:"):
        label = label[5:]
    label = re.sub(r"\.(jpe?g|png|webp)$", "", label, flags=re.IGNORECASE)
    label = label.replace("_", " ").strip()
    label = sanitize_text(label, max_len=64)
    if label:
        return f"Wikimedia Commons · {label}"
    return f"Wikimedia Commons · {country}"


def _pick_best_photo_for_title(title: str) -> tuple[str, str] | None:
    params = urllib.parse.urlencode(
        {
            "action": "query",
            "titles": title,
            "generator": "images",
            "gimlimit": "24",
            "prop": "imageinfo",
            "iiprop": "url|size|mime",
            "iiurlwidth": "720",
            "format": "json",
            "redirects": "1",
        }
    )
    raw, _ = _https_get(f"{WIKIPEDIA_API_URL}?{params}", max_bytes=MAX_API_BYTES, timeout=7.0)
    data = json.loads(raw.decode("utf-8", errors="replace"))
    pages = list((data.get("query") or {}).get("pages", {}).values())

    candidates: list[tuple[int, str, str]] = []
    for page in pages:
        file_title = str(page.get("title") or "")
        if not file_title.lower().endswith((".jpg", ".jpeg")):
            continue
        if _BAD_TITLE_RE.search(file_title):
            continue
        info_list = page.get("imageinfo") or []
        if not info_list:
            continue
        ii = info_list[0]
        w = int(ii.get("width") or 0)
        h = int(ii.get("height") or 0)
        if w < 550 or h < 320:
            continue
        aspect = w / float(max(1, h))
        if not (1.15 <= aspect <= 2.45):
            continue
        url = str(ii.get("thumburl") or ii.get("url") or "")
        if not url.startswith("https://"):
            continue
        parsed = urllib.parse.urlsplit(url)
        host = (parsed.hostname or "").lower()
        if not any(host == allowed or host.endswith(f".{allowed}") for allowed in _ALLOWED_IMAGE_HOSTS):
            continue
        candidates.append((w * h, file_title, url))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1], candidates[0][2]


def fetch_country_photo(country: str, city: str = "") -> dict[str, Any] | None:
    """Returns a CSP-safe data URI + attribution for a real country photograph, or None."""
    clean_country = sanitize_text(country, max_len=80)
    clean_city = sanitize_text(city, max_len=80)
    cache_key = (clean_country or clean_city).strip().casefold()
    if not cache_key:
        return None

    with _CACHE_LOCK:
        if cache_key in _PHOTO_CACHE:
            cached = _PHOTO_CACHE[cache_key]
            return dict(cached) if cached else None

    search_titles: list[str] = []
    if clean_country:
        search_titles.extend(
            [
                f"Tourism in {clean_country}",
                f"Tourism in the {clean_country}",
                clean_country,
            ]
        )
    if clean_city and clean_city.casefold() != clean_country.casefold():
        search_titles.append(clean_city)

    result: dict[str, str] | None = None
    try:
        picked: tuple[str, str] | None = None
        for title in search_titles:
            try:
                picked = _pick_best_photo_for_title(title)
            except Exception:
                picked = None
            if picked is not None:
                break

        if picked is not None:
            file_title, img_url = picked
            img_bytes, mime = _https_get(img_url, max_bytes=MAX_IMAGE_BYTES, timeout=8.0)
            if mime in _ALLOWED_MIMES and len(img_bytes) >= 2048:
                b64 = base64.b64encode(img_bytes).decode("ascii")
                result = {
                    "dataUrl": f"data:{mime};base64,{b64}",
                    "source": _clean_photo_caption(file_title, clean_country or clean_city),
                    "country": clean_country or clean_city,
                }
    except Exception:
        result = None

    with _CACHE_LOCK:
        if len(_PHOTO_CACHE) > 96:
            _PHOTO_CACHE.clear()
        _PHOTO_CACHE[cache_key] = result

    return dict(result) if result else None
