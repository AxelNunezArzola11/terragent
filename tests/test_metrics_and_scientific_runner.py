"""Tests for Section 7 observability metrics, admin endpoint auth, and Phase 3 scientific runner."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
import xarray as xr
from fastapi.testclient import TestClient

from scripts.export_metrics_report import main as export_metrics_main
from services.agent.app import create_app
from services.agent.context import StateStore
from services.discovery.models import BBox, Granule
from services.processing.scientific_runner import (
    _extract_scalar_attr,
    _normalize_vi_scale,
    run_bounded_scientific_workflow,
    sinusoidal_tile_bounds,
)
from services.storage.tigris import TigrisStore
from tests.test_storage import FakeS3Client


def test_execution_metrics_status_separation_and_admin_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ADMIN_METRICS_SECRET", "top-secret-admin-key")
    db = tmp_path / "metrics.db"
    store = StateStore(db_path=db, kek="metrics-kek")

    # Planned and awaiting_confirmation must NEVER count as completed tasks
    store.record_metric(
        task_id="plan-only-1",
        user_id="alice",
        status="planned",
        provider="openrouter",
        model="liquid/lfm-3-1.7b:free",
        collection_id="C2631828309-LPCLOUD",
        inference_duration_s=0.5,
        total_tokens=40,
        observed_cost_usd=0.0,
    )
    store.record_metric(
        task_id="plan-await-2",
        user_id="alice",
        status="awaiting_confirmation",
        collection_id="C2631828309-LPCLOUD",
    )
    store.record_metric(
        task_id="job-done-1",
        user_id="alice",
        status="completed",
        collection_id="C2631828309-LPCLOUD",
        granule_ids=["G3237562296-LPCLOUD"],
        downloaded_bytes=10_000_000,
        output_bytes=250_000,
        processing_duration_s=4.2,
        storage_backend="tigris",
        observed_cost_usd=0.0,
        estimated_cost_usd=0.001,
        scientific_validation_status="passed",
    )
    store.record_metric(
        task_id="job-fail-1",
        user_id="bob",
        status="failed",
        error_category="TimeoutError",
        processing_duration_s=2.0,
    )

    summary = store.summarize_metrics()
    assert summary["total_records"] == 4
    assert summary["plans_only_count"] == 2
    assert summary["completed_scientific_tasks"] == 1
    assert summary["terminal_tasks_count"] == 2
    assert summary["completion_rate"] == 0.5
    assert summary["unknown_cost_records"] == 2
    # Tenant PII never stored raw in records
    rows = store.list_metrics()
    assert all(
        r["tenant_hash"] not in ("alice", "bob") and len(r["tenant_hash"]) == 16 for r in rows
    )
    store.close()

    app = create_app(db_path=db, storage_root=tmp_path / "runs")
    client = TestClient(app)
    assert client.get("/api/admin/metrics").status_code == 401
    assert client.get("/api/admin/metrics", headers={"X-Admin-Secret": "wrong"}).status_code == 401
    ok = client.get("/api/admin/metrics", headers={"X-Admin-Secret": "top-secret-admin-key"})
    assert ok.status_code == 200
    assert ok.json()["summary"]["completed_scientific_tasks"] == 1


def test_export_metrics_cli_outputs_sanitized_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "cli_metrics.db"
    st = StateStore(db_path=db, kek="cli-kek")
    st.record_metric(task_id="t-1", user_id="secret-user-name", status="completed")
    st.close()

    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "nonexistent.env"))
    rc = export_metrics_main(["--db-path", str(db), "--limit", "10"])
    assert rc == 0
    captured = capsys.readouterr().out
    parsed = json.loads(captured)
    assert parsed["summary"]["completed_scientific_tasks"] == 1
    assert "secret-user-name" not in captured


def test_bounded_scientific_workflow_mocked_netcdf_and_tigris(tmp_path: Path) -> None:
    # Build synthetic NetCDF fixture matching Central Valleys of Oaxaca bounds
    bbox = BBox(west=-96.95, south=16.85, east=-96.55, north=17.20)
    lats = np.linspace(17.15, 16.90, 10)
    lons = np.linspace(-96.90, -96.60, 12)
    ndvi_dn = np.full((10, 12), 5400, dtype="int16")
    ndvi_dn[0, 0] = -15000
    qa = np.zeros((10, 12), dtype="int16")
    qa[0, 1] = 2

    ds = xr.Dataset(
        data_vars={
            "NDVI": (
                ("lat", "lon"),
                ndvi_dn,
                {"scale_factor": 0.0001, "add_offset": 0.0, "_FillValue": -15000},
            ),
            "VI_QA": (("lat", "lon"), qa),
        },
        coords={"lat": lats, "lon": lons},
        attrs={"crs": "EPSG:4326", "temporal_coverage": "2024-08"},
    )
    in_nc = tmp_path / "VNP13A3_mock_oaxaca.nc"
    ds.to_netcdf(in_nc)

    store = StateStore(db_path=tmp_path / "sci.db", kek="sci-kek")
    obj_store = TigrisStore(bucket="terrabase", s3_client=FakeS3Client())
    granule = Granule(
        concept_id="G-MOCK-VNP13A3",
        collection_concept_id="C2631828309-LPCLOUD",
        title="Mock Oaxaca VNP13A3",
        size_mb=0.05,
    )

    res = run_bounded_scientific_workflow(
        store=store,
        object_store=obj_store,
        user_id="sci-tester",
        job_id="job-sci-mock-1",
        collection_id="C2631828309-LPCLOUD",
        granule=granule,
        bbox=bbox,
        work_dir=tmp_path / "work",
        local_input_path=in_nc,
    )

    assert res["validation"]["all_passed"] is True
    assert res["summary"]["mean"] == pytest.approx(0.54, abs=1e-4)
    assert res["uploaded"]["geotiff"]["verified"] is True
    assert res["uploaded"]["netcdf"]["verified"] is True
    assert res["uploaded"]["provenance"]["verified"] is True
    assert store.summarize_metrics()["completed_scientific_tasks"] == 1
    assert sinusoidal_tile_bounds("VNP13A3.A2024214.h08v07.002.h5")[0] < 0
    assert _extract_scalar_attr(np.array([-15000, -15000])) == -15000
    assert _extract_scalar_attr(np.array([], dtype="int16"), -15000) == -15000
    assert _normalize_vi_scale(np.array([10000.0])) == (0.0001, 10000.0)
    store.close()
    assert sys.version_info >= (3, 11)
