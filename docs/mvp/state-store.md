# OB-8 — State Store Persistence & Cold-Start Recovery Verification

Date: 2026-11-28 UTC
Selected Store: **SQLite in WAL mode** (`services/agent/context.py`, `/home/sprite/terraagent/runs/terraagent_state.db`)
Status: **PASS (Live Cold-Wake Lifecycle, Service Restart, & Interrupted-Task Recovery Verified)**

## 1. Live Sprite Cold-Wake & Public URL Verification (`terragent`, `2026-11-28T02:39Z`)

- **Pre-wake state (`02:39:04Z`, ~9h idle)**: `sprite info -s terragent` reported `Status: cold`; checkpoints `v1`, `v2`, `v3` intact.
- **Public URL wake probe (`02:39:16Z`)**: `curl -sS -D - https://terragent-b6zq4.sprites.app/health` returned **`HTTP/2 302`** in **`0.846s`** (`fly-request-id: 01M8G0AVTRENR6M82VR6FRQ3QY-dfw`), redirecting to `https://sprites.dev/auth/sprite?...` per `url-auth: sprite`. Immediately afterward, `sprite info` reported `Status: warm`, `Last running: 2026-11-28T02:39:11Z`.
- **Cold-wake readiness (`02:39:38Z`–`02:39:39Z`, `1.37s` total)**: `sprite exec` woke `terragent`; `sprite-env services list` showed `web` `running`; `GET http://127.0.0.1:8080/health` returned **`HTTP 200`** (`{"status":"ok","storage_backend":"local_hmac","supports_recurring":false}`).
- **SQLite WAL Survival**: `PRAGMA journal_mode` confirmed `wal`; 9-hour-old `conv-live-oaxaca-01` slots (`{'month': '2024-08', 'place_name': 'Oaxaca, Mexico', 'scientific_intent': 'MODIS surface reflectance'}`) and unconfirmed `PlanCard` (`plan-bac8e5ea389c`) survived cold sleep intact.

## 2. Interrupted-Task Recovery & Idempotent Retry (Local Implementation)

- `StateStore.recover_interrupted_tasks()` runs at FastAPI startup (`create_app()`), detecting tasks left in `running` state after crash/sleep, transitioning them to `failed` with `interrupted_on_restart` (`recoverable: true`), and logging `task_interrupted_recovered` in `audit_log`.
- `POST /api/jobs/{job_id}/retry` calls `StateStore.retry_interrupted_task()`, idempotently re-queuing the existing `job_id` without creating duplicate task rows. Verified in `tests/test_recovery_and_limits.py::test_ob8_interrupted_task_recovery_and_idempotent_retry`.
