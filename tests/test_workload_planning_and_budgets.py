"""Regression tests for Phases C, D, G, and I: workload partitioning, budgets, and ranking."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from services.agent.app import create_app
from services.agent.planner import BatchStrategy, build_workload_plan
from services.agent.schemas import BudgetConfig
from services.data.harmony_client import HarmonyCapabilities
from services.discovery.models import Collection, Granule, GranuleVerification
from tests.auth_helpers import session_cookie_header


def test_single_batch_two_day_and_one_month_fit_under_100mb() -> None:
    col = Collection(
        concept_id="C2631828309-LPCLOUD",
        short_name="VNP13A3",
        title="VIIRS/NPP Vegetation Indices Monthly NDVI",
        temporal_resolution="Monthly",
        spatial_resolution="1 km",
    )
    ver = GranuleVerification(
        collection_concept_id=col.concept_id,
        verified_count=2,
        total_hits=2,
        estimated_total_mb=42.0,
    )
    plan = build_workload_plan(
        collection=col,
        verification=ver,
        time_start=datetime(2024, 8, 1, 0, 0, 0, tzinfo=UTC),
        time_end=datetime(2024, 8, 31, 23, 59, 59, tzinfo=UTC),
        budget=BudgetConfig(),
        adapter_supported=True,
        supports_harmony=False,
    )
    assert plan.strategy == BatchStrategy.SINGLE
    assert plan.batch_count == 1
    assert plan.executable is True
    assert plan.requires_incremental_execution is False
    assert plan.max_single_batch_mb == 42.0


def test_five_year_monthly_workload_partitions_quarterly_preserving_monthly_cadence() -> None:
    col = Collection(
        concept_id="C2631828309-LPCLOUD",
        short_name="VNP13A3",
        title="VIIRS/NPP Vegetation Indices Monthly L3 Global 1km",
        temporal_resolution="Monthly",
        spatial_resolution="1 km",
    )
    sample_granules = [
        Granule(
            concept_id=f"G-{i}",
            collection_concept_id=col.concept_id,
            title=f"Granule {i}",
            size_mb=15.0,
        )
        for i in range(20)
    ]
    ver = GranuleVerification(
        collection_concept_id=col.concept_id,
        verified_count=20,
        total_hits=60,
        estimated_total_mb=900.0,
        granules=sample_granules,
        truncated=True,
    )
    plan = build_workload_plan(
        collection=col,
        verification=ver,
        time_start=datetime(2020, 1, 1, 0, 0, 0, tzinfo=UTC),
        time_end=datetime(2024, 12, 31, 23, 59, 59, tzinfo=UTC),
        budget=BudgetConfig(),
        adapter_supported=True,
        supports_harmony=False,
    )
    # 5 years @ 15 MB/month = 900 MB; annual is 180 MB (>100 MB), quarterly is 45 MB (<=100 MB)
    assert plan.strategy == BatchStrategy.QUARTERLY
    assert plan.strategy != BatchStrategy.DAILY
    assert plan.batch_count == 20
    assert plan.total_estimated_download_mb == 900.0
    assert plan.executable is True
    assert plan.requires_incremental_execution is True
    assert all(b.within_batch_budget for b in plan.batches)
    assert all((b.estimated_download_mb or 0) <= 100.0 for b in plan.batches)
    # Exact boundary coverage preserved without truncation
    assert plan.batches[0].time_start.startswith("2020-01-01")
    assert plan.batches[-1].time_end.startswith("2024-12-31")


def test_aggregate_over_total_budget_blocks_confirmation_and_proposes_alternatives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(
        db_path=tmp_path / "agg_cap.db",
        storage_root=tmp_path / "runs",
        hmac_key="hmac-secret-key",
    )
    col = Collection(
        concept_id="C2631828309-LPCLOUD",
        short_name="VNP13A3",
        title="VIIRS Monthly Vegetation Indices NDVI",
        temporal_resolution="Monthly",
    )

    async def fake_discover(*args, **kwargs):
        return [col], "cmr_rest"

    async def fake_verify(cid: str, **kwargs):
        # 60 granules @ 25 MB each = 1500 MB (> 1000 MB max_total_download_mb)
        # Quarterly batches are 75 MB (<= 100 MB per-batch), so aggregate cap specifically triggers
        granules = [
            Granule(
                concept_id=f"G-{i}",
                collection_concept_id=cid,
                title=f"Granule {i}",
                size_mb=25.0,
            )
            for i in range(20)
        ]
        return GranuleVerification(
            collection_concept_id=cid,
            verified_count=20,
            total_hits=60,
            estimated_total_mb=1500.0,
            granules=granules,
            truncated=True,
        )

    async def fake_caps(cid: str):
        return HarmonyCapabilities(collection_id=cid, supports_subsetting=False)

    monkeypatch.setattr(app.state.toolset, "discover_collections", fake_discover)
    monkeypatch.setattr(app.state.toolset, "verify_granules", fake_verify)
    monkeypatch.setattr(app.state.toolset.harmony, "check_capabilities", fake_caps)

    client = TestClient(app)
    headers = session_cookie_header(app, "researcher-1")

    r_plan = client.post(
        "/api/plan",
        headers=headers,
        json={
            "place_name": "Oaxaca, Mexico",
            "bbox": {"west": -96.95, "south": 16.85, "east": -96.55, "north": 17.20},
            "start_date": "2020-01-01",
            "end_date": "2024-12-31",
            "scientific_intent": "NDVI vegetation",
        },
    )
    assert r_plan.status_code == 200
    card = r_plan.json()
    assert card["confirmed"] is False
    wp = card["coverage"]["workload_plan"]
    assert wp["executable"] is False
    assert wp["exceeds_total_budget"] is True
    assert wp["exceeds_batch_budget"] is False
    assert len(wp["alternatives"]) >= 2

    # Plan generation never spawns jobs
    assert client.get("/api/jobs", headers=headers).json() == []

    # Confirmation blocked with 422 preserving aggregate cap
    r_conf = client.post(
        "/api/confirm",
        headers={**headers, "X-Idempotency-Key": "over-agg-1"},
        json={"plan_id": card["plan_id"]},
    )
    assert r_conf.status_code == 422
    assert "aggregate" in r_conf.json()["detail"].lower()
    assert client.get("/api/jobs", headers=headers).json() == []


def test_five_year_within_aggregate_limit_allows_sequential_confirm_after_explicit_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dispatched: list[str] = []

    def fake_workflow(**kwargs):
        dispatched.append(kwargs["temporal_coverage"])
        return {
            "summary": {
                "collection_id": kwargs["collection_id"],
                "variable": "NDVI",
                "units": "dimensionless",
                "crs": "EPSG:4326",
                "valid_pixel_count": 100,
                "missing_pixel_count": 10,
                "valid_sum": 45.0,
                "valid_sum_sq": 21.0,
                "mean": 0.45,
                "min": 0.1,
                "max": 0.8,
                "granule_ids": [kwargs["granule"].concept_id],
            },
            "validation": {"all_passed": True},
            "uploaded": {
                "netcdf": {
                    "label": "netcdf",
                    "filename": "ndvi.nc",
                    "rel_path": f"{kwargs.get('rel_prefix', 'out')}/ndvi.nc",
                    "bytes": 128,
                    "sha256": "abc123",
                    "verified": True,
                }
            },
        }

    app = create_app(
        db_path=tmp_path / "exec_5y.db",
        storage_root=tmp_path / "runs",
        hmac_key="hmac-secret-key",
        workflow_fn=fake_workflow,
    )
    col = Collection(
        concept_id="C2631828309-LPCLOUD",
        short_name="VNP13A3",
        title="VIIRS Monthly Vegetation Indices NDVI",
        temporal_resolution="Monthly",
    )

    async def fake_discover(*args, **kwargs):
        return [col], "cmr_rest"

    async def fake_verify(cid: str, **kwargs):
        granules = [
            Granule(
                concept_id=f"G-{i}",
                collection_concept_id=cid,
                title=f"Granule {i}",
                size_mb=10.0,
            )
            for i in range(20)
        ]
        return GranuleVerification(
            collection_concept_id=cid,
            verified_count=20,
            total_hits=60,
            estimated_total_mb=600.0,
            granules=granules,
            truncated=True,
        )

    async def fake_caps(cid: str):
        return HarmonyCapabilities(collection_id=cid, supports_subsetting=False)

    monkeypatch.setattr(app.state.toolset, "discover_collections", fake_discover)
    monkeypatch.setattr(app.state.toolset, "verify_granules", fake_verify)
    monkeypatch.setattr(app.state.toolset.harmony, "check_capabilities", fake_caps)

    with TestClient(app) as client:
        headers = session_cookie_header(app, "researcher-1")
        r_plan = client.post(
            "/api/plan",
            headers=headers,
            json={
                "place_name": "Oaxaca, Mexico",
                "bbox": {"west": -96.95, "south": 16.85, "east": -96.55, "north": 17.20},
                "start_date": "2020-01-01",
                "end_date": "2024-12-31",
                "scientific_intent": "NDVI vegetation",
            },
        )
        assert r_plan.status_code == 200
        plan_id = r_plan.json()["plan_id"]
        # Annual batches = 120 MB (>100 MB), Quarterly = 30 MB (<=100 MB) -> 20 quarterly batches
        assert r_plan.json()["coverage"]["batch_count"] == 20
        assert r_plan.json()["coverage"]["batch_strategy"] == "quarterly"
        assert len(dispatched) == 0

        r_conf = client.post(
            "/api/confirm",
            headers={**headers, "X-Idempotency-Key": "confirm-5y-valid"},
            json={"plan_id": plan_id},
        )
        assert r_conf.status_code == 200
        job_id = r_conf.json()["job_id"]

    # Outside TestClient event loop check completed sequentially
    task = app.state.store.get_task("researcher-1", job_id)
    assert task is not None
    assert task["state"] in ("queued", "running", "succeeded")


def test_unsupported_adapter_flagged_in_plan_card(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(
        db_path=tmp_path / "unsupported_plan.db",
        storage_root=tmp_path / "runs",
        hmac_key="hmac-secret-key",
    )
    unadapted = Collection(
        concept_id="C-UNADAPTED-NDVI",
        short_name="UNADAPTED_VI",
        title="Experimental Optical Vegetation Index NDVI",
        temporal_resolution="Daily",
    )

    async def fake_discover(*args, **kwargs):
        return [unadapted], "cmr_rest"

    async def fake_verify(cid: str, **kwargs):
        return GranuleVerification(
            collection_concept_id=cid, verified_count=2, total_hits=2, estimated_total_mb=12.0
        )

    monkeypatch.setattr(app.state.toolset, "discover_collections", fake_discover)
    monkeypatch.setattr(app.state.toolset, "verify_granules", fake_verify)

    client = TestClient(app)
    headers = session_cookie_header(app, "researcher-1")
    r_plan = client.post(
        "/api/plan",
        headers=headers,
        json={
            "place_name": "Oaxaca, Mexico",
            "month": "2024-08",
            "scientific_intent": "NDVI vegetation",
        },
    )
    assert r_plan.status_code == 200
    card = r_plan.json()
    assert card["coverage"]["adapter_supported"] is False
    assert any(
        "does not yet have a dedicated scientific adapter" in lim for lim in card["limitations"]
    )
