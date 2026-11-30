"""Step 7 external trigger verification, idempotency dedup, missed-run, and breaker tests."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from services.agent.app import create_app
from services.agent.context import StateStore
from services.data.earthaccess_client import CircuitBreaker
from services.scheduler.models import TriggerEvent
from services.scheduler.runner import ScheduleRunner
from services.scheduler.trigger import TriggerAuthError, TriggerValidationError, verify
from tests.auth_helpers import session_cookie_header


def test_trigger_verify_constant_time_and_uuid4() -> None:
    body = json.dumps(
        {
            "schedule_id": "sched-1",
            "run_key": "rk-1",
            "fired_at": "2026-11-27T12:00:00Z",
        }
    ).encode("utf-8")
    good_headers = {
        "X-Trigger-Secret": "my-secret",
        "X-Idempotency-Key": str(uuid.uuid4()),
    }
    ev = verify(good_headers, body, expected_secret="my-secret")
    assert ev.schedule_id == "sched-1"

    with pytest.raises(TriggerAuthError):
        verify(
            {"X-Trigger-Secret": "wrong", "X-Idempotency-Key": str(uuid.uuid4())},
            body,
            expected_secret="my-secret",
        )

    with pytest.raises(TriggerValidationError):
        verify(
            {"X-Trigger-Secret": "my-secret", "X-Idempotency-Key": "not-a-uuid"},
            body,
            expected_secret="my-secret",
        )


def test_schedule_dedup_missed_run_incremental_and_breaker_parking(tmp_path: Path) -> None:
    store = StateStore(db_path=tmp_path / "sched.db")
    now = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
    store.create_schedule(
        "sched-1",
        "alice",
        {"cadence": "daily", "collection_id": "C2565807736-LPCLOUD"},
        tz="America/Mexico_City",
        next_run_at=now.isoformat(),
    )
    runner = ScheduleRunner(store=store, missed_grace_minutes=30)

    # 1. On-time trigger with 2 granules
    ev1 = TriggerEvent(
        schedule_id="sched-1",
        run_key="rk-day1",
        fired_at=now + timedelta(minutes=5),
        idempotency_key=str(uuid.uuid4()),
    )
    r1 = runner.execute(ev1, observed_granule_ids=["G1", "G2"])
    assert r1.state == "succeeded"
    assert r1.deduped is False
    assert r1.new_granules == ["G1", "G2"]

    # 2. Duplicate trigger within 24h collapses to 1 run
    r1_dup = runner.execute(ev1, observed_granule_ids=["G1", "G2"])
    assert r1_dup.deduped is True
    assert r1_dup.run_id == r1.run_id

    # 3. Missed window (> 30 min past next_run_at) -> skipped with notice, no bulk catch-up
    sched = store.get_schedule("alice", "sched-1")
    assert sched is not None
    next_dt = datetime.fromisoformat(sched["next_run_at"])
    ev_late = TriggerEvent(
        schedule_id="sched-1",
        run_key="rk-day2-late",
        fired_at=next_dt + timedelta(hours=3),
        idempotency_key=str(uuid.uuid4()),
    )
    r_late = runner.execute(ev_late)
    assert r_late.state == "missed_skipped"
    assert r_late.missed_window is True
    assert "Missed scheduled window" in (r_late.notice or "")

    # 4. Open circuit breaker -> parked, retries skipped
    breaker = CircuitBreaker(failure_threshold=1)
    breaker.record_failure()
    parked_runner = ScheduleRunner(store=store, breaker=breaker)
    ev_park = TriggerEvent(
        schedule_id="sched-1",
        run_key="rk-day3",
        fired_at=next_dt + timedelta(days=1),
        idempotency_key=str(uuid.uuid4()),
    )
    r_park = parked_runner.execute(ev_park)
    assert r_park.state == "parked"


def test_trigger_endpoint_http_contracts(tmp_path: Path) -> None:
    app = create_app(
        db_path=tmp_path / "trig.db",
        storage_root=tmp_path / "runs",
        trigger_secret="super-secret",
    )
    client = TestClient(app)
    r_create = client.post(
        "/api/schedules?allow_local_degraded=true",
        headers=session_cookie_header(app, "alice"),
        json={
            "schedule_id": "sched-http-1",
            "name": "Oaxaca Daily",
            "collection_id": "C2565807736-LPCLOUD",
            "region_label": "Oaxaca",
            "bbox": [-98.5, 15.6, -93.8, 18.7],
            "confirmed": True,
        },
    )
    assert r_create.status_code == 200

    # Bad secret -> 401
    r_bad = client.post(
        "/trigger",
        headers={"X-Trigger-Secret": "wrong", "X-Idempotency-Key": str(uuid.uuid4())},
        json={
            "schedule_id": "sched-http-1",
            "run_key": "rk-http-1",
            "fired_at": "2026-11-27T12:00:00Z",
        },
    )
    assert r_bad.status_code == 401

    # Valid trigger -> 200, then replay -> deduped=True
    payload = {
        "schedule_id": "sched-http-1",
        "run_key": "rk-http-1",
        "fired_at": "2026-11-27T12:05:00Z",
    }
    r_ok1 = client.post(
        "/trigger",
        headers={"X-Trigger-Secret": "super-secret", "X-Idempotency-Key": str(uuid.uuid4())},
        json=payload,
    )
    assert r_ok1.status_code == 200
    assert r_ok1.json()["deduped"] is False

    r_ok2 = client.post(
        "/trigger",
        headers={"X-Trigger-Secret": "super-secret", "X-Idempotency-Key": str(uuid.uuid4())},
        json=payload,
    )
    assert r_ok2.status_code == 200
    assert r_ok2.json()["deduped"] is True
    assert r_ok2.json()["run_id"] == r_ok1.json()["run_id"]
