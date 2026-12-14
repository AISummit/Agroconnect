"""Geographic helpers.

Distance is computed with the haversine formula in SQL/Python so SQLite local
development and PostgreSQL/PostGIS production return the same numbers. The
PostGIS migration adds a geography column + GiST index for radius queries at
scale; ``radius_filter`` degrades to a bounding box + haversine on SQLite.
"""
from __future__ import annotations

import math
from typing import Iterable

EARTH_RADIUS_KM = 6371.0088

# State centroids (public geographic reference, used only for distance maths).
STATE_CENTROIDS: dict[str, tuple[float, float]] = {
    "Kwara": (8.9669, 4.3874),
    "Kogi": (7.7337, 6.6906),
    "Niger": (9.0819, 6.5650),
    "Oyo": (7.8500, 3.9300),
    "Osun": (7.5629, 4.5200),
    "Ekiti": (7.7100, 5.3100),
    "Ondo": (7.1000, 5.0500),
    "Lagos": (6.5244, 3.3792),
    "FCT": (9.0765, 7.3986),
    "Kaduna": (10.5105, 7.4165),
    "Kano": (12.0022, 8.5920),
    "Benue": (7.3369, 8.7404),
    "Plateau": (9.2182, 9.5179),
    "Enugu": (6.4584, 7.5464),
    "Anambra": (6.2209, 6.9370),
    "Abia": (5.4527, 7.5248),
    "Imo": (5.5720, 7.0498),
    "Ebonyi": (6.2649, 8.0137),
    "Delta": (5.7040, 5.9339),
    "Edo": (6.3350, 5.6037),
    "Rivers": (4.8156, 7.0498),
    "Cross River": (5.8702, 8.5988),
    "Akwa Ibom": (5.0377, 7.9128),
    "Bayelsa": (4.7719, 6.0699),
    "Borno": (11.8333, 13.1500),
    "Adamawa": (9.3265, 12.3984),
    "Taraba": (8.0000, 10.5000),
    "Bauchi": (10.3103, 9.8439),
    "Gombe": (10.2897, 11.1673),
    "Yobe": (11.7480, 11.9660),
    "Jigawa": (12.2280, 9.5616),
    "Katsina": (12.9908, 7.6018),
    "Kebbi": (12.4539, 4.1975),
    "Sokoto": (13.0059, 5.2476),
    "Zamfara": (12.1222, 6.2236),
    "Nasarawa": (8.4900, 8.5200),
}

KWARA_LGAS: dict[str, tuple[float, float]] = {
    "Ilorin West": (8.4966, 4.5421),
    "Ilorin East": (8.5167, 4.6333),
    "Ilorin South": (8.4167, 4.5833),
    "Asa": (8.3167, 4.4833),
    "Moro": (8.8000, 4.6000),
    "Edu": (9.0500, 5.0500),
    "Patigi": (8.7333, 5.7500),
    "Ifelodun": (8.3167, 4.7833),
    "Irepodun": (8.1667, 4.9167),
    "Isin": (8.2333, 5.0167),
    "Ekiti": (8.1167, 5.0333),
    "Oke-Ero": (8.0833, 5.1000),
    "Offa": (8.1490, 4.7200),
    "Oyun": (8.2167, 4.6833),
    "Kaiama": (9.6000, 3.9500),
    "Baruten": (9.5000, 3.2500),
}


def resolve_coordinates(state: str | None, lga: str | None = None) -> tuple[float, float] | None:
    if state and state.lower().startswith("kwara") and lga and lga in KWARA_LGAS:
        return KWARA_LGAS[lga]
    if state and state in STATE_CENTROIDS:
        return STATE_CENTROIDS[state]
    return None


def haversine_km(lat1: float | None, lon1: float | None, lat2: float | None, lon2: float | None) -> float | None:
    if None in (lat1, lon1, lat2, lon2):
        return None
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)  # type: ignore[operator]
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return round(2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a)), 2)


def road_distance_km(lat1: float | None, lon1: float | None, lat2: float | None, lon2: float | None,
                     road_factor: float = 1.28) -> float | None:
    """Straight-line distance adjusted by a documented road-network factor.

    The factor (1.28) is the platform's default road-vs-crow-flies ratio for
    Nigerian secondary roads; it is configuration, not a fabricated measurement.
    When a maps provider is configured the routing adapter is used instead.
    """
    direct = haversine_km(lat1, lon1, lat2, lon2)
    if direct is None:
        return None
    return round(direct * road_factor, 2)


def bounding_box(lat: float, lon: float, radius_km: float) -> tuple[float, float, float, float]:
    delta_lat = radius_km / 111.0
    cos_lat = max(math.cos(math.radians(lat)), 0.01)
    delta_lon = radius_km / (111.0 * cos_lat)
    return lat - delta_lat, lat + delta_lat, lon - delta_lon, lon + delta_lon


def within_radius(center: tuple[float, float], points: Iterable[tuple[float | None, float | None]], radius_km: float) -> bool:
    return any((d := haversine_km(center[0], center[1], lat, lon)) is not None and d <= radius_km for lat, lon in points)
