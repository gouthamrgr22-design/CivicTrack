
"""
CivicTrack geocoding service.

Resolves complaint location text to coordinates with OpenStreetMap
Nominatim, following its usage policy:

- at most one request per second (serialized process-wide),
- a descriptive User-Agent identifying this application,
- results (including failures) cached in the local SQLite database so
  the same location is never requested twice,
- only the complaint's location text is sent. Titles, descriptions,
  citizen names, phone numbers and e-mail addresses are never sent.

Coordinates are never invented: a result is rejected when it is too
coarse (state/country level) or does not share any meaningful token with
the requested location. The resolution level is always recorded, so a
district-level match is never presented as a village-level one.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time

from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from core.database import get_connection


NOMINATIM_SEARCH_URL = os.environ.get(
    "CIVICTRACK_NOMINATIM_URL",
    "https://nominatim.openstreetmap.org/search",
)

APPLICATION_URL = "https://github.com/gouthamrgr22-design/CivicTrack"

MIN_REQUEST_INTERVAL = 1.1  # Nominatim: maximum 1 request per second.

DEFAULT_TIMEOUT = 5.0

UNRESOLVED_CACHE_DAYS = 7

COORDINATE_PATTERN = re.compile(
    r"^Coordinates:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)$",
    re.IGNORECASE,
)

# Ordered from most to least precise. A result below district level is
# too coarse to represent a complaint location.
ACCURACY_LEVELS = {
    "coordinates": 100,
    "address": 90,
    "street": 80,
    "locality": 70,
    "village": 60,
    "town": 55,
    "city": 50,
    "district": 40,
    "state": 30,
    "country": 10,
}

MINIMUM_ACCURACY = "district"

# Words that carry no identifying value on their own.
STOP_WORDS = {
    "india", "taluk", "taluku", "tehsil", "district", "state", "division",
    "road", "street", "layout", "stage", "block", "phase", "area", "near",
    "opposite", "behind", "the", "and", "main", "cross", "nagar", "colony",
    "city", "town", "village", "po", "pin", "post", "office", "location",
}

# Placeholder locations ("Test Location", "Demo Location") are not real
# addresses. They are never sent to the provider as a match candidate.
PLACEHOLDER_WORDS = {
    "test", "demo", "sample", "dummy", "example", "unknown", "fake",
    "placeholder",
}

# Query words that indicate a street/address-level location. Without one,
# a result is capped at settlement (locality/village/town/city) level.
ADDRESS_HINT_WORDS = {
    "road", "street", "avenue", "lane", "highway", "house", "building",
    "floor", "shop", "gate", "temple", "school", "hospital", "bus",
    "stand", "metro", "station", "circle", "junction", "signal",
    "path", "footpath", "opposite", "near",
}

_rate_lock = threading.Lock()
_last_request_at = 0.0


class GeocodingUnavailableError(Exception):
    """The provider could not be reached; do not cache this outcome."""


# ==========================================
# COORDINATE HELPERS
# ==========================================

def valid_coordinates(latitude, longitude):
    """Return (lat, lng) floats, or None for missing/invalid values."""

    try:
        lat = float(latitude)
        lng = float(longitude)
    except (TypeError, ValueError):
        return None

    if not math.isfinite(lat) or not math.isfinite(lng):
        return None
    if lat < -90 or lat > 90 or lng < -180 or lng > 180:
        return None
    # (0, 0) is the conventional "missing value" sentinel.
    if lat == 0 and lng == 0:
        return None

    return lat, lng


def parse_coordinate_text(location):
    """Extract coordinates the map picker stored as location text."""

    if not isinstance(location, str):
        return None

    match = COORDINATE_PATTERN.match(location.strip())
    if not match:
        return None

    return valid_coordinates(match.group(1), match.group(2))


# ==========================================
# LOCATION TEXT
# ==========================================

def clean_location_text(location):
    """Minimal, privacy-preserving query text (location only)."""

    if not isinstance(location, str):
        return ""

    text = " ".join(location.split())
    return text[:200]


def query_key(location):
    return " ".join(clean_location_text(location).casefold().split())


def candidate_queries(location):
    """Original query first, then one conservative simplified fallback.

    "Timarni, Bahala, Madhya Pradesh, India" -> "Timarni, Madhya Pradesh,
    India". The first component is kept: a place is only ever resolved
    around the location the citizen actually named.
    """

    text = clean_location_text(location)
    candidates = [text]

    parts = [part.strip() for part in text.split(",") if part.strip()]

    if len(parts) >= 4:
        fallback = ", ".join([parts[0]] + parts[-2:])
        if fallback.casefold() != text.casefold():
            candidates.append(fallback)

    return candidates


def _meaningful_tokens(location):
    tokens = re.findall(r"[a-z0-9]+", location.casefold())
    return {
        token
        for token in tokens
        if len(token) >= 3 and token not in STOP_WORDS
    }


def _result_matches_query(location, result):
    """A result must share at least one meaningful token with the query."""

    raw_tokens = set(re.findall(r"[a-z0-9]+", location.casefold()))
    if raw_tokens & PLACEHOLDER_WORDS:
        return False

    tokens = _meaningful_tokens(location)
    if not tokens:
        return False

    haystack = " ".join(
        str(value)
        for value in (
            result.get("display_name", ""),
            result.get("name", ""),
            result.get("type", ""),
        )
    ).casefold()

    address = result.get("address")
    if isinstance(address, dict):
        haystack += " " + " ".join(
            str(value) for value in address.values()
        ).casefold()

    return any(token in haystack for token in tokens)


# ==========================================
# ACCURACY
# ==========================================

_ADDRESS_TYPES = {
    "house", "building", "address", "amenity", "shop", "office",
    "tourism", "leisure", "healthcare", "education", "place_of_worship",
}

_STREET_TYPES = {
    "road", "pedestrian", "residential", "path", "footway", "cycleway",
    "highway", "street", "lane", "avenue", "service", "track", "living_street",
}

_LOCALITY_TYPES = {
    "neighbourhood", "suburb", "quarter", "hamlet", "isolated_dwelling",
    "locality", "borough",
}

_DISTRICT_TYPES = {
    "county", "city_district", "district", "state_district", "municipality",
}


def result_accuracy(result):
    """Resolution level of a Nominatim result."""

    address_type = str(result.get("addresstype") or "").casefold()
    result_type = str(result.get("type") or "").casefold()
    category = str(result.get("category") or "").casefold()

    for value in (address_type, result_type):
        if value in _ADDRESS_TYPES:
            return "address"
        if value in _STREET_TYPES:
            return "street"
        if value in _LOCALITY_TYPES:
            return "locality"
        if value in _DISTRICT_TYPES:
            return "district"
        if value == "village":
            return "village"
        if value == "town":
            return "town"
        if value == "city":
            return "city"
        if value in ("state", "region", "province"):
            return "state"
        if value == "country":
            return "country"

    if category == "boundary":
        return "district"

    try:
        place_rank = int(result.get("place_rank"))
    except (TypeError, ValueError):
        return "locality"

    if place_rank >= 26:
        return "address"
    if place_rank >= 22:
        return "street"
    if place_rank >= 20:
        return "locality"
    if place_rank >= 18:
        return "village"
    if place_rank >= 16:
        return "town"
    if place_rank >= 14:
        return "city"
    if place_rank >= 10:
        return "district"
    if place_rank >= 8:
        return "state"

    return "country"


def accuracy_is_acceptable(accuracy):
    return (
        ACCURACY_LEVELS.get(accuracy, 0)
        >= ACCURACY_LEVELS[MINIMUM_ACCURACY]
    )


# Ordered from the finest settlement level to the coarsest.
_SETTLEMENT_TYPES = (
    ("village", "village"),
    ("hamlet", "locality"),
    ("suburb", "locality"),
    ("neighbourhood", "locality"),
    ("town", "town"),
    ("municipality", "city"),
    ("city", "city"),
    ("city_district", "district"),
    ("county", "district"),
    ("state_district", "district"),
    ("state", "state"),
)


def _settlement_accuracy(result):
    """Finest settlement level present in the result's address."""

    address = result.get("address")
    if not isinstance(address, dict):
        return None

    for key, level in _SETTLEMENT_TYPES:
        if address.get(key):
            return level

    return None


def effective_accuracy(location, result):
    """Resolution level, capped by what the query actually specifies.

    "Whitefield, Bengaluru" only identifies an area, even if the provider
    returns a road inside it; it must not be shown as an exact address.
    """

    base = result_accuracy(result)

    query_words = set(re.findall(r"[a-z0-9]+", location.casefold()))
    if query_words & ADDRESS_HINT_WORDS:
        return base

    settlement = _settlement_accuracy(result) or "locality"

    if ACCURACY_LEVELS.get(settlement, 0) < ACCURACY_LEVELS.get(base, 0):
        return settlement

    return base


# ==========================================
# NOMINATIM REQUESTS
# ==========================================

def user_agent():
    contact = os.environ.get("CIVICTRACK_GEOCODER_CONTACT", "").strip()
    agent = f"CivicTrack/4.0 (+{APPLICATION_URL})"
    if contact:
        agent += f" contact:{contact}"
    return agent


def _throttle():
    """Serialize requests so Nominatim never sees more than 1/second."""

    global _last_request_at

    with _rate_lock:
        elapsed = time.monotonic() - _last_request_at
        wait = MIN_REQUEST_INTERVAL - elapsed
        if wait > 0:
            time.sleep(wait)
        _last_request_at = time.monotonic()


def build_search_url(location):
    params = {
        "q": clean_location_text(location),
        "format": "jsonv2",
        "limit": "1",
        "addressdetails": "1",
    }
    return f"{NOMINATIM_SEARCH_URL}?{urlencode(params)}"


def fetch_nominatim(location, timeout=None):
    """One rate-limited request. Returns the first raw result or None."""

    timeout = DEFAULT_TIMEOUT if timeout is None else timeout

    request = Request(
        build_search_url(location),
        headers={
            "User-Agent": user_agent(),
            "Accept": "application/json",
        },
    )

    for attempt in range(2):
        _throttle()
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = json.loads(
                    response.read().decode("utf-8")
                )
            if not isinstance(payload, list) or not payload:
                return None
            first = payload[0]
            return first if isinstance(first, dict) else None

        except HTTPError as error:
            # Respect provider back-off, then retry once.
            if error.code in (429, 503) and attempt == 0:
                time.sleep(2.0)
                continue
            raise GeocodingUnavailableError(
                f"Geocoding provider returned HTTP {error.code}"
            ) from error

        except (URLError, TimeoutError, OSError, ValueError) as error:
            raise GeocodingUnavailableError(
                "Geocoding provider is unavailable."
            ) from error

    return None


# ==========================================
# CACHE
# ==========================================

def _cache_get(key):
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT latitude, longitude, accuracy, display_name,
                   status, provider, fetched_at
            FROM geocode_cache
            WHERE query_key = ?
            """,
            (key,),
        ).fetchone()

    if row is None:
        return None

    record = dict(row)

    if record["status"] == "unresolved":
        try:
            fetched = datetime.fromisoformat(record["fetched_at"])
        except (TypeError, ValueError):
            return None
        if fetched.tzinfo is None:
            fetched = fetched.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) - fetched > timedelta(
            days=UNRESOLVED_CACHE_DAYS
        ):
            return None

    return record


def _cache_put(key, *, latitude=None, longitude=None, accuracy=None,
               display_name=None, status="resolved", provider="nominatim"):
    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO geocode_cache (
                query_key, latitude, longitude, accuracy, display_name,
                status, provider, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(query_key) DO UPDATE SET
                latitude = excluded.latitude,
                longitude = excluded.longitude,
                accuracy = excluded.accuracy,
                display_name = excluded.display_name,
                status = excluded.status,
                provider = excluded.provider,
                fetched_at = excluded.fetched_at
            """,
            (
                key,
                latitude,
                longitude,
                accuracy,
                display_name,
                status,
                provider,
                datetime.now(timezone.utc).isoformat(timespec="seconds"),
            ),
        )


# ==========================================
# PUBLIC API
# ==========================================

def geocoding_enabled():
    return os.environ.get("CIVICTRACK_GEOCODING_ENABLED", "1") != "0"


def geocode_location(location, *, use_cache=True, write_cache=True,
                     timeout=None, fetcher=None):
    """Resolve a location to coordinates.

    Returns a dict with latitude, longitude, accuracy, display_name and
    source, or None when the location cannot be reliably resolved.
    Never raises for provider/network failures.
    """

    text = clean_location_text(location)
    if not text:
        return None

    stored = parse_coordinate_text(text)
    if stored:
        return {
            "latitude": stored[0],
            "longitude": stored[1],
            "accuracy": "coordinates",
            "display_name": "",
            "source": "stored-coordinates",
        }

    # Placeholder or content-free locations are never sent anywhere.
    raw_tokens = set(re.findall(r"[a-z0-9]+", text.casefold()))
    if raw_tokens & PLACEHOLDER_WORDS:
        return None
    if not _meaningful_tokens(text):
        return None

    key = query_key(text)

    if use_cache:
        try:
            cached = _cache_get(key)
        except Exception:
            cached = None

        if cached is not None:
            if cached["status"] != "resolved":
                return None
            coordinates = valid_coordinates(
                cached["latitude"], cached["longitude"]
            )
            if coordinates:
                return {
                    "latitude": coordinates[0],
                    "longitude": coordinates[1],
                    "accuracy": cached["accuracy"] or "locality",
                    "display_name": cached["display_name"] or "",
                    "source": cached["provider"] or "nominatim",
                }
            return None

    fetcher = fetcher or fetch_nominatim

    result = None
    matched_query = text

    try:
        for candidate in candidate_queries(text):
            try:
                result = fetcher(candidate, timeout=timeout)
            except TypeError:
                # Test/double fetchers may only accept the location text.
                result = fetcher(candidate)

            if isinstance(result, dict):
                matched_query = candidate
                break

            result = None

    except Exception:
        # A broken/unreachable provider must never break complaint
        # submission, and must not be cached as a negative result.
        return None

    coordinates = None
    accuracy = None
    display_name = ""

    if isinstance(result, dict):
        coordinates = valid_coordinates(result.get("lat"), result.get("lon"))
        accuracy = effective_accuracy(matched_query, result)
        display_name = str(result.get("display_name") or "")

    accepted = (
        coordinates is not None
        and accuracy is not None
        and accuracy_is_acceptable(accuracy)
        and _result_matches_query(text, result)
    )

    if write_cache:
        try:
            if accepted:
                _cache_put(
                    key,
                    latitude=coordinates[0],
                    longitude=coordinates[1],
                    accuracy=accuracy,
                    display_name=display_name,
                )
            else:
                _cache_put(
                    key,
                    status="unresolved",
                    display_name=display_name,
                )
        except Exception:
            # Cache problems must not break submission either.
            pass

    if not accepted:
        return None

    return {
        "latitude": coordinates[0],
        "longitude": coordinates[1],
        "accuracy": accuracy,
        "display_name": display_name,
        "source": "nominatim",
    }


def is_approximate(accuracy):
    return ACCURACY_LEVELS.get(accuracy or "", 0) < ACCURACY_LEVELS["address"]
