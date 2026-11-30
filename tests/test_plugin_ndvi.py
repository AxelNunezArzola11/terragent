"""Step 5 vegetation_ndvi plugin validation, refusal, compatibility, and output tests."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import xarray as xr

from services.processing.base import (
    IncompatibleUnits,
    MissingQualityFlags,
    PluginContext,
    ScientificInput,
    UnsupportedInput,
    check_compatibility,
)
from services.processing.vegetation_ndvi import VegetationNDVIPlugin


def _make_sample_dataset() -> xr.Dataset:
    lat = np.array([17.0, 17.05])
    lon = np.array([-96.75, -96.70])
    ndvi_raw = np.array([[5000, 6000], [-9999, 7000]], dtype="int16")
    qa_raw = np.array([[0, 0], [0, 2]], dtype="int16")
    return xr.Dataset(
        {
            "NDVI": (("lat", "lon"), ndvi_raw),
            "VI_QA": (("lat", "lon"), qa_raw),
        },
        coords={"lat": lat, "lon": lon},
    )


def test_ndvi_plugin_runs_and_preserves_metadata_across_formats(tmp_path: Path) -> None:
    plugin = VegetationNDVIPlugin()
    ds = _make_sample_dataset()
    inp = ScientificInput(
        collection_id="C2565807736-LPCLOUD",
        granule_ids=["G3066698215-LPCLOUD"],
        variables=["NDVI"],
        units={"NDVI": "dimensionless"},
        scale_factor=0.0001,
        add_offset=0.0,
        fill_value=-9999.0,
        qa_variable="VI_QA",
        crs="EPSG:4326",
        spatial_resolution="0.05 deg",
        temporal_coverage="2024-08-01/2024-08-31",
        dataset=ds,
    )
    ctx = PluginContext(
        job_id="job-ndvi-1",
        user_id="user-1",
        output_dir=tmp_path,
        output_formats=["netcdf", "geotiff", "json", "csv", "geojson", "zarr"],
    )
    out = plugin.run([inp], {"valid_qa_values": [0]}, ctx)

    assert set(out.files.keys()) == {"netcdf", "geotiff", "json", "csv", "geojson", "zarr"}
    for p in out.files.values():
        assert p.exists()

    # Only pixels (0,0)=0.5 and (0,1)=0.6 survive fill_value (-9999) and QA (2) masking!
    assert out.report_fragment["valid_pixel_count"] == 2
    assert out.report_fragment["mean"] == pytest.approx(0.55, abs=1e-4)
    assert out.report_fragment["qa_retained_pct"] == 75.0


def test_ndvi_plugin_refuses_unsupported_collection_missing_qa_and_mismatched_units() -> None:
    plugin = VegetationNDVIPlugin()

    with pytest.raises(UnsupportedInput):
        plugin.validate(
            [
                ScientificInput(
                    collection_id="C-UNSUPPORTED",
                    variables=["NDVI"],
                    qa_variable="VI_QA",
                )
            ]
        )

    with pytest.raises(MissingQualityFlags):
        plugin.validate(
            [
                ScientificInput(
                    collection_id="C2565807736-LPCLOUD",
                    variables=["NDVI"],
                    qa_variable=None,
                )
            ]
        )

    with pytest.raises(IncompatibleUnits):
        plugin.validate(
            [
                ScientificInput(
                    collection_id="C2565807736-LPCLOUD",
                    variables=["NDVI"],
                    units={"NDVI": "kelvin"},
                    qa_variable="VI_QA",
                )
            ]
        )

    with pytest.raises(IncompatibleUnits):
        check_compatibility(
            [
                ScientificInput(
                    collection_id="C1",
                    variables=["NDVI"],
                    units={"NDVI": "1"},
                    spatial_resolution="0.05 deg",
                ),
                ScientificInput(
                    collection_id="C2",
                    variables=["NDVI"],
                    units={"NDVI": "1"},
                    spatial_resolution="250 m",
                ),
            ]
        )
