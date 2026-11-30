"""Comprehensive tests for scientific NDVI summary and per-pixel CSV exports."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pytest
import rasterio
import xarray as xr
from rasterio.transform import from_bounds

from services.agent.context import StateStore
from services.agent.schemas import JobState
from services.discovery.models import BBox, Granule
from services.processing.base import PluginContext, ScientificInput
from services.processing.csv_exports import (
    PIXEL_CSV_COLUMNS,
    REQUIRED_SUMMARY_METRICS,
    SUMMARY_CSV_COLUMNS,
    build_ndvi_csv_stem,
    export_ndvi_csvs_from_processed_artifacts,
    export_ndvi_pixels_csv,
    export_ndvi_summary_csv,
    validate_ndvi_csv_exports,
)
from services.processing.scientific_runner import (
    SINUSOIDAL_PROJ4,
    run_bounded_scientific_workflow,
)
from services.processing.vegetation_ndvi import VegetationNDVIPlugin
from services.storage.local import LocalHMACStore


def test_summary_csv_headers_utf8_escaping_and_metadata(tmp_path: Path) -> None:
    out_csv = tmp_path / f"{build_ndvi_csv_stem('abc123')}_summary.csv"
    assert out_csv.name == "vegetation_ndvi_job-abc123_summary.csv"

    summary = {
        "collection_id": "C2631828309-LPCLOUD",
        "granule_ids": ["G3237562296-LPCLOUD"],
        "variable": "NDVI",
        "units": "dimensionless",
        "crs": "EPSG:4326",
        "spatial_resolution": '1 km, "Sinusoidal"',
        "temporal_coverage": "2024-08",
        "scale_factor": 0.0001,
        "add_offset": 0.0,
        "valid_pixel_count": 371,
        "missing_pixel_count": 1029,
        "total_pixel_count": 1400,
        "mean": 0.72998,
        "min": 0.3835,
        "max": 0.901,
        "std": 0.11675,
    }
    export_ndvi_summary_csv(summary, out_csv, qa_status_source="source_qa_band")

    raw_bytes = out_csv.read_bytes()
    text = raw_bytes.decode("utf-8")
    assert "VNP13A3" in text

    with out_csv.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        assert list(reader.fieldnames or []) == SUMMARY_CSV_COLUMNS
        by_metric = {row["metric"]: row for row in reader}

    for key in REQUIRED_SUMMARY_METRICS:
        assert key in by_metric
    assert by_metric["ndvi_min"]["value"] == "0.3835"
    assert by_metric["ndvi_max"]["value"] == "0.901"
    assert by_metric["ndvi_mean"]["value"] == "0.72998"
    assert by_metric["ndvi_std"]["value"] == "0.11675"
    assert by_metric["valid_pixels"]["value"] == "371"
    assert by_metric["missing_pixels"]["value"] == "1029"
    assert by_metric["total_pixels"]["value"] == "1400"
    assert by_metric["valid_pixel_percentage"]["value"] == "26.50"
    assert by_metric["requested_start_date"]["value"] == "2024-08-01"
    assert by_metric["requested_end_date"]["value"] == "2024-08-31"
    assert by_metric["temporal_coverage_type"]["value"] == "monthly_composite"
    assert by_metric["dataset_short_name"]["value"] == "VNP13A3"
    assert by_metric["spatial_resolution"]["value"] == '1 km, "Sinusoidal"'


def test_pixels_csv_coordinate_reprojection_qa_and_determinism(tmp_path: Path) -> None:
    # 2x3 projected grid in Sinusoidal meters covering central Oaxaca
    left, bottom, right, top = -10350000.0, 1875000.0, -10320000.0, 1895000.0
    transform = from_bounds(left, bottom, right, top, 3, 2)
    raw = np.array([[5000, -15000, 7500], [6000, 8000, 9000]], dtype="int16")
    qa = np.array([[0, 0, 2], [1, 3, 0]], dtype="int16")
    scaled = np.where((raw != -15000) & np.isin(qa, [0, 1]), raw * 0.0001 + 0.02, np.nan)

    p1 = tmp_path / "p1.csv"
    p2 = tmp_path / "p2.csv"
    meta1 = export_ndvi_pixels_csv(
        scaled,
        p1,
        crs=SINUSOIDAL_PROJ4,
        transform=transform,
        qa_arr=qa,
        valid_qa_values=[0, 1],
        raw_arr=raw,
        fill_value=-15000.0,
    )
    export_ndvi_pixels_csv(
        scaled,
        p2,
        crs=SINUSOIDAL_PROJ4,
        transform=transform,
        qa_arr=qa,
        valid_qa_values=[0, 1],
        raw_arr=raw,
        fill_value=-15000.0,
    )
    assert p1.read_bytes() == p2.read_bytes()
    assert meta1["rows_written"] == 6
    assert meta1["valid_pixels"] == 3
    assert meta1["missing_pixels"] == 3

    with p1.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        assert list(reader.fieldnames or []) == PIXEL_CSV_COLUMNS
        rows = list(reader)

    assert len(rows) == 6
    # Valid pixel (0,0): 5000 * 0.0001 + 0.02 = 0.520000
    assert rows[0]["ndvi"] == "0.520000"
    assert rows[0]["qa_status"] == "valid"
    # Reprojected from Sinusoidal to WGS84 lon/lat
    assert -100.0 < float(rows[0]["longitude"]) < -95.0
    assert 15.0 < float(rows[0]["latitude"]) < 19.0
    # Missing cells are empty fields, never "0", with accurate fill vs qa_masked status
    assert rows[1]["ndvi"] == ""
    assert rows[1]["qa_status"] == "fill_nodata"
    assert rows[2]["ndvi"] == ""
    assert rows[2]["qa_status"] == "qa_masked"
    assert rows[4]["ndvi"] == ""
    assert rows[4]["qa_status"] == "qa_masked"


def test_pixels_csv_missing_qa_uses_defensible_valid_nodata_only(tmp_path: Path) -> None:
    ndvi = np.array([[0.4, np.nan], [0.6, 0.8]], dtype="float64")
    transform = from_bounds(-96.95, 16.85, -96.55, 17.20, 2, 2)
    tif_path = tmp_path / "test.tif"
    with rasterio.open(
        tif_path,
        "w",
        driver="GTiff",
        height=2,
        width=2,
        count=1,
        dtype="float64",
        crs="EPSG:4326",
        transform=transform,
    ) as dst:
        dst.write(ndvi, 1)

    summary = {
        "collection_id": "C2631828309-LPCLOUD",
        "granule_ids": ["G-NOQA"],
        "variable": "NDVI",
        "units": "dimensionless",
        "crs": "EPSG:4326",
        "spatial_resolution": "1 km",
        "temporal_coverage": "2024-08",
        "scale_factor": 0.0001,
        "add_offset": 0.0,
        "valid_pixel_count": 3,
        "missing_pixel_count": 1,
        "total_pixel_count": 4,
        "min": 0.4,
        "max": 0.8,
        "mean": 0.6,
        "std": round(float(np.std([0.4, 0.6, 0.8])), 5),
    }
    exported = export_ndvi_csvs_from_processed_artifacts(
        geotiff_path=tif_path,
        netcdf_path=None,
        summary=summary,
        job_id="job-noqa1",
        output_dir=tmp_path,
    )
    with exported["pixels_csv"].open("r", encoding="utf-8", newline="") as fh:
        statuses = [r["qa_status"] for r in csv.DictReader(fh)]
    assert statuses == ["valid", "nodata", "valid", "valid"]

    val = validate_ndvi_csv_exports(
        summary_csv_path=exported["summary_csv"],
        pixels_csv_path=exported["pixels_csv"],
        expected_summary=summary,
        geotiff_path=tif_path,
    )
    assert val["csv_all_passed"] is True


def test_csv_exports_reject_empty_oversized_and_bad_shapes(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        export_ndvi_summary_csv({}, tmp_path / "empty.csv")

    with pytest.raises(ValueError):
        export_ndvi_pixels_csv(
            np.empty((0, 4), dtype="float64"),
            tmp_path / "empty_pix.csv",
            lats=np.array([]),
            lons=np.array([1.0, 2.0, 3.0, 4.0]),
        )

    # Reject grids exceeding memory/safety cap without generating giant outputs
    with pytest.raises(ValueError, match="safety limit"):
        export_ndvi_pixels_csv(
            np.zeros((10, 10), dtype="float64"),
            tmp_path / "cap.csv",
            transform=from_bounds(-97, 16, -96, 17, 10, 10),
            max_pixels=50,
        )


def test_streaming_large_grid_export_and_consistency(tmp_path: Path) -> None:
    # 120 x 150 = 18,000 rows streamed cleanly
    h, w = 120, 150
    grid = np.linspace(0.1, 0.8, h * w, dtype="float64").reshape(h, w)
    grid[::3, ::4] = np.nan
    transform = from_bounds(-96.95, 16.85, -96.55, 17.20, w, h)
    p = tmp_path / "large.csv"
    res = export_ndvi_pixels_csv(grid, p, crs="EPSG:4326", transform=transform)
    assert res["rows_written"] == 18000
    assert res["valid_pixels"] + res["missing_pixels"] == 18000


def test_workflow_emits_all_eight_artifacts_and_validates_csvs(tmp_path: Path) -> None:
    lats = np.linspace(17.15, 16.90, 6)
    lons = np.linspace(-96.90, -96.60, 7)
    raw = np.full((6, 7), 6500, dtype="int16")
    raw[0, 0] = -15000
    raw[1, 1] = 8000
    qa = np.zeros((6, 7), dtype="int16")
    qa[2, 2] = 3
    ds = xr.Dataset(
        {"NDVI": (("lat", "lon"), raw), "VI_QA": (("lat", "lon"), qa)},
        coords={"lat": lats, "lon": lons},
        attrs={"crs": "EPSG:4326"},
    )
    ds["NDVI"].attrs.update({"scale_factor": 0.0001, "add_offset": 0.0, "_FillValue": -15000})
    nc_in = tmp_path / "input.nc"
    ds.to_netcdf(nc_in)

    store = StateStore(db_path=tmp_path / "wf.db", kek="wf-test-kek")
    obj_store = LocalHMACStore(root_dir=tmp_path / "runs", hmac_key="wf-test-kek")
    res = run_bounded_scientific_workflow(
        store=store,
        object_store=obj_store,
        user_id="alice",
        job_id="job-csvwf1",
        collection_id="C2631828309-LPCLOUD",
        granule=Granule(
            concept_id="G3237562296-LPCLOUD",
            collection_concept_id="C2631828309-LPCLOUD",
            title="VNP13A3 test",
        ),
        bbox=BBox(west=-96.95, south=16.85, east=-96.55, north=17.20),
        work_dir=tmp_path / "work",
        temporal_coverage="2024-08",
        local_input_path=nc_in,
        output_formats=["netcdf", "json"],
    )

    uploaded = res["uploaded"]
    assert set(uploaded.keys()) == {
        "netcdf",
        "geotiff",
        "json",
        "summary_csv",
        "pixels_csv",
        "manifest",
        "provenance",
        "report",
    }
    assert uploaded["summary_csv"]["filename"] == "vegetation_ndvi_job-csvwf1_summary.csv"
    assert uploaded["pixels_csv"]["filename"] == "vegetation_ndvi_job-csvwf1_pixels.csv"
    assert res["validation"]["summary_csv_valid"] is True
    assert res["validation"]["pixels_csv_valid"] is True
    assert res["validation"]["csv_all_passed"] is True

    manifest = json.loads(obj_store.get("alice", "job-csvwf1", "out/manifest.json").decode("utf-8"))
    assert "summary_csv" in manifest["checksums"]
    assert "pixels_csv" in manifest["checksums"]


def test_append_task_artifacts_preserves_original_records_and_state(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "append.db", kek="append-kek")
    task, _ = store.create_task("alice", {}, "idem-1", job_id="job-hist1")
    orig_art = {
        "label": "netcdf",
        "filename": "vegetation_ndvi_job-hist1.nc",
        "rel_path": "out/vegetation_ndvi_job-hist1.nc",
        "bytes": 100,
        "sha256": "origsha",
        "verified": True,
    }
    store.append_task_stage(
        "alice",
        "job-hist1",
        stage="finalized",
        state=JobState.SUCCEEDED,
        message="Done",
        artifacts=[orig_art],
        validation_status="passed",
        completed_at="2026-11-29T23:40:36+00:00",
    )

    updated = store.append_task_artifacts(
        "alice",
        "job-hist1",
        [
            {"label": "netcdf", "sha256": "MUST_NOT_OVERWRITE"},
            {
                "label": "summary_csv",
                "filename": "vegetation_ndvi_job-hist1_summary.csv",
                "rel_path": "out/vegetation_ndvi_job-hist1_summary.csv",
                "bytes": 900,
                "sha256": "sumsha",
                "verified": True,
            },
        ],
    )
    assert updated is not None
    assert updated["state"] == "succeeded"
    assert updated["completed_at"] == "2026-11-29T23:40:36+00:00"
    assert len(updated["artifacts"]) == 2
    assert updated["artifacts"][0]["sha256"] == "origsha"
    assert updated["artifacts"][1]["label"] == "summary_csv"
    assert task["job_id"] == "job-hist1"


def test_unsupported_plugin_refuses_csv_export(tmp_path: Path) -> None:
    plugin = VegetationNDVIPlugin()
    with pytest.raises(Exception):
        plugin.run(
            [
                ScientificInput(
                    collection_id="C-UNSUPPORTED",
                    variables=["NDVI"],
                    qa_variable="VI_QA",
                )
            ],
            {},
            PluginContext(job_id="bad", user_id="u", output_dir=tmp_path),
        )
