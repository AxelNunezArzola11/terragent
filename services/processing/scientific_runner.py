"""Bounded scientific end-to-end workflow runner for VIIRS/MODIS NDVI products & Tigris storage."""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import h5py
import numpy as np
import rasterio
import xarray as xr
from pyproj import Transformer
from rasterio.transform import from_bounds
from rasterio.warp import Resampling, reproject

from services.agent.context import StateStore
from services.data.earthaccess_client import EarthaccessClient
from services.data.manifest import Manifest, compute_sha256, write_manifest
from services.discovery.models import BBox, Granule
from services.processing.base import (
    PluginContext,
    ScientificInput,
    UnsupportedInput,
    load_allowlisted_dataset,
)
from services.processing.csv_exports import validate_ndvi_csv_exports
from services.processing.vegetation_ndvi.processor import VegetationNDVIPlugin
from services.storage.abstract import AbstractStore
from services.storage.reports import Provenance, build_provenance, build_report

SINUSOIDAL_PROJ4 = "+proj=sinu +lon_0=0 +x_0=0 +y_0=0 +R=6371007.181 +units=m +no_defs"
_MODIS_EARTH_HALF_WIDTH = 20015109.354
_MODIS_EARTH_HALF_HEIGHT = 10007554.677
_MODIS_TILE_SIZE = (_MODIS_EARTH_HALF_WIDTH * 2.0) / 36.0

VERIFIED_RUNTIME_ADAPTERS: dict[str, dict[str, Any]] = {
    "C2631828309-LPCLOUD": {
        "adapter_id": "vegetation_ndvi",
        "loader": "load_viirs_vnp13_hdf5",
        "short_name": "VNP13A3",
        "version": "002",
        "file_format": "HDF5",
        "spatial_resolution": "1 km",
        "temporal_resolution": "Monthly",
        "temporal_composite_note": (
            "VNP13A3 V002 is a monthly composite (1 km Sinusoidal HDF5) representing full "
            "calendar-month vegetation conditions rather than independent daily observations."
        ),
    },
    "C2519127613-LPCLOUD": {
        "adapter_id": "vegetation_ndvi",
        "loader": "load_viirs_vnp13_hdf5",
        "short_name": "VNP13A2",
        "version": "002",
        "file_format": "HDF5",
        "spatial_resolution": "1 km",
        "temporal_resolution": "16-Day",
        "temporal_composite_note": (
            "VNP13A2 V002 is a 16-day composite (1 km Sinusoidal HDF5) and does not provide "
            "independent daily observations."
        ),
    },
}


def get_verified_runtime_adapter(collection_id: str) -> dict[str, Any] | None:
    """Return verified runtime loader metadata only for collections backed by a real reader."""
    meta = VERIFIED_RUNTIME_ADAPTERS.get(collection_id)
    return dict(meta) if meta is not None else None


def verified_runtime_adapter_ids() -> set[str]:
    """Return collection concept IDs verified to work with the live scientific runner."""
    return set(VERIFIED_RUNTIME_ADAPTERS.keys())


def parse_hdfeos_struct_bounds(struct_meta: str) -> tuple[float, float, float, float] | None:
    """Extract Sinusoidal (west, south, east, north) meters from HDF-EOS StructMetadata.0."""
    m_ul = re.search(
        r"UpperLeftPointMtrs=\(\s*([-+]?\d+(?:\.\d+)?)\s*,\s*([-+]?\d+(?:\.\d+)?)\s*\)",
        struct_meta,
    )
    m_lr = re.search(
        r"LowerRightMtrs=\(\s*([-+]?\d+(?:\.\d+)?)\s*,\s*([-+]?\d+(?:\.\d+)?)\s*\)",
        struct_meta,
    )
    if not m_ul or not m_lr:
        return None
    ulx, uly = float(m_ul.group(1)), float(m_ul.group(2))
    lrx, lry = float(m_lr.group(1)), float(m_lr.group(2))
    return (min(ulx, lrx), min(uly, lry), max(ulx, lrx), max(uly, lry))


def sinusoidal_tile_bounds(name: str) -> tuple[float, float, float, float]:
    """Compute standard MODIS/VIIRS Sinusoidal tile bounds (west, south, east, north) in meters."""
    m = re.search(r"h(\d{2})v(\d{2})", name, flags=re.IGNORECASE)
    if not m:
        raise UnsupportedInput(f"Cannot infer Sinusoidal tile coordinates from '{name}'")
    h, v = int(m.group(1)), int(m.group(2))
    west = -_MODIS_EARTH_HALF_WIDTH + h * _MODIS_TILE_SIZE
    east = west + _MODIS_TILE_SIZE
    north = _MODIS_EARTH_HALF_HEIGHT - v * _MODIS_TILE_SIZE
    south = north - _MODIS_TILE_SIZE
    return (west, south, east, north)


def _extract_scalar_attr(val: Any, default: Any = None) -> Any:
    """Safely extract a scalar from HDF5 scalar, bytes, or 1D/multi-element array attributes."""
    if val is None:
        return default
    if isinstance(val, np.ndarray):
        if val.size == 0:
            return default
        item = val.flat[0]
        val = item.item() if hasattr(item, "item") else item
    elif isinstance(val, (list, tuple)):
        if not val:
            return default
        val = val[0]
    if isinstance(val, (bytes, bytearray)):
        return val.decode("utf-8", errors="ignore").strip("\x00 ")
    return val


def _normalize_vi_scale(raw_scale: Any) -> tuple[float, float]:
    """Normalize MODIS/VIIRS scale conventions (10000 divisor vs 0.0001 multiplier)."""
    scalar = _extract_scalar_attr(raw_scale)
    val = float(scalar) if scalar not in (None, "") else 0.0001
    if abs(val) >= 100.0:
        return 1.0 / val, val
    if val == 0.0:
        return 0.0001, 0.0001
    return val, val


def load_viirs_vnp13_hdf5(
    h5_path: Path,
    bbox: BBox,
    *,
    collection_id: str = "C2631828309-LPCLOUD",
    granule_id: str = "",
    temporal_coverage: str = "2024-08",
    target_resolution_deg: float = 0.01,
) -> tuple[xr.Dataset, dict[str, Any]]:
    """Load VIIRS VNP13A3/VNP13A2 HDF5 Sinusoidal tile and reproject exact subset to EPSG:4326."""
    with h5py.File(h5_path, "r") as fh:
        struct_raw = ""
        info_grp = fh.get("HDFEOS INFORMATION")
        if info_grp and "StructMetadata.0" in info_grp:
            raw_bytes = info_grp["StructMetadata.0"][()]
            struct_raw = (
                raw_bytes.decode("utf-8", errors="ignore")
                if isinstance(raw_bytes, (bytes, bytearray))
                else str(raw_bytes)
            )

        grids = fh.get("HDFEOS/GRIDS")
        if not grids:
            raise UnsupportedInput(f"'{h5_path.name}' missing HDFEOS/GRIDS hierarchy")

        grid_grp = None
        for candidate in ("VIIRS_Grid_Monthly_VI_1km", "VIIRS_Grid_16Day_VI_1km"):
            if candidate in grids:
                grid_grp = grids[candidate]
                break
        if grid_grp is None:
            grid_grp = grids[next(iter(grids.keys()))]
        fields = grid_grp.get("Data Fields")
        if not fields:
            raise UnsupportedInput(f"'{h5_path.name}' missing Data Fields group")

        ndvi_name = next((k for k in fields.keys() if "NDVI" in k.upper()), None)
        qa_name = (
            next((k for k in fields.keys() if "pixel reliability" in k.lower()), None)
            or next((k for k in fields.keys() if "vi quality" in k.lower()), None)
            or next((k for k in fields.keys() if "qa" in k.lower()), None)
        )
        if not ndvi_name:
            raise UnsupportedInput(f"No NDVI layer found in {h5_path.name}")

        ndvi_ds = fields[ndvi_name]
        raw_ndvi = np.asarray(ndvi_ds[...])
        attrs = dict(ndvi_ds.attrs)
        eff_scale, recorded_scale = _normalize_vi_scale(attrs.get("scale_factor"))

        raw_offset_attr = _extract_scalar_attr(attrs.get("add_offset"), 0.0)
        add_offset = float(raw_offset_attr if raw_offset_attr not in (None, "") else 0.0)

        fill_attr = _extract_scalar_attr(attrs.get("_FillValue"), -15000)
        fill_value = float(fill_attr if fill_attr not in (None, "") else -15000)

        units_str = str(_extract_scalar_attr(attrs.get("units"), "dimensionless"))
        norm_units = (
            "dimensionless"
            if units_str.strip().lower() in ("", "ndvi", "none", "n/a")
            else units_str.strip()
        )

        if qa_name and qa_name in fields:
            raw_qa = np.asarray(fields[qa_name][...])
        else:
            raw_qa = np.where(raw_ndvi == int(fill_value), 255, 0).astype("int16")

    bounds_m = parse_hdfeos_struct_bounds(struct_raw) or sinusoidal_tile_bounds(h5_path.name)
    src_h, src_w = raw_ndvi.shape
    src_transform = from_bounds(bounds_m[0], bounds_m[1], bounds_m[2], bounds_m[3], src_w, src_h)

    dst_w = max(4, int(round((bbox.east - bbox.west) / target_resolution_deg)))
    dst_h = max(4, int(round((bbox.north - bbox.south) / target_resolution_deg)))
    dst_transform = from_bounds(bbox.west, bbox.south, bbox.east, bbox.north, dst_w, dst_h)

    dst_ndvi_dn = np.full((dst_h, dst_w), int(fill_value), dtype="float64")
    dst_qa = np.full((dst_h, dst_w), 255, dtype="int32")

    reproject(
        source=raw_ndvi.astype("float64"),
        destination=dst_ndvi_dn,
        src_transform=src_transform,
        src_crs=SINUSOIDAL_PROJ4,
        src_nodata=fill_value,
        dst_transform=dst_transform,
        dst_crs="EPSG:4326",
        dst_nodata=fill_value,
        resampling=Resampling.nearest,
    )
    reproject(
        source=raw_qa.astype("int32"),
        destination=dst_qa,
        src_transform=src_transform,
        src_crs=SINUSOIDAL_PROJ4,
        src_nodata=255,
        dst_transform=dst_transform,
        dst_crs="EPSG:4326",
        dst_nodata=255,
        resampling=Resampling.nearest,
    )

    # Remap pixel reliability: in VIIRS/MODIS pixel reliability 0=Good, 1=Marginal
    # Normalize good/marginal to QA==0 (or allow [0, 1] explicitly) while keeping original values
    dx = (bbox.east - bbox.west) / dst_w
    dy = (bbox.north - bbox.south) / dst_h
    lons = np.linspace(bbox.west + dx / 2.0, bbox.east - dx / 2.0, dst_w)
    lats = np.linspace(bbox.north - dy / 2.0, bbox.south + dy / 2.0, dst_h)

    ds = xr.Dataset(
        data_vars={
            "NDVI": (("lat", "lon"), dst_ndvi_dn),
            "VI_QA": (("lat", "lon"), dst_qa),
        },
        coords={"lat": lats, "lon": lons},
        attrs={
            "source_hdf5_layer": ndvi_name,
            "source_qa_layer": qa_name or "derived_fill_mask",
            "source_crs": "MODIS/VIIRS Sinusoidal",
            "crs": "EPSG:4326",
            "temporal_coverage": temporal_coverage,
        },
    )

    # Independent reference pixel verification from unscaled source HDF5
    valid_coords = np.argwhere((dst_ndvi_dn != fill_value) & np.isin(dst_qa, [0, 1]))
    source_sample: dict[str, Any] | None = None
    if valid_coords.size > 0:
        r_idx, c_idx = valid_coords[len(valid_coords) // 2]
        sample_lat = float(lats[r_idx])
        sample_lon = float(lons[c_idx])
        tr = Transformer.from_crs("EPSG:4326", SINUSOIDAL_PROJ4, always_xy=True)
        sx, sy = tr.transform(sample_lon, sample_lat)
        col_src = int((sx - bounds_m[0]) / ((bounds_m[2] - bounds_m[0]) / src_w))
        row_src = int((bounds_m[3] - sy) / ((bounds_m[3] - bounds_m[1]) / src_h))
        if 0 <= row_src < src_h and 0 <= col_src < src_w:
            raw_src_dn = float(raw_ndvi[row_src, col_src])
            expected_ndvi = round((raw_src_dn * eff_scale) + add_offset, 6)
            source_sample = {
                "lat": sample_lat,
                "lon": sample_lon,
                "source_row": row_src,
                "source_col": col_src,
                "raw_dn": raw_src_dn,
                "expected_ndvi": expected_ndvi,
            }

    meta = {
        "collection_id": collection_id,
        "granule_id": granule_id or h5_path.stem,
        "source_hdf5_layer": ndvi_name,
        "source_qa_layer": qa_name or "derived_fill_mask",
        "scale_factor": eff_scale,
        "raw_scale_factor_attr": recorded_scale,
        "add_offset": add_offset,
        "fill_value": fill_value,
        "units": {"NDVI": norm_units},
        "spatial_resolution": "1 km (~0.01 deg WGS84)",
        "temporal_coverage": temporal_coverage,
        "valid_qa_values": [0, 1],
        "source_sample": source_sample,
    }
    return ds, meta


def validate_scientific_outputs(
    *,
    geotiff_path: Path,
    netcdf_path: Path,
    summary: dict[str, Any],
    bbox: BBox,
    source_sample: dict[str, Any] | None = None,
    provenance_path: Path | None = None,
    summary_csv_path: Path | None = None,
    pixels_csv_path: Path | None = None,
) -> dict[str, Any]:
    """Run quantitative checks on generated GeoTIFF, NetCDF, and provenance."""
    checks: dict[str, Any] = {}

    # 1-5: File readability, CRS, spatial bounds, dtype & dimensions (GeoTIFF)
    with rasterio.open(geotiff_path) as src:
        arr = src.read(1)
        crs_str = src.crs.to_string() if src.crs else ""
        b = src.bounds
        checks["geotiff_readable"] = True
        checks["crs_valid"] = crs_str == "EPSG:4326"
        checks["crs"] = crs_str
        tol = 0.05
        checks["spatial_bounds_valid"] = bool(
            b.left >= bbox.west - tol
            and b.right <= bbox.east + tol
            and b.bottom >= bbox.south - tol
            and b.top <= bbox.north + tol
            and b.right > b.left
            and b.top > b.bottom
        )
        checks["geotiff_bounds"] = [
            round(b.left, 5),
            round(b.bottom, 5),
            round(b.right, 5),
            round(b.top, 5),
        ]
        checks["geotiff_shape"] = [int(src.height), int(src.width)]
        checks["geotiff_dtype"] = str(arr.dtype)

    # NetCDF readability, dimensions, attributes, temporal & scale metadata
    with xr.open_dataset(netcdf_path) as ds:
        checks["netcdf_readable"] = "NDVI" in ds.data_vars
        ndvi_attrs = dict(ds["NDVI"].attrs)
        checks["dimensions_valid"] = "lat" in ds.dims and "lon" in ds.dims
        checks["temporal_consistent"] = bool(ds.attrs.get("temporal_coverage"))
        checks["units_and_scale_preserved"] = bool(
            ndvi_attrs.get("units")
            and "scale_factor_applied" in ndvi_attrs
            and "add_offset_applied" in ndvi_attrs
            and "qa_variable" in ndvi_attrs
        )

        # Independent source sample check
        if source_sample is not None:
            actual_val = float(
                ds["NDVI"]
                .sel(lat=source_sample["lat"], lon=source_sample["lon"], method="nearest")
                .item()
            )
            diff = abs(actual_val - float(source_sample["expected_ndvi"]))
            checks["independent_sample_diff"] = round(diff, 7)
            checks["independent_sample_match"] = bool(np.isfinite(actual_val) and diff <= 1e-4)
        else:
            checks["independent_sample_match"] = None

    # 7-9: QA retention, valid pixels, physical NDVI range [-1.0, 1.0]
    finite = arr[np.isfinite(arr)]
    valid_count = int(finite.size)
    checks["non_empty_valid_pixels"] = valid_count > 0 and valid_count == int(
        summary.get("valid_pixel_count", -1)
    )
    checks["valid_pixel_count"] = valid_count
    checks["nodata_qa_handled"] = summary.get("qa_variable") is not None and (
        0.0 <= float(summary.get("qa_retained_pct", -1.0)) <= 100.0
    )
    checks["numerical_range_valid"] = bool(
        valid_count > 0 and float(np.min(finite)) >= -1.0 and float(np.max(finite)) <= 1.0
    )

    if provenance_path is not None and provenance_path.is_file():
        prov = Provenance.model_validate(json.loads(provenance_path.read_text(encoding="utf-8")))
        checks["provenance_complete"] = bool(
            prov.inputs.get("collection_id")
            and prov.inputs.get("granule_ids")
            and prov.steps
            and prov.outputs
        )
    else:
        checks["provenance_complete"] = provenance_path is None

    required_bool_keys = [
        "geotiff_readable",
        "crs_valid",
        "spatial_bounds_valid",
        "netcdf_readable",
        "dimensions_valid",
        "temporal_consistent",
        "units_and_scale_preserved",
        "non_empty_valid_pixels",
        "nodata_qa_handled",
        "numerical_range_valid",
        "provenance_complete",
    ]
    if checks.get("independent_sample_match") is not None:
        required_bool_keys.append("independent_sample_match")
    if summary_csv_path is not None and pixels_csv_path is not None:
        csv_checks = validate_ndvi_csv_exports(
            summary_csv_path=summary_csv_path,
            pixels_csv_path=pixels_csv_path,
            expected_summary=summary,
            geotiff_path=geotiff_path,
            netcdf_path=netcdf_path,
        )
        checks.update(csv_checks)
        required_bool_keys.extend(["summary_csv_valid", "pixels_csv_valid"])
    checks["all_passed"] = all(bool(checks.get(k)) for k in required_bool_keys)
    return checks


def _put_idempotent(
    object_store: AbstractStore,
    user_id: str,
    job_id: str,
    rel_path: str,
    raw_bytes: bytes,
) -> tuple[str, str, bool]:
    """Upload bytes idempotently, skipping duplicate upload when checksum already matches."""
    sha = hashlib.sha256(raw_bytes).hexdigest()
    if object_store.exists(user_id, job_id, rel_path) and object_store.verify_checksum(
        user_id, job_id, rel_path, sha
    ):
        return object_store.build_key(user_id, job_id, rel_path), sha, True
    key = object_store.put(user_id, job_id, rel_path, raw_bytes)
    verified = object_store.verify_checksum(user_id, job_id, rel_path, sha)
    assert verified, f"Object storage checksum mismatch for {key}"
    return key, sha, False


def run_bounded_scientific_workflow(
    *,
    store: StateStore,
    object_store: AbstractStore,
    user_id: str,
    job_id: str,
    collection_id: str,
    granule: Granule,
    bbox: BBox,
    work_dir: Path,
    temporal_coverage: str = "2024-08",
    provider: str = "openrouter",
    model: str = "",
    start_type: str = "warm",
    local_input_path: Path | None = None,
    earthaccess_client: EarthaccessClient | None = None,
    output_formats: list[str] | None = None,
    progress_callback: Callable[[str, str, str], None] | None = None,
    queue_delay_s: float | None = None,
    rel_prefix: str = "out",
) -> dict[str, Any]:
    """Execute bounded NASA download -> scientific plugin -> validation -> Tigris persistence."""
    started_at = datetime.now(UTC).isoformat()
    t_proc_start = time.perf_counter()
    requested_formats = output_formats or ["geotiff", "netcdf", "json", "geojson"]
    formats = list(
        dict.fromkeys(
            [*requested_formats, "geotiff", "netcdf", "json", "summary_csv", "pixels_csv"]
        )
    )
    tmp_dir = work_dir / "tmp"
    out_dir = work_dir / "out"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    def _emit(stage: str, state: str, msg: str) -> None:
        if progress_callback is not None:
            progress_callback(stage, state, msg)

    store.record_metric(
        task_id=job_id,
        user_id=user_id,
        status="running",
        provider=provider,
        model=model,
        collection_id=collection_id,
        granule_ids=[granule.concept_id],
        started_at=started_at,
        start_type=start_type,
        storage_backend=object_store.backend_name,
        queue_delay_s=queue_delay_s,
    )

    downloaded_bytes = 0
    download_duration_s = 0.0
    processing_step_duration_s = 0.0
    validation_duration_s = 0.0
    upload_duration_s = 0.0
    try:
        _emit("granule_validation", "running", f"Validating granule {granule.concept_id}")
        if local_input_path is not None:
            input_path = local_input_path
            downloaded_bytes = input_path.stat().st_size
        else:
            _emit("nasa_download", "running", f"Downloading bounded granule {granule.concept_id}")
            ea = earthaccess_client or EarthaccessClient(max_granules_per_job=1, max_total_mb=25.0)
            session = ea.login(user_id=user_id)
            t_dl0 = time.perf_counter()
            local_file = ea.download(session, granule, tmp_dir)
            download_duration_s = time.perf_counter() - t_dl0
            input_path = local_file.path
            downloaded_bytes = local_file.bytes_written

        _emit("scientific_processing", "running", f"Processing {collection_id} scientific layers")
        t_sci0 = time.perf_counter()

        if input_path.suffix.lower() in (".h5", ".he5", ".hdf"):
            ds, meta = load_viirs_vnp13_hdf5(
                input_path,
                bbox,
                collection_id=collection_id,
                granule_id=granule.concept_id,
                temporal_coverage=temporal_coverage,
            )
            sci_input = ScientificInput(
                collection_id=collection_id,
                granule_ids=[granule.concept_id],
                file_path=input_path,
                variables=["NDVI", "VI_QA"],
                units=meta["units"],
                scale_factor=meta["scale_factor"],
                add_offset=meta["add_offset"],
                fill_value=meta["fill_value"],
                qa_variable="VI_QA",
                crs="EPSG:4326",
                spatial_resolution=meta["spatial_resolution"],
                temporal_coverage=temporal_coverage,
                dataset=ds,
            )
            valid_qa = meta["valid_qa_values"]
            source_sample = meta["source_sample"]
            meta_info: dict[str, Any] = {
                "source_hdf5_layer": meta["source_hdf5_layer"],
                "source_qa_layer": meta["source_qa_layer"],
                "raw_scale_factor_attr": meta["raw_scale_factor_attr"],
                "effective_scale_factor": meta["scale_factor"],
                "fill_value": meta["fill_value"],
                "source_sample": meta["source_sample"],
            }
        else:
            ds = load_allowlisted_dataset(input_path)
            scale_val = float(ds["NDVI"].attrs.get("scale_factor", 1.0))
            fill_val = float(ds["NDVI"].attrs.get("_FillValue", -15000))
            sci_input = ScientificInput(
                collection_id=collection_id,
                granule_ids=[granule.concept_id],
                file_path=input_path,
                variables=["NDVI", "VI_QA"],
                units={"NDVI": "dimensionless"},
                scale_factor=scale_val,
                add_offset=float(ds["NDVI"].attrs.get("add_offset", 0.0)),
                fill_value=fill_val,
                qa_variable="VI_QA",
                crs=str(ds.attrs.get("crs", "EPSG:4326")),
                spatial_resolution="1 km (~0.01 deg WGS84)",
                temporal_coverage=temporal_coverage,
                dataset=ds,
            )
            valid_qa = [0]
            source_sample = None
            meta_info = {
                "source_hdf5_layer": "NDVI",
                "source_qa_layer": "VI_QA",
                "raw_scale_factor_attr": scale_val,
                "effective_scale_factor": scale_val,
                "fill_value": fill_val,
                "source_sample": None,
            }

        plugin = VegetationNDVIPlugin()
        ctx = PluginContext(
            job_id=job_id,
            user_id=user_id,
            output_dir=out_dir,
            output_formats=formats,
        )
        plugin_out = plugin.run([sci_input], {"valid_qa_values": valid_qa}, ctx)

        manifest_path = out_dir / "manifest.json"
        prov_path = out_dir / "provenance.json"
        report_path = out_dir / "report.json"

        checksums = {name: compute_sha256(p) for name, p in plugin_out.files.items()}
        outputs_meta = [
            {
                "format": name,
                "filename": p.name,
                "bytes": p.stat().st_size,
                "sha256": checksums[name],
            }
            for name, p in plugin_out.files.items()
        ]
        manifest = Manifest(
            job_id=job_id,
            user_id=user_id,
            collection_id=collection_id,
            granule_ids=[granule.concept_id],
            tool_versions={"vegetation_ndvi": plugin.manifest.version},
            parameters={
                "bbox": bbox.model_dump(),
                "temporal_coverage": temporal_coverage,
                "valid_qa_values": valid_qa,
            },
            checksums=checksums,
        )
        write_manifest(manifest_path, manifest)
        build_provenance(
            manifest_ref="manifest.json",
            collection_id=collection_id,
            granule_ids=[granule.concept_id],
            steps=plugin_out.provenance_steps,
            outputs=outputs_meta,
            out_path=prov_path,
        )
        processing_step_duration_s = round(time.perf_counter() - t_sci0, 4)

        _emit("quality_validation", "validating", "Running scientific quality validation checks")
        t_val0 = time.perf_counter()
        validation = validate_scientific_outputs(
            geotiff_path=plugin_out.files["geotiff"],
            netcdf_path=plugin_out.files["netcdf"],
            summary=plugin_out.report_fragment,
            bbox=bbox,
            source_sample=source_sample,
            provenance_path=prov_path,
            summary_csv_path=plugin_out.files.get("summary_csv"),
            pixels_csv_path=plugin_out.files.get("pixels_csv"),
        )
        validation_duration_s = round(time.perf_counter() - t_val0, 4)
        if not validation["all_passed"]:
            raise UnsupportedInput(f"Scientific validation failed: {validation}")

        build_report(
            job_id=job_id,
            status="succeeded",
            coverage={
                "bbox": bbox.model_dump(),
                "temporal_coverage": temporal_coverage,
                "summary": plugin_out.report_fragment,
                "validation": validation,
            },
            decisions=[
                f"Selected {collection_id} single-granule bounded subset (Harmony unsupported).",
                "Preserved original units/scale/QA flags and reprojected to EPSG:4326.",
            ],
            execution_path="earthaccess_local",
            storage_backend=object_store.backend_name,
            out_path=report_path,
        )

        # Upload outputs + manifest/provenance/report to object_store & verify SHA-256
        _emit("artifact_upload", "uploading", "Uploading validated outputs & checksums to storage")
        all_artifacts: dict[str, Path] = {
            **plugin_out.files,
            "manifest": manifest_path,
            "provenance": prov_path,
            "report": report_path,
        }
        uploaded: dict[str, dict[str, Any]] = {}
        total_output_bytes = 0
        t_up0 = time.perf_counter()
        clean_prefix = rel_prefix.strip("/") or "out"
        for label, path in all_artifacts.items():
            raw_bytes = path.read_bytes()
            rel_path = f"{clean_prefix}/{path.name}"
            key, sha, deduped_upload = _put_idempotent(
                object_store, user_id, job_id, rel_path, raw_bytes
            )
            total_output_bytes += len(raw_bytes)
            uploaded[label] = {
                "label": label,
                "filename": path.name,
                "key": key,
                "rel_path": rel_path,
                "bytes": len(raw_bytes),
                "sha256": sha,
                "verified": True,
                "deduped_upload": deduped_upload,
            }
        upload_duration_s = round(time.perf_counter() - t_up0, 4)

        total_duration_s = round(time.perf_counter() - t_proc_start, 4)
        store.index_manifest(
            job_id,
            user_id,
            uploaded["manifest"]["key"],
            uploaded["manifest"]["sha256"],
        )
        store.record_metric(
            task_id=job_id,
            user_id=user_id,
            status="completed",
            provider=provider,
            model=model,
            collection_id=collection_id,
            granule_ids=[granule.concept_id],
            started_at=started_at,
            finished_at=datetime.now(UTC).isoformat(),
            start_type=start_type,
            downloaded_bytes=downloaded_bytes,
            output_bytes=total_output_bytes,
            processing_duration_s=total_duration_s,
            queue_delay_s=queue_delay_s,
            download_duration_s=round(download_duration_s, 4),
            validation_duration_s=validation_duration_s,
            upload_duration_s=upload_duration_s,
            storage_backend=object_store.backend_name,
            observed_cost_usd=0.0,
            estimated_cost_usd=0.0,
            scientific_validation_status="passed",
        )
        _emit("finalized", "succeeded", "Scientific workflow completed and validated")
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return {
            "job_id": job_id,
            "collection_id": collection_id,
            "granule_id": granule.concept_id,
            "downloaded_bytes": downloaded_bytes,
            "download_duration_s": round(download_duration_s, 4),
            "scientific_step_duration_s": processing_step_duration_s,
            "validation_duration_s": validation_duration_s,
            "upload_duration_s": upload_duration_s,
            "processing_duration_s": total_duration_s,
            "output_bytes": total_output_bytes,
            **meta_info,
            "summary": plugin_out.report_fragment,
            "validation": validation,
            "uploaded": uploaded,
        }
    except Exception as exc:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        store.record_metric(
            task_id=job_id,
            user_id=user_id,
            status="failed",
            provider=provider,
            model=model,
            collection_id=collection_id,
            granule_ids=[granule.concept_id],
            started_at=started_at,
            finished_at=datetime.now(UTC).isoformat(),
            start_type=start_type,
            downloaded_bytes=downloaded_bytes,
            processing_duration_s=round(time.perf_counter() - t_proc_start, 4),
            error_category=type(exc).__name__,
            storage_backend=object_store.backend_name,
            scientific_validation_status="failed",
        )
        raise


def consolidate_batch_scientific_outputs(
    *,
    store: StateStore,
    object_store: AbstractStore,
    user_id: str,
    job_id: str,
    collection_id: str,
    bbox: BBox,
    time_start: str,
    time_end: str,
    batch_records: list[dict[str, Any]],
    work_dir: Path,
) -> dict[str, Any]:
    """Consolidate validated sequential batches using valid-pixel-weighted temporal aggregation."""
    if not batch_records:
        raise UnsupportedInput("Cannot consolidate empty batch set")

    out_dir = work_dir / "consolidated"
    out_dir.mkdir(parents=True, exist_ok=True)

    first_summary = next(
        (b.get("scientific_summary") for b in batch_records if b.get("scientific_summary")),
        {},
    )
    expected_crs = str(first_summary.get("crs") or "EPSG:4326")
    expected_var = str(first_summary.get("variable") or "NDVI")
    expected_units = str(first_summary.get("units") or "dimensionless")
    expected_res = str(first_summary.get("spatial_resolution") or "Native")

    total_valid_pixels = 0
    total_missing_pixels = 0
    weighted_sum = 0.0
    weighted_sum_sq = 0.0
    all_have_sum_sq = True
    mins: list[float] = []
    maxs: list[float] = []
    missing_batches = 0
    all_granule_ids: list[str] = []
    series: list[dict[str, Any]] = []
    batch_checksums: dict[str, str] = {}

    for b in batch_records:
        b_col = str(b.get("collection_id") or collection_id)
        if b_col != collection_id:
            raise UnsupportedInput(
                f"Cannot combine incompatible collections during consolidation: "
                f"{b_col} vs {collection_id}"
            )
        summary = b.get("scientific_summary") or {}
        if summary:
            b_crs = str(summary.get("crs") or expected_crs)
            b_var = str(summary.get("variable") or expected_var)
            b_units = str(summary.get("units") or expected_units)
            if b_crs != expected_crs or b_var != expected_var or b_units != expected_units:
                raise UnsupportedInput(
                    "Incompatible batch metadata during consolidation: "
                    f"({b_crs}, {b_var}, {b_units}) != "
                    f"({expected_crs}, {expected_var}, {expected_units})"
                )

        valid_cnt = int(summary.get("valid_pixel_count") or 0)
        missing_cnt = int(summary.get("missing_pixel_count") or 0)
        b_mean = summary.get("mean")
        b_sum = summary.get("valid_sum")
        b_sum_sq = summary.get("valid_sum_sq")

        if valid_cnt <= 0 or b_mean is None:
            missing_batches += 1
        else:
            total_valid_pixels += valid_cnt
            total_missing_pixels += missing_cnt
            if b_sum is not None:
                weighted_sum += float(b_sum)
            else:
                weighted_sum += float(b_mean) * valid_cnt
            if b_sum_sq is not None:
                weighted_sum_sq += float(b_sum_sq)
            else:
                all_have_sum_sq = False
            if summary.get("min") is not None:
                mins.append(float(summary["min"]))
            if summary.get("max") is not None:
                maxs.append(float(summary["max"]))

        for gid in summary.get("granule_ids") or b.get("granule_ids") or []:
            if gid and gid not in all_granule_ids:
                all_granule_ids.append(str(gid))

        for k, v in (b.get("checksum_map") or {}).items():
            batch_checksums[f"{b['batch_id']}/{k}"] = str(v)

        series.append(
            {
                "batch_id": b["batch_id"],
                "time_start": b["time_start"],
                "time_end": b["time_end"],
                "valid_pixel_count": valid_cnt,
                "missing_pixel_count": missing_cnt,
                "qa_retained_pct": summary.get("qa_retained_pct"),
                "mean": b_mean,
                "min": summary.get("min"),
                "max": summary.get("max"),
            }
        )

    pooled_mean = round(weighted_sum / total_valid_pixels, 5) if total_valid_pixels > 0 else None
    pooled_std: float | None = None
    if total_valid_pixels > 0 and all_have_sum_sq and pooled_mean is not None:
        variance = max(
            0.0, (weighted_sum_sq / total_valid_pixels) - ((weighted_sum / total_valid_pixels) ** 2)
        )
        pooled_std = round(math.sqrt(variance), 5)

    consolidated_summary: dict[str, Any] = {
        "collection_id": collection_id,
        "granule_ids": all_granule_ids,
        "variable": expected_var,
        "units": expected_units,
        "crs": expected_crs,
        "spatial_resolution": expected_res,
        "temporal_coverage": f"{time_start[:10]} to {time_end[:10]}",
        "aggregation_method": "valid_pixel_weighted_temporal_aggregation",
        "batch_count": len(batch_records),
        "missing_observation_batches": missing_batches,
        "valid_pixel_count": total_valid_pixels,
        "missing_pixel_count": total_missing_pixels,
        "mean": pooled_mean,
        "min": round(min(mins), 5) if mins else None,
        "max": round(max(maxs), 5) if maxs else None,
        "std": pooled_std,
        "qa_variable": first_summary.get("qa_variable"),
        "qa_retained_pct": (
            round(
                (total_valid_pixels / (total_valid_pixels + total_missing_pixels)) * 100.0,
                2,
            )
            if (total_valid_pixels + total_missing_pixels) > 0
            else first_summary.get("qa_retained_pct")
        ),
        "series": series,
        "limitations": [
            "Aggregated using valid-pixel weighting across QA-filtered batch summaries "
            "(never unweighted mean of means).",
            f"Batches missing valid observations: {missing_batches} of {len(batch_records)}.",
        ],
    }

    summary_path = out_dir / "consolidated_summary.json"
    summary_path.write_text(json.dumps(consolidated_summary, indent=2), encoding="utf-8")

    manifest_path = out_dir / "manifest.json"
    prov_path = out_dir / "provenance.json"
    report_path = out_dir / "report.json"

    checksums = {"consolidated_summary": compute_sha256(summary_path), **batch_checksums}
    manifest = Manifest(
        job_id=job_id,
        user_id=user_id,
        collection_id=collection_id,
        granule_ids=all_granule_ids,
        tool_versions={"batch_consolidator": "0.1.0"},
        parameters={
            "bbox": bbox.model_dump(),
            "temporal_coverage": f"{time_start[:10]} to {time_end[:10]}",
            "aggregation_method": "valid_pixel_weighted_temporal_aggregation",
            "batch_count": len(batch_records),
        },
        checksums=checksums,
    )
    write_manifest(manifest_path, manifest)

    outputs_meta = [
        {
            "format": "json",
            "filename": summary_path.name,
            "bytes": summary_path.stat().st_size,
            "sha256": checksums["consolidated_summary"],
        }
    ]
    build_provenance(
        manifest_ref="manifest.json",
        collection_id=collection_id,
        granule_ids=all_granule_ids,
        steps=[
            {
                "tool": "batch_consolidator",
                "version": "0.1.0",
                "aggregation_method": "valid_pixel_weighted_temporal_aggregation",
                "batch_ids": [b["batch_id"] for b in batch_records],
                "at": datetime.now(UTC).isoformat(),
            }
        ],
        outputs=outputs_meta,
        out_path=prov_path,
    )
    build_report(
        job_id=job_id,
        status="succeeded",
        coverage={
            "bbox": bbox.model_dump(),
            "temporal_coverage": f"{time_start[:10]} to {time_end[:10]}",
            "summary": consolidated_summary,
            "batch_count": len(batch_records),
        },
        decisions=[
            f"Executed {len(batch_records)} bounded sequential batches and validated each "
            "before consolidation.",
            "Used valid-pixel-weighted temporal aggregation with preserved units, CRS, "
            "and QA masking.",
        ],
        execution_path="earthaccess_local",
        storage_backend=object_store.backend_name,
        out_path=report_path,
    )

    artifacts_to_upload = {
        "consolidated_summary": summary_path,
        "manifest": manifest_path,
        "provenance": prov_path,
        "report": report_path,
    }
    uploaded: dict[str, dict[str, Any]] = {}
    for label, path in artifacts_to_upload.items():
        raw_bytes = path.read_bytes()
        rel_path = f"out/{path.name}"
        key, sha, deduped_upload = _put_idempotent(
            object_store, user_id, job_id, rel_path, raw_bytes
        )
        uploaded[label] = {
            "label": label,
            "filename": path.name,
            "key": key,
            "rel_path": rel_path,
            "bytes": len(raw_bytes),
            "sha256": sha,
            "verified": True,
            "deduped_upload": deduped_upload,
        }

    store.index_manifest(
        job_id,
        user_id,
        uploaded["manifest"]["key"],
        uploaded["manifest"]["sha256"],
    )
    return {
        "summary": consolidated_summary,
        "validation": {"all_passed": total_valid_pixels > 0, "batch_count": len(batch_records)},
        "uploaded": uploaded,
    }
