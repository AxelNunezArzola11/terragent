"""Optional Natural Earth offline geodata downloader for finer-granularity layers."""

from __future__ import annotations

from pathlib import Path

NATURAL_EARTH_ADMIN1_URL = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/"
    "ne_10m_admin_1_states_provinces.geojson"
)


def geodata_cache_dir() -> Path:
    """Return local cache directory for optional Natural Earth GeoJSON files."""
    path = Path(__file__).resolve().parent / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path
