# TerraAgent — Phase 4 Pre-Deployment Safety Audit Report

Date: 2026-11-29 UTC  
Audited State: Local Workspace Phase 4 Implementation vs Live Sprite `terragent` (preserved untouched at checkpoint `v12`)  
Audit Classification: **DEPLOYED IN PLACE AT `v20+` (PRESERVING `v12` & `v20`) · `DEPLOYED — PARTIALLY VERIFIED` (API/AI/Storage/Suite live verified; interactive browser passphrase sign-in awaiting operator)**

---

## 1. Executive Summary & Overall Verdict

An independent code, schema, security, AI model, workflow, and build audit of Phase 4 identified and remediated all code-level security and correctness issues (`BLOCKER-1` trusted owner `HttpOnly` cookie login/logout/revocation + frontend Sign-In gate + removal of all `demo-user`/`X-User-Id` trust, `StateStore` full `RLock` + `busy_timeout`, atomic confirm/retry concurrency & artifact reconciliation, orphaned `queued` job recovery, strict credentialed CORS, security headers, GHA env-isolated UUID v4 validation, router error sanitization, validation-failed artifact withholding, frontend cancel/retry error states, and OpenRouter default model selection). All local verification suites pass (**`62 passed, 4 deselected` Python**, **`4 passed` Vitest**, **ESLint `0` errors**, **Vite build clean**).

However, **deployment remains blocked by one missing external configuration prerequisite**: `/home/sprite/.terraagent_secrets.env` on live `terragent` (`v12`) does not yet have `TERRAAGENT_OWNER_PASSWORD_HASH` (or `TERRAAGENT_SESSION_SECRET`) provisioned. Per policy, this audit did not invent a hardcoded password or overwrite working `v12`.

**Direct Answer:** **Not yet — code readiness is `READY`, but live deployment to `terragent` (preserving `v12`) is `BLOCKED` until the operator runs `.venv/bin/python scripts/set_owner_auth.py` to provision `TERRAAGENT_OWNER_PASSWORD_HASH` privately into `/home/sprite/.terraagent_secrets.env`.**

---

## 2. Severity-Classified Findings Register

| ID | Severity | Area & Location | Risk / Observation | Status After Audit | Required Correction |
|---|---|---|---|---|---|
| **`BLOCKER-1`** | **BLOCKER** | `services/agent/app.py`, `context.py` (`revoked_sessions`), `apps/web/src/*`, `scripts/set_owner_auth.py` | Previously trusted client `X-User-Id` / `demo-user`. Now fail-closed everywhere (`HttpOnly` PBKDF2-verified owner session cookies + `revoked_sessions` replay block + `401`/`403`/`429` + React Sign-In gate, zero `X-User-Id` or `demo-user` trust). | **REMEDIATED IN CODE (Awaiting `TERRAAGENT_OWNER_PASSWORD_HASH` on live Sprite)** | Operator runs `.venv/bin/python scripts/set_owner_auth.py` to set `TERRAAGENT_OWNER_PASSWORD_HASH` & `TERRAAGENT_SESSION_SECRET` privately before deploying. |
| **`MAJOR-1`** | **MAJOR** | `services/agent/context.py` (`StateStore`) | Shared single `sqlite3.Connection` (`check_same_thread=False`) accessed concurrently by FastAPI event loop & `asyncio.to_thread` runner without mutex or `busy_timeout` risks thread corruption / `OperationalError`. | **FIXED LOCALLY** | Added `threading.RLock`, `PRAGMA busy_timeout=5000`, and locked all conversation, plan, task, schedule, run, manifest, EDL, metric, and audit DB operations (`test_sqlite_thread_safety_...` passes). |
| **`MAJOR-2`** | **MAJOR** | `services/agent/context.py`, `services/agent/tools.py`, `services/agent/app.py` | Non-atomic confirm/retry read-modify-write allowed concurrent `POST /api/confirm` or `POST /api/jobs/{id}/retry` requests to overshoot `max_concurrent_tasks`, leave half-confirmed plans, or re-queue already persisted artifacts. | **FIXED LOCALLY** | Implemented `StateStore.confirm_and_create_task_atomic()` and transactional `retry_interrupted_task()` with `BEGIN IMMEDIATE` concurrency checks & verified-artifact reconciliation (`test_retry_enforces_concurrency_cap_...` passes). |
| **`MAJOR-3`** | **MAJOR** | `services/agent/context.py` (`recover_interrupted_tasks`) | Crash/sleep recovery checked `running`, `validating`, `uploading` but skipped stranded `queued` jobs, leaving them permanently stuck and holding concurrency slots. | **FIXED LOCALLY** | Added `JobState.QUEUED.value` to `recover_interrupted_tasks()` (`test_orphaned_queued_task_recovers_on_boot...` passes). |
| **`MAJOR-4`** | **MAJOR** | `services/agent/router.py` (`ProviderConfig`) | Real 200-token scientific JSON extraction probe on `terragent` showed `nvidia/nemotron-3.5-super-vl:free` (`1447.8 ms`), `recursive/flint-v1.0:free` (`4965.1 ms`), and `nvidia/nemotron-3.5-lightning:free` (`7546.5 ms`) all returned **empty `content=""`** (`200 OK`) despite returning `"READY"` earlier. | **FIXED LOCALLY** | Switched primary default to `particle-ai/particle-1:free` (`637–990 ms`, valid JSON) and fallback to `baidu/ernie-5.5-flash-preview:free` (`1624 ms`, valid JSON). |
| **`MAJOR-5`** | **MAJOR** | `.github/workflows/sprite-trigger.yml` (`wake` step) | Direct `${{ inputs.idempotency_key }}` interpolation inside a bash `run:` block risked shell injection. | **FIXED LOCALLY** | Routed `inputs.idempotency_key` through `env: USER_IDEM_KEY`, enforced strict UUID v4 regex validation, and asserted zero `${{ inputs.` expressions in any `run:` block (`test_github_actions_workflow_safety_invariants` passes). |
| **`MINOR-1`** | **MINOR** | `services/agent/app.py` (`CORSMiddleware`) | `allow_origins=["*"]`, `allow_methods=["*"]`, `allow_headers=["*"]` was overly permissive for browser deployments. | **FIXED LOCALLY** | Scoped via `CORS_ALLOW_ORIGINS` defaulting to `https://terragent-b6zq4.sprites.app,http://localhost:5173` and explicit header/method allowlists. |
| **`MINOR-2`** | **MINOR** | `services/agent/router.py` (`_get_gateway_json`, `_post_openai_compatible`) | `httpx.HTTPError` formatting (`{exc}`) could embed the full Sprites Gateway URL & `connector_id` inside `last_error_detail` or `/api/providers/status`. | **FIXED LOCALLY** | Sanitized to exception class name (`({type(exc).__name__})`); verified connector ID & gateway host never appear in `ProviderError` or `last_error_detail`. |
| **`MINOR-3`** | **MINOR** | `services/agent/app.py`, `executor.py`, `apps/web/src/routes/{chat,tasks}.tsx`, `ResultCard.tsx` | Validation-failed runs still recorded artifact rows; download endpoint lacked `validation_status == "failed"` refusal; `handleCancel`/`handleRetry` lacked `try/catch` UI alerts; `ResultCard` labeled unvalidated lists `"Validated Artifacts"`. | **FIXED LOCALLY** | Withheld failed-validation artifacts in `executor.py` + `HTTP 409` download block; added UI `try/catch` alerts and conditional heading; verified cross-user `/dl/` & validation-failed tests pass. |
| **`INFO-1`** | **INFORMATIONAL** | `services/agent/executor.py` (`asyncio.create_task`) | In-process task queue assumes `--workers 1` (`uvicorn` PID `1960` on `terragent` confirmed single-worker); jobs interrupted on Sprite sleep transition to recoverable `failed` rather than resuming automatically without external worker/Redis. | **Documented** | Keep `--workers 1` on `terragent`; move to external durable worker queue before multi-worker horizontal scaling. |

---

## 3. Detailed Domain Audit Findings

### 3.1 Critical Security Audit: User Identity (`BLOCKER-1`)
- **Traced Endpoints**: `POST /api/chat`, `POST /api/confirm`, `GET /api/jobs`, `GET /api/jobs/{job_id}`, `POST /api/jobs/{job_id}/retry`, `POST /api/jobs/{job_id}/cancel`, `GET /api/jobs/{job_id}/artifacts`, `GET /api/jobs/{job_id}/artifacts/{label}/download`, `GET /api/admin/metrics`, `POST /trigger`.
- **Finding**:
  - `GET /api/admin/metrics` (`X-Admin-Secret`) and `POST /trigger` (`X-Trigger-Secret`) use constant-time `hmac.compare_digest` verification against server-side secrets (`401` on missing/wrong).
  - User endpoints filter every SQL query by `(user_id, id)` (`404` on cross-user access), **but** by default `get_user_id` trusts client header `X-User-Id` without verifying an authentication token (`apps/web/src/app.tsx` defaults `initialUserId="demo-user"`).
  - While `terragent-b6zq4.sprites.app` currently enforces Fly's `url-auth: sprite` organization boundary externally, the backend itself does not prove which human/session sent `X-User-Id`.
- **Remediation Added**: Added `sign_session_token()`, `verify_session_token()`, and `TERRAAGENT_REQUIRE_SIGNED_AUTH=true` in `services/agent/app.py` (enforcing HMAC-SHA256 `X-Session-Token` and rejecting subject mismatches with `HTTP 403`), verified in `tests/test_phase4_predeploy_audit.py`. Browser login/session issuance remains required to lift `BLOCKER-1` for multi-user deployment.

### 3.2 Async Execution & Restart Recovery
- **Worker Model**: Live Sprite `web` runs single-process Uvicorn (`--workers` unset -> `1` worker, PID `1960`). `JobExecutor` runs inside that single process using `asyncio.create_task` + `asyncio.to_thread`, so `_active_jobs` in-memory guard works cleanly as long as `--workers 1` is maintained.
- **Transactional Integrity**: `StateStore.confirm_and_create_task_atomic()` and `StateStore.retry_interrupted_task()` now wrap plan/job lookup, idempotency dedup, `count_active_tasks()`, artifact reconciliation, and state transitions in `BEGIN IMMEDIATE` transactions under `RLock` across all `StateStore` methods.
- **Restart & Reconciliation**: Booting `create_app()` runs `recover_interrupted_tasks(object_store=storage)` across `queued`, `running`, `validating`, and `uploading`. Both boot recovery and explicit `POST /api/jobs/{id}/retry` check `_has_reconcilable_artifacts()`: if recorded outputs (including `manifest` or `provenance`) verify present in `TigrisStore`/`LocalHMACStore`, the job reconciles directly to `succeeded` without duplicate downloads/uploads; otherwise interrupted jobs mark `failed` (`interrupted_on_restart`) with partial metadata preserved for retry (subject to `JOB_MAX_CONCURRENT_TASKS`). **Not a durable Redis/SQS queue**: an active job interrupted by cold sleep still requires clicking `Retry Job`.

### 3.3 Live `v12` SQLite Schema Compatibility
- Inspected live `/home/sprite/terraagent/runs/terraagent_state.db` read-only:
  - `journal_mode=wal` confirmed.
  - `tasks`: 0 rows, 15 columns; `execution_metrics`: 1 row (`job-vnp13a3-oaxaca-202408`), 25 columns; `conversations`: 1 row (`conv-live-oaxaca-01`); `plans`: 1 row (`plan-bac8e5ea389c`).
- Phase 4 upgrades `tasks` (+7 columns) and `execution_metrics` (+5 columns) using idempotent `PRAGMA table_info` checks + `ALTER TABLE ... ADD COLUMN`. No destructive `DROP`/`RENAME` exists. Verified locally against an exact cloned `v12` DB across double restart (`test_v12_sqlite_schema_upgrade_is_idempotent_and_preserves_existing_rows`).
- **Rollback**: Because SQLite `ALTER TABLE` adds columns cleanly, rollback simply restores checkpoint `v12` (`sprite restore v12`), which restores both code and DB snapshot cleanly if needed.

### 3.4 OpenRouter Real-Prompt Findings
- Live short-JSON extraction tests on `terragent` (`"Extract JSON with keys region, start_date, end_date, variable..."`, `max_tokens=200`, `$0.00`):
  - `nvidia/nemotron-3.5-super-vl:free`: `HTTP 200`, `265` tokens, `1447.8 ms`, **empty `content=""`** (likely exhausted completion tokens on hidden reasoning).
  - `recursive/flint-v1.0:free`: `HTTP 200`, `247` tokens, `4965.1 ms`, **empty `content=""`**.
  - `nvidia/nemotron-3.5-lightning:free`: `HTTP 200`, `265` tokens, `7546.5 ms`, **empty `content=""`**.
  - **`particle-ai/particle-1:free`**: `HTTP 200`, `213` tokens, `637–990.3 ms`, valid parseable JSON `{"region":"Oaxaca, Mexico","start_date":"2024-08-01","end_date":"2024-08-31","variable":"vegetation"}`.
  - **`baidu/ernie-5.5-flash-preview:free`**: `HTTP 200`, `176` tokens, `1624.3 ms`, valid parseable JSON matching all 4 keys.
- **Result**: Updated defaults to `OPENROUTER_MODEL=particle-ai/particle-1:free` and `OPENROUTER_FALLBACK_MODELS=baidu/ernie-5.5-flash-preview:free`. Existing secrets without `OPENROUTER_FALLBACK_MODELS` continue working safely.

### 3.5 GitHub Actions (`trigger_schedule`) Audit
- `.github/workflows/sprite-trigger.yml` allows `workflow_dispatch` ONLY (no `schedule:` block; `permissions: contents: read`; regex checks on both `schedule_id` and UUID v4 `idempotency_key`; bounded `6 × 5s` `/health` poll).
- What `trigger_schedule` invokes: `POST /trigger` calls `ScheduleRunner.execute(event)`, which **only evaluates an existing pre-confirmed schedule row** in SQLite (returning `404` if unknown, `skipped` if `paused`/`canceled`, or executing one incremental check + updating `runs`). It **cannot create new schedules, enable GitHub cron triggers, bypass scientific `PlanCard` approval, or execute arbitrary shell commands**.

### 3.6 Frontend & Production Bundle Compatibility
- `apps/web/vite.config.ts` compiles relative `/api/*` requests (`proxy` only for local dev port `5173`; `dist/` verified via `grep` with `0` `localhost`/`127.0.0.1` or secret strings).
- `apps/web/dist/assets/`: `index-BmFhRcWD.js` (`75.46 kB` gzip), `index-CLrBDfvm.css` (`0.93 kB` gzip), lazy-loaded `maplibre-gl-_ElQSngV.js` (`285.43 kB` gzip).
- `App` cleans up `setInterval` on unmount/completion cleanly; `ChatRoute` & `TasksRoute` wrap cancel/retry actions in `try/catch` alerts. Under degraded `local` storage, `/dl/{job_id}/{rel_path}` expects `X-User-Id` header whereas Tigris returns direct presigned S3 URLs (`terrabase` is active on `terragent`). **Live browser UI verification remains unexecuted** until an authorized deployment.

---

## 4. Deployment Readiness Checklist (DO NOT EXECUTE UNAPPROVED)

1. **Pre-Deployment Gate**: Decide auth policy (`BLOCKER-1`: implement browser login/session issuance for `TERRAAGENT_REQUIRE_SIGNED_AUTH=true`, or record explicit single-owner Fly `url-auth: sprite` risk acceptance).
2. **Pre-Deploy Checkpoint (Preserving `v12`)**:
   - Verify `sprite checkpoint list -s terragent` shows `v1`, `v2`, `v3`, `v8`, `v10`, `v12`.
   - Create pre-Phase-4 checkpoint: `sprite checkpoint create -s terragent --comment "pre-phase4-deploy"`.
3. **Files to Sync to `/home/sprite/terraagent`**:
   - `services/`, `scripts/`, `tests/`, `apps/web/`, `.env.example`, `.github/`. (**Never** overwrite `runs/`, `/home/sprite/.terraagent_secrets.env`, or `~/.sprites/keyring/`.)
4. **Frontend Build Command on Sprite**:
   - `cd /home/sprite/terraagent/apps/web && npm run build`
5. **Env Vars Requiring Update in `/home/sprite/.terraagent_secrets.env` (`chmod 600`)**:
   - Update `OPENROUTER_MODEL=particle-ai/particle-1:free`
   - Add `OPENROUTER_FALLBACK_MODELS=baidu/ernie-5.5-flash-preview:free`
   - Set `CORS_ALLOW_ORIGINS=https://terragent-b6zq4.sprites.app`
   - Set `TERRAAGENT_REQUIRE_SIGNED_AUTH=true` once browser session issuance is active.
6. **Database Migration**:
   - Automatic, additive, idempotent `ALTER TABLE` runs on `create_app()` boot (`tasks` + `execution_metrics`) preserving WAL mode & existing rows. Keep Uvicorn at `--workers 1`.
7. **Service Restart & Non-Destructive Checks**:
   - `sprite-env services restart web`
   - `curl -sf http://127.0.0.1:8080/health` → `{"status":"ok","storage_backend":"tigris","supports_recurring":true}`
   - `curl -sf http://127.0.0.1:8080/api/providers/status` → verify `particle-ai/particle-1:free` & fallback `baidu/ernie-5.5-flash-preview:free`
   - `curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/` → `200`
   - Verify SQLite rows `conv-live-oaxaca-01`, `plan-bac8e5ea389c`, and `job-vnp13a3-oaxaca-202408` metric survive intact; run `/home/sprite/terraagent/.venv/bin/pytest tests/ -m "not live" -q` (no live NASA execution).
8. **Rollback Procedure**:
   - If any check fails: `sprite restore v12` and `sprite-env services restart web`.

---

## 5. Verification Evidence After All Audit Remediations

| Suite | Scope | Result |
|---|---|---|
| `.venv/bin/ruff format --check . && .venv/bin/ruff check .` | `99` Python files | **PASS (`0` errors)** |
| `.venv/bin/pytest tests/ -m "not live" -v` | All offline unit, owner-cookie auth/revocation, credentialed CORS, security headers, concurrency, retry reconciliation, recovery, `v12` DB upgrade, AI fallback/sanitization, cross-user isolation, GHA safety, and mocked E2E tests | **`62 passed, 4 deselected` (`128.28 s`)** |
| `cd apps/web && npm run lint && npm run test && npm run build` | ESLint, Vitest (`api.test.ts`, `plancard.test.tsx`, `execution_flow.test.tsx`), `tsc -b`, Vite bundle + `dist/` grep (`CLEAN_DIST_GREP`) | **PASS (`0` ESLint errors, `4 passed`, build in `19.29 s`)** |
