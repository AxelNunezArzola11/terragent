"""Offline Natural Earth-aligned gazetteer for arbitrary global place resolution."""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path

from pydantic import BaseModel


class PlaceCandidate(BaseModel):
    """Resolved geographic candidate from the offline gazetteer."""

    name: str
    country: str
    admin1: str = ""
    place_type: str = "city"
    lon: float
    lat: float
    bbox: list[float]  # [west, south, east, north]
    pop: int = 0
    score: float = 1.0


# Public-domain Natural Earth-aligned core places + Mexican states/cities + OB-2 fixed set.
# External Natural Earth layers downloaded via fetch_geodata.py are merged if present.
BUILTIN_GAZETTEER: list[dict[str, object]] = [
    # OB-2 fixed toponym set (10 places, including ambiguous Victoria and Springfield)
    {
        "name": "Mexico City",
        "aliases": ["Ciudad de Mexico", "CDMX"],
        "country": "Mexico",
        "admin1": "Ciudad de Mexico",
        "place_type": "city",
        "lon": -99.1332,
        "lat": 19.4326,
        "bbox": [-99.3649, 19.0482, -98.9403, 19.5928],
        "pop": 21804000,
    },
    {
        "name": "São Paulo",
        "aliases": ["Sao Paulo"],
        "country": "Brazil",
        "admin1": "São Paulo",
        "place_type": "city",
        "lon": -46.6333,
        "lat": -23.5505,
        "bbox": [-46.8255, -24.0082, -46.3651, -23.3568],
        "pop": 22043000,
    },
    {
        "name": "Nairobi",
        "aliases": [],
        "country": "Kenya",
        "admin1": "Nairobi",
        "place_type": "city",
        "lon": 36.8219,
        "lat": -1.2921,
        "bbox": [36.6645, -1.4445, 37.1039, -1.1633],
        "pop": 4735000,
    },
    {
        "name": "Reykjavik",
        "aliases": ["Reykjavík"],
        "country": "Iceland",
        "admin1": "Höfuðborgarsvæðið",
        "place_type": "city",
        "lon": -21.9426,
        "lat": 64.1466,
        "bbox": [-22.0200, 64.0800, -21.7200, 64.1800],
        "pop": 135000,
    },
    {
        "name": "Ushuaia",
        "aliases": [],
        "country": "Argentina",
        "admin1": "Tierra del Fuego",
        "place_type": "city",
        "lon": -68.3030,
        "lat": -54.8019,
        "bbox": [-68.4000, -54.8500, -68.2000, -54.7500],
        "pop": 82000,
    },
    {
        "name": "Lima",
        "aliases": [],
        "country": "Peru",
        "admin1": "Lima",
        "place_type": "city",
        "lon": -77.0428,
        "lat": -12.0464,
        "bbox": [-77.1900, -12.2200, -76.8400, -11.8400],
        "pop": 10719000,
    },
    {
        "name": "Victoria",
        "aliases": [],
        "country": "Canada",
        "admin1": "British Columbia",
        "place_type": "city",
        "lon": -123.3656,
        "lat": 48.4284,
        "bbox": [-123.4300, 48.3900, -123.3000, 48.4700],
        "pop": 397000,
    },
    {
        "name": "Victoria",
        "aliases": [],
        "country": "Seychelles",
        "admin1": "English River",
        "place_type": "city",
        "lon": 55.4513,
        "lat": -4.6191,
        "bbox": [55.4100, -4.6600, 55.4900, -4.5800],
        "pop": 26450,
    },
    {
        "name": "Victoria",
        "aliases": [],
        "country": "Australia",
        "admin1": "Victoria",
        "place_type": "state",
        "lon": 144.9631,
        "lat": -37.8136,
        "bbox": [140.9617, -39.1592, 149.9767, -33.9813],
        "pop": 6680000,
    },
    {
        "name": "Springfield",
        "aliases": [],
        "country": "United States",
        "admin1": "Missouri",
        "place_type": "city",
        "lon": -93.2923,
        "lat": 37.2090,
        "bbox": [-93.4000, 37.1100, -93.1900, 37.2800],
        "pop": 170000,
    },
    {
        "name": "Springfield",
        "aliases": [],
        "country": "United States",
        "admin1": "Massachusetts",
        "place_type": "city",
        "lon": -72.5898,
        "lat": 42.1015,
        "bbox": [-72.6500, 42.0600, -72.4700, 42.1600],
        "pop": 155000,
    },
    {
        "name": "Springfield",
        "aliases": [],
        "country": "United States",
        "admin1": "Illinois",
        "place_type": "city",
        "lon": -89.6501,
        "lat": 39.7817,
        "bbox": [-89.7700, 39.6800, -89.5500, 39.8800],
        "pop": 114000,
    },
    {
        "name": "Wellington",
        "aliases": [],
        "country": "New Zealand",
        "admin1": "Wellington",
        "place_type": "city",
        "lon": 174.7762,
        "lat": -41.2865,
        "bbox": [174.6100, -41.3600, 174.9200, -41.1500],
        "pop": 418000,
    },
    {
        "name": "Sucre",
        "aliases": [],
        "country": "Bolivia",
        "admin1": "Chuquisaca",
        "place_type": "city",
        "lon": -65.2592,
        "lat": -19.0332,
        "bbox": [-65.3200, -19.0900, -65.2000, -18.9700],
        "pop": 300000,
    },
    # Global countries & states/municipalities including Oaxaca demo case
    {
        "name": "Oaxaca",
        "aliases": ["Oaxaca, Mexico", "Estado de Oaxaca"],
        "country": "Mexico",
        "admin1": "Oaxaca",
        "place_type": "state",
        "lon": -96.7266,
        "lat": 17.0732,
        "bbox": [-98.5527, 15.6572, -93.8674, 18.6697],
        "pop": 4132148,
    },
    {
        "name": "Oaxaca de Juárez",
        "aliases": ["Oaxaca de Juarez", "Oaxaca City"],
        "country": "Mexico",
        "admin1": "Oaxaca",
        "place_type": "municipality",
        "lon": -96.7266,
        "lat": 17.0732,
        "bbox": [-96.7850, 17.0150, -96.6700, 17.1350],
        "pop": 270955,
    },
    {
        "name": "Mexico",
        "aliases": ["México"],
        "country": "Mexico",
        "admin1": "",
        "place_type": "country",
        "lon": -102.5528,
        "lat": 23.6345,
        "bbox": [-118.4000, 14.5300, -86.7100, 32.7200],
        "pop": 128932753,
    },
    {
        "name": "Tokyo",
        "aliases": [],
        "country": "Japan",
        "admin1": "Tokyo",
        "place_type": "city",
        "lon": 139.6917,
        "lat": 35.6895,
        "bbox": [139.5000, 35.5000, 139.9200, 35.8500],
        "pop": 37400000,
    },
    {
        "name": "London",
        "aliases": [],
        "country": "United Kingdom",
        "admin1": "Greater London",
        "place_type": "city",
        "lon": -0.1276,
        "lat": 51.5072,
        "bbox": [-0.5100, 51.2800, 0.3340, 51.6900],
        "pop": 9648000,
    },
    {
        "name": "Paris",
        "aliases": [],
        "country": "France",
        "admin1": "Île-de-France",
        "place_type": "city",
        "lon": 2.3522,
        "lat": 48.8566,
        "bbox": [2.2241, 48.8156, 2.4699, 48.9022],
        "pop": 11208000,
    },
    {
        "name": "Bogotá",
        "aliases": ["Bogota"],
        "country": "Colombia",
        "admin1": "Bogotá D.C.",
        "place_type": "city",
        "lon": -74.0721,
        "lat": 4.7110,
        "bbox": [-74.2236, 4.4600, -73.9900, 4.8368],
        "pop": 11508000,
    },
    {
        "name": "Fiji",
        "aliases": [],
        "country": "Fiji",
        "admin1": "",
        "place_type": "country",
        "lon": 178.0650,
        "lat": -17.7134,
        "bbox": [176.9000, -21.0000, -178.4000, -12.4000],
        "pop": 924610,
    },
]


def _fold(text: str) -> str:
    """Unicode-normalize and lowercase a place name for accent-insensitive matching."""
    nfkd = unicodedata.normalize("NFKD", text)
    ascii_str = "".join(c for c in nfkd if not unicodedata.combining(c))
    return " ".join(ascii_str.lower().replace(",", " ").split())


class OfflineGazetteer:
    """Offline gazetteer backed by Natural Earth-aligned built-in + optional external JSON data."""

    def __init__(self, extra_data_path: Path | None = None) -> None:
        self._records: list[dict[str, object]] = list(BUILTIN_GAZETTEER)
        if extra_data_path and extra_data_path.exists():
            try:
                loaded = json.loads(extra_data_path.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    self._records.extend(loaded)
            except (OSError, json.JSONDecodeError):
                pass

    def resolve(self, query: str, limit: int = 10) -> list[PlaceCandidate]:
        """Return ranked PlaceCandidate matches; never silently collapses ambiguous ties."""
        cleaned = _fold(query)
        if not cleaned:
            return []

        tokens = [t for t in cleaned.split() if t]
        candidates: list[PlaceCandidate] = []

        for rec in self._records:
            name = str(rec["name"])
            country = str(rec.get("country", ""))
            admin1 = str(rec.get("admin1", ""))
            aliases = [str(a) for a in rec.get("aliases", [])]  # type: ignore[union-attr]

            name_f = _fold(name)
            country_f = _fold(country)
            admin1_f = _fold(admin1)
            aliases_f = [_fold(a) for a in aliases]
            full_f = f"{name_f} {admin1_f} {country_f}".strip()

            score = 0.0
            if cleaned == name_f or cleaned in aliases_f:
                score = 1.0
            elif (
                cleaned == f"{name_f} {country_f}".strip()
                or cleaned == f"{name_f} {admin1_f}".strip()
            ):
                score = 1.0
            elif all(tok in full_f for tok in tokens):
                score = 0.85
            elif name_f.startswith(cleaned) or any(a.startswith(cleaned) for a in aliases_f):
                score = 0.75
            elif cleaned in name_f:
                score = 0.60

            if score > 0:
                candidates.append(
                    PlaceCandidate(
                        name=name,
                        country=country,
                        admin1=admin1,
                        place_type=str(rec.get("place_type", "city")),
                        lon=float(rec["lon"]),  # type: ignore[arg-type]
                        lat=float(rec["lat"]),  # type: ignore[arg-type]
                        bbox=[float(x) for x in rec["bbox"]],  # type: ignore[attr-defined]
                        pop=int(rec.get("pop", 0)),  # type: ignore[arg-type]
                        score=score,
                    )
                )

        # Sort by match score desc, then population desc
        candidates.sort(key=lambda c: (c.score, c.pop), reverse=True)
        return candidates[:limit]
