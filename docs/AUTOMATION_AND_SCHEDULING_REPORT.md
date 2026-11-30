# TerraAgent — Automation and Scheduling Report

Date: 2026-11-28 UTC  
Sprite: `terragent` (`https://terragent-b6zq4.sprites.app`, checkpoint `v10`)  
Recurring External Trigger Status: **Implemented & Locally/Live-Endpoint Verified; Recurring Schedule NOT Activated**

---

## 1. Trigger Architecture

Because Fly.io Sprites sleep to `cold` state when idle (`0/10 running` observed in Phase 0), TerraAgent avoids in-process cron loops and pairs:
1. **External Wake Trigger** (`.github/workflows/sprite-trigger.yml`): Uses GitHub Actions `workflow_dispatch` (with `schedule:` commented out until explicit approval) to POST an authenticated request to `SPRITE_TRIGGER_URL` (`https://terragent-b6zq4.sprites.app/trigger`) with `--retry 3 --retry-delay 5 --retry-all-errors`, waking `terragent` cleanly on demand.
2. **Persisted SQLite Schedule & Run Ledger** (`services/agent/context.py`, `services/scheduler/runner.py`):
   - `schedules` table stores `definition` (`cadence`, `timezone`, `collection_id`, `bbox`), `state` (`active`, `paused`, `canceled`, `parked`), optimistic-locking `version`, `last_run_at`, and `next_run_at` calculated timezone-aware via `compute_next_run()` (`ZoneInfo`).
   - `runs` table stores immutable trigger execution attempts indexed by unique composite `run_key` (`<schedule_id>:<run_key>`), supporting 24-hour duplicate collapse, missed-window policy (`missed_skipped` beyond `30`-minute grace window instead of silent bulk catch-up), incremental granule filtering, and circuit-breaker `parked` protection.

---

## 2. Idempotency, Authentication, & Security Guarantees

- **Trigger Authentication (`services/scheduler/trigger.py`)**:
  - Constant-time `hmac.compare_digest` check on `X-Trigger-Secret` header against `TRIGGER_SHARED_SECRET`. Missing/wrong secret returns HTTP **`401`**.
  - Optional `Authorization: Bearer ${{ secrets.SPRITE_API_TOKEN }}` header in `.github/workflows/sprite-trigger.yml` when Sprite proxy auth (`url-auth: sprite`) requires Fly bearer authentication.
  - Strict UUID v4 validation on `X-Idempotency-Key` (`400` on invalid UUID).
- **Retry Idempotency**: `.github/workflows/sprite-trigger.yml` generates `IDEM_KEY` and `RUN_KEY="gha-${GITHUB_RUN_ID}-${SCHEDULE_ID}"` once per workflow run and reuses both across `curl` retries so cold-wake retries never enqueue duplicate runs.
- **Required GitHub Secrets (Names Only — Never Values)**:
  - `SPRITE_TRIGGER_URL`
  - `TRIGGER_SHARED_SECRET`
  - `SPRITE_API_TOKEN` (required when Sprite URL retains `url-auth: sprite`)
  - Optional variable: `DEFAULT_SCHEDULE_ID`

---

## 3. Live Validation Results on `terragent` (`v10`, 2026-11-28 UTC)

### 3.1 Cold-Wake & Warm-Start Latency (Public URL & Internal API)
| Measurement | Method | Observed Result |
|---|---|---|
| **Cold-start public URL hit** (`cold` → Sprite proxy) | `curl` from host to `https://terragent-b6zq4.sprites.app/health` | HTTP `302` (`url-auth: sprite` login redirect) in **`738.61 ms`** HTTP transfer, **`1,340 ms`** total wall elapsed |
| **Warm public URL hit** | `curl` from host after Sprite awake | HTTP `302` in **`598.08 ms`** |
| **Warm internal `/health`** | 5 sequential requests inside `terragent` (`http://127.0.0.1:8080/health`) | `[2.62, 1.62, 1.23, 1.03, 1.30] ms`, avg **`1.56 ms`** |

*(Note: `url-auth: sprite` intercepts unauthenticated external HTTP calls with HTTP `302` at the Sprite gateway before forwarding to uvicorn; therefore unauthenticated/public browser probes verify Fly wake + proxy TLS routing, while authenticated `SPRITE_API_TOKEN` delivery via external GitHub Actions remains to be tested once pushed to GitHub.)*

### 3.2 Controlled Scheduler Lifecycle & Trigger Tests (Live `http://127.0.0.1:8080`)
All checks ran against the live uvicorn service with `STORAGE_BACKEND=tigris` (`supports_recurring: true`), followed by complete cleanup of synthetic rows:

| Check | Endpoint / Input | Observed Outcome |
|---|---|---|
| Schedule creation (no `allow_local_degraded` bypass) | `POST /api/schedules` (`cadence=daily`, `America/Mexico_City`) | **HTTP `200`**, `version=1` (previously blocked `409` under `local_hmac`) |
| Wrong trigger secret | `POST /trigger` bad `X-Trigger-Secret` | **HTTP `401`** |
| Invalid `X-Idempotency-Key` | `POST /trigger` `"not-a-uuid"` | **HTTP `400`** |
| Unknown schedule ID | `POST /trigger` `"sched-nonexistent"` | **HTTP `404`** |
| Authorized valid trigger | `POST /trigger` with `TRIGGER_SHARED_SECRET` + UUID4 | **HTTP `200`** in **`2.43 ms`**, `state="succeeded"`, `deduped=false` |
| Duplicate replay trigger | Same `run_key` & `X-Idempotency-Key` | **HTTP `200`**, **`deduped=true`**, same `run_id` |
| Pause & trigger while paused | `POST /pause?expected_version=2` → `POST /trigger` | **HTTP `200`**, **`state="skipped"`** |
| Resume & stale-version PATCH | `POST /resume?expected_version=3` → `PATCH` with `expected_version=3` | **`409`** optimistic-lock conflict on stale version; valid `expected_version=4` updated cadence to `"weekly"` (`200`) |
| Cancel & trigger while canceled | `POST /cancel?expected_version=5` → `POST /trigger` | **HTTP `200`**, **`state="skipped"`** (`3` persisted run records total) |

---

## 4. Recurring Execution & Cost Projection (NOT Activated)

- **Current Status**: **NOT ACTIVATED** (`schedule:` remains commented out in `.github/workflows/sprite-trigger.yml`, workspace has no Git remote/CI secrets configured, and live external GitHub-runner-to-Sprite wakeup has NOT been fired yet).
- **Expected External Trigger Usage (GitHub Actions `ubuntu-latest`)**:
  - Single workflow trigger runtime: ~`15–45 s` wall clock (`curl` + cold wake wait), rounded up to **`1` billed minute** per execution under GitHub Actions billing rules (`2,000` free Linux min/month on Free private repos; unlimited on public repos; `$0.006/min` overage).
  - Proposed **Weekly** cadence (`4–5` runs/month): **`~4–5 min/month`** GHA (`$0.00` within free tier).
  - Proposed **Daily** cadence (`30` runs/month): **`~30 min/month`** GHA (`$0.00` within free tier).
- **Trigger-vs-Task Distinction**: `/trigger` returns immediate `run_id`/`state`/`notice` for dispatch durability and persists execution history; failed or skipped runs (`missed_skipped`, `parked`, `skipped`) are explicitly recorded separately from succeeded scientific runs.
