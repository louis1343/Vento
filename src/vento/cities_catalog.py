"""Curated Global Cities Catalog & City Side-Facts Resolver for Vento.

Provides 54 major world cities across Tier 1 (overview >=1.0x), Tier 2 (>=1.55x),
and Tier 3 (>=2.3x) spanning all 6 inhabited continents, each paired with CSP-safe
local SVG architectural/landscape illustrations and CC0 1.0 attribution.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from .geolocation import round_coordinates
from .security import sanitize_text

DEFAULT_PICTURE_SOURCE = "Vento Architectural Vector Collection (CC0 1.0 Public Domain)"
REGIONAL_PICTURE_SOURCE = "Vento Regional Vector Collection (CC0 1.0 Public Domain)"

CONTINENT_REGIONAL_ASSETS: dict[str, str] = {
    "Europe": "assets/cities/europe_rhine.svg",
    "Asia": "assets/cities/asia_skyline.svg",
    "Africa": "assets/cities/africa_savanna.svg",
    "North America": "assets/cities/americas_coast.svg",
    "South America": "assets/cities/rio_harbor.svg",
    "Oceania": "assets/cities/oceania_bay.svg",
}


def _city(
    cid: str,
    name: str,
    region: str,
    country: str,
    continent: str,
    latitude: float,
    longitude: float,
    tier: int,
    area_km2: float,
    population: int,
    picture_asset: str,
    picture_source: str = DEFAULT_PICTURE_SOURCE,
) -> dict[str, Any]:
    rlat, rlon = round_coordinates(latitude, longitude)
    return {
        "id": cid,
        "name": name,
        "region": region,
        "country": country,
        "continent": continent,
        "latitude": rlat,
        "longitude": rlon,
        "tier": tier,
        "area_km2": area_km2,
        "population": population,
        "picture_asset": picture_asset,
        "picture_source": picture_source,
    }


CITIES_CATALOG: tuple[dict[str, Any], ...] = (
    # --- Tier 1: 14 Global Hubs (visible at zoom >= 1.0) ---
    _city("new-york", "New York", "New York", "United States", "North America", 40.71, -74.01, 1, 783.8, 8335897, "assets/cities/nyc_skyline.svg"),
    _city("london", "London", "Greater London", "United Kingdom", "Europe", 51.51, -0.13, 1, 1572.0, 8866180, "assets/cities/london_bridge.svg"),
    _city("paris", "Paris", "Île-de-France", "France", "Europe", 48.86, 2.35, 1, 105.4, 2102650, "assets/cities/paris_eiffel.svg"),
    _city("berlin", "Berlin", "Berlin", "Germany", "Europe", 52.52, 13.41, 1, 891.7, 3755251, "assets/cities/berlin_gate.svg"),
    _city("tokyo", "Tokyo", "Kanto", "Japan", "Asia", 35.68, 139.77, 1, 2194.1, 14094034, "assets/cities/tokyo_tower.svg"),
    _city("sydney", "Sydney", "New South Wales", "Australia", "Oceania", -33.87, 151.21, 1, 12368.0, 5312163, "assets/cities/sydney_opera.svg"),
    _city("rio-de-janeiro", "Rio de Janeiro", "Rio de Janeiro", "Brazil", "South America", -22.91, -43.17, 1, 1200.3, 6211423, "assets/cities/rio_harbor.svg"),
    _city("cairo", "Cairo", "Cairo Governorate", "Egypt", "Africa", 30.04, 31.24, 1, 3085.1, 10107125, "assets/cities/cairo_pyramids.svg"),
    _city("nairobi", "Nairobi", "Nairobi County", "Kenya", "Africa", -1.29, 36.82, 1, 696.1, 4397073, "assets/cities/africa_savanna.svg"),
    _city("mumbai", "Mumbai", "Maharashtra", "India", "Asia", 19.08, 72.88, 1, 603.4, 12442373, "assets/cities/asia_skyline.svg"),
    _city("singapore", "Singapore", "Central Singapore", "Singapore", "Asia", 1.35, 103.82, 1, 734.3, 5917600, "assets/cities/asia_skyline.svg"),
    _city("toronto", "Toronto", "Ontario", "Canada", "North America", 43.65, -79.38, 1, 630.2, 2794356, "assets/cities/americas_coast.svg"),
    _city("dubai", "Dubai", "Dubai", "United Arab Emirates", "Asia", 25.20, 55.27, 1, 4114.0, 3637000, "assets/cities/asia_skyline.svg"),
    _city("johannesburg", "Johannesburg", "Gauteng", "South Africa", "Africa", -26.20, 28.05, 1, 1645.0, 4803262, "assets/cities/africa_savanna.svg"),

    # --- Tier 2: 20 Major Regional Cities (revealed at zoom >= 1.55) ---
    _city("duesseldorf", "Düsseldorf", "North Rhine-Westphalia", "Germany", "Europe", 51.23, 6.78, 2, 217.4, 629047, "assets/cities/europe_rhine.svg"),
    _city("zurich", "Zurich", "Zurich", "Switzerland", "Europe", 47.38, 8.54, 2, 87.9, 428737, "assets/cities/europe_rhine.svg"),
    _city("madrid", "Madrid", "Community of Madrid", "Spain", "Europe", 40.42, -3.70, 2, 604.3, 3332035, "assets/cities/europe_rhine.svg"),
    _city("rome", "Rome", "Lazio", "Italy", "Europe", 41.90, 12.50, 2, 1285.3, 2755309, "assets/cities/europe_rhine.svg"),
    _city("stockholm", "Stockholm", "Stockholm County", "Sweden", "Europe", 59.33, 18.07, 2, 188.0, 984748, "assets/cities/nordic_fjord.svg"),
    _city("istanbul", "Istanbul", "Marmara", "Turkey", "Europe", 41.01, 28.98, 2, 5461.0, 15655924, "assets/cities/europe_rhine.svg"),
    _city("seoul", "Seoul", "Seoul Capital Area", "South Korea", "Asia", 37.57, 126.98, 2, 605.2, 9411000, "assets/cities/asia_skyline.svg"),
    _city("bangkok", "Bangkok", "Bangkok", "Thailand", "Asia", 13.76, 100.50, 2, 1568.7, 10539000, "assets/cities/asia_skyline.svg"),
    _city("jakarta", "Jakarta", "DKI Jakarta", "Indonesia", "Asia", -6.21, 106.85, 2, 661.5, 10672100, "assets/cities/asia_skyline.svg"),
    _city("mexico-city", "Mexico City", "CDMX", "Mexico", "North America", 19.43, -99.13, 2, 1485.0, 9209944, "assets/cities/americas_coast.svg"),
    _city("buenos-aires", "Buenos Aires", "Buenos Aires", "Argentina", "South America", -34.60, -58.38, 2, 203.0, 3120612, "assets/cities/rio_harbor.svg"),
    _city("lima", "Lima", "Lima Province", "Peru", "South America", -12.05, -77.04, 2, 2672.3, 10092000, "assets/cities/rio_harbor.svg"),
    _city("los-angeles", "Los Angeles", "California", "United States", "North America", 34.05, -118.24, 2, 1302.0, 3820914, "assets/cities/americas_coast.svg"),
    _city("chicago", "Chicago", "Illinois", "United States", "North America", 41.88, -87.63, 2, 606.1, 2665039, "assets/cities/nyc_skyline.svg"),
    _city("casablanca", "Casablanca", "Casablanca-Settat", "Morocco", "Africa", 33.57, -7.59, 2, 220.0, 3236000, "assets/cities/cairo_pyramids.svg"),
    _city("lagos", "Lagos", "Lagos State", "Nigeria", "Africa", 6.52, 3.38, 2, 1171.3, 15946000, "assets/cities/africa_savanna.svg"),
    _city("riyadh", "Riyadh", "Riyadh Province", "Saudi Arabia", "Asia", 24.71, 46.68, 2, 1973.0, 7009120, "assets/cities/cairo_pyramids.svg"),
    _city("delhi", "Delhi", "National Capital Territory", "India", "Asia", 28.61, 77.21, 2, 1484.0, 16787941, "assets/cities/asia_skyline.svg"),
    _city("shanghai", "Shanghai", "Shanghai", "China", "Asia", 31.23, 121.47, 2, 6340.5, 24870895, "assets/cities/asia_skyline.svg"),
    _city("auckland", "Auckland", "Auckland Region", "New Zealand", "Oceania", -36.85, 174.76, 2, 1086.0, 1531400, "assets/cities/oceania_bay.svg"),

    # --- Tier 3: 20 Detailed Cities (revealed at zoom >= 2.3) ---
    _city("munich", "Munich", "Bavaria", "Germany", "Europe", 48.14, 11.58, 3, 310.7, 1512491, "assets/cities/berlin_gate.svg"),
    _city("vienna", "Vienna", "Vienna", "Austria", "Europe", 48.21, 16.37, 3, 414.9, 2005760, "assets/cities/europe_rhine.svg"),
    _city("amsterdam", "Amsterdam", "North Holland", "Netherlands", "Europe", 52.37, 4.90, 3, 219.3, 921468, "assets/cities/europe_rhine.svg"),
    _city("lisbon", "Lisbon", "Lisbon District", "Portugal", "Europe", 38.72, -9.14, 3, 100.1, 545796, "assets/cities/europe_rhine.svg"),
    _city("athens", "Athens", "Attica", "Greece", "Europe", 37.98, 23.73, 3, 412.0, 643452, "assets/cities/europe_rhine.svg"),
    _city("oslo", "Oslo", "Oslo", "Norway", "Europe", 59.91, 10.75, 3, 454.1, 717710, "assets/cities/nordic_fjord.svg"),
    _city("reykjavik", "Reykjavik", "Capital Region", "Iceland", "Europe", 64.15, -21.94, 3, 273.0, 139875, "assets/cities/nordic_fjord.svg"),
    _city("prague", "Prague", "Prague", "Czechia", "Europe", 50.08, 14.44, 3, 496.2, 1357326, "assets/cities/europe_rhine.svg"),
    _city("warsaw", "Warsaw", "Masovian", "Poland", "Europe", 52.23, 21.01, 3, 517.2, 1861644, "assets/cities/europe_rhine.svg"),
    _city("cape-town", "Cape Town", "Western Cape", "South Africa", "Africa", -33.92, 18.42, 3, 2461.0, 4772846, "assets/cities/africa_savanna.svg"),
    _city("addis-ababa", "Addis Ababa", "Addis Ababa", "Ethiopia", "Africa", 9.03, 38.74, 3, 527.0, 3945000, "assets/cities/africa_savanna.svg"),
    _city("osaka", "Osaka", "Kansai", "Japan", "Asia", 34.69, 135.50, 3, 225.3, 2752412, "assets/cities/tokyo_tower.svg"),
    _city("taipei", "Taipei", "Northern Taiwan", "Taiwan", "Asia", 25.03, 121.57, 3, 271.8, 2494813, "assets/cities/asia_skyline.svg"),
    _city("manila", "Manila", "Metro Manila", "Philippines", "Asia", 14.60, 120.98, 3, 42.9, 1846513, "assets/cities/asia_skyline.svg"),
    _city("perth", "Perth", "Western Australia", "Australia", "Oceania", -31.95, 115.86, 3, 6417.9, 2309338, "assets/cities/oceania_bay.svg"),
    _city("santiago", "Santiago", "Santiago Metropolitan", "Chile", "South America", -33.45, -70.67, 3, 641.4, 6257516, "assets/cities/rio_harbor.svg"),
    _city("bogota", "Bogotá", "Cundinamarca", "Colombia", "South America", 4.71, -74.07, 3, 1587.0, 7968095, "assets/cities/rio_harbor.svg"),
    _city("vancouver", "Vancouver", "British Columbia", "Canada", "North America", 49.28, -123.12, 3, 115.2, 662248, "assets/cities/americas_coast.svg"),
    _city("miami", "Miami", "Florida", "United States", "North America", 25.76, -80.19, 3, 143.1, 455924, "assets/cities/americas_coast.svg"),
    _city("honolulu", "Honolulu", "Hawaii", "United States", "Oceania", 21.31, -157.86, 3, 177.2, 350964, "assets/cities/oceania_bay.svg"),
)


def _fold(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", str(text or ""))
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return stripped.strip().casefold()


def _infer_continent(country: str, lat: float, lon: float) -> str:
    c = _fold(country)
    europe_hints = (
        "germany", "france", "united kingdom", "uk", "switzerland", "spain", "italy",
        "sweden", "norway", "iceland", "austria", "netherlands", "portugal", "greece",
        "czech", "poland", "belgium", "denmark", "finland", "ireland", "turkey", "ukraine",
    )
    na_hints = ("united states", "usa", "canada", "mexico", "cuba", "jamaica", "panama", "costa rica")
    sa_hints = ("brazil", "argentina", "peru", "chile", "colombia", "ecuador", "uruguay", "bolivia", "venezuela")
    africa_hints = ("egypt", "kenya", "south africa", "morocco", "nigeria", "ethiopia", "ghana", "algeria", "tunisia", "tanzania")
    oceania_hints = ("australia", "new zealand", "fiji", "papua", "samoa")
    asia_hints = ("japan", "india", "china", "singapore", "south korea", "korea", "thailand", "indonesia", "taiwan", "philippines", "uae", "emirates", "saudi", "vietnam", "malaysia", "israel")

    if any(h in c for h in oceania_hints):
        return "Oceania"
    if any(h in c for h in sa_hints):
        return "South America"
    if any(h in c for h in na_hints):
        return "North America"
    if any(h in c for h in europe_hints):
        return "Europe"
    if any(h in c for h in africa_hints):
        return "Africa"
    if any(h in c for h in asia_hints):
        return "Asia"

    # Coordinate bounding-box fallback
    if lon <= -30.0:
        return "South America" if lat < 12.5 else "North America"
    if lon >= 110.0 and lat <= -10.0:
        return "Oceania"
    if -20.0 <= lon <= 55.0 and lat <= 35.5:
        return "Africa"
    if -26.0 <= lon <= 45.0 and lat > 35.5:
        return "Europe"
    return "Asia"


def _copy_city(city: dict[str, Any], *, is_catalog: bool = True) -> dict[str, Any]:
    out = dict(city)
    out["is_catalog_city"] = is_catalog
    return out


def get_all_cities() -> list[dict[str, Any]]:
    """Returns copies of all curated cities in the catalog."""
    return [_copy_city(c, is_catalog=True) for c in CITIES_CATALOG]


def get_cities_for_zoom(zoom: float) -> list[dict[str, Any]]:
    """Returns progressively disclosed cities based on map/globe zoom factor."""
    z = float(zoom)
    max_tier = 1
    if z >= 2.3:
        max_tier = 3
    elif z >= 1.55:
        max_tier = 2
    return [_copy_city(c, is_catalog=True) for c in CITIES_CATALOG if int(c["tier"]) <= max_tier]


def find_city_facts(
    name: str = "",
    latitude: float | None = None,
    longitude: float | None = None,
    country: str = "",
    region: str = "",
) -> dict[str, Any]:
    """Resolves City Side-Facts in priority order:
    1. Coordinate proximity (`<= 0.5°` in both lat and lon, preferring closest match).
    2. Exact case-insensitive `(name, country)` match.
    3. Unique name match ONLY when `country` is empty or matches.
    4. Synthesized fallback City Side-Facts with continent inference, rounded coords, and regional SVG.
    """
    clean_name = sanitize_text(name, max_len=80)
    clean_country = sanitize_text(country, max_len=80)
    clean_region = sanitize_text(region, max_len=80)

    has_coords = latitude is not None and longitude is not None
    rlat, rlon = round_coordinates(float(latitude), float(longitude)) if has_coords else (0.0, 0.0)

    # 1. Coordinate proximity (<= 0.5 deg)
    if has_coords:
        best_city: dict[str, Any] | None = None
        best_dist = float("inf")
        for city in CITIES_CATALOG:
            dlat = abs(city["latitude"] - rlat)
            dlon = abs(city["longitude"] - rlon)
            if dlat <= 0.5 and dlon <= 0.5:
                dist = (dlat * dlat) + (dlon * dlon)
                if dist < best_dist:
                    best_dist = dist
                    best_city = city
        if best_city is not None:
            return _copy_city(best_city, is_catalog=True)

    folded_name = _fold(clean_name)
    folded_country = _fold(clean_country)

    # 2. Exact (name, country) match
    if folded_name and folded_country:
        for city in CITIES_CATALOG:
            if _fold(city["name"]) == folded_name and _fold(city["country"]) == folded_country:
                return _copy_city(city, is_catalog=True)

    # 3. Unique name match ONLY when country is empty or matches
    if folded_name and not folded_country:
        matches = [c for c in CITIES_CATALOG if _fold(c["name"]) == folded_name]
        if len(matches) == 1:
            return _copy_city(matches[0], is_catalog=True)

    # 4. Synthesized fallback
    continent = _infer_continent(clean_country, rlat, rlon)
    pic_asset = CONTINENT_REGIONAL_ASSETS.get(continent, "assets/cities/europe_rhine.svg")
    if continent == "Europe" and rlat >= 56.0:
        pic_asset = "assets/cities/nordic_fjord.svg"

    display_name = clean_name or "Selected Location"
    cid = _fold(display_name).replace(" ", "-") or "custom-location"
    return {
        "id": cid,
        "name": display_name,
        "region": clean_region,
        "country": clean_country,
        "continent": continent,
        "latitude": rlat,
        "longitude": rlon,
        "tier": 3,
        "area_km2": None,
        "population": None,
        "picture_asset": pic_asset,
        "picture_source": REGIONAL_PICTURE_SOURCE,
        "is_catalog_city": False,
    }
