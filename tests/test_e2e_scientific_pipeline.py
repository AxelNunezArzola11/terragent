"""End-to-end 14-step scientific workflow test (Oaxaca Aug 2024 -> NDVI -> provenance -> DL)."""

from __future__ import annotations

import uuid
from pathlib import Path

import numpy as np
import pytest
import xarray as xr
from fastapi.testclient import TestClient

from services.agent.app import create_app
from services.agent.schemas import JobState
from services.data.harmony_client import HarmonyCapabilities
from services.data.manifest import Manifest, compute_sha256, read_manifest, write_manifest
from services.discovery.models import Collection, Granule, GranuleVerification
from services.processing.base import PluginContext, ScientificInput
from services.processing.vegetation_ndvi import VegetationNDVIPlugin
from services.storage.reports import build_provenance, build_report
from tests.auth_helpers import session_cookie_header


def test_oaxaca_end_to_end_scientific_pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    app = create_app(
        db_path=tmp_path / "e2e.db",
        storage_root=tmp_path / "runs",
        hmac_key="e2e-hmac-secret-key",
    )

    async def fake_discover(*args, **kwargs):
        return (
            [
                Collection(
                    concept_id="C2565807736-LPCLOUD",
                    short_name="MCD19A3CMG",
                    title="MODIS/Terra+Aqua MAIAC Vegetation Index Daily L3 Global 0.05Deg",
                    spatial_resolution="0.05 deg",
                    temporal_resolution="1 Day",
                    formats=["HDF-EOS"],
                )
            ],
            "mcp",
        )

    async def fake_verify(collection_concept_id: str, **kwargs):
        return GranuleVerification(
            collection_concept_id=collection_concept_id,
            verified_count=1,
            total_hits=1,
            estimated_total_mb=31.0,
            granules=[
                Granule(
                    concept_id="G3066698215-LPCLOUD",
                    collection_concept_id=collection_concept_id,
                    title="MCD19A3CMG.A2024214.061",
                    size_mb=31.0,
                )
            ],
        )

    async def fake_caps(collection_id: str):
        return HarmonyCapabilities(collection_id=collection_id)

    monkeypatch.setattr(app.state.toolset, "discover_collections", fake_discover)
    monkeypatch.setattr(app.state.toolset, "verify_granules", fake_verify)
    monkeypatch.setattr(app.state.toolset.harmony, "check_capabilities", fake_caps)

    client = TestClient(app)
    headers = session_cookie_header(app, "oaxaca-researcher")
    other_headers = session_cookie_header(app, "other-user")

    # Steps 1-8: Chat -> geo -> date -> discovery -> granule verify -> unconfirmed PlanCard
    r_chat = client.post(
        "/api/chat",
        headers=headers,
        json={
            "conversation_id": "conv-oaxaca-e2e",
            "message": (
                "Find available satellite observations for Oaxaca, Mexico, during August 2024. "
                "Compare the available collections, explain their spatial and temporal resolution, "
                "and prepare a data acquisition plan."
            ),
        },
    )
    assert r_chat.status_code == 200
    chat_body = r_chat.json()
    plan_card = chat_body["plan_card"]
    assert plan_card["confirmed"] is False
    assert plan_card["execution_path"] == "earthaccess_local"
    assert plan_card["granule_counts"]["C2565807736-LPCLOUD"] == 1
    plan_id = plan_card["plan_id"]

    # Step 9: Explicit user confirmation required (idempotent)
    idem_key = str(uuid.uuid4())
    r_confirm = client.post(
        "/api/confirm",
        headers={**headers, "X-Idempotency-Key": idem_key},
        json={"plan_id": plan_id},
    )
    assert r_confirm.status_code == 200
    job_id = r_confirm.json()["job_id"]

    # Idempotent replay returns identical job_id
    r_replay = client.post(
        "/api/confirm",
        headers={**headers, "X-Idempotency-Key": idem_key},
        json={"plan_id": plan_id},
    )
    assert r_replay.status_code == 200
    assert r_replay.json()["job_id"] == job_id
    assert r_replay.json()["deduped"] is True

    # Steps 10-12: Synthetic local processing via VegetationNDVIPlugin + Manifest/Report/Provenance
    synthetic_ds = xr.Dataset(
        {
            "NDVI": (("lat", "lon"), np.array([[6200, 7100], [-9999, 5400]], dtype="int16")),
            "VI_QA": (("lat", "lon"), np.array([[0, 0], [0, 1]], dtype="int16")),
        },
        coords={"lat": np.array([17.0, 17.05]), "lon": np.array([-96.75, -96.70])},
    )
    job_dir = tmp_path / "runs" / "oaxaca-researcher" / job_id
    plugin = VegetationNDVIPlugin()
    sci_input = ScientificInput(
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
        dataset=synthetic_ds,
    )
    ctx = PluginContext(
        job_id=job_id,
        user_id="oaxaca-researcher",
        output_dir=job_dir,
        output_formats=["netcdf", "geotiff", "zarr", "json", "csv", "geojson"],
    )
    plugin_out = plugin.run([sci_input], {"valid_qa_values": [0]}, ctx)
    assert set(plugin_out.files.keys()) == {
        "netcdf",
        "geotiff",
        "zarr",
        "json",
        "csv",
        "geojson",
    }

    nc_path = plugin_out.files["netcdf"]
    nc_sha = compute_sha256(nc_path)
    manifest_path = job_dir / "manifest.json"
    manifest = Manifest(
        job_id=job_id,
        user_id="oaxaca-researcher",
        collection_id="C2565807736-LPCLOUD",
        granule_ids=["G3066698215-LPCLOUD"],
        tool_versions={"vegetation_ndvi": plugin.manifest.version},
        parameters={"valid_qa_values": [0]},
        checksums={nc_path.name: nc_sha},
    )
    write_manifest(manifest_path, manifest)
    assert read_manifest(manifest_path).checksums[nc_path.name] == nc_sha

    report_path = job_dir / "report.json"
    prov_path = job_dir / "provenance.json"
    build_report(
        job_id=job_id,
        status="succeeded",
        coverage=plan_card["coverage"],
        decisions=[plan_card["method"]],
        out_path=report_path,
    )
    build_provenance(
        manifest_ref=manifest_path.name,
        collection_id="C2565807736-LPCLOUD",
        granule_ids=["G3066698215-LPCLOUD"],
        steps=plugin_out.provenance_steps,
        outputs=[{"path": nc_path.name, "sha256": nc_sha}],
        out_path=prov_path,
    )

    # Step 13: Storage + signed download authorization (owner 200, cross-user 404, tampered 403)
    signed_nc_url = app.state.storage.sign("oaxaca-researcher", job_id, nc_path.name, ttl_s=300)
    app.state.store.update_task(
        "oaxaca-researcher",
        job_id,
        state=JobState.SUCCEEDED,
        progress_pct=100,
        message="Completed",
        result_urls=[signed_nc_url],
        manifest_path=str(manifest_path),
        report_path=str(report_path),
        provenance_path=str(prov_path),
    )
    app.state.store.index_manifest(job_id, "oaxaca-researcher", str(manifest_path), nc_sha)

    assert client.get(signed_nc_url, headers=headers).status_code == 200
    assert client.get(signed_nc_url, headers=other_headers).status_code == 404
    assert client.get(f"{signed_nc_url}bad", headers=headers).status_code == 403

    # Step 14: Task history, outputs index, and audit trail
    st = client.get(f"/api/jobs/{job_id}", headers=headers).json()
    assert st["state"] == "succeeded"
    assert len(client.get("/api/outputs", headers=headers).json()) == 1
    assert len(client.get("/api/outputs", headers=other_headers).json()) == 0
