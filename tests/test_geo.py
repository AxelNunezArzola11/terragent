"""Step 2 geospatial and temporal normalization tests."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from shapely.geometry import MultiPolygon, Polygon

from services.geo.normalize import (
    InvalidGeometry,
    InvalidTimeSpec,
    TimeSpec,
    normalize_geometry,
    normalize_timerange,
    resolve_place,
    resolve_place_with_ambiguity,
)

OB2_FIXED_TOPONYMS = [
    "Mexico City",
    "São Paulo",
    "Nairobi",
    "Reykjavik",
    "Ushuaia",
    "Lima",
    "Victoria",
    "Springfield",
    "Wellington",
    "Sucre",
]


def test_ob2_fixed_toponym_benchmark_10_of_10() -> None:
    """Assert offline gazetteer resolves all 10 OB-2 fixed toponyms (>=8/10 required)."""
    hits = 0
    for place in OB2_FIXED_TOPONYMS:
        candidates = resolve_place(place)
        if candidates and candidates[0].score >= 0.8:
            hits += 1
    assert hits == 10


def test_ambiguity_asks_never_auto_picks_ties() -> None:
    """Victoria and Springfield must report ambiguous=True with multiple candidates."""
    for ambiguous_name in ("Victoria", "Springfield"):
        res = resolve_place_with_ambiguity(ambiguous_name)
        assert res.ambiguous is True
        assert res.selected is None
        assert len(res.candidates) >= 2
        assert "ambiguous" in res.message.lower()


def test_oaxaca_resolution() -> None:
    res = resolve_place_with_ambiguity("Oaxaca, Mexico")
    assert res.ambiguous is False
    assert res.selected is not None
    assert res.selected.name == "Oaxaca"
    assert res.selected.country == "Mexico"


def test_normalize_geometry_valid_and_antimeridian() -> None:
    poly = normalize_geometry({"bbox": [-98.5, 15.6, -93.8, 18.7]})
    assert isinstance(poly, Polygon)
    assert poly.is_valid

    # Antimeridian crossing bbox [175, -20, -175, -15] -> MultiPolygon
    anti = normalize_geometry({"bbox": [175.0, -20.0, -175.0, -15.0]})
    assert isinstance(anti, MultiPolygon)
    assert anti.is_valid
    assert len(anti.geoms) == 2


def test_normalize_geometry_rejects_invalid_wgs84() -> None:
    with pytest.raises(InvalidGeometry):
        normalize_geometry({"bbox": [-100.0, 95.0, -90.0, 99.0]})

    with pytest.raises(InvalidGeometry):
        normalize_geometry({"type": "Point", "coordinates": [0, 0]})


def test_normalize_timerange_month_and_tz() -> None:
    tr = normalize_timerange(TimeSpec(month="2024-08"), tz="America/Mexico_City")
    assert tr.start.tzinfo == UTC
    assert tr.start.isoformat() == "2024-08-01T06:00:00+00:00"
    assert tr.end.isoformat() == "2024-09-01T05:59:59+00:00"

    ref = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
    trailing = normalize_timerange(TimeSpec(trailing_days=7, reference_now=ref), tz="UTC")
    assert (trailing.end - trailing.start).days == 7

    with pytest.raises(InvalidTimeSpec):
        normalize_timerange(TimeSpec(start="2024-08-10", end="2024-08-01"), tz="UTC")
