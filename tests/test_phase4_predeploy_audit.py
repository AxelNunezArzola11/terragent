"""Phase 4 security, owner-cookie auth, concurrency, schema upgrade, and workflow tests."""

from __future__ import annotations

import base64
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from services.agent.app import (
    SESSION_COOKIE_NAME,
    create_app,
    hash_owner_password,
    sign_session_token,
    verify_session_token,
)
from services.agent.context import StateStore
from services.agent.router import OpenRouterConnectorProvider, ProviderError, ProviderRouter
from services.agent.schemas import BudgetConfig, JobState
from tests.auth_helpers import session_cookie_header
from tests.test_phase4_conversational_and_ai import _seed_oaxaca_plan


def test_owner_cookie_login_session_revocation_rate_limit_and_spoof_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.delenv("TERRAAGENT_OWNER_PASSWORD_HASH", raising=False)
    monkeypatch.delenv("TERRAAGENT_OWNER_ACCESS_KEY", raising=False)
    monkeypatch.delenv("TERRAAGENT_SESSION_SECRET", raising=False)
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("TRIGGER_SHARED_SECRET", "trig-secret-audit")

    # 1. Fail closed when owner credentials are NOT configured
    unconf_app = create_app(
        db_path=tmp_path / "unconf.db",
        storage_root=tmp_path / "runs_unconf",
        hmac_key="hmac-k",
    )
    unconf_client = TestClient(unconf_app)
    assert unconf_client.get("/api/auth/config").json()["owner_auth_configured"] is False
    assert (
        unconf_client.post("/api/auth/login", json={"password": "any-password"}).status_code == 503
    )
    assert unconf_client.get("/api/auth/session").status_code == 401
    # Raw X-User-Id alone MUST ALWAYS be rejected with 401 (no demo-user fallback)
    assert unconf_client.get("/api/jobs", headers={"X-User-Id": "alice"}).status_code == 401

    # 2. Configure PBKDF2-HMAC-SHA256 owner verifier
    pw = "Correct-Owner-Passphrase-2026!"
    pw_hash = hash_owner_password(pw)
    app = create_app(
        db_path=tmp_path / "auth.db",
        storage_root=tmp_path / "runs",
        hmac_key="hmac-k",
        session_secret="dedicated-session-signing-secret",
        owner_password_hash=pw_hash,
        owner_user_id="nunez-arzola-axel",
        cookie_secure=True,
    )
    client = TestClient(app)

    assert client.get("/api/auth/config").json()["owner_auth_configured"] is True
    assert client.get("/api/auth/session").status_code == 401
    assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401

    # 3. Successful owner login sets HttpOnly, Secure, SameSite=lax cookie
    login_res = client.post("/api/auth/login", json={"password": pw})
    assert login_res.status_code == 200
    body = login_res.json()
    assert body["authenticated"] is True
    assert body["user_id"] == "nunez-arzola-axel"
    assert "token" not in json.dumps(body).lower()
    assert "dedicated-session-signing-secret" not in json.dumps(body)

    set_cookie = login_res.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE_NAME}=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "Secure" in set_cookie
    assert "SameSite=lax" in set_cookie.replace("SameSite=Lax", "SameSite=lax")
    assert "Path=/" in set_cookie

    # Extract raw cookie value & keep copy to test revocation replay
    cookie_val = login_res.cookies[SESSION_COOKIE_NAME]
    client.cookies.set(SESSION_COOKIE_NAME, cookie_val)

    # 4. Authenticated session works cleanly; spoofing mismatched X-User-Id -> 403
    sess = client.get("/api/auth/session")
    assert sess.status_code == 200
    assert sess.json()["user_id"] == "nunez-arzola-axel"
    assert client.get("/api/jobs").status_code == 200
    assert client.get("/api/jobs", headers={"X-User-Id": "evil-user"}).status_code == 403

    # 5. Tampered / invalid signature / expired token MUST return 401
    assert (
        client.get(
            "/api/jobs",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}=tampered.sig"},
        ).status_code
        == 401
    )
    payload_part, sig_part = cookie_val.rsplit(".", 1)
    forged_payload = base64.urlsafe_b64encode(
        json.dumps({"sub": "admin", "jti": "x", "exp": int(time.time()) + 600}).encode("utf-8")
    ).decode("ascii")
    assert (
        client.get(
            "/api/jobs",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}={forged_payload}.{sig_part}"},
        ).status_code
        == 401
    )

    expired_token = sign_session_token("alice", "dedicated-session-signing-secret", ttl_s=1)
    assert (
        verify_session_token(
            expired_token, "dedicated-session-signing-secret", now=int(time.time()) + 120
        )
        is None
    )
    old_client = TestClient(app)
    assert (
        old_client.get(
            "/api/jobs",
            headers={"X-Session-Token": "forged.token"},
        ).status_code
        == 401
    )

    # 6. Logout revokes jti in SQLite so replaying the old cookie returns 401
    logout_res = client.post("/api/auth/logout")
    assert logout_res.status_code == 200
    assert logout_res.json()["authenticated"] is False
    assert client.get("/api/auth/session").status_code == 401
    assert (
        TestClient(app)
        .get("/api/jobs", headers={"Cookie": f"{SESSION_COOKIE_NAME}={cookie_val}"})
        .status_code
        == 401
    )

    # 7. Repeated wrong logins trigger HTTP 429 rate limit
    rl_client = TestClient(app)
    for _ in range(10):
        assert rl_client.post("/api/auth/login", json={"password": "bad"}).status_code == 401
    assert rl_client.post("/api/auth/login", json={"password": "bad"}).status_code == 429


def test_credentialed_cors_and_security_headers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("CORS_ALLOW_ORIGINS", "https://terragent-b6zq4.sprites.app")

    app = create_app(db_path=tmp_path / "cors.db", storage_root=tmp_path / "runs")
    client = TestClient(app)

    r_ok = client.options(
        "/api/auth/session",
        headers={
            "Origin": "https://terragent-b6zq4.sprites.app",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.headers.get("access-control-allow-origin") == "https://terragent-b6zq4.sprites.app"
    assert r_ok.headers.get("access-control-allow-credentials") == "true"

    r_bad = client.get("/health", headers={"Origin": "https://evil.example"})
    assert r_bad.status_code == 200
    assert "access-control-allow-origin" not in {k.lower() for k in r_bad.headers}
    assert r_bad.headers.get("x-content-type-options") == "nosniff"
    assert r_bad.headers.get("x-frame-options") == "DENY"
    assert r_bad.headers.get("referrer-policy") == "strict-origin-when-cross-origin"

    r_api = client.get("/api/auth/config")
    assert r_api.headers.get("cache-control") == "no-store"


def test_cross_user_isolation_across_plans_jobs_retry_cancel_and_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    app = create_app(db_path=tmp_path / "iso.db", storage_root=tmp_path / "runs")
    _seed_oaxaca_plan(app.state.store, "alice", "plan-alice-only", with_url=False)
    app.state.store.create_task(
        "alice",
        {"execution_path": "earthaccess_local"},
        "idem-alice-1",
        plan_id="plan-alice-only",
        job_id="job-alice-1",
    )
    app.state.store.update_task(
        "alice",
        "job-alice-1",
        artifacts=[{"label": "geotiff", "filename": "a.tif", "rel_path": "out/a.tif", "bytes": 4}],
    )
    client = TestClient(app)

    bob_hdr = session_cookie_header(app, "bob")
    assert (
        client.post(
            "/api/confirm", headers=bob_hdr, json={"plan_id": "plan-alice-only"}
        ).status_code
        == 404
    )
    assert client.get("/api/jobs/job-alice-1", headers=bob_hdr).status_code == 404
    assert client.post("/api/jobs/job-alice-1/retry", headers=bob_hdr).status_code == 404
    assert client.post("/api/jobs/job-alice-1/cancel", headers=bob_hdr).status_code == 404
    assert client.get("/api/jobs/job-alice-1/artifacts", headers=bob_hdr).status_code == 404
    assert (
        client.get("/api/jobs/job-alice-1/artifacts/geotiff/download", headers=bob_hdr).status_code
        == 404
    )
    assert client.get("/api/admin/metrics").status_code == 401
    assert client.post("/trigger", json={}).status_code == 401


def test_orphaned_queued_task_recovers_on_boot_and_releases_concurrency_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    db = tmp_path / "queued_crash.db"
    st = StateStore(db_path=db, kek="q-kek")
    st.create_task("alice", {"execution_path": "earthaccess_local"}, "idem-q", job_id="job-q-1")
    st.close()

    app = create_app(db_path=db, storage_root=tmp_path / "runs", hmac_key="q-kek")
    assert len(app.state.recovered_on_boot) == 1
    assert app.state.recovered_on_boot[0]["job_id"] == "job-q-1"
    assert app.state.recovered_on_boot[0]["state"] == "failed"
    assert app.state.store.count_active_tasks() == 0


def test_sqlite_thread_safety_and_atomic_concurrency_cap_no_half_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("JOB_MAX_CONCURRENT_TASKS", "2")

    app = create_app(db_path=tmp_path / "thread.db", storage_root=tmp_path / "runs")
    _seed_oaxaca_plan(app.state.store, "alice", "p-cap-1", with_url=False)
    _seed_oaxaca_plan(app.state.store, "alice", "p-cap-2", with_url=False)
    _seed_oaxaca_plan(app.state.store, "alice", "p-cap-3", with_url=False)

    client = TestClient(app)
    hdr = session_cookie_header(app, "alice")
    assert client.post("/api/confirm", headers=hdr, json={"plan_id": "p-cap-1"}).status_code == 200
    assert client.post("/api/confirm", headers=hdr, json={"plan_id": "p-cap-2"}).status_code == 200
    assert client.post("/api/confirm", headers=hdr, json={"plan_id": "p-cap-3"}).status_code == 429
    # Rejected plan MUST remain unconfirmed cleanly
    p3 = app.state.store.get_plan("alice", "p-cap-3")
    assert p3 is not None and p3["confirmed"] is False

    # Exercise concurrent reads & writes across threads on the shared StateStore
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            for j in range(5):
                app.state.store.record_metric(
                    task_id=f"t-{idx}-{j}",
                    user_id="alice",
                    status="completed",
                    queue_delay_s=0.01 * j,
                )
                app.state.store.list_tasks("alice")
        except Exception as exc:  # pragma: no cover
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert errors == []
    assert app.state.store.summarize_metrics()["completed_scientific_tasks"] == 30


def test_v12_sqlite_schema_upgrade_is_idempotent_and_preserves_existing_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")

    # Build an exact copy of live v12 schema (without Phase 4 ALTER columns or revoked_sessions)
    db = tmp_path / "v12_clone.db"
    con = sqlite3.connect(str(db))
    con.executescript(
        """
        PRAGMA journal_mode=WAL;
        CREATE TABLE conversations (
            user_id TEXT NOT NULL, id TEXT NOT NULL,
            slots TEXT NOT NULL DEFAULT '{}', updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, id)
        );
        CREATE TABLE plans (
            plan_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
            payload TEXT NOT NULL, confirmed INTEGER NOT NULL DEFAULT 0,
            confirmed_job_id TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE tasks (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, plan_id TEXT,
            definition TEXT NOT NULL, state TEXT NOT NULL, idempotency_key TEXT UNIQUE NOT NULL,
            progress_pct INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '',
            result_urls TEXT NOT NULL DEFAULT '[]', manifest_path TEXT,
            report_path TEXT, provenance_path TEXT, errors TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE execution_metrics (
            id TEXT PRIMARY KEY, task_id TEXT NOT NULL, tenant_hash TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
            collection_id TEXT NOT NULL DEFAULT '', granule_ids TEXT NOT NULL DEFAULT '[]',
            started_at TEXT NOT NULL, finished_at TEXT, start_type TEXT NOT NULL DEFAULT 'unknown',
            input_tokens INTEGER, output_tokens INTEGER, total_tokens INTEGER,
            downloaded_bytes INTEGER NOT NULL DEFAULT 0, output_bytes INTEGER NOT NULL DEFAULT 0,
            processing_duration_s REAL, inference_duration_s REAL,
            retry_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL, error_category TEXT,
            storage_backend TEXT NOT NULL DEFAULT 'local_hmac',
            observed_cost_usd REAL, estimated_cost_usd REAL,
            scientific_validation_status TEXT NOT NULL DEFAULT 'unverified',
            created_at TEXT NOT NULL
        );
        INSERT INTO conversations VALUES (
            'u1', 'conv-live-oaxaca-01', '{"place_name":"Oaxaca"}', '2026-11-27T00:00:00Z'
        );
        INSERT INTO plans VALUES (
            'plan-bac8e5ea389c', 'u1', 'conv-live-oaxaca-01', '{}', 0, NULL,
            '2026-11-27T00:00:00Z'
        );
        INSERT INTO execution_metrics (
            id, task_id, tenant_hash, status, started_at, created_at
        ) VALUES (
            'met-job-vnp13a3', 'job-vnp13a3-oaxaca-202408', 'abc123',
            'completed', '2026-11-29T00:00:00Z', '2026-11-29T00:00:00Z'
        );
        """
    )
    con.commit()
    con.close()

    # Boot twice to prove idempotent restart upgrades
    app1 = create_app(db_path=db, storage_root=tmp_path / "runs")
    app1.state.store.close()
    app2 = create_app(db_path=db, storage_root=tmp_path / "runs")

    check_con = sqlite3.connect(str(db))
    tables = {
        r[0]
        for r in check_con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    assert "revoked_sessions" in tables
    task_cols = {r[1] for r in check_con.execute("PRAGMA table_info(tasks)").fetchall()}
    metric_cols = {
        r[1] for r in check_con.execute("PRAGMA table_info(execution_metrics)").fetchall()
    }
    assert {
        "stage",
        "stage_events",
        "artifacts",
        "scientific_summary",
        "validation_status",
    }.issubset(task_cols)
    assert {
        "queue_delay_s",
        "download_duration_s",
        "validation_duration_s",
        "upload_duration_s",
    }.issubset(metric_cols)
    assert (
        check_con.execute(
            "SELECT COUNT(*) FROM conversations WHERE id='conv-live-oaxaca-01'"
        ).fetchone()[0]
        == 1
    )
    assert (
        check_con.execute(
            "SELECT COUNT(*) FROM plans WHERE plan_id='plan-bac8e5ea389c'"
        ).fetchone()[0]
        == 1
    )
    assert app2.state.store.summarize_metrics()["completed_scientific_tasks"] == 1
    check_con.close()
    app2.state.store.close()


def test_retry_enforces_concurrency_cap_and_reconciles_existing_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("JOB_MAX_CONCURRENT_TASKS", "1")

    workflow_calls: list[str] = []

    def fake_workflow(**kwargs: object) -> dict[str, object]:
        workflow_calls.append(str(kwargs.get("job_id")))
        return {"uploaded": {}, "validation": {"all_passed": True}, "summary": {}}

    app = create_app(
        db_path=tmp_path / "retry.db",
        storage_root=tmp_path / "runs",
        workflow_fn=fake_workflow,
    )
    _seed_oaxaca_plan(app.state.store, "alice", "plan-retry-1", with_url=True)
    app.state.store.create_task(
        "alice",
        {"execution_path": "earthaccess_local"},
        "idem-active",
        job_id="job-active-1",
    )
    app.state.store.create_task(
        "alice",
        {"execution_path": "earthaccess_local"},
        "idem-failed",
        plan_id="plan-retry-1",
        job_id="job-failed-1",
    )
    app.state.store.update_task(
        "alice",
        "job-failed-1",
        state=JobState.FAILED,
        message="Interrupted before completion",
    )
    client = TestClient(app)
    hdr = session_cookie_header(app, "alice")

    # Active count == 1 reaches limit 1 -> retry must be refused with HTTP 429 and remain failed
    r_cap = client.post("/api/jobs/job-failed-1/retry", headers=hdr)
    assert r_cap.status_code == 429
    failed_task = app.state.store.get_task("alice", "job-failed-1")
    assert failed_task is not None and failed_task["state"] == "failed"

    # Cancel active slot, then put verified manifest+output in storage -> retry reconciles cleanly
    assert client.post("/api/jobs/job-active-1/cancel", headers=hdr).status_code == 200
    app.state.storage.put("alice", "job-failed-1", "out/manifest.json", b'{"ok":true}')
    app.state.store.update_task(
        "alice",
        "job-failed-1",
        artifacts=[
            {
                "label": "manifest",
                "filename": "manifest.json",
                "rel_path": "out/manifest.json",
                "bytes": 11,
                "sha256": "abc",
                "verified": True,
            }
        ],
    )
    r_rec = client.post("/api/jobs/job-failed-1/retry", headers=hdr)
    assert r_rec.status_code == 200
    assert r_rec.json()["state"] == "succeeded"
    assert workflow_calls == []


def test_cross_user_isolation_includes_conversations_schedules_edl_and_local_dl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")

    app = create_app(db_path=tmp_path / "full_iso.db", storage_root=tmp_path / "runs")
    app.state.store.upsert_conversation_slots("alice", "shared-conv", {"place_name": "Oaxaca"})
    assert app.state.store.get_conversation_slots("bob", "shared-conv") == {}

    app.state.store.create_schedule(
        "sched-alice-1",
        "alice",
        {"collection_id": "C1", "cadence": "daily"},
        "UTC",
    )
    app.state.store.create_task(
        "alice",
        {"execution_path": "earthaccess_local"},
        "idem-dl",
        job_id="job-dl-1",
    )
    app.state.storage.put("alice", "job-dl-1", "out/ndvi.tif", b"TIFF")
    app.state.store.update_task(
        "alice",
        "job-dl-1",
        validation_status="passed",
        artifacts=[
            {
                "label": "geotiff",
                "filename": "ndvi.tif",
                "rel_path": "out/ndvi.tif",
                "bytes": 4,
                "sha256": "deadbeef",
                "verified": True,
            }
        ],
    )

    client = TestClient(app)
    alice_hdr = session_cookie_header(app, "alice")
    bob_hdr = session_cookie_header(app, "bob")

    # Bob cannot see Alice's EDL credentials
    assert (
        client.post(
            "/api/settings/edl",
            headers=alice_hdr,
            json={"username": "alice_edl", "password": "secret"},
        ).status_code
        == 200
    )
    assert client.get("/api/settings/edl", headers=bob_hdr).json()["enrolled"] is False

    # Bob cannot see or mutate Alice's schedules
    assert client.get("/api/schedules", headers=bob_hdr).json()["schedules"] == []
    assert (
        client.post(
            "/api/schedules/sched-alice-1/pause?expected_version=1", headers=bob_hdr
        ).status_code
        == 404
    )
    assert (
        client.patch(
            "/api/schedules/sched-alice-1",
            headers=bob_hdr,
            json={"expected_version": 1, "cadence": "weekly"},
        ).status_code
        == 404
    )

    # Signed local URL generated for Alice cannot be downloaded by Bob
    dl_meta = client.get("/api/jobs/job-dl-1/artifacts/geotiff/download", headers=alice_hdr)
    assert dl_meta.status_code == 200
    signed_url = dl_meta.json()["download_url"]
    assert client.get(signed_url, headers=bob_hdr).status_code == 404
    assert client.get(signed_url, headers=alice_hdr).status_code == 200

    # Validation-failed jobs must block artifact download links with 409
    app.state.store.update_task("alice", "job-dl-1", validation_status="failed")
    assert (
        client.get("/api/jobs/job-dl-1/artifacts/geotiff/download", headers=alice_hdr).status_code
        == 409
    )


def test_github_actions_workflow_safety_invariants() -> None:
    wf_path = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "sprite-trigger.yml"
    content = wf_path.read_text(encoding="utf-8")

    assert "workflow_dispatch:" in content
    assert re.search(r"^\s*schedule\s*:", content, flags=re.MULTILINE) is None
    assert "permissions:\n  contents: read" in content

    # Verify zero `${{ inputs.` expressions inside `run:` shell scripts (prevents injection)
    in_run = False
    run_indent = 0
    for line in content.splitlines():
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if re.match(r"run:\s*\|", stripped):
            in_run = True
            run_indent = indent
            continue
        if in_run:
            if stripped and indent <= run_indent:
                in_run = False
            else:
                assert "${{ inputs." not in line, f"Unsafe input interpolation in run: {line}"


@pytest.mark.asyncio
async def test_openrouter_error_sanitization_and_all_fail_behavior() -> None:
    secret_connector = "conn-secret-99999"
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content.decode("utf-8"))
            model = body["model"]
            seen_models.append(model)
            if model == "m1-empty":
                return httpx.Response(
                    200,
                    json={"model": model, "choices": [{"message": {"content": "   "}}]},
                )
            if model == "m2-network":
                raise httpx.ConnectError("Connection reset", request=request)
            if model == "m3-ok":
                return httpx.Response(
                    200,
                    json={
                        "model": model,
                        "choices": [{"message": {"content": '{"status":"ok"}'}}],
                        "usage": {"total_tokens": 12},
                    },
                )
        raise httpx.ConnectError("Unreachable", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        prov = OpenRouterConnectorProvider(
            connector_id=secret_connector,
            model="m1-empty",
            fallback_models=("m2-network", "m3-ok"),
            gateway_base="https://api.sprites.dev/v1/gateway",
            http_client=http,
        )
        res = await prov.complete([{"role": "user", "content": "test"}])
        assert res.model == "m3-ok"
        assert res.fallback_used is True
        assert seen_models == ["m1-empty", "m2-network", "m3-ok"]

        # Unhealthy models m1-empty & m2-network remain skipped on cooldown
        seen_models.clear()
        res2 = await prov.complete([{"role": "user", "content": "test2"}])
        assert res2.model == "m3-ok"
        assert seen_models == ["m3-ok"]

        # When all models fail, error message must sanitize connector ID / gateway URL
        failing = OpenRouterConnectorProvider(
            connector_id=secret_connector,
            model="m2-network",
            fallback_models=("m1-empty",),
            gateway_base="https://api.sprites.dev/v1/gateway",
            http_client=http,
        )
        router = ProviderRouter(
            providers={"openrouter": failing},
            order=("openrouter",),
            budget=BudgetConfig(provider_max_retries=0),
            sleep_fn=None,
        )
        with pytest.raises(ProviderError) as exc_info:
            await router.complete([{"role": "user", "content": "fail"}])
        msg = exc_info.value.message
        assert secret_connector not in msg
        assert "api.sprites.dev" not in msg
        assert failing.last_error_detail is not None
        assert secret_connector not in failing.last_error_detail
