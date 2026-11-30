"""Comprehensive tests for OB-8 recovery, OB-11 backend limits, Priority E, OB-6, and OB-5."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from services.agent.app import create_app
from services.agent.context import StateStore
from services.agent.router import (
    OllamaCloudConnectorProvider,
    OpenRouterConnectorProvider,
    ProviderError,
    ProviderRouter,
)
from services.agent.schemas import BudgetConfig, JobState
from services.agent.tools import BudgetLimitExceeded
from services.storage.local import LocalHMACStore
from services.storage.tigris import TigrisConfigError, TigrisStore, select_storage_backend
from tests.auth_helpers import session_cookie_header

ROOT = Path(__file__).resolve().parent.parent


def _seed_plan(
    store: StateStore,
    user_id: str,
    plan_id: str,
    *,
    files: int = 5,
    estimated_mb: float = 20.0,
    estimated_wall_min: float = 3.0,
) -> None:
    store.save_plan(
        plan_id,
        user_id,
        "conv-1",
        {
            "plan_id": plan_id,
            "conversation_id": "conv-1",
            "user_id": user_id,
            "region_label": "Oaxaca, Mexico",
            "bbox": {"west": -98.5, "south": 15.6, "east": -93.8, "north": 18.7},
            "time_start": "2024-08-01T00:00:00Z",
            "time_end": "2024-08-31T23:59:59Z",
            "collections": [],
            "selected_collection_id": "C2565807736-LPCLOUD",
            "granule_counts": {"C2565807736-LPCLOUD": files},
            "confidence": "exact",
            "coverage": {},
            "resolution": {},
            "estimates": {
                "files": files,
                "estimated_mb": estimated_mb,
                "estimated_wall_min": estimated_wall_min,
                "estimated_cost_usd": 0.0,
            },
            "method": "earthaccess_local",
            "limitations": [],
            "execution_path": "earthaccess_local",
            "output_formats": ["netcdf", "json"],
        },
    )


def test_ob8_interrupted_task_recovery_and_idempotent_retry(tmp_path: Path) -> None:
    db = tmp_path / "recovery.db"
    store1 = StateStore(db_path=db, kek="recovery-test-kek")
    _seed_plan(store1, "alice", "plan-rec-1")
    task, _ = store1.create_task(
        "alice",
        {"execution_path": "earthaccess_local"},
        "idem-rec-1",
        plan_id="plan-rec-1",
        job_id="job-interrupted-1",
    )
    store1.update_task("alice", task["job_id"], state=JobState.RUNNING, progress_pct=45)
    store1.close()

    # Booting FastAPI app on existing SQLite DB recovers interrupted `running` tasks
    app = create_app(db_path=db, storage_root=tmp_path / "runs", hmac_key="recovery-test-kek")
    assert len(app.state.recovered_on_boot) == 1
    assert app.state.recovered_on_boot[0]["state"] == "failed"
    assert app.state.recovered_on_boot[0]["errors"][0]["code"] == "interrupted_on_restart"

    client = TestClient(app)
    headers = session_cookie_header(app, "alice")
    # Retry re-queues the same job_id idempotently without creating a duplicate task
    r1 = client.post("/api/jobs/job-interrupted-1/retry", headers=headers)
    assert r1.status_code == 200
    assert r1.json()["state"] == "queued"

    r2 = client.post("/api/jobs/job-interrupted-1/retry", headers=headers)
    assert r2.status_code == 200
    assert r2.json()["job_id"] == "job-interrupted-1"
    assert len(client.get("/api/jobs", headers=headers).json()) == 1


def test_ob11_backend_budget_concurrency_and_temp_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JOB_MAX_FILES", "3")
    monkeypatch.setenv("JOB_MAX_DOWNLOAD_MB", "50.0")
    monkeypatch.setenv("JOB_MAX_CONCURRENT_TASKS", "2")
    monkeypatch.setenv("JOB_BUDGET_WALL_MIN", "10")

    app = create_app(db_path=tmp_path / "limits.db", storage_root=tmp_path / "runs")
    client = TestClient(app)
    headers = session_cookie_header(app, "alice")

    limits = client.get("/api/limits").json()
    assert limits["max_files_per_task"] == 3
    assert limits["max_download_mb"] == 50.0
    assert limits["max_concurrent_tasks"] == 2

    # 1. Over file limit -> 422
    _seed_plan(app.state.store, "alice", "plan-too-many-files", files=5, estimated_mb=10.0)
    assert (
        client.post(
            "/api/confirm", headers=headers, json={"plan_id": "plan-too-many-files"}
        ).status_code
        == 422
    )

    # 2. Over download MB limit -> 422
    _seed_plan(app.state.store, "alice", "plan-too-big", files=2, estimated_mb=155.0)
    assert (
        client.post("/api/confirm", headers=headers, json={"plan_id": "plan-too-big"}).status_code
        == 422
    )

    # 3. Over wall-time limit -> 422
    _seed_plan(
        app.state.store,
        "alice",
        "plan-too-slow",
        files=1,
        estimated_mb=5.0,
        estimated_wall_min=20.0,
    )
    assert (
        client.post("/api/confirm", headers=headers, json={"plan_id": "plan-too-slow"}).status_code
        == 422
    )

    # 4. Concurrent task cap -> 3rd concurrent confirm rejected with 429
    _seed_plan(app.state.store, "alice", "plan-ok-1", files=2, estimated_mb=10.0)
    _seed_plan(app.state.store, "alice", "plan-ok-2", files=2, estimated_mb=10.0)
    _seed_plan(app.state.store, "alice", "plan-ok-3", files=2, estimated_mb=10.0)

    r_c1 = client.post("/api/confirm", headers=headers, json={"plan_id": "plan-ok-1"})
    assert r_c1.status_code == 200
    job1 = r_c1.json()["job_id"]
    assert (
        client.post("/api/confirm", headers=headers, json={"plan_id": "plan-ok-2"}).status_code
        == 200
    )
    assert (
        client.post("/api/confirm", headers=headers, json={"plan_id": "plan-ok-3"}).status_code
        == 429
    )

    # 5. Cancel cleans up temporary scratch files and frees concurrency slot
    tmp_dir = tmp_path / "runs" / "alice" / job1 / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    (tmp_dir / "partial.hdf.part").write_bytes(b"scratch-bytes")
    r_cancel = client.post(f"/api/jobs/{job1}/cancel", headers=headers)
    assert r_cancel.status_code == 200
    assert not tmp_dir.exists()
    assert (
        client.post("/api/confirm", headers=headers, json={"plan_id": "plan-ok-3"}).status_code
        == 200
    )


@pytest.mark.asyncio
async def test_ob11_wall_timeout_enforced_and_cleans_temp_files(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "timeout.db")
    _seed_plan(store, "alice", "plan-to")
    task, _ = store.create_task("alice", {}, "idem-to", plan_id="plan-to", job_id="job-to-1")
    tmp_dir = tmp_path / "runs" / "alice" / "job-to-1" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    (tmp_dir / "scratch.tmp").write_bytes(b"temp")

    from services.agent.tools import AgentToolset

    toolset = AgentToolset(store=store, runs_root=tmp_path / "runs")

    async def slow_op() -> None:
        await asyncio.sleep(5.0)

    with pytest.raises(BudgetLimitExceeded):
        await toolset.run_with_timeout("alice", "job-to-1", slow_op(), timeout_s=0.05)

    assert not tmp_dir.exists()
    failed = store.get_task("alice", "job-to-1")
    assert failed is not None
    assert failed["state"] == "failed"
    assert failed["errors"][0]["code"] == "wall_time_exceeded"
    store.close()


@pytest.mark.asyncio
async def test_priority_e_ollama_402_billing_state_and_retry_limits(tmp_path: Path) -> None:
    attempts = {"ollama_chat": 0, "openrouter_chat": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/api/tags"):
            return httpx.Response(200, json={"models": [{"name": "gpt-oss:120b"}]})
        if "/ollama/" in request.url.path:
            attempts["ollama_chat"] += 1
            return httpx.Response(
                402,
                json={"error": {"message": "Add usage credits"}},
            )
        if "/openrouter/" in request.url.path:
            attempts["openrouter_chat"] += 1
            if attempts["openrouter_chat"] == 1:
                return httpx.Response(429, text="rate limit")
            return httpx.Response(
                200,
                json={
                    "model": "nvidia/nemotron-3.5-lightning:free",
                    "choices": [{"message": {"content": "OK"}}],
                    "usage": {"total_tokens": 20},
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        or_prov = OpenRouterConnectorProvider("conn-or", http_client=http)
        ol_prov = OllamaCloudConnectorProvider("conn-ol", http_client=http)
        router = ProviderRouter(
            providers={"openrouter": or_prov, "ollama_cloud": ol_prov},
            order=("openrouter", "ollama_cloud"),
            budget=BudgetConfig(provider_max_retries=1),
            sleep_fn=lambda _: None,
        )

        # Discovery succeeds for Ollama, but inference_status must stay untested, not healthy
        models = await ol_prov.list_models()
        assert models == ["gpt-oss:120b"]
        assert ol_prov.discovery_ok is True
        assert ol_prov.inference_status == "configured_untested"

        # 402 is terminal/non-retryable -> zero extra retries
        with pytest.raises(ProviderError) as exc_info:
            await ol_prov.complete([{"role": "user", "content": "hi"}])
        assert exc_info.value.code == "upstream_billing_required"
        assert attempts["ollama_chat"] == 1
        assert ol_prov.inference_status == "unavailable_billing"

        # OpenRouter retries once on 429 and succeeds
        res = await router.complete([{"role": "user", "content": "hi"}])
        assert res.provider == "openrouter"
        assert attempts["openrouter_chat"] == 2
        assert or_prov.inference_status == "healthy"

        app = create_app(db_path=tmp_path / "prov.db", storage_root=tmp_path / "runs")
        app.state.provider_router = router
        client = TestClient(app)
        status_payload = client.get("/api/providers/status").json()
        assert status_payload["providers"]["openrouter"]["inference_status"] == "healthy"
        assert status_payload["providers"]["ollama_cloud"]["discovery_ok"] is True
        assert (
            status_payload["providers"]["ollama_cloud"]["inference_status"] == "unavailable_billing"
        )


def test_ob6_tigris_config_validation_and_fallback_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STORAGE_BACKEND", "tigris")
    monkeypatch.delenv("TIGRIS_BUCKET", raising=False)
    monkeypatch.delenv("BUCKET_NAME", raising=False)
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY", raising=False)

    with pytest.raises(TigrisConfigError):
        TigrisStore.validate_config()

    # Fallback activates cleanly when Tigris env vars are absent
    store = select_storage_backend(storage_root=tmp_path, hmac_key="test-hmac")
    assert isinstance(store, LocalHMACStore)
    assert store.supports_recurring is False

    # Setting BUCKET_NAME + AWS_REGION + credentials selects TigrisStore
    monkeypatch.setenv("BUCKET_NAME", "terrabase")
    monkeypatch.setenv("AWS_REGION", "auto")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://t3.storage.dev")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "key-id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret-key")
    assert TigrisStore.missing_env_vars() == []

    class DummyClient:
        pass

    monkeypatch.setattr("services.storage.tigris.boto3.client", lambda *a, **kw: DummyClient())
    selected = select_storage_backend(storage_root=tmp_path, hmac_key="test-hmac")
    assert isinstance(selected, TigrisStore)
    assert selected.bucket == "terrabase"
    assert selected.region_name == "auto"

    # Client init error falls back safely to LocalHMACStore without crashing
    def boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("transient s3 init error")

    monkeypatch.setattr("services.storage.tigris.boto3.client", boom)
    fallback = select_storage_backend(storage_root=tmp_path, hmac_key="test-hmac")
    assert isinstance(fallback, LocalHMACStore)

    # Verify SHA-256 metadata attached on Tigris put
    seen_puts: list[dict] = []

    class RecordingS3:
        def put_object(self, **kwargs) -> None:
            seen_puts.append(kwargs)

        def delete_object(self, **kwargs) -> None:
            pass

    tstore = TigrisStore(bucket="bkt", s3_client=RecordingS3())
    key = tstore.put("alice", "job-9", "out.nc", b"payload")
    assert key == "alice/job-9/out.nc"
    assert seen_puts[0]["Metadata"]["sha256"]
    assert tstore.cleanup_job("alice", "job-9", ["out.nc"]) == 1


def test_ob5_github_workflow_yaml_and_schedule_lifecycle(tmp_path: Path) -> None:
    wf_path = ROOT / ".github" / "workflows" / "sprite-trigger.yml"
    parsed = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    # PyYAML parses `on:` key as True or "on"
    on_block = parsed.get("on") if "on" in parsed else parsed.get(True)
    assert "workflow_dispatch" in on_block
    assert "schedule" not in on_block  # Must remain disabled until explicit approval
    step_text = json.dumps(parsed)
    assert "X-Trigger-Secret" in step_text
    assert "X-Idempotency-Key" in step_text
    assert "SPRITE_API_TOKEN" in step_text

    app = create_app(db_path=tmp_path / "sched_lc.db", storage_root=tmp_path / "runs")
    client = TestClient(app)
    headers = session_cookie_header(app, "alice")

    r_create = client.post(
        "/api/schedules?allow_local_degraded=true",
        headers=headers,
        json={
            "schedule_id": "sched-lc-1",
            "name": "Oaxaca Monitor",
            "collection_id": "C2202497474-LPCLOUD",
            "region_label": "Oaxaca",
            "bbox": [-98.5, 15.6, -93.8, 18.7],
            "confirmed": True,
        },
    )
    assert r_create.status_code == 200
    assert r_create.json()["version"] == 1

    # Pause -> Resume -> Modify -> Cancel with optimistic locking
    r_pause = client.post("/api/schedules/sched-lc-1/pause?expected_version=1", headers=headers)
    assert r_pause.status_code == 200
    assert r_pause.json()["state"] == "paused"

    # Stale version rejected with 409
    assert (
        client.post(
            "/api/schedules/sched-lc-1/resume?expected_version=1", headers=headers
        ).status_code
        == 409
    )
    r_res = client.post("/api/schedules/sched-lc-1/resume?expected_version=2", headers=headers)
    assert r_res.status_code == 200
    assert r_res.json()["state"] == "active"

    r_mod = client.patch(
        "/api/schedules/sched-lc-1",
        headers=headers,
        json={"expected_version": 3, "cadence": "weekly"},
    )
    assert r_mod.status_code == 200
    assert r_mod.json()["definition"]["cadence"] == "weekly"

    r_can = client.post("/api/schedules/sched-lc-1/cancel?expected_version=4", headers=headers)
    assert r_can.status_code == 200
    assert r_can.json()["state"] == "canceled"
