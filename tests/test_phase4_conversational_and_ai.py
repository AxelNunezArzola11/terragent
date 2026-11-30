"""Phase 4 tests: async conversational execution, recovery, artifact auth, AI, and GHA."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
import xarray as xr
import yaml

from services.agent.app import create_app
from services.agent.context import StateStore
from services.agent.router import OpenRouterConnectorProvider, ProviderConfig, ProviderError
from services.agent.schemas import BudgetConfig, JobState
from services.discovery.models import BBox, Granule
from services.processing.scientific_runner import run_bounded_scientific_workflow
from services.storage.local import LocalHMACStore
from tests.auth_helpers import session_cookie_header

ROOT = Path(__file__).resolve().parent.parent


def _seed_oaxaca_plan(
    store: StateStore,
    user_id: str,
    plan_id: str,
    *,
    collection_id: str = "C2631828309-LPCLOUD",
    with_url: bool = True,
) -> None:
    urls = ["https://example.org/VNP13A3.A2024214.h08v07.002.h5"] if with_url else []
    payload = {
        "plan_id": plan_id,
        "conversation_id": "conv-p4",
        "user_id": user_id,
        "region_label": "Central Valleys, Oaxaca, Mexico",
        "bbox": {"west": -96.95, "south": 16.85, "east": -96.55, "north": 17.20},
        "time_start": "2024-08-01T00:00:00Z",
        "time_end": "2024-08-31T23:59:59Z",
        "collections": [],
        "selected_collection_id": collection_id,
        "granule_counts": {collection_id: 1},
        "granule_verifications": {
            collection_id: {
                "collection_concept_id": collection_id,
                "verified_count": 1,
                "total_hits": 1,
                "confidence": "exact",
                "granules": [
                    {
                        "concept_id": "G-SYN-VNP13A3",
                        "collection_concept_id": collection_id,
                        "title": "Synthetic VNP13A3",
                        "size_mb": 0.1,
                        "data_urls": urls,
                    }
                ],
            }
        },
        "confidence": "exact",
        "coverage": {},
        "resolution": {},
        "estimates": {
            "files": 1,
            "estimated_mb": 1.0,
            "estimated_wall_min": 2.0,
            "estimated_cost_usd": 0.0,
        },
        "method": "earthaccess download + local scientific processing",
        "limitations": [],
        "execution_path": "earthaccess_local",
        "output_formats": ["geotiff", "netcdf", "json", "geojson"],
    }
    store.save_plan(plan_id, user_id, "conv-p4", payload)


def _write_synthetic_nc(path: Path) -> None:
    lats = np.linspace(17.15, 16.90, 8)
    lons = np.linspace(-96.90, -96.60, 10)
    ndvi_dn = np.full((8, 10), 6100, dtype="int16")
    qa = np.zeros((8, 10), dtype="int16")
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
    ds.to_netcdf(path)


@pytest.mark.asyncio
async def test_phase4_async_confirm_stages_artifacts_auth_and_metrics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("ADMIN_METRICS_SECRET", "adm-sec-p4")

    fixture_nc = tmp_path / "synthetic_vnp13a3.nc"
    _write_synthetic_nc(fixture_nc)

    def injected_workflow(**kwargs: Any) -> dict[str, Any]:
        kwargs["local_input_path"] = fixture_nc
        return run_bounded_scientific_workflow(**kwargs)

    app = create_app(
        db_path=tmp_path / "p4.db",
        storage_root=tmp_path / "runs",
        hmac_key="p4-hmac-secret",
        workflow_fn=injected_workflow,
    )
    _seed_oaxaca_plan(app.state.store, "alice", "plan-async-1")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        h_alice_base = session_cookie_header(app, "alice")
        h_alice = {**h_alice_base, "X-Idempotency-Key": "idem-p4-1"}
        h_bob = session_cookie_header(app, "bob")

        # Prompt non-blocking return
        t0 = time.perf_counter()
        r_conf = await ac.post("/api/confirm", headers=h_alice, json={"plan_id": "plan-async-1"})
        assert time.perf_counter() - t0 < 2.0
        assert r_conf.status_code == 200
        body = r_conf.json()
        assert body["state"] == "queued"
        assert body["deduped"] is False
        job_id = body["job_id"]

        # Duplicate confirmation does not start duplicate job
        r_dup = await ac.post("/api/confirm", headers=h_alice, json={"plan_id": "plan-async-1"})
        assert r_dup.status_code == 200
        assert r_dup.json()["deduped"] is True
        assert r_dup.json()["job_id"] == job_id

        await app.state.executor.drain(timeout_s=15.0)

        r_status = await ac.get(f"/api/jobs/{job_id}", headers=h_alice_base)
        assert r_status.status_code == 200
        st = r_status.json()
        assert st["state"] == "succeeded"
        assert st["stage"] == "finalized"
        assert st["validation_status"] == "passed"
        stages = [ev["stage"] for ev in st["stage_events"]]
        assert "accepted" in stages
        assert "scientific_processing" in stages
        assert "quality_validation" in stages
        assert "artifact_upload" in stages
        assert "finalized" in stages
        assert st["scientific_summary"]["mean"] == pytest.approx(0.61, abs=1e-4)

        # Artifacts list & short-lived authorized download; cross-user / unauth rejected
        assert (await ac.get(f"/api/jobs/{job_id}/artifacts")).status_code == 401
        assert (await ac.get(f"/api/jobs/{job_id}/artifacts", headers=h_bob)).status_code == 404

        r_arts = await ac.get(f"/api/jobs/{job_id}/artifacts", headers=h_alice_base)
        assert r_arts.status_code == 200
        assert len(r_arts.json()["artifacts"]) >= 4

        assert (
            await ac.get(f"/api/jobs/{job_id}/artifacts/geotiff/download", headers=h_bob)
        ).status_code == 404

        r_dl_meta = await ac.get(
            f"/api/jobs/{job_id}/artifacts/geotiff/download", headers=h_alice_base
        )
        assert r_dl_meta.status_code == 200
        dl_url = r_dl_meta.json()["download_url"]
        assert r_dl_meta.json()["expires_in_s"] == 300
        r_dl_file = await ac.get(dl_url, headers=h_alice_base)
        assert r_dl_file.status_code == 200
        assert len(r_dl_file.content) > 100

        # Metrics persisted including granular durations
        r_met = await ac.get("/api/admin/metrics", headers={"X-Admin-Secret": "adm-sec-p4"})
        assert r_met.status_code == 200
        rec = r_met.json()["records"][0]
        assert rec["status"] == "completed"
        assert rec["validation_duration_s"] is not None
        assert rec["upload_duration_s"] is not None
        assert rec["queue_delay_s"] is not None


@pytest.mark.asyncio
async def test_phase4_unsupported_adapter_fails_cleanly_without_fabricating_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    app = create_app(db_path=tmp_path / "unsup.db", storage_root=tmp_path / "runs")
    _seed_oaxaca_plan(app.state.store, "alice", "plan-unsup", collection_id="C999999999-UNKNOWN")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        h_alice_base = session_cookie_header(app, "alice")
        r = await ac.post(
            "/api/confirm",
            headers={**h_alice_base, "X-Idempotency-Key": "idem-unsup"},
            json={"plan_id": "plan-unsup"},
        )
        assert r.status_code == 200
        job_id = r.json()["job_id"]
        await app.state.executor.drain(timeout_s=5.0)
        st = (await ac.get(f"/api/jobs/{job_id}", headers=h_alice_base)).json()
        assert st["state"] == "failed"
        assert st["errors"][0]["code"] == "unsupported_processing_adapter"
        assert st["artifacts"] == []


def test_phase4_restart_reconciliation_from_verified_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")

    db = tmp_path / "reconcile.db"
    runs_dir = tmp_path / "runs"
    store = StateStore(db_path=db, kek="recon-kek")
    obj_store = LocalHMACStore(root_dir=runs_dir, hmac_key="recon-kek")
    obj_store.put("alice", "job-uploading-1", "out/provenance.json", b'{"ok":true}')
    task, _ = store.create_task(
        "alice",
        {"execution_path": "earthaccess_local"},
        "idem-recon-1",
        job_id="job-uploading-1",
    )
    store.update_task(
        "alice",
        task["job_id"],
        state=JobState.UPLOADING,
        artifacts=[
            {
                "label": "provenance",
                "filename": "provenance.json",
                "rel_path": "out/provenance.json",
                "bytes": 11,
                "sha256": "abc",
            }
        ],
    )
    store.close()

    app = create_app(db_path=db, storage_root=runs_dir, hmac_key="recon-kek")
    assert len(app.state.recovered_on_boot) == 1
    assert app.state.recovered_on_boot[0]["state"] == "succeeded"
    assert app.state.recovered_on_boot[0]["validation_status"] == "passed"


@pytest.mark.asyncio
async def test_phase4_openrouter_rejects_empty_malformed_and_uses_fallback() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        model = body["model"]
        calls.append(model)
        if model == "model-empty":
            return httpx.Response(
                200,
                json={"model": model, "choices": [{"message": {"content": "   "}}]},
            )
        if model == "model-bad-json":
            return httpx.Response(200, content=b"{not-valid-json")
        if model == "model-no-msg":
            return httpx.Response(200, json={"model": model, "choices": [{}]})
        if model == "model-timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        if model == "model-good":
            return httpx.Response(
                200,
                json={
                    "model": model,
                    "choices": [{"message": {"content": "Valid scientific summary"}}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
                },
            )
        return httpx.Response(429, text="rate limited")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        # 1. Empty 200 -> malformed -> missing msg -> timeout -> fallback success
        prov = OpenRouterConnectorProvider(
            connector_id="conn-or",
            model="model-empty",
            fallback_models=("model-bad-json", "model-no-msg", "model-timeout", "model-good"),
            unhealthy_cooldown_s=60.0,
            http_client=http,
        )
        res = await prov.complete([{"role": "user", "content": "hello"}])
        assert res.content == "Valid scientific summary"
        assert res.model == "model-good"
        assert res.fallback_used is True
        assert res.input_tokens == 12
        assert res.output_tokens == 8
        assert calls == [
            "model-empty",
            "model-bad-json",
            "model-no-msg",
            "model-timeout",
            "model-good",
        ]

        # 2. Subsequent call skips models in cooldown and hits model-good directly
        calls.clear()
        res2 = await prov.complete([{"role": "user", "content": "second"}])
        assert res2.model == "model-good"
        assert calls == ["model-good"]

        # 3. Single empty-content HTTP 200 model without fallbacks raises explicit ProviderError
        strict = OpenRouterConnectorProvider(
            connector_id="conn-or",
            model="model-empty",
            http_client=http,
        )
        with pytest.raises(ProviderError) as exc_info:
            await strict.complete([{"role": "user", "content": "hi"}])
        assert exc_info.value.code == "empty_assistant_content"

        # 4. All candidates failing raises controlled error
        all_bad = OpenRouterConnectorProvider(
            connector_id="conn-or",
            model="model-empty",
            fallback_models=("model-429",),
            http_client=http,
        )
        with pytest.raises(ProviderError):
            await all_bad.complete([{"role": "user", "content": "hi"}])


def test_phase4_provider_config_defaults_and_github_workflow_safety(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    monkeypatch.delenv("OPENROUTER_FALLBACK_MODELS", raising=False)
    cfg = ProviderConfig.from_env()
    assert cfg.openrouter_model == "particle-ai/particle-1:free"
    assert "baidu/ernie-5.5-flash-preview:free" in cfg.openrouter_fallback_models

    wf_path = ROOT / ".github" / "workflows" / "sprite-trigger.yml"
    parsed = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    on_block = parsed.get("on") if "on" in parsed else parsed.get(True)
    assert list(on_block.keys()) == ["workflow_dispatch"]
    assert "schedule" not in on_block
    assert parsed["permissions"] == {"contents": "read"}
    inputs = on_block["workflow_dispatch"]["inputs"]
    assert "task_type" in inputs
    assert "health_check" in inputs["task_type"]["options"]
    raw_text = wf_path.read_text(encoding="utf-8")
    assert "FLY_API_TOKEN" in raw_text
    assert "TERRAAGENT_AUTOMATION_SECRET" in raw_text
    assert "X-Trigger-Secret" in raw_text
    assert "X-Idempotency-Key" in raw_text
    assert "BudgetConfig" and BudgetConfig().max_concurrent_tasks == 2
    assert isinstance(Granule(concept_id="g", collection_concept_id="c", title="t"), Granule)
    assert BBox(west=0, south=0, east=1, north=1).east == 1
    assert asyncio.iscoroutinefunction(run_bounded_scientific_workflow) is False
