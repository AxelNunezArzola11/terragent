"""Geospatial and temporal normalization for TerraAgent."""

from __future__ import annotations

import calendar
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field
from shapely import make_valid
from shapely.geometry import LineString, MultiPolygon, Polygon, box, shape
from shapely.ops import split

from services.discovery.models import (
    ErrorAudience,
    ErrorNature,
    ErrorRetryability,
    TerraAgentError,
)
from services.geo.gazetteer import OfflineGazetteer, PlaceCandidate

_DEFAULT_GAZETTEER = OfflineGazetteer()


class InvalidGeometry(TerraAgentError):
    """Raised when input coordinates or GeoJSON violate WGS84/polygon rules."""

    def __init__(self, reason: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            f"Invalid geometry: {reason}",
            code="invalid_geometry",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
            audience=ErrorAudience.USER_ACTIONABLE,
            details={"reason": reason, **(details or {})},
        )


class InvalidTimeSpec(TerraAgentError):
    """Raised when a temporal range or timezone specification is invalid."""

    def __init__(self, reason: str) -> None:
        super().__init__(
            f"Invalid time specification: {reason}",
            code="invalid_time_spec",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
            audience=ErrorAudience.USER_ACTIONABLE,
            details={"reason": reason},
        )


class TimeSpec(BaseModel):
    """Flexible temporal input supporting exact dates, ranges, trailing days, and recurrence."""

    start: str | None = None
    end: str | None = None
    trailing_days: int | None = Field(default=None, ge=1, le=3650)
    month: str | None = None  # e.g. "2024-08"
    reference_now: datetime | None = None


class TimeRange(BaseModel):
    """Normalized UTC-anchored time range preserving requested IANA timezone."""

    start: datetime
    end: datetime
    timezone: str = "UTC"
    description: str = ""


class PlaceResolution(BaseModel):
    """Outcome of place resolution explicitly flagging ambiguity."""

    query: str
    ambiguous: bool
    candidates: list[PlaceCandidate]
    selected: PlaceCandidate | None = None
    message: str = ""


def resolve_place(
    name: str,
    gazetteer: OfflineGazetteer | None = None,
) -> list[PlaceCandidate]:
    """Resolve a country, state, municipality, or city name to ranked PlaceCandidates."""
    gz = gazetteer or _DEFAULT_GAZETTEER
    return gz.resolve(name)


def resolve_place_with_ambiguity(
    name: str,
    gazetteer: OfflineGazetteer | None = None,
) -> PlaceResolution:
    """Resolve a place and explicitly flag ties/ambiguities instead of guessing."""
    candidates = resolve_place(name, gazetteer=gazetteer)
    if not candidates:
        return PlaceResolution(
            query=name,
            ambiguous=False,
            candidates=[],
            selected=None,
            message=(
                f"Could not resolve '{name}' in the offline gazetteer. Provide coordinates or bbox."
            ),
        )

    if len(candidates) > 1:
        top_score = candidates[0].score
        top_name = candidates[0].name.lower()
        same_name_ties = [
            c for c in candidates if c.score == top_score and c.name.lower() == top_name
        ]
        if len(same_name_ties) > 1:
            labels = [
                f"{c.name}, {c.admin1 + ', ' if c.admin1 else ''}{c.country} ({c.place_type})"
                for c in same_name_ties
            ]
            return PlaceResolution(
                query=name,
                ambiguous=True,
                candidates=same_name_ties,
                selected=None,
                message=f"'{name}' is ambiguous. Please confirm one of: {'; '.join(labels)}.",
            )

    return PlaceResolution(
        query=name,
        ambiguous=False,
        candidates=candidates,
        selected=candidates[0],
        message=f"Resolved '{name}' to {candidates[0].name}, {candidates[0].country}.",
    )


def _validate_wgs84_coords(coords: Any) -> None:
    """Recursively validate all [lon, lat] pairs in GeoJSON coordinates."""
    if not isinstance(coords, (list, tuple)) or len(coords) == 0:
        raise InvalidGeometry("Empty coordinate sequence")
    if isinstance(coords[0], (int, float)):
        if len(coords) < 2 or not isinstance(coords[1], (int, float)):
            raise InvalidGeometry(f"Coordinate must be [lon, lat], got {coords}")
        lon, lat = float(coords[0]), float(coords[1])
        if not (-90.0 <= lat <= 90.0):
            raise InvalidGeometry(f"Latitude {lat} out of WGS84 range [-90, 90]")
        if not (-180.0 <= lon <= 360.0):
            raise InvalidGeometry(f"Longitude {lon} out of range [-180, 360]")
        return
    for item in coords:
        _validate_wgs84_coords(item)


def _split_antimeridian_ring(ring: list[tuple[float, float]]) -> Polygon | MultiPolygon:
    """Split a polygon spanning the antimeridian (e.g., [170, -170]) into [-180, 180]."""
    # Shift negative longitudes by +360 to build continuous geometry around 180
    shifted: list[tuple[float, float]] = []
    for lon, lat in ring:
        shifted.append((lon + 360.0 if lon < 0 else lon, lat))

    poly = Polygon(shifted)
    if not poly.is_valid:
        poly = make_valid(poly)
    if poly.is_empty:
        raise InvalidGeometry("Antimeridian polygon collapsed to empty geometry")

    meridian = LineString([(180.0, -90.0), (180.0, 90.0)])
    parts = split(poly, meridian)
    west_parts: list[Polygon] = []
    for geom in parts.geoms:
        if not isinstance(geom, Polygon) or geom.is_empty or geom.area == 0:
            continue
        minx, _, maxx, _ = geom.bounds
        if minx >= 180.0 - 1e-9:
            coords = [(x - 360.0, y) for x, y in geom.exterior.coords]
            west_parts.append(Polygon(coords))
        else:
            west_parts.append(geom)

    if len(west_parts) == 1:
        return west_parts[0]
    if len(west_parts) > 1:
        return MultiPolygon(west_parts)
    raise InvalidGeometry("Unable to split antimeridian-crossing polygon")


def normalize_geometry(geojson: dict[str, Any]) -> Polygon | MultiPolygon:
    """Validate and normalize GeoJSON (Polygon, MultiPolygon, Feature, or BBox) in WGS84."""
    if not isinstance(geojson, dict):
        raise InvalidGeometry("Input must be a GeoJSON object")

    gtype = geojson.get("type")
    if gtype == "Feature":
        geom_obj = geojson.get("geometry")
        if not isinstance(geom_obj, dict):
            raise InvalidGeometry("Feature missing geometry object")
        return normalize_geometry(geom_obj)

    if gtype == "FeatureCollection":
        features = geojson.get("features") or []
        if not features:
            raise InvalidGeometry("FeatureCollection contains no features")
        return normalize_geometry(features[0])

    if "bbox" in geojson and gtype is None:
        bbox_vals = geojson["bbox"]
        if not isinstance(bbox_vals, list) or len(bbox_vals) != 4:
            raise InvalidGeometry("bbox must be [west, south, east, north]")
        w, s, e, n = [float(x) for x in bbox_vals]
        if not (-90.0 <= s < n <= 90.0):
            raise InvalidGeometry(f"Invalid latitude bounds [{s}, {n}]")
        if not (-180.0 <= w <= 180.0 and -180.0 <= e <= 180.0):
            raise InvalidGeometry(f"Longitude bounds [{w}, {e}] out of [-180, 180]")
        if w > e:
            ring = [(w, s), (e, s), (e, n), (w, n), (w, s)]
            return _split_antimeridian_ring(ring)
        return box(w, s, e, n)

    if gtype not in ("Polygon", "MultiPolygon"):
        raise InvalidGeometry(
            f"Unsupported GeoJSON type '{gtype}'; expected Polygon or MultiPolygon"
        )

    coords = geojson.get("coordinates")
    _validate_wgs84_coords(coords)

    if gtype == "Polygon":
        exterior = coords[0]
        if len(exterior) < 4:
            raise InvalidGeometry("Polygon exterior ring requires at least 4 coordinates")
        lons = [float(pt[0]) for pt in exterior]
        # Detect antimeridian crossing: large longitudinal jump > 180 deg or lon > 180
        has_jump = any(abs(lons[i + 1] - lons[i]) > 180.0 for i in range(len(lons) - 1))
        if has_jump or any(lon > 180.0 for lon in lons):
            ring = [(float(pt[0]), float(pt[1])) for pt in exterior]
            return _split_antimeridian_ring(ring)

    geom = shape(geojson)
    if not geom.is_valid:
        repaired = make_valid(geom)
        if not isinstance(repaired, (Polygon, MultiPolygon)) or repaired.is_empty:
            raise InvalidGeometry("Geometry could not be repaired into a valid Polygon")
        geom = repaired

    if geom.is_empty or geom.area == 0:
        raise InvalidGeometry("Geometry has zero area")
    if not isinstance(geom, (Polygon, MultiPolygon)):
        raise InvalidGeometry(f"Expected Polygon or MultiPolygon, got {geom.geom_type}")
    return geom


MAX_ANALYSIS_YEARS = 5


def _add_calendar_years(dt: datetime, years: int) -> datetime:
    """Add calendar years cleanly, mapping Feb 29 to Feb 28 in non-leap target years."""
    target_year = dt.year + years
    if dt.month == 2 and dt.day == 29 and not calendar.isleap(target_year):
        return dt.replace(year=target_year, day=28)
    return dt.replace(year=target_year)


def validate_temporal_span(
    start: datetime,
    end: datetime,
    *,
    max_years: int = MAX_ANALYSIS_YEARS,
) -> None:
    """Enforce valid temporal ordering and the configurable multi-year analysis ceiling."""
    if end < start:
        raise InvalidTimeSpec("End date precedes start date")
    if max_years <= 0:
        raise InvalidTimeSpec("Maximum analysis years must be positive")

    if start.month == 2 and start.day == 29 and not calendar.isleap(start.year + max_years):
        upper_bound = start.replace(
            year=start.year + max_years,
            month=2,
            day=28,
            hour=23,
            minute=59,
            second=59,
        )
    else:
        upper_bound = _add_calendar_years(start, max_years)

    if end > upper_bound:
        raise InvalidTimeSpec(
            f"Requested analysis window ({start.date()} to {end.date()}) exceeds the "
            f"{max_years}-year maximum. Please narrow your date range to {max_years} years or less."
        )


def normalize_timerange(
    spec: TimeSpec,
    tz: str = "UTC",
    *,
    max_years: int = MAX_ANALYSIS_YEARS,
) -> TimeRange:
    """Normalize exact dates, YYYY-MM month strings, or trailing periods into UTC TimeRange."""
    try:
        zone = ZoneInfo(tz)
    except ZoneInfoNotFoundError as exc:
        raise InvalidTimeSpec(f"Unknown IANA timezone '{tz}'") from exc

    if spec.month:
        m = re.fullmatch(r"(\d{4})-(\d{2})", spec.month.strip())
        if not m:
            raise InvalidTimeSpec(f"Month must be YYYY-MM, got '{spec.month}'")
        year, month_num = int(m.group(1)), int(m.group(2))
        if not (1 <= month_num <= 12):
            raise InvalidTimeSpec(f"Month out of range: {month_num}")
        start_local = datetime(year, month_num, 1, 0, 0, 0, tzinfo=zone)
        if month_num == 12:
            next_month = datetime(year + 1, 1, 1, 0, 0, 0, tzinfo=zone)
        else:
            next_month = datetime(year, month_num + 1, 1, 0, 0, 0, tzinfo=zone)
        end_local = next_month - timedelta(seconds=1)
        validate_temporal_span(start_local, end_local, max_years=max_years)
        return TimeRange(
            start=start_local.astimezone(UTC),
            end=end_local.astimezone(UTC),
            timezone=tz,
            description=f"{spec.month} ({tz})",
        )

    if spec.trailing_days is not None:
        now = spec.reference_now or datetime.now(tz=zone)
        if now.tzinfo is None:
            now = now.replace(tzinfo=zone)
        start_local = now - timedelta(days=spec.trailing_days)
        validate_temporal_span(start_local, now, max_years=max_years)
        return TimeRange(
            start=start_local.astimezone(UTC),
            end=now.astimezone(UTC),
            timezone=tz,
            description=f"Trailing {spec.trailing_days} days ({tz})",
        )

    if spec.start and spec.end:
        start_dt = _parse_iso_in_tz(spec.start, zone)
        end_dt = _parse_iso_in_tz(spec.end, zone, is_end=True)
        validate_temporal_span(start_dt, end_dt, max_years=max_years)
        return TimeRange(
            start=start_dt.astimezone(UTC),
            end=end_dt.astimezone(UTC),
            timezone=tz,
            description=f"{spec.start} to {spec.end} ({tz})",
        )

    raise InvalidTimeSpec("Provide start+end, month (YYYY-MM), or trailing_days")


def _parse_iso_in_tz(value: str, zone: ZoneInfo, *, is_end: bool = False) -> datetime:
    cleaned = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", cleaned):
        try:
            dt = datetime.fromisoformat(cleaned)
        except ValueError as exc:
            raise InvalidTimeSpec(f"Invalid calendar date '{value}'") from exc
        if is_end:
            return dt.replace(hour=23, minute=59, second=59, tzinfo=zone)
        return dt.replace(hour=0, minute=0, second=0, tzinfo=zone)
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidTimeSpec(f"Invalid ISO datetime '{value}'") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=zone)
    return dt
