"""Regression tests for Phases E & F: sequential batches, resume, idempotency, and consolidation."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from services.agent.app import create_app
from services.agent.context import StateStore
from services.agent.executor import JobExecutor
from services.agent.schemas import BudgetConfig, JobState
from services.agent.tools import AgentToolset
from services.discovery.models import BBox
from services.processing.base import UnsupportedInput
from services.processing.scientific_runner import (
    _put_idempotent,
    consolidate_batch_scientific_outputs,
)
from services.storage.local import LocalHMACStore
from tests.auth_helpers import session_cookie_header


def _seed_multibatch_plan(
    store: StateStore,
    user_id: str,
    plan_id: str,
    *,
    collection_id: str = "C2631828309-LPCLOUD",
    batch_count: int = 3,
) -> dict[str, Any]:
    batches = [
        {
            "batch_index": i,
            "batch_id": f"batch-{i + 1:03d}",
            "time_start": f"2024-0{i + 1}-01T00:00:00+00:00",
            "time_end": f"2024-0{i + 1}-28T23:59:59+00:00",
            "estimated_granules": 1,
            "estimated_download_mb": 20.0,
            "estimated_storage_mb": 10.0,
            "estimated_wall_min": 2.0,
            "granule_ids": [f"G-{i + 1}"],
            "within_batch_budget": True,
        }
        for i in range(batch_count)
    ]
    payload = {
        "plan_id": plan_id,
        "conversation_id": "conv-mb",
        "user_id": user_id,
        "region_label": "Oaxaca, Mexico",
        "bbox": {"west": -96.95, "south": 16.85, "east": -96.55, "north": 17.20},
        "time_start": "2024-01-01T00:00:00+00:00",
        "time_end": f"2024-0{batch_count}-28T23:59:59+00:00",
        "collections": [],
        "selected_collection_id": collection_id,
        "granule_counts": {collection_id: batch_count},
        "confidence": "exact",
        "coverage": {
            "workload_plan": {
                "strategy": "monthly",
                "batch_count": batch_count,
                "total_estimated_download_mb": 20.0 * batch_count,
                "total_estimated_storage_mb": 10.0 * batch_count,
                "executable": True,
                "batches": batches,
            }
        },
        "resolution": {},
        "estimates": {
            "files": batch_count,
            "estimated_mb": 20.0 * batch_count,
            "estimated_wall_min": 6.0,
            "estimated_cost_usd": 0.0,
        },
        "method": "earthaccess_local",
        "limitations": [],
        "execution_path": "earthaccess_local",
        "output_formats": ["netcdf", "json"],
    }
    store.save_plan(plan_id, user_id, "conv-mb", payload)
    return store.get_plan(user_id, plan_id)  # type: ignore[return-value]


@pytest.mark.asyncio
async def test_sequential_execution_retry_resume_and_weighted_consolidation(tmp_path: Path) -> None:
    db = tmp_path / "batch_resume.db"
    runs_dir = tmp_path / "runs"
    store = StateStore(db_path=db, kek="batch-test-kek")
    obj_store = LocalHMACStore(root_dir=runs_dir, hmac_key="batch-test-kek")
    toolset = AgentToolset(
        store=store,
        budget=BudgetConfig(max_retries_per_batch=0, max_concurrent_batches=1),
        runs_root=runs_dir,
    )

    plan = _seed_multibatch_plan(store, "alice", "plan-mb-1", batch_count=3)
    task, deduped = toolset.submit_confirmed_job("alice", "plan-mb-1", "idem-mb-1")
    assert deduped is False
    job_id = task["job_id"]

    executed_calls: list[str] = []
    fail_second_batch_once = {"should_fail": True}
    max_in_flight = {"cur": 0, "peak": 0}

    def workflow_step(**kwargs):
        max_in_flight["cur"] += 1
        max_in_flight["peak"] = max(max_in_flight["peak"], max_in_flight["cur"])
        try:
            cov = kwargs["temporal_coverage"]
            executed_calls.append(cov)
            if "2024-02" in cov and fail_second_batch_once["should_fail"]:
                fail_second_batch_once["should_fail"] = False
                raise RuntimeError("Transient NASA download timeout")

            rel_prefix = kwargs.get("rel_prefix", "out")
            rel_path = f"{rel_prefix}/batch_summary.json"
            payload = f'{{"window": "{cov}"}}'.encode()
            obj_store.put("alice", job_id, rel_path, payload)
            sha = hashlib.sha256(payload).hexdigest()

            # Deliberately skewed pixel counts so weighted mean != simple average of means!
            # batch 1: 100 px @ mean 0.2 (sum=20); batch 2: 300 px @ mean 0.6 (sum=180);
            # batch 3: 100 px @ mean 0.2 (sum=20)
            # unweighted mean = (0.2+0.6+0.2)/3 = 0.33333; weighted = 220/500 = 0.44
            if "2024-02" in cov:
                px, mean_v, s_v, sq_v = 300, 0.6, 180.0, 108.0
            else:
                px, mean_v, s_v, sq_v = 100, 0.2, 20.0, 4.0

            return {
                "downloaded_bytes": 1024,
                "output_bytes": len(payload),
                "summary": {
                    "collection_id": kwargs["collection_id"],
                    "variable": "NDVI",
                    "units": "dimensionless",
                    "crs": "EPSG:4326",
                    "valid_pixel_count": px,
                    "missing_pixel_count": 0,
                    "valid_sum": s_v,
                    "valid_sum_sq": sq_v,
                    "mean": mean_v,
                    "min": mean_v,
                    "max": mean_v,
                    "granule_ids": [kwargs["granule"].concept_id],
                },
                "validation": {"all_passed": True},
                "uploaded": {
                    "summary": {
                        "label": "summary",
                        "filename": "batch_summary.json",
                        "rel_path": rel_path,
                        "bytes": len(payload),
                        "sha256": sha,
                        "verified": True,
                    }
                },
            }
        finally:
            max_in_flight["cur"] -= 1

    executor = JobExecutor(
        store=store, toolset=toolset, object_store=obj_store, workflow_fn=workflow_step
    )
    assert executor.enqueue("alice", job_id, plan) is True
    await executor.drain()

    # After batch 2 failed (max_retries_per_batch=0), batch 1 succeeded, batch 2 failed,
    # batch 3 stayed queued; consolidated outputs MUST NOT exist yet.
    failed_task = store.get_task("alice", job_id)
    assert failed_task is not None
    assert failed_task["state"] == JobState.FAILED.value
    assert not obj_store.exists("alice", job_id, "out/consolidated_summary.json")
    batches_mid = store.list_job_batches("alice", job_id)
    assert [b["state"] for b in batches_mid] == ["succeeded", "failed", "queued"]
    assert max_in_flight["peak"] == 1
    assert len(executed_calls) == 2

    # Resume via retry_interrupted_task -> skips already-succeeded batch 1!
    resumed = store.retry_interrupted_task("alice", job_id, object_store=obj_store)
    assert resumed is not None and resumed["state"] == JobState.QUEUED.value
    assert executor.enqueue("alice", job_id, plan) is True
    await executor.drain()

    done_task = store.get_task("alice", job_id)
    assert done_task is not None
    assert done_task["state"] == JobState.SUCCEEDED.value
    assert done_task["validation_status"] == "passed"
    # Batch 1 was NOT re-executed; only batch 2 and batch 3 ran on resume!
    assert len(executed_calls) == 4
    assert sum(1 for c in executed_calls if "2024-01" in c) == 1

    # Weighted mean must equal 0.44 (NOT unweighted 0.33333)
    assert done_task["scientific_summary"] is not None
    assert done_task["scientific_summary"]["mean"] == pytest.approx(0.44, abs=1e-4)
    assert (
        done_task["scientific_summary"]["aggregation_method"]
        == "valid_pixel_weighted_temporal_aggregation"
    )
    assert obj_store.exists("alice", job_id, "out/consolidated_summary.json")
    assert obj_store.exists("alice", job_id, "out/manifest.json")
    assert obj_store.exists("alice", job_id, "out/provenance.json")


def test_idempotent_upload_skips_duplicate_put_and_rejects_incompatible_consolidation(
    tmp_path: Path,
) -> None:
    store = StateStore(db_path=tmp_path / "idem.db", kek="idem-test-kek")
    obj_store = LocalHMACStore(root_dir=tmp_path / "runs", hmac_key="idem-test-kek")

    put_calls = {"count": 0}
    orig_put = obj_store.put

    def counted_put(user_id: str, job_id: str, rel_path: str, data: bytes) -> str:
        put_calls["count"] += 1
        return orig_put(user_id, job_id, rel_path, data)

    obj_store.put = counted_put  # type: ignore[method-assign]

    _, sha1, dedup1 = _put_idempotent(obj_store, "alice", "job-1", "out/test.json", b'{"ok":1}')
    _, sha2, dedup2 = _put_idempotent(obj_store, "alice", "job-1", "out/test.json", b'{"ok":1}')
    assert dedup1 is False
    assert dedup2 is True
    assert sha1 == sha2
    assert put_calls["count"] == 1

    # Incompatible units/CRS across batches must fail cleanly
    with pytest.raises(UnsupportedInput):
        consolidate_batch_scientific_outputs(
            store=store,
            object_store=obj_store,
            user_id="alice",
            job_id="job-1",
            collection_id="C2631828309-LPCLOUD",
            bbox=BBox(west=-96.95, south=16.85, east=-96.55, north=17.20),
            time_start="2024-01-01",
            time_end="2024-02-28",
            batch_records=[
                {
                    "batch_id": "batch-001",
                    "collection_id": "C2631828309-LPCLOUD",
                    "time_start": "2024-01-01",
                    "time_end": "2024-01-31",
                    "scientific_summary": {
                        "variable": "NDVI",
                        "units": "dimensionless",
                        "crs": "EPSG:4326",
                        "valid_pixel_count": 10,
                        "mean": 0.4,
                    },
                },
                {
                    "batch_id": "batch-002",
                    "collection_id": "C2631828309-LPCLOUD",
                    "time_start": "2024-02-01",
                    "time_end": "2024-02-28",
                    "scientific_summary": {
                        "variable": "NDVI",
                        "units": "Kelvin",
                        "crs": "EPSG:4326",
                        "valid_pixel_count": 10,
                        "mean": 0.5,
                    },
                },
            ],
            work_dir=tmp_path / "cons",
        )


def test_cross_user_isolation_and_restart_batch_recovery(tmp_path: Path) -> None:
    db = tmp_path / "restart_batches.db"
    store1 = StateStore(db_path=db, kek="restart-kek")
    _seed_multibatch_plan(store1, "alice", "plan-r1", batch_count=2)
    task, _ = store1.create_task("alice", {}, "idem-r1", plan_id="plan-r1", job_id="job-r1")
    store1.init_job_batches(
        user_id="alice",
        job_id="job-r1",
        collection_id="C2631828309-LPCLOUD",
        batches=[
            {
                "batch_index": 0,
                "batch_id": "batch-001",
                "time_start": "2024-01-01",
                "time_end": "2024-01-31",
            },
            {
                "batch_index": 1,
                "batch_id": "batch-002",
                "time_start": "2024-02-01",
                "time_end": "2024-02-28",
            },
        ],
    )
    store1.update_job_batch("alice", "job-r1", 0, state=JobState.SUCCEEDED)
    store1.update_job_batch("alice", "job-r1", 1, state=JobState.RUNNING)
    store1.update_task("alice", task["job_id"], state=JobState.RUNNING)
    store1.close()

    app = create_app(db_path=db, storage_root=tmp_path / "runs", hmac_key="restart-kek")
    batches_after = app.state.store.list_job_batches("alice", "job-r1")
    assert batches_after[0]["state"] == "succeeded"
    assert batches_after[1]["state"] == "failed"

    client = TestClient(app)
    bob_headers = session_cookie_header(app, "bob")
    assert client.get("/api/jobs/job-r1", headers=bob_headers).status_code == 404
    assert client.get("/api/jobs/job-r1/artifacts", headers=bob_headers).status_code == 404
    assert client.get("/api/jobs/job-r1").status_code == 401
