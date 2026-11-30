"""Modular scientific processing plugin contract, compatibility checks, and exporters."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import xarray as xr
from pydantic import BaseModel, Field

from services.discovery.models import (
    ErrorAudience,
    ErrorNature,
    ErrorRetryability,
    TerraAgentError,
)


class ProcessingError(TerraAgentError):
    """Base error for scientific processing validation and execution."""


class UnsupportedInput(ProcessingError):
    def __init__(self, reason: str) -> None:
        super().__init__(
            f"Unsupported input: {reason}",
            code="unsupported_input",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
            audience=ErrorAudience.USER_ACTIONABLE,
        )


class IncompatibleUnits(ProcessingError):
    def __init__(self, reason: str) -> None:
        super().__init__(
            f"Incompatible units or resolution: {reason}",
            code="incompatible_units",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
            audience=ErrorAudience.USER_ACTIONABLE,
        )


class MissingQualityFlags(ProcessingError):
    def __init__(self, reason: str) -> None:
        super().__init__(
            f"Missing required QA flags: {reason}",
            code="missing_quality_flags",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
            audience=ErrorAudience.USER_ACTIONABLE,
        )


class PluginManifest(BaseModel):
    """Declared plugin capabilities and scientific input/output contract."""

    id: str
    version: str
    collections: list[str]
    variables: list[str]
    inputs: list[str]
    outputs: list[str]
    requires_qa: bool = True
    description: str = ""


class ScientificInput(BaseModel):
    """Metadata + path for an allowlisted scientific input dataset."""

    collection_id: str
    granule_ids: list[str] = Field(default_factory=list)
    file_path: Path | None = None
    variables: list[str] = Field(default_factory=list)
    units: dict[str, str] = Field(default_factory=dict)
    scale_factor: float = 1.0
    add_offset: float = 0.0
    fill_value: float | None = None
    qa_variable: str | None = None
    crs: str = "EPSG:4326"
    spatial_resolution: str = ""
    temporal_coverage: str = ""
    dataset: Any | None = None  # Optional preloaded xarray.Dataset for in-memory tests

    model_config = {"arbitrary_types_allowed": True}


class PluginContext(BaseModel):
    job_id: str
    user_id: str
    output_dir: Path
    output_formats: list[str] = Field(default_factory=lambda: ["netcdf", "json"])
    preserve_originals: bool = True

    model_config = {"arbitrary_types_allowed": True}


class PluginOutputs(BaseModel):
    files: dict[str, Path]
    report_fragment: dict[str, Any]
    provenance_steps: list[dict[str, Any]] = Field(default_factory=list)

    model_config = {"arbitrary_types_allowed": True}


def check_compatibility(inputs: list[ScientificInput]) -> None:
    """Block incompatible units, CRS, or spatial resolutions BEFORE confirmation or merging."""
    if len(inputs) <= 1:
        return
    ref = inputs[0]
    for item in inputs[1:]:
        if item.crs != ref.crs:
            raise IncompatibleUnits(f"CRS mismatch: {ref.crs} vs {item.crs}")
        if (
            ref.spatial_resolution
            and item.spatial_resolution
            and item.spatial_resolution != ref.spatial_resolution
        ):
            raise IncompatibleUnits(
                f"Spatial resolution mismatch: {ref.spatial_resolution} vs "
                f"{item.spatial_resolution}. Explicit regridding is required before combining."
            )
        for var, unit in item.units.items():
            if var in ref.units and ref.units[var] != unit:
                raise IncompatibleUnits(
                    f"Unit mismatch for variable '{var}': {ref.units[var]} vs {unit}"
                )


def load_allowlisted_dataset(path: Path) -> xr.Dataset:
    """Load NetCDF/HDF/Zarr/GeoTIFF using allowlisted scientific loaders only (never pickle)."""
    suffix = path.suffix.lower()
    if suffix in (".nc", ".nc4", ".hdf", ".h5", ".he5"):
        return xr.open_dataset(path)
    if suffix == ".zarr" or path.is_dir():
        return xr.open_zarr(path)
    if suffix in (".tif", ".tiff"):
        import rioxarray  # noqa: F401

        da = xr.open_dataarray(path, engine="rasterio")
        return da.to_dataset(name="band_data")
    raise UnsupportedInput(
        f"File format '{suffix}' is not on the allowlisted scientific loader list"
    )


def export_dataset_outputs(
    ds: xr.Dataset,
    summary_stats: dict[str, Any],
    output_dir: Path,
    stem: str,
    formats: list[str],
    *,
    geojson_feature: dict[str, Any] | None = None,
    qa_arr: np.ndarray | None = None,
    raw_arr: np.ndarray | None = None,
    valid_qa_values: list[int] | None = None,
    fill_value: float | None = None,
    raster_transform: Any | None = None,
) -> dict[str, Path]:
    """Export raster arrays to NetCDF/Zarr/GeoTIFF and summaries to JSON/CSV/GeoJSON."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    norm_formats = {f.lower().strip() for f in formats}

    if "netcdf" in norm_formats or "nc" in norm_formats:
        nc_path = output_dir / f"{stem}.nc"
        ds.to_netcdf(nc_path)
        written["netcdf"] = nc_path

    if "zarr" in norm_formats:
        zarr_path = output_dir / f"{stem}.zarr"
        ds.to_zarr(zarr_path, mode="w")
        written["zarr"] = zarr_path

    if "geotiff" in norm_formats or "tif" in norm_formats or "tiff" in norm_formats:
        import rioxarray  # noqa: F401

        first_var = next(iter(ds.data_vars))
        da = ds[first_var]
        if "time" in da.dims:
            da = da.isel(time=0)
        if "lat" in da.dims and "lon" in da.dims:
            da = da.rio.set_spatial_dims(x_dim="lon", y_dim="lat")
        elif "latitude" in da.dims and "longitude" in da.dims:
            da = da.rio.set_spatial_dims(x_dim="longitude", y_dim="latitude")
        if not da.rio.crs:
            da = da.rio.write_crs(str(ds.attrs.get("crs", "EPSG:4326")))
        tif_path = output_dir / f"{stem}.tif"
        da.rio.to_raster(tif_path)
        written["geotiff"] = tif_path

    if "json" in norm_formats:
        json_path = output_dir / f"{stem}_summary.json"
        json_path.write_text(json.dumps(summary_stats, indent=2, default=str), encoding="utf-8")
        written["json"] = json_path

    if "csv" in norm_formats or "summary_csv" in norm_formats:
        # Never force raw multidimensional arrays into CSV; export only explicit 1D/summary tables
        if not summary_stats:
            raise UnsupportedInput(
                "Multidimensional raster data cannot be forced into CSV without tabular summary"
            )
        from services.processing.csv_exports import export_ndvi_summary_csv

        csv_path = output_dir / f"{stem}_summary.csv"
        if "valid_pixel_count" in summary_stats and "collection_id" in summary_stats:
            export_ndvi_summary_csv(summary_stats, csv_path)
        else:
            flat_row = {
                k: (json.dumps(v) if isinstance(v, (dict, list)) else v)
                for k, v in summary_stats.items()
            }
            pd.DataFrame([flat_row]).to_csv(csv_path, index=False)
        if "csv" in norm_formats:
            written["csv"] = csv_path
        if "summary_csv" in norm_formats:
            written["summary_csv"] = csv_path

    if "pixels_csv" in norm_formats:
        from services.processing.csv_exports import export_ndvi_pixels_csv

        first_var = str(summary_stats.get("variable") or next(iter(ds.data_vars)))
        da = ds[first_var]
        if "time" in da.dims:
            da = da.isel(time=0)
        ndvi_2d = np.asarray(da.values, dtype="float64")
        crs_str = str(summary_stats.get("crs") or ds.attrs.get("crs") or "EPSG:4326")
        lats = (
            np.asarray(ds.coords["lat"].values, dtype="float64")
            if "lat" in ds.coords
            else (
                np.asarray(ds.coords["latitude"].values, dtype="float64")
                if "latitude" in ds.coords
                else None
            )
        )
        lons = (
            np.asarray(ds.coords["lon"].values, dtype="float64")
            if "lon" in ds.coords
            else (
                np.asarray(ds.coords["longitude"].values, dtype="float64")
                if "longitude" in ds.coords
                else None
            )
        )
        t_mat = raster_transform
        if t_mat is None and "geotiff" in written and written["geotiff"].is_file():
            import rasterio

            with rasterio.open(written["geotiff"]) as src:
                t_mat = src.transform
                if src.crs:
                    crs_str = src.crs.to_string()
        pixels_csv_path = output_dir / f"{stem}_pixels.csv"
        export_ndvi_pixels_csv(
            ndvi_2d,
            pixels_csv_path,
            crs=crs_str,
            transform=t_mat,
            lats=lats,
            lons=lons,
            qa_arr=qa_arr,
            valid_qa_values=valid_qa_values,
            raw_arr=raw_arr,
            fill_value=fill_value,
        )
        written["pixels_csv"] = pixels_csv_path

    if "geojson" in norm_formats:
        gj_path = output_dir / f"{stem}.geojson"
        feature = geojson_feature or {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": summary_stats,
                    "geometry": None,
                }
            ],
        }
        gj_path.write_text(json.dumps(feature, indent=2, default=str), encoding="utf-8")
        written["geojson"] = gj_path

    return written


def apply_scale_offset_fill(
    arr: np.ndarray,
    *,
    scale_factor: float = 1.0,
    add_offset: float = 0.0,
    fill_value: float | None = None,
) -> np.ndarray:
    """Apply CF-convention scale/offset while masking fill values to NaN."""
    data = arr.astype("float64", copy=True)
    if fill_value is not None:
        data[data == fill_value] = np.nan
    return (data * scale_factor) + add_offset


class ProcessingPlugin(ABC):
    """Abstract base class for TerraAgent scientific processing plugins."""

    manifest: PluginManifest

    @abstractmethod
    def validate(self, inputs: list[ScientificInput]) -> None:
        """Validate compatibility, collection/variable support, and QA presence."""

    @abstractmethod
    def run(
        self,
        inputs: list[ScientificInput],
        params: dict[str, Any],
        ctx: PluginContext,
    ) -> PluginOutputs:
        """Execute validated processing and emit files + metadata/provenance."""
