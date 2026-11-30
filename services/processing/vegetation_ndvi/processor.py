"""vegetation_ndvi v0.1 scientific processor with strict validation and metadata preservation."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import xarray as xr

from services.processing.base import (
    IncompatibleUnits,
    MissingQualityFlags,
    PluginContext,
    PluginManifest,
    PluginOutputs,
    ProcessingPlugin,
    ScientificInput,
    UnsupportedInput,
    apply_scale_offset_fill,
    check_compatibility,
    export_dataset_outputs,
    load_allowlisted_dataset,
)

_MANIFEST_PATH = Path(__file__).resolve().parent / "manifest.json"


class VegetationNDVIPlugin(ProcessingPlugin):
    """Computes QA-filtered vegetation index statistics and gridded outputs."""

    def __init__(self) -> None:
        raw = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))
        self.manifest = PluginManifest.model_validate(raw)

    def validate(self, inputs: list[ScientificInput]) -> None:
        if not inputs:
            raise UnsupportedInput("At least one input dataset is required")

        check_compatibility(inputs)

        for item in inputs:
            if item.collection_id not in self.manifest.collections:
                raise UnsupportedInput(
                    f"Collection '{item.collection_id}' is not supported by "
                    f"vegetation_ndvi v{self.manifest.version}. "
                    f"Supported: {self.manifest.collections}"
                )
            has_vi_var = any(
                v.upper() in ("NDVI", "EVI", "VI") or "NDVI" in v.upper() or "EVI" in v.upper()
                for v in item.variables
            )
            if not has_vi_var:
                raise UnsupportedInput(
                    f"Input variables {item.variables} do not include NDVI/EVI vegetation layers."
                )
            for v in item.variables:
                unit = item.units.get(v, "dimensionless").lower()
                if unit not in ("dimensionless", "1", "index", "ndvi", "evi", ""):
                    raise IncompatibleUnits(
                        f"Vegetation index variable '{v}' has incompatible unit '{unit}' "
                        "(expected dimensionless index)"
                    )
            if self.manifest.requires_qa and not item.qa_variable:
                raise MissingQualityFlags(
                    f"Input from {item.collection_id} lacks a QA flag variable ('qa_variable')."
                )

    def run(
        self,
        inputs: list[ScientificInput],
        params: dict[str, Any],
        ctx: PluginContext,
    ) -> PluginOutputs:
        self.validate(inputs)
        item = inputs[0]

        ds = item.dataset
        if ds is None and item.file_path is not None:
            ds = load_allowlisted_dataset(item.file_path)
        if ds is None:
            raise UnsupportedInput("No xarray Dataset or readable file_path supplied")

        vi_name = next(
            (v for v in item.variables if "NDVI" in v.upper() or "EVI" in v.upper()),
            item.variables[0],
        )
        if vi_name not in ds:
            raise UnsupportedInput(f"Variable '{vi_name}' missing from dataset")
        if item.qa_variable and item.qa_variable not in ds:
            raise MissingQualityFlags(
                f"Declared QA variable '{item.qa_variable}' missing from dataset"
            )

        raw_vi = ds[vi_name].values
        scaled_vi = apply_scale_offset_fill(
            raw_vi,
            scale_factor=item.scale_factor,
            add_offset=item.add_offset,
            fill_value=item.fill_value,
        )

        # Mask poor-quality pixels (QA != 0 treated as masked when QA provided; configurable)
        valid_qa_values = params.get("valid_qa_values", [0])
        qa_arr: np.ndarray | None = None
        if item.qa_variable:
            qa_arr = ds[item.qa_variable].values
            qa_mask = np.isin(qa_arr, valid_qa_values)
            filtered_vi = np.where(qa_mask, scaled_vi, np.nan)
            qa_retained_pct = round(float(np.mean(qa_mask) * 100.0), 2)
        else:
            filtered_vi = scaled_vi
            qa_retained_pct = 100.0

        valid_vals = filtered_vi[~np.isnan(filtered_vi)]
        total_pixels = int(filtered_vi.size)
        valid_count = int(valid_vals.size)
        missing_count = max(0, total_pixels - valid_count)
        mean_val = round(float(np.mean(valid_vals)), 5) if valid_count else None
        min_val = round(float(np.min(valid_vals)), 5) if valid_count else None
        max_val = round(float(np.max(valid_vals)), 5) if valid_count else None
        std_val = round(float(np.std(valid_vals)), 5) if valid_count else None
        valid_sum = round(float(np.sum(valid_vals)), 8) if valid_count else 0.0
        valid_sum_sq = round(float(np.sum(np.square(valid_vals))), 8) if valid_count else 0.0

        out_da = xr.DataArray(
            filtered_vi,
            dims=ds[vi_name].dims,
            coords=ds[vi_name].coords,
            name=vi_name,
            attrs={
                "units": item.units.get(vi_name, "dimensionless"),
                "source_collection": item.collection_id,
                "source_granules": ",".join(item.granule_ids),
                "scale_factor_applied": item.scale_factor,
                "add_offset_applied": item.add_offset,
                "original_fill_value": str(item.fill_value),
                "qa_variable": str(item.qa_variable),
                "valid_qa_values": str(valid_qa_values),
                "crs": item.crs,
            },
        )
        out_ds = out_da.to_dataset()
        out_ds.attrs.update(
            {
                "title": f"TerraAgent {vi_name} derived product",
                "crs": item.crs,
                "spatial_resolution": item.spatial_resolution,
                "temporal_coverage": item.temporal_coverage,
                "plugin": f"{self.manifest.id}@{self.manifest.version}",
            }
        )

        summary = {
            "plugin_id": self.manifest.id,
            "plugin_version": self.manifest.version,
            "collection_id": item.collection_id,
            "granule_ids": item.granule_ids,
            "variable": vi_name,
            "units": item.units.get(vi_name, "dimensionless"),
            "crs": item.crs,
            "spatial_resolution": item.spatial_resolution,
            "temporal_coverage": item.temporal_coverage,
            "scale_factor": item.scale_factor,
            "add_offset": item.add_offset,
            "fill_value": item.fill_value,
            "qa_variable": item.qa_variable,
            "qa_retained_pct": qa_retained_pct,
            "total_pixel_count": total_pixels,
            "valid_pixel_count": valid_count,
            "missing_pixel_count": missing_count,
            "valid_sum": valid_sum,
            "valid_sum_sq": valid_sum_sq,
            "mean": mean_val,
            "min": min_val,
            "max": max_val,
            "std": std_val,
            "limitations": [
                "QA mask excludes pixels outside valid_qa_values.",
                "Derived statistics are valid only over non-masked pixels in the requested window.",
            ],
        }

        files = export_dataset_outputs(
            out_ds,
            summary,
            ctx.output_dir,
            stem=f"{self.manifest.id}_{ctx.job_id}",
            formats=ctx.output_formats,
            qa_arr=qa_arr,
            raw_arr=raw_vi,
            valid_qa_values=[int(x) for x in valid_qa_values],
            fill_value=item.fill_value,
        )

        return PluginOutputs(
            files=files,
            report_fragment=summary,
            provenance_steps=[
                {
                    "tool": self.manifest.id,
                    "version": self.manifest.version,
                    "params": {"valid_qa_values": valid_qa_values, **params},
                    "at": datetime.now(UTC).isoformat(),
                }
            ],
        )
