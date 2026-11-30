"""Scientific CSV export and independent validation helpers for Vegetation NDVI workflows."""

from __future__ import annotations

import calendar
import csv
import math
import re
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
import xarray as xr
from pyproj import Transformer

SUMMARY_CSV_COLUMNS = ["metric", "value", "unit", "description"]
PIXEL_CSV_COLUMNS = ["row", "column", "latitude", "longitude", "ndvi", "qa_status"]

REQUIRED_SUMMARY_METRICS = (
    "ndvi_min",
    "ndvi_max",
    "ndvi_mean",
    "ndvi_std",
    "valid_pixels",
    "missing_pixels",
    "total_pixels",
    "valid_pixel_percentage",
    "requested_start_date",
    "requested_end_date",
    "dataset_short_name",
    "collection_id",
    "granule_id",
    "crs",
    "spatial_resolution",
    "scale_factor",
)

_KNOWN_COLLECTION_SHORT_NAMES = {
    "C2631828309-LPCLOUD": ("VNP13A3", "monthly_composite"),
    "C2519127613-LPCLOUD": ("VNP13A2", "16_day_composite"),
    "C2565807736-LPCLOUD": ("MCD19A3CMG", "8_day_or_daily_cmg"),
}


def build_ndvi_csv_stem(job_id: str) -> str:
    """Return canonical NDVI output stem matching `vegetation_ndvi_job-{id}`."""
    clean = str(job_id).strip()
    if clean.startswith("job-"):
        return f"vegetation_ndvi_{clean}"
    return f"vegetation_ndvi_job-{clean}"


def _infer_temporal_bounds(
    summary: dict[str, Any],
    *,
    requested_start_date: str | None = None,
    requested_end_date: str | None = None,
    temporal_coverage_type: str | None = None,
) -> tuple[str, str, str]:
    """Derive explicit start/end dates and composite type from summary metadata."""
    tc = str(summary.get("temporal_coverage") or "").strip()
    cid = str(summary.get("collection_id") or "")
    _, known_type = _KNOWN_COLLECTION_SHORT_NAMES.get(cid, ("", ""))

    if requested_start_date and requested_end_date:
        cov_type = temporal_coverage_type or known_type or "requested_window"
        return requested_start_date, requested_end_date, cov_type

    m_month = re.fullmatch(r"(\d{4})-(\d{2})", tc)
    if m_month:
        y, m = int(m_month.group(1)), int(m_month.group(2))
        last_day = calendar.monthrange(y, m)[1]
        return (
            requested_start_date or f"{y:04d}-{m:02d}-01",
            requested_end_date or f"{y:04d}-{m:02d}-{last_day:02d}",
            temporal_coverage_type or known_type or "monthly_composite",
        )

    m_range = re.match(
        r"(\d{4}-\d{2}-\d{2})\s*(?:to|_to_|/)\s*(\d{4}-\d{2}-\d{2})",
        tc,
    )
    if m_range:
        return (
            requested_start_date or m_range.group(1),
            requested_end_date or m_range.group(2),
            temporal_coverage_type or known_type or "explicit_date_range",
        )

    return (
        requested_start_date or tc or "unknown",
        requested_end_date or tc or "unknown",
        temporal_coverage_type or known_type or "custom",
    )


def export_ndvi_summary_csv(
    summary: dict[str, Any],
    out_path: Path,
    *,
    requested_start_date: str | None = None,
    requested_end_date: str | None = None,
    dataset_short_name: str | None = None,
    temporal_coverage_type: str | None = None,
    qa_status_source: str = "source_qa_band",
) -> Path:
    """Write Excel-compatible UTF-8 NDVI statistics summary CSV."""
    if not summary:
        raise ValueError("Cannot export summary CSV from empty scientific summary")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    cid = str(summary.get("collection_id") or "")
    known_short, _ = _KNOWN_COLLECTION_SHORT_NAMES.get(cid, ("", ""))
    short_name = str(dataset_short_name or summary.get("dataset_short_name") or known_short or cid)

    valid_px = int(summary.get("valid_pixel_count") or 0)
    missing_px = summary.get("missing_pixel_count")
    total_px = summary.get("total_pixel_count")
    if total_px is None and missing_px is not None:
        total_px = valid_px + int(missing_px)
    elif missing_px is None and total_px is not None:
        missing_px = max(0, int(total_px) - valid_px)
    elif total_px is None and missing_px is None:
        total_px = valid_px
        missing_px = 0
    total_px_i = int(total_px)
    missing_px_i = int(missing_px)
    valid_pct = round((valid_px / total_px_i) * 100.0, 2) if total_px_i > 0 else 0.0

    start_d, end_d, cov_type = _infer_temporal_bounds(
        summary,
        requested_start_date=requested_start_date or summary.get("requested_start_date"),
        requested_end_date=requested_end_date or summary.get("requested_end_date"),
        temporal_coverage_type=temporal_coverage_type or summary.get("temporal_coverage_type"),
    )
    granules = summary.get("granule_ids") or []
    granule_str = ",".join(str(g) for g in granules) if granules else ""
    units = str(summary.get("units") or "dimensionless")
    scale_factor = summary.get("scale_factor")
    add_offset = summary.get("add_offset")

    def _fmt_num(val: Any) -> str:
        if val is None:
            return ""
        return str(val)

    rows = [
        ("ndvi_min", _fmt_num(summary.get("min")), units, "Minimum QA-filtered NDVI value"),
        ("ndvi_max", _fmt_num(summary.get("max")), units, "Maximum QA-filtered NDVI value"),
        ("ndvi_mean", _fmt_num(summary.get("mean")), units, "Mean NDVI over valid pixels only"),
        (
            "ndvi_std",
            _fmt_num(summary.get("std")),
            units,
            "Standard deviation of NDVI over valid pixels",
        ),
        ("valid_pixels", str(valid_px), "pixels", "Count of finite QA-retained grid cells"),
        (
            "missing_pixels",
            str(missing_px_i),
            "pixels",
            "Count of fill, nodata, or QA-masked grid cells",
        ),
        ("total_pixels", str(total_px_i), "pixels", "Total grid cells in spatial subset"),
        (
            "valid_pixel_percentage",
            f"{valid_pct:.2f}",
            "percent",
            "Percentage of grid cells passing QA and nodata filters",
        ),
        (
            "requested_start_date",
            start_d,
            "ISO-8601",
            f"Start date of observation coverage ({cov_type})",
        ),
        (
            "requested_end_date",
            end_d,
            "ISO-8601",
            f"End date of observation coverage ({cov_type})",
        ),
        (
            "temporal_coverage_type",
            cov_type,
            "category",
            "Product temporal representation (e.g., monthly composite vs dated range)",
        ),
        ("dataset_short_name", short_name, "identifier", "NASA Earthdata product short name"),
        ("collection_id", cid, "identifier", "NASA CMR collection concept identifier"),
        ("granule_id", granule_str, "identifier", "NASA CMR granule identifier(s)"),
        ("crs", str(summary.get("crs") or ""), "CRS", "Spatial coordinate reference system"),
        (
            "spatial_resolution",
            str(summary.get("spatial_resolution") or ""),
            "resolution",
            "Spatial grid resolution",
        ),
        (
            "scale_factor",
            _fmt_num(scale_factor),
            "multiplier",
            "Multiplicative scale factor applied to raw digital numbers",
        ),
        (
            "add_offset",
            _fmt_num(add_offset),
            units,
            "Additive offset applied after scaling raw digital numbers",
        ),
        (
            "qa_status_source",
            qa_status_source,
            "metadata",
            "Provenance of per-pixel QA labels (source QA band vs processed nodata)",
        ),
    ]

    with out_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(SUMMARY_CSV_COLUMNS)
        for row in rows:
            writer.writerow(row)

    return out_path


def _is_geographic_4326(crs: str) -> bool:
    norm = crs.strip().upper()
    return norm in ("EPSG:4326", "OGC:CRS84", "WGS84")


def export_ndvi_pixels_csv(
    ndvi_2d: np.ndarray,
    out_path: Path,
    *,
    crs: str = "EPSG:4326",
    transform: Any | None = None,
    lats: np.ndarray | None = None,
    lons: np.ndarray | None = None,
    qa_arr: np.ndarray | None = None,
    valid_qa_values: list[int] | None = None,
    raw_arr: np.ndarray | None = None,
    fill_value: float | None = None,
    max_pixels: int = 2_000_000,
) -> dict[str, Any]:
    """Stream per-pixel NDVI CSV row-by-row with exact pixel-center WGS84 coordinates."""
    arr = np.asarray(ndvi_2d, dtype="float64")
    if arr.ndim != 2 or arr.shape[0] <= 0 or arr.shape[1] <= 0:
        raise ValueError(f"Expected non-empty 2D NDVI grid, got shape {arr.shape}")

    height, width = arr.shape
    total_pixels = height * width
    if total_pixels > max_pixels:
        raise ValueError(
            f"Grid pixel count ({total_pixels}) exceeds CSV safety limit ({max_pixels})"
        )

    if transform is None:
        if lats is None or lons is None:
            raise ValueError("Either affine transform or 1D lat/lon coordinate arrays are required")
        lats_arr = np.asarray(lats, dtype="float64")
        lons_arr = np.asarray(lons, dtype="float64")
        if lats_arr.shape != (height,) or lons_arr.shape != (width,):
            raise ValueError(
                f"Coordinate shapes {lats_arr.shape}/{lons_arr.shape} do not match grid {arr.shape}"
            )
    else:
        lats_arr = None
        lons_arr = None

    if qa_arr is not None and np.asarray(qa_arr).shape != arr.shape:
        raise ValueError("qa_arr shape must match NDVI grid shape")
    if raw_arr is not None and np.asarray(raw_arr).shape != arr.shape:
        raise ValueError("raw_arr shape must match NDVI grid shape")

    transformer: Transformer | None = None
    if crs and not _is_geographic_4326(crs):
        transformer = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)

    qa_np = np.asarray(qa_arr) if qa_arr is not None else None
    raw_np = np.asarray(raw_arr, dtype="float64") if raw_arr is not None else None
    valid_qa_set = set(valid_qa_values if valid_qa_values is not None else [0, 1])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    valid_written = 0
    missing_written = 0
    cols_idx = np.arange(width, dtype="float64") + 0.5

    with out_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(PIXEL_CSV_COLUMNS)

        for r in range(height):
            if transform is not None:
                row_center = float(r) + 0.5
                xs = transform.a * cols_idx + transform.b * row_center + transform.c
                ys = transform.d * cols_idx + transform.e * row_center + transform.f
            else:
                assert lats_arr is not None and lons_arr is not None
                xs = lons_arr
                ys = np.full(width, float(lats_arr[r]), dtype="float64")

            if transformer is not None:
                lon_row, lat_row = transformer.transform(xs, ys)
            else:
                lon_row, lat_row = xs, ys

            ndvi_row = arr[r]
            qa_row = qa_np[r] if qa_np is not None else None
            raw_row = raw_np[r] if raw_np is not None else None

            for c in range(width):
                v = float(ndvi_row[c])
                lat_val = float(lat_row[c])
                lon_val = float(lon_row[c])
                if np.isfinite(v):
                    valid_written += 1
                    writer.writerow([r, c, f"{lat_val:.6f}", f"{lon_val:.6f}", f"{v:.6f}", "valid"])
                else:
                    missing_written += 1
                    if qa_row is not None:
                        if raw_row is not None and (
                            not np.isfinite(float(raw_row[c]))
                            or (fill_value is not None and float(raw_row[c]) == float(fill_value))
                        ):
                            status = "fill_nodata"
                        elif int(qa_row[c]) not in valid_qa_set:
                            status = "qa_masked"
                        else:
                            status = "nodata"
                    else:
                        status = "nodata"
                    writer.writerow([r, c, f"{lat_val:.6f}", f"{lon_val:.6f}", "", status])

    return {
        "rows_written": total_pixels,
        "height": height,
        "width": width,
        "valid_pixels": valid_written,
        "missing_pixels": missing_written,
        "qa_status_source": "source_qa_band"
        if qa_np is not None
        else "derived_from_processed_nodata",
    }


def export_ndvi_csvs_from_processed_artifacts(
    *,
    geotiff_path: Path | None,
    netcdf_path: Path | None,
    summary: dict[str, Any],
    job_id: str,
    output_dir: Path,
    requested_start_date: str | None = None,
    requested_end_date: str | None = None,
    dataset_short_name: str | None = None,
) -> dict[str, Path]:
    """Generate both summary and pixel CSVs from already-validated GeoTIFF/NetCDF artifacts."""
    if geotiff_path is None and netcdf_path is None:
        raise ValueError("At least one processed GeoTIFF or NetCDF artifact is required")

    output_dir.mkdir(parents=True, exist_ok=True)
    stem = build_ndvi_csv_stem(job_id)
    summary_csv_path = output_dir / f"{stem}_summary.csv"
    pixels_csv_path = output_dir / f"{stem}_pixels.csv"

    ndvi_2d: np.ndarray | None = None
    crs_str = str(summary.get("crs") or "EPSG:4326")
    transform = None
    lats = None
    lons = None

    if geotiff_path is not None and geotiff_path.is_file():
        with rasterio.open(geotiff_path) as src:
            ndvi_2d = src.read(1).astype("float64")
            if src.nodata is not None and np.isfinite(float(src.nodata)):
                ndvi_2d[ndvi_2d == float(src.nodata)] = np.nan
            if src.crs:
                crs_str = src.crs.to_string()
            transform = src.transform

    if netcdf_path is not None and netcdf_path.is_file():
        with xr.open_dataset(netcdf_path) as ds:
            var_name = str(summary.get("variable") or "NDVI")
            if var_name not in ds.data_vars:
                var_name = next(iter(ds.data_vars))
            if ndvi_2d is None:
                da = ds[var_name]
                if "time" in da.dims:
                    da = da.isel(time=0)
                ndvi_2d = np.asarray(da.values, dtype="float64")
                if "lat" in ds.coords and "lon" in ds.coords:
                    lats = np.asarray(ds.coords["lat"].values, dtype="float64")
                    lons = np.asarray(ds.coords["lon"].values, dtype="float64")
                crs_str = str(ds[var_name].attrs.get("crs") or ds.attrs.get("crs") or crs_str)

    if ndvi_2d is None:
        raise ValueError("Unable to load NDVI raster from processed artifacts")

    export_ndvi_pixels_csv(
        ndvi_2d,
        pixels_csv_path,
        crs=crs_str,
        transform=transform,
        lats=lats,
        lons=lons,
        qa_arr=None,
    )
    export_ndvi_summary_csv(
        summary,
        summary_csv_path,
        requested_start_date=requested_start_date,
        requested_end_date=requested_end_date,
        dataset_short_name=dataset_short_name,
        qa_status_source="derived_from_processed_nodata",
    )
    return {"summary_csv": summary_csv_path, "pixels_csv": pixels_csv_path}


def validate_ndvi_csv_exports(
    *,
    summary_csv_path: Path,
    pixels_csv_path: Path,
    expected_summary: dict[str, Any],
    geotiff_path: Path | None = None,
    netcdf_path: Path | None = None,
) -> dict[str, Any]:
    """Independently parse both CSVs and cross-check values, counts, headers, and grids."""
    if not summary_csv_path.is_file() or not pixels_csv_path.is_file():
        return {
            "summary_csv_valid": False,
            "pixels_csv_valid": False,
            "csv_all_passed": False,
        }

    with summary_csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        sum_cols = list(reader.fieldnames or [])
        sum_map = {row["metric"]: row["value"] for row in reader if row.get("metric")}

    summary_headers_ok = sum_cols == SUMMARY_CSV_COLUMNS
    summary_metrics_ok = all(m in sum_map for m in REQUIRED_SUMMARY_METRICS)

    ref_arr: np.ndarray | None = None
    ref_transform = None
    ref_crs = "EPSG:4326"
    if geotiff_path is not None and geotiff_path.is_file():
        with rasterio.open(geotiff_path) as src:
            ref_arr = src.read(1).astype("float64")
            ref_transform = src.transform
            if src.crs:
                ref_crs = src.crs.to_string()
    elif netcdf_path is not None and netcdf_path.is_file():
        with xr.open_dataset(netcdf_path) as ds:
            var_name = str(expected_summary.get("variable") or "NDVI")
            if var_name not in ds.data_vars:
                var_name = next(iter(ds.data_vars))
            ref_arr = np.asarray(ds[var_name].values, dtype="float64")

    transformer: Transformer | None = None
    if ref_transform is not None and not _is_geographic_4326(ref_crs):
        transformer = Transformer.from_crs(ref_crs, "EPSG:4326", always_xy=True)

    valid_vals: list[float] = []
    missing_rows = 0
    total_rows = 0
    empty_missing_ok = True
    range_ok = True
    coords_match = True
    raster_match = True
    lat_min = math.inf
    lat_max = -math.inf
    lon_min = math.inf
    lon_max = -math.inf

    with pixels_csv_path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        pix_cols = list(reader.fieldnames or [])
        pixel_headers_ok = pix_cols == PIXEL_CSV_COLUMNS

        for row in reader:
            total_rows += 1
            r_idx = int(row["row"])
            c_idx = int(row["column"])
            lat_v = float(row["latitude"])
            lon_v = float(row["longitude"])
            lat_min = min(lat_min, lat_v)
            lat_max = max(lat_max, lat_v)
            lon_min = min(lon_min, lon_v)
            lon_max = max(lon_max, lon_v)
            ndvi_str = row["ndvi"]
            qa_st = row["qa_status"]

            if qa_st == "valid":
                if ndvi_str == "":
                    empty_missing_ok = False
                else:
                    val = float(ndvi_str)
                    valid_vals.append(val)
                    if not (-1.0 <= val <= 1.0):
                        range_ok = False
            else:
                missing_rows += 1
                if ndvi_str != "":
                    empty_missing_ok = False

            if ref_arr is not None:
                if not (0 <= r_idx < ref_arr.shape[0] and 0 <= c_idx < ref_arr.shape[1]):
                    raster_match = False
                else:
                    ref_v = float(ref_arr[r_idx, c_idx])
                    if np.isfinite(ref_v):
                        if ndvi_str == "" or abs(float(ndvi_str) - ref_v) > 1e-4:
                            raster_match = False
                    elif ndvi_str != "":
                        raster_match = False

                if ref_transform is not None:
                    rx = (
                        ref_transform.a * (c_idx + 0.5)
                        + ref_transform.b * (r_idx + 0.5)
                        + ref_transform.c
                    )
                    ry = (
                        ref_transform.d * (c_idx + 0.5)
                        + ref_transform.e * (r_idx + 0.5)
                        + ref_transform.f
                    )
                    if transformer is not None:
                        rx, ry = transformer.transform(rx, ry)
                    if abs(rx - lon_v) > 1e-4 or abs(ry - lat_v) > 1e-4:
                        coords_match = False

    exp_valid = int(expected_summary.get("valid_pixel_count") or 0)
    exp_total = expected_summary.get("total_pixel_count")
    if ref_arr is not None and exp_total is None:
        exp_total = int(ref_arr.shape[0] * ref_arr.shape[1])

    counts_match = len(valid_vals) == exp_valid and (
        exp_total is None or total_rows == int(exp_total)
    )

    stats_match = True
    if valid_vals:
        arr_v = np.asarray(valid_vals, dtype="float64")
        tol = 2e-4
        for key, calc in (
            ("min", float(np.min(arr_v))),
            ("max", float(np.max(arr_v))),
            ("mean", float(np.mean(arr_v))),
            ("std", float(np.std(arr_v))),
        ):
            if expected_summary.get(key) is not None:
                if abs(calc - float(expected_summary[key])) > tol:
                    stats_match = False
        if (
            sum_map.get("ndvi_mean")
            and abs(float(np.mean(arr_v)) - float(sum_map["ndvi_mean"])) > tol
        ):
            stats_match = False

    summary_valid = summary_headers_ok and summary_metrics_ok
    pixels_valid = (
        pixel_headers_ok
        and total_rows > 0
        and empty_missing_ok
        and range_ok
        and counts_match
        and stats_match
        and raster_match
        and coords_match
    )
    return {
        "summary_csv_valid": summary_valid,
        "pixels_csv_valid": pixels_valid,
        "csv_row_count": total_rows,
        "csv_valid_count": len(valid_vals),
        "csv_missing_count": missing_rows,
        "csv_counts_match": counts_match,
        "csv_stats_match": stats_match,
        "csv_raster_match": raster_match,
        "csv_coords_match": coords_match,
        "csv_lat_range": [round(lat_min, 6), round(lat_max, 6)] if total_rows else None,
        "csv_lon_range": [round(lon_min, 6), round(lon_max, 6)] if total_rows else None,
        "csv_all_passed": summary_valid and pixels_valid,
    }
