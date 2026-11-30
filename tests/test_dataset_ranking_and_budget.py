"""Regression tests for scientific candidate ranking and download budget transparency."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from services.agent.app import create_app
from services.agent.context import StateStore
from services.agent.schemas import BudgetConfig, PlanRequest
from services.agent.tools import AgentToolset
from services.data.harmony_client import HarmonyCapabilities
from services.discovery.models import BBox, Collection, Granule, GranuleVerification
from tests.auth_helpers import session_cookie_header


class _StubHarmony:
    async def check_capabilities(self, collection_id: str) -> HarmonyCapabilities:
        return HarmonyCapabilities(collection_id=collection_id, supports_subsetting=False)


def _make_toolset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    candidates: list[Collection],
    verifications: dict[str, GranuleVerification],
    max_download_mb: float = 100.0,
) -> AgentToolset:
    store = StateStore(db_path=tmp_path / "ranking.db", kek="test-kek-32-bytes-minimum-secret")
    toolset = AgentToolset(
        store=store,
        harmony_client=_StubHarmony(),  # type: ignore[arg-type]
        budget=BudgetConfig(max_download_mb=max_download_mb),
        runs_root=tmp_path / "runs",
    )

    async def fake_discover(*args, **kwargs):
        return candidates, "cmr_rest"

    async def fake_verify(collection_concept_id: str, **kwargs):
        return verifications[collection_concept_id]

    monkeypatch.setattr(toolset, "discover_collections", fake_discover)
    monkeypatch.setattr(toolset, "verify_granules", fake_verify)
    return toolset


@pytest.mark.asyncio
async def test_prefers_within_budget_suitable_candidate_and_surfaces_tradeoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    high_res_over = Collection(
        concept_id="C2631828309-LPCLOUD",
        short_name="VNP13A3",
        title="VIIRS/NPP Vegetation Indices Monthly L3 Global 1km (NDVI/EVI)",
        spatial_resolution="1 km",
        temporal_resolution="Monthly",
    )
    compact_suitable = Collection(
        concept_id="C2519127613-LPCLOUD",
        short_name="VNP13A2",
        title="VIIRS/NPP Vegetation Indices 16-Day L3 Global 1km (NDVI/EVI)",
        spatial_resolution="1 km",
        temporal_resolution="16-Day",
    )
    toolset = _make_toolset(
        tmp_path,
        monkeypatch,
        candidates=[high_res_over, compact_suitable],
        verifications={
            "C2631828309-LPCLOUD": GranuleVerification(
                collection_concept_id="C2631828309-LPCLOUD",
                verified_count=10,
                total_hits=10,
                estimated_total_mb=185.0,
            ),
            "C2519127613-LPCLOUD": GranuleVerification(
                collection_concept_id="C2519127613-LPCLOUD",
                verified_count=10,
                total_hits=10,
                estimated_total_mb=42.0,
            ),
        },
    )

    card = await toolset.propose_plan(
        "user-1",
        PlanRequest(
            bbox=BBox(west=-96.95, south=16.85, east=-96.55, north=17.20),
            place_name="Central Valleys of Oaxaca, Mexico",
            month="2024-08",
            scientific_intent="Analyze NDVI vegetation greenness",
        ),
    )

    assert card.confirmed is False
    assert card.selected_collection_id == "C2519127613-LPCLOUD"
    assert card.coverage["exceeds_download_budget"] is False
    assert card.coverage["max_download_mb"] == 100.0
    assert card.coverage["adapter_supported"] is True
    assert card.coverage["adapter_loader"] == "load_viirs_vnp13_hdf5"
    assert any("VNP13A3" in lim and "185.0 MB" in lim for lim in card.limitations)


@pytest.mark.asyncio
async def test_never_picks_tiny_unsuitable_dataset_just_to_fit_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tiny_unsuitable = Collection(
        concept_id="C2723754864-GES_DISC",
        short_name="GPM_3IMERGHH",
        title="GPM IMERG Final Precipitation Half-Hourly",
        summary="Global precipitation rainfall rate product.",
        spatial_resolution="0.1 deg",
        temporal_resolution="30 min",
    )
    suitable_over = Collection(
        concept_id="C2565807736-LPCLOUD",
        short_name="MCD19A3CMG",
        title="MODIS/Terra+Aqua Vegetation Indices NDVI/EVI",
        summary="Terrestrial vegetation index NDVI and EVI.",
        spatial_resolution="0.05 deg",
        temporal_resolution="8-Day",
    )
    toolset = _make_toolset(
        tmp_path,
        monkeypatch,
        candidates=[tiny_unsuitable, suitable_over],
        verifications={
            "C2723754864-GES_DISC": GranuleVerification(
                collection_concept_id="C2723754864-GES_DISC",
                verified_count=8,
                total_hits=8,
                estimated_total_mb=3.5,
            ),
            "C2565807736-LPCLOUD": GranuleVerification(
                collection_concept_id="C2565807736-LPCLOUD",
                verified_count=8,
                total_hits=8,
                estimated_total_mb=160.0,
            ),
        },
    )

    card = await toolset.propose_plan(
        "user-1",
        PlanRequest(
            bbox=BBox(west=-96.95, south=16.85, east=-96.55, north=17.20),
            place_name="Central Valleys of Oaxaca, Mexico",
            month="2024-08",
            scientific_intent="Calculate NDVI vegetation anomalies",
        ),
    )

    assert card.selected_collection_id == "C2565807736-LPCLOUD"
    assert card.coverage["scientifically_suitable"] is True
    assert card.coverage["exceeds_download_budget"] is True
    assert card.confirmed is False


@pytest.mark.asyncio
async def test_skips_zero_granule_candidates_even_if_suitable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_suitable = Collection(
        concept_id="VIP30",
        short_name="VIP30",
        title="MEaSUREs Vegetation Index Monthly NDVI",
    )
    verified_suitable = Collection(
        concept_id="C2565807736-LPCLOUD",
        short_name="MCD19A3CMG",
        title="MODIS/Terra+Aqua Vegetation Indices NDVI",
    )
    toolset = _make_toolset(
        tmp_path,
        monkeypatch,
        candidates=[empty_suitable, verified_suitable],
        verifications={
            "VIP30": GranuleVerification(
                collection_concept_id="VIP30",
                verified_count=0,
                total_hits=0,
                estimated_total_mb=0.0,
            ),
            "C2565807736-LPCLOUD": GranuleVerification(
                collection_concept_id="C2565807736-LPCLOUD",
                verified_count=6,
                total_hits=6,
                estimated_total_mb=28.0,
            ),
        },
    )

    card = await toolset.propose_plan(
        "user-1",
        PlanRequest(
            bbox=BBox(west=-96.95, south=16.85, east=-96.55, north=17.20),
            place_name="Oaxaca, Mexico",
            month="2024-08",
            scientific_intent="NDVI vegetation",
        ),
    )

    assert card.selected_collection_id == "C2565807736-LPCLOUD"
    assert card.granule_counts["C2565807736-LPCLOUD"] == 6


def test_over_budget_plan_remains_unconfirmed_and_confirm_still_enforces_100mb_422(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(
        db_path=tmp_path / "budget_api.db",
        storage_root=tmp_path / "runs",
        hmac_key="hmac-secret-key",
        trigger_secret="trigger-secret",
    )

    candidates = [
        Collection(
            concept_id="C2631828309-LPCLOUD",
            short_name="VNP13A3",
            title="VIIRS Vegetation Indices Monthly NDVI",
            spatial_resolution="1 km",
            temporal_resolution="Monthly",
        ),
        Collection(
            concept_id="C2519127613-LPCLOUD",
            short_name="VNP13A2",
            title="VIIRS Vegetation Indices 16-Day NDVI",
            spatial_resolution="1 km",
            temporal_resolution="16-Day",
        ),
        Collection(
            concept_id="C-TINY-UNSUITABLE",
            short_name="GPM_3IMERGHH",
            title="GPM IMERG Precipitation Rate",
            summary="Rainfall precipitation only",
        ),
    ]
    verifications = {
        "C2631828309-LPCLOUD": GranuleVerification(
            collection_concept_id="C2631828309-LPCLOUD",
            verified_count=12,
            total_hits=12,
            estimated_total_mb=250.0,
        ),
        "C2519127613-LPCLOUD": GranuleVerification(
            collection_concept_id="C2519127613-LPCLOUD",
            verified_count=10,
            total_hits=10,
            estimated_total_mb=145.0,
        ),
        "C-TINY-UNSUITABLE": GranuleVerification(
            collection_concept_id="C-TINY-UNSUITABLE",
            verified_count=5,
            total_hits=5,
            estimated_total_mb=2.0,
        ),
    }

    async def fake_discover(*args, **kwargs):
        return candidates, "cmr_rest"

    async def fake_verify(collection_concept_id: str, **kwargs):
        return verifications[collection_concept_id]

    async def fake_caps(collection_id: str):
        return HarmonyCapabilities(collection_id=collection_id, supports_subsetting=False)

    monkeypatch.setattr(app.state.toolset, "discover_collections", fake_discover)
    monkeypatch.setattr(app.state.toolset, "verify_granules", fake_verify)
    monkeypatch.setattr(app.state.toolset.harmony, "check_capabilities", fake_caps)

    client = TestClient(app)
    headers = session_cookie_header(app, "researcher-1")

    plan_resp = client.post(
        "/api/plan",
        headers=headers,
        json={
            "place_name": "Central Valleys of Oaxaca, Mexico",
            "bbox": {"west": -96.95, "south": 16.85, "east": -96.55, "north": 17.20},
            "month": "2024-08",
            "scientific_intent": "NDVI vegetation analysis",
        },
    )
    assert plan_resp.status_code == 200
    plan_data = plan_resp.json()
    assert plan_data["confirmed"] is False
    assert plan_data["selected_collection_id"] == "C2519127613-LPCLOUD"
    assert plan_data["coverage"]["exceeds_download_budget"] is True
    assert plan_data["coverage"]["max_download_mb"] == 100.0
    assert any("145.0 MB" in lim and "100.0 MB" in lim for lim in plan_data["limitations"])

    # No job should exist prior to confirmation
    assert client.get("/api/jobs", headers=headers).json() == []

    # Confirmation must still refuse > 100.0 MB with HTTP 422
    confirm_resp = client.post(
        "/api/confirm",
        headers={**headers, "X-Idempotency-Key": "budget-check-key-1"},
        json={"plan_id": plan_data["plan_id"]},
    )
    assert confirm_resp.status_code == 422
    detail = confirm_resp.json()["detail"]
    assert "145.0 MB" in detail
    assert "100.0 MB" in detail
    assert client.get("/api/jobs", headers=headers).json() == []


@pytest.mark.asyncio
async def test_vnp13a3_outranks_discovery_only_collections_and_preserves_monthly_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    discovery_only_modis = Collection(
        concept_id="C2565788905-LPCLOUD",
        short_name="MOD13A2",
        title="MODIS/Terra Vegetation Indices 16-Day L3 Global 1km SIN Grid V061",
        spatial_resolution="1 km",
        temporal_resolution="16-Day",
    )
    discovery_only_cmg = Collection(
        concept_id="C2565807736-LPCLOUD",
        short_name="MCD19A3CMG",
        title="MODIS/Terra+Aqua BRDF-Corrected Vegetation Indices Daily CMG",
        spatial_resolution="0.05 deg",
        temporal_resolution="Daily",
    )
    supported_viirs = Collection(
        concept_id="C2631828309-LPCLOUD",
        short_name="VNP13A3",
        version_id="002",
        title="VIIRS/NPP Vegetation Indices Monthly L3 Global 1km SIN Grid V002",
    )
    toolset = _make_toolset(
        tmp_path,
        monkeypatch,
        candidates=[discovery_only_modis, discovery_only_cmg, supported_viirs],
        verifications={
            "C2565788905-LPCLOUD": GranuleVerification(
                collection_concept_id="C2565788905-LPCLOUD",
                verified_count=3,
                total_hits=3,
                estimated_total_mb=7.11,
            ),
            "C2565807736-LPCLOUD": GranuleVerification(
                collection_concept_id="C2565807736-LPCLOUD",
                verified_count=31,
                total_hits=31,
                estimated_total_mb=65.0,
            ),
            "C2631828309-LPCLOUD": GranuleVerification(
                collection_concept_id="C2631828309-LPCLOUD",
                verified_count=1,
                total_hits=1,
                estimated_total_mb=10.01,
                granules=[
                    Granule(
                        concept_id="G3237562296-LPCLOUD",
                        collection_concept_id="C2631828309-LPCLOUD",
                        title="VNP13A3.A2024214.h08v07.002.2024257100132",
                        time_start=datetime(2024, 8, 1, 0, 0, 0, tzinfo=UTC),
                        time_end=datetime(2024, 8, 31, 23, 59, 59, tzinfo=UTC),
                        size_mb=10.01,
                    )
                ],
            ),
        },
    )

    card = await toolset.propose_plan(
        "user-1",
        PlanRequest(
            bbox=BBox(west=-96.95, south=16.85, east=-96.55, north=17.20),
            place_name="Central Valleys of Oaxaca, Mexico",
            start_date="2024-08-01",
            end_date="2024-08-31",
            scientific_intent="vegetation index NDVI",
        ),
    )

    assert card.confirmed is False
    assert card.selected_collection_id == "C2631828309-LPCLOUD"
    assert card.coverage["adapter_supported"] is True
    assert card.coverage["adapter_id"] == "vegetation_ndvi"
    assert card.coverage["adapter_loader"] == "load_viirs_vnp13_hdf5"
    assert card.coverage["selected_granule_ids"] == ["G3237562296-LPCLOUD"]
    assert card.coverage["actual_granule_temporal_coverage"] == {
        "start": "2024-08-01T00:00:00+00:00",
        "end": "2024-08-31T23:59:59+00:00",
    }
    assert card.coverage["batch_count"] == 1
    assert card.estimates.estimated_mb == pytest.approx(10.01, abs=1e-2)
    assert card.resolution["spatial"] == "1 km"
    assert card.resolution["temporal"] == "Monthly"
    assert any("monthly composite" in lim.lower() for lim in card.limitations)
    assert any("rather than independent daily observations" in lim for lim in card.limitations)


@pytest.mark.asyncio
async def test_legacy_unverified_loader_collections_stay_discovery_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cmg_col = Collection(
        concept_id="C2565807736-LPCLOUD",
        short_name="MCD19A3CMG",
        title="MODIS/Terra+Aqua BRDF-Corrected Vegetation Indices",
        spatial_resolution="0.05 deg",
        temporal_resolution="8-Day",
    )
    toolset = _make_toolset(
        tmp_path,
        monkeypatch,
        candidates=[cmg_col],
        verifications={
            "C2565807736-LPCLOUD": GranuleVerification(
                collection_concept_id="C2565807736-LPCLOUD",
                verified_count=2,
                total_hits=2,
                estimated_total_mb=20.0,
            )
        },
    )
    card = await toolset.propose_plan(
        "user-1",
        PlanRequest(
            bbox=BBox(west=-96.95, south=16.85, east=-96.55, north=17.20),
            place_name="Oaxaca, Mexico",
            month="2024-08",
            scientific_intent="vegetation index NDVI",
            collection_id="C2565807736-LPCLOUD",
        ),
    )
    assert card.coverage["adapter_supported"] is False
    assert card.coverage["adapter_loader"] is None
    assert any(
        "does not yet have a dedicated scientific adapter" in lim for lim in card.limitations
    )


@pytest.mark.asyncio
async def test_discover_collections_merges_verified_adapter_candidates_when_mcp_omits_them(
    tmp_path: Path,
) -> None:
    class _StubMCP:
        async def list_collections(self, keyword: str, limit: int = 10) -> list[Collection]:
            return [
                Collection(
                    concept_id="C2763268456-LPCLOUD",
                    short_name="VIPPHEN_NDVI",
                    title="VIP Phenology Unscoped",
                )
            ]

    class _StubCMR:
        async def search_collections(self, **kwargs) -> list[Collection]:
            return []

        async def search_collections_by_ids(
            self, concept_ids: list[str], **kwargs
        ) -> list[Collection]:
            return [
                Collection(
                    concept_id="C2631828309-LPCLOUD",
                    short_name="VNP13A3",
                    version_id="002",
                    title="VIIRS/NPP Vegetation Indices Monthly L3 Global 1km SIN Grid V002",
                )
            ]

    store = StateStore(db_path=tmp_path / "merge.db", kek="merge-test-kek")
    toolset = AgentToolset(
        store=store,
        mcp_client=_StubMCP(),  # type: ignore[arg-type]
        cmr_client=_StubCMR(),  # type: ignore[arg-type]
        harmony_client=_StubHarmony(),  # type: ignore[arg-type]
    )
    cols, source = await toolset.discover_collections(
        "vegetation index NDVI",
        bbox=BBox(west=-96.95, south=16.85, east=-96.55, north=17.20),
        start=datetime(2024, 8, 1, tzinfo=UTC),
        end=datetime(2024, 8, 31, tzinfo=UTC),
    )
    assert source == "mcp"
    assert [c.concept_id for c in cols] == ["C2763268456-LPCLOUD", "C2631828309-LPCLOUD"]
