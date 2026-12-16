"""Real Iconic Country Landmark Photograph Fetcher for Vento City Side-Facts.

Maps countries to their most famous, iconic landmark on Wikipedia/Wikimedia Commons
(e.g. Statue of Liberty for United States, Mount Fuji for Japan, Brandenburg Gate
for Germany, Eiffel Tower for France, Sydney Opera House for Australia, etc.),
fetches the high-resolution photograph over hardened HTTPS (SSRF-checked, TLS 1.2+,
strict size & MIME caps), caches it in memory, and returns a CSP-safe `data:` URI.
"""

from __future__ import annotations

import base64
import json
import re
import ssl
import threading
import unicodedata
import urllib.parse
import urllib.request
from typing import Any

from .security import SafeRedirectHandler, SecurityViolationError, sanitize_text, validate_outbound_url

WIKIPEDIA_API_URL = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "VentoWeatherApp/2.0 (Linux Desktop; https://github.com/louis1343/Vento)"
MAX_IMAGE_BYTES = 650_000
MAX_API_BYTES = 512_000

# Country -> (Wikipedia landmark article title, clean display caption)
COUNTRY_ICONIC_LANDMARKS: dict[str, tuple[str, str]] = {
    "united states": ("Statue of Liberty", "Statue of Liberty"),
    "united states of america": ("Statue of Liberty", "Statue of Liberty"),
    "usa": ("Statue of Liberty", "Statue of Liberty"),
    "united kingdom": ("Tower Bridge", "Tower Bridge"),
    "uk": ("Tower Bridge", "Tower Bridge"),
    "france": ("Eiffel Tower", "Eiffel Tower"),
    "germany": ("Brandenburg Gate", "Brandenburg Gate"),
    "deutschland": ("Brandenburg Gate", "Brandenburg Gate"),
    "japan": ("Mount Fuji", "Mount Fuji"),
    "australia": ("Sydney Opera House", "Sydney Opera House"),
    "brazil": ("Christ the Redeemer (statue)", "Christ the Redeemer"),
    "egypt": ("Great Pyramid of Giza", "Great Pyramid of Giza"),
    "kenya": ("Maasai Mara", "Maasai Mara"),
    "india": ("Taj Mahal", "Taj Mahal"),
    "singapore": ("Marina Bay Sands", "Marina Bay Sands"),
    "canada": ("Banff National Park", "Banff National Park"),
    "united arab emirates": ("Burj Khalifa", "Burj Khalifa"),
    "uae": ("Burj Khalifa", "Burj Khalifa"),
    "south africa": ("Table Mountain", "Table Mountain"),
    "switzerland": ("Matterhorn", "Matterhorn"),
    "spain": ("Sagrada Família", "Sagrada Família"),
    "italy": ("Colosseum", "Colosseum"),
    "sweden": ("Stockholm Palace", "Stockholm Palace"),
    "turkey": ("Hagia Sophia", "Hagia Sophia"),
    "turkiye": ("Hagia Sophia", "Hagia Sophia"),
    "south korea": ("Gyeongbokgung", "Gyeongbokgung Palace"),
    "korea": ("Gyeongbokgung", "Gyeongbokgung Palace"),
    "thailand": ("Wat Arun", "Wat Arun"),
    "indonesia": ("Borobudur", "Borobudur"),
    "mexico": ("Chichen Itza", "Chichen Itza"),
    "argentina": ("Iguazu Falls", "Iguazu Falls"),
    "peru": ("Machu Picchu", "Machu Picchu"),
    "morocco": ("Hassan II Mosque", "Hassan II Mosque"),
    "nigeria": ("Zuma Rock", "Zuma Rock"),
    "saudi arabia": ("Kingdom Centre", "Kingdom Centre"),
    "china": ("Great Wall of China", "Great Wall of China"),
    "new zealand": ("Milford Sound", "Milford Sound"),
    "austria": ("Schönbrunn Palace", "Schönbrunn Palace"),
    "netherlands": ("Kinderdijk", "Kinderdijk Windmills"),
    "the netherlands": ("Kinderdijk", "Kinderdijk Windmills"),
    "portugal": ("Pena Palace", "Pena Palace"),
    "greece": ("Parthenon", "Parthenon"),
    "norway": ("Geirangerfjord", "Geirangerfjord"),
    "iceland": ("Kirkjufell", "Kirkjufell"),
    "czechia": ("Charles Bridge", "Charles Bridge"),
    "czech republic": ("Charles Bridge", "Charles Bridge"),
    "poland": ("Wawel Castle", "Wawel Castle"),
    "ethiopia": ("Lalibela", "Rock-Hewn Churches of Lalibela"),
    "taiwan": ("Taipei 101", "Taipei 101"),
    "philippines": ("Mayon", "Mayon Volcano"),
    "chile": ("Torres del Paine National Park", "Torres del Paine"),
    "colombia": ("Cartagena, Colombia", "Cartagena"),
    "ireland": ("Cliffs of Moher", "Cliffs of Moher"),
    "belgium": ("Grand-Place", "Grand-Place, Brussels"),
    "denmark": ("Nyhavn", "Nyhavn, Copenhagen"),
    "finland": ("Helsinki Cathedral", "Helsinki Cathedral"),
    "russia": ("Saint Basil's Cathedral", "Saint Basil's Cathedral"),
    "ukraine": ("Saint Sophia Cathedral, Kyiv", "Saint Sophia Cathedral"),
    "vietnam": ("Hạ Long Bay", "Hạ Long Bay"),
    "malaysia": ("Petronas Towers", "Petronas Towers"),
    "jordan": ("Petra", "Petra"),
    "israel": ("Dome of the Rock", "Dome of the Rock"),
    "croatia": ("Dubrovnik", "Dubrovnik"),
    "hungary": ("Hungarian Parliament Building", "Hungarian Parliament"),
    "romania": ("Bran Castle", "Bran Castle"),
    "cuba": ("Old Havana", "Old Havana"),
}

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


def _fold(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", str(text or ""))
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return stripped.strip().casefold()


def _build_opener() -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context()
    if hasattr(ssl, "TLSVersion"):
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ctx),
        SafeRedirectHandler(allow_loopback_test=False),
    )


def _is_allowed_wikimedia_url(url: str) -> bool:
    if not url.startswith("https://"):
        return False
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    return any(host == allowed or host.endswith(f".{allowed}") for allowed in _ALLOWED_IMAGE_HOSTS)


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


def _fetch_pageimage_for_landmark(article_title: str) -> str | None:
    """Fetches the curated lead thumbnail photograph for a landmark's Wikipedia article."""
    params = urllib.parse.urlencode(
        {
            "action": "query",
            "titles": article_title,
            "prop": "pageimages",
            "piprop": "thumbnail",
            "pithumbsize": "800",
            "format": "json",
            "redirects": "1",
        }
    )
    raw, _ = _https_get(f"{WIKIPEDIA_API_URL}?{params}", max_bytes=MAX_API_BYTES, timeout=7.0)
    data = json.loads(raw.decode("utf-8", errors="replace"))
    pages = list((data.get("query") or {}).get("pages", {}).values())
    for page in pages:
        thumb = (page.get("thumbnail") or {}).get("source")
        if isinstance(thumb, str) and _is_allowed_wikimedia_url(thumb):
            return thumb
    return None


def _clean_photo_caption(file_title: str, country: str) -> str:
    label = file_title
    if label.lower().startswith("file:"):
        label = label[5:]
    label = re.sub(r"\.(jpe?g|png|webp)$", "", label, flags=re.IGNORECASE)
    label = label.replace("_", " ").strip()
    label = sanitize_text(label, max_len=64)
    if label:
        return f"{label} · Wikimedia Commons"
    return f"{country} · Wikimedia Commons"


def _pick_fallback_photo_for_title(title: str) -> tuple[str, str] | None:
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
        if not _is_allowed_wikimedia_url(url):
            continue
        candidates.append((w * h, file_title, url))

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1], candidates[0][2]


def fetch_country_photo(country: str, city: str = "") -> dict[str, Any] | None:
    """Returns a CSP-safe data URI + attribution for the country's most iconic landmark photograph."""
    clean_country = sanitize_text(country, max_len=80)
    clean_city = sanitize_text(city, max_len=80)
    country_key = _fold(clean_country)
    cache_key = country_key or _fold(clean_city)
    if not cache_key:
        return None

    with _CACHE_LOCK:
        if cache_key in _PHOTO_CACHE:
            cached = _PHOTO_CACHE[cache_key]
            return dict(cached) if cached else None

    result: dict[str, str] | None = None
    try:
        img_url: str | None = None
        caption: str = ""

        # 1. Primary path: Iconic curated landmark for the country
        landmark = COUNTRY_ICONIC_LANDMARKS.get(country_key)
        if landmark is not None:
            article_title, display_name = landmark
            img_url = _fetch_pageimage_for_landmark(article_title)
            if img_url:
                caption = f"{display_name} · Wikimedia Commons"

        # 2. Fallback for unlisted countries: Wikipedia Tourism / Country landscape photo
        if not img_url:
            search_titles: list[str] = []
            if clean_country:
                search_titles.extend([f"Tourism in {clean_country}", f"Tourism in the {clean_country}", clean_country])
            if clean_city and _fold(clean_city) != country_key:
                search_titles.append(clean_city)
            for title in search_titles:
                try:
                    picked = _pick_fallback_photo_for_title(title)
                except Exception:
                    picked = None
                if picked is not None:
                    file_title, img_url = picked
                    caption = _clean_photo_caption(file_title, clean_country or clean_city)
                    break

        if img_url:
            img_bytes, mime = _https_get(img_url, max_bytes=MAX_IMAGE_BYTES, timeout=8.0)
            if mime in _ALLOWED_MIMES and len(img_bytes) >= 2048:
                b64 = base64.b64encode(img_bytes).decode("ascii")
                result = {
                    "dataUrl": f"data:{mime};base64,{b64}",
                    "source": caption or f"{clean_country or clean_city} · Wikimedia Commons",
                    "country": clean_country or clean_city,
                }
    except Exception:
        result = None

    with _CACHE_LOCK:
        if len(_PHOTO_CACHE) > 96:
            _PHOTO_CACHE.clear()
        _PHOTO_CACHE[cache_key] = result

    return dict(result) if result else None
