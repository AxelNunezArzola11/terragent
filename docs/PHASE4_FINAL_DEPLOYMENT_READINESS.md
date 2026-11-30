# TerraAgent — Phase 4 Final Deployment Readiness Report

Date: 2026-11-29 UTC  
Target Sprite: `terragent` (`sprite-c806a23e-ee4b-4c7b-bd00-97e04b860e63`, organization `nunez-arzola-axel`)  
Public URL: `https://terragent-b6zq4.sprites.app` (`Auth: sprite`)  
Application Directory: `/home/sprite/terraagent`  
Baseline Preserved Checkpoint: `v12` (`phase3-vnp13a3-e2e-live-verified`)  
Readiness Status: **`READY — DEPLOYMENT BLOCKED BY EXTERNAL PREREQUISITE`**

---

## 1. Exact Implementation Summary

1. **Trusted Owner Cookie Authentication (`BLOCKER-1` remediated in code)**:
   - Added PBKDF2-HMAC-SHA256 (`260,000` iterations) password hashing & constant-time verification (`hash_owner_password`, `verify_owner_password`) in `services/agent/app.py`.
   - Added HMAC-SHA256 `HttpOnly` / `SameSite=lax` / `Path=/` / `Secure` (HTTPS/env-aware) session cookies (`terraagent_session`, default `12h` TTL), `revoked_sessions` SQLite replay blocklist (`StateStore.revoke_session`, `is_session_revoked`), and login rate limiting (`HTTP 429` after 10 failures in 300s).
   - Fail-closed `get_user_id`: raw client `X-User-Id` headers are **never** accepted without a matching verified session cookie or signed `X-Session-Token` (`401` on missing/expired/invalid/revoked; `403` on subject mismatch).
   - Updated React frontend (`apps/web/src/app.tsx`, `client.ts`, `schedules.ts`, `routes/*`, `ResultCard.tsx`): removed all `demo-user` defaults and `X-User-Id` headers, added `credentials: "include"`, gated protected views behind Owner Sign-In (`GET /api/auth/session` / `POST /api/auth/login`), and added `Sign Out` (`POST /api/auth/logout`).
2. **Security Headers & Credentialed CORS**:
   - Wildcard `*` origins stripped; explicit `CORS_ALLOW_ORIGINS` (`https://terragent-b6zq4.sprites.app,http://localhost:5173`) with `allow_credentials=True`.
   - Security middleware sets `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Cache-Control: no-store` on `/api/*` and `/dl/*`.
3. **Async Execution, SQLite WAL & Recovery**:
   - `StateStore` (`RLock`, `PRAGMA busy_timeout=5000`) with atomic `BEGIN IMMEDIATE` confirm & retry concurrency guards, verified-artifact reconciliation on both boot & retry, and `queued`/`running`/`validating`/`uploading` crash recovery. Single Uvicorn worker constraint maintained.
4. **AI Connector & GitHub Actions Safety**:
   - Verified OpenRouter defaults `particle-ai/particle-1:free` and fallback `baidu/ernie-5.5-flash-preview:free` with live `$0.00` JSON extraction probes on `terragent`; gateway error sanitization preserves `connector_id` confidentiality.
   - `.github/workflows/sprite-trigger.yml` restricted to manual `workflow_dispatch`, `permissions: contents: read`, env-isolated UUID v4 validation, no cron triggers.

---

## 2. Live Sprite vs Local Configuration Comparison (Names Only)

| Variable Name | Live `terragent` (`v12`) | Required for Phase 4 Deploy | Purpose / Notes |
|---|---|---|---|
| `EARTHDATA_USERNAME`, `EARTHDATA_PASSWORD` | Present | Preserve untouched | Verified NASA EDL credentials |
| `BUCKET_NAME`, `TIGRIS_BUCKET`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `STORAGE_BACKEND` | Present (`tigris` / `terrabase`) | Preserve untouched | Private Tigris object storage |
| `MODEL_CONNECTOR`, `OLLAMA_CONNECTOR`, `OLLAMA_PROVIDER_SLUG`, `OLLAMA_MODEL`, `AI_PROVIDER_ORDER` | Present | Preserve untouched | Fly Sprites Connectors |
| `LOCAL_DL_HMAC_KEY`, `TRIGGER_SHARED_SECRET`, `NASA_MCP_URL`, `STATE_DB_PATH` | Present | Preserve untouched | Storage signing, scheduler HMAC, SQLite path |
| `TERRAAGENT_OWNER_PASSWORD_HASH` | **MISSING (External Prerequisite)** | **REQUIRED** | PBKDF2-HMAC-SHA256 verifier for `POST /api/auth/login` |
| `TERRAAGENT_SESSION_SECRET` | **MISSING** | **REQUIRED (Recommended)** | Dedicated 64-hex HMAC signing key for session cookies |
| `TERRAAGENT_OWNER_USER_ID` | **MISSING** | **REQUIRED** | Owner principal stored in session claims (e.g. `nunez-arzola-axel`) |
| `TERRAAGENT_REQUIRE_SIGNED_AUTH` | **MISSING** | `true` | Enables strict signed-auth defense-in-depth |
| `TERRAAGENT_COOKIE_SECURE` | **MISSING** | `true` | Marks `terraagent_session` cookie `Secure` behind HTTPS |
| `CORS_ALLOW_ORIGINS` | **MISSING** | `https://terragent-b6zq4.sprites.app` | Restricts credentialed CORS origins |
| `OPENROUTER_MODEL`, `OPENROUTER_FALLBACK_MODELS` | Old `OPENROUTER_MODEL` present | `particle-ai/particle-1:free` / `baidu/ernie-5.5-flash-preview:free` | Empirically verified non-empty JSON `:free` models |
| `ADMIN_METRICS_SECRET` | Optional (uses `TRIGGER_SHARED_SECRET`) | Optional | Dedicated secret for `GET /api/admin/metrics` |

---

## 3. Required External Prerequisite Before Deployment

Because `/home/sprite/.terraagent_secrets.env` currently lacks `TERRAAGENT_OWNER_PASSWORD_HASH`, deploying Phase 4 now would boot into fail-closed `HTTP 503` on `/api/auth/login`.

**Action required from operator (private terminal — never paste passphrase into chat):**
```bash
.venv/bin/python scripts/set_owner_auth.py
```

---

## 4. Database, Storage & Worker Compatibility

- **Database**: Idempotent `ALTER TABLE` + `CREATE TABLE IF NOT EXISTS revoked_sessions` preserves `v12` rows (`conv-live-oaxaca-01`, `plan-bac8e5ea389c`, `job-vnp13a3-oaxaca-202408`). WAL mode and `busy_timeout=5000` remain enabled.
- **Storage**: `terrabase` Tigris bucket (`https://t3.storage.dev`) remains private and untouched; failed-validation artifacts are withheld from UI and blocked with `HTTP 409` on `/download`.
- **Worker Model**: Live `web` service runs single-worker Uvicorn (`PID 1960`, `--workers` unset). Must remain `1` worker unless migrated to an external durable broker.

---

## 5. Deployment & Checkpoint Checklist (Execute After `scripts/set_owner_auth.py`)

1. `sprite info -s terragent` (verify `Name: terragent`, `Auth: sprite`).
2. `sprite checkpoint list -s terragent` (confirm `v12` is present).
3. `sprite checkpoint create -s terragent --comment "phase4-predeployment-$(date -u +%Y%m%d)"`.
4. `sprite exec -s terragent -- bash -lc 'mkdir -p /home/sprite/backups && cp -a /home/sprite/terraagent/runs/terraagent_state.db* /home/sprite/backups/'`.
5. Sync `services/`, `scripts/`, `tests/`, `apps/web/`, `.env.example`, `.github/` to `/home/sprite/terraagent` (preserve `runs/` and `/home/sprite/.terraagent_secrets.env`).
6. `sprite exec -s terragent -- bash -lc 'cd /home/sprite/terraagent/apps/web && npm ci && npm run build'`.
7. `sprite exec -s terragent -- sprite-env services restart web`.
8. Run post-deploy checks:
   - `GET /health` -> `200` (`tigris`, `supports_recurring: true`)
   - `GET /api/auth/config` -> `{"owner_auth_configured":true,"auth_mode":"owner_cookie_hmac"}`
   - `GET /api/jobs` (unauth) -> `401`
   - Browser `https://terragent-b6zq4.sprites.app` -> Fly `url-auth` -> Owner Sign-In -> chat/plan/confirm/progress/artifact download -> Sign Out -> replay `401`.
9. Rollback if any step fails: `sprite restore -s terragent v12 && sprite exec -s terragent -- sprite-env services restart web`.

---

## 6. Known Limitations

- In-process `JobExecutor` (`asyncio.create_task`) assumes single-worker Uvicorn; Sprite cold sleep mid-execution marks jobs `failed` (`interrupted_on_restart`) on wake rather than resuming automatically, requiring explicit `Retry Job`.
- Fly CLI keyring encryption (`~/.sprites/keyring/`) remains intentionally deferred per pre-production decision.
- Local workspace is not a Git repository (`NOT_A_GIT_REPO`); GitHub Actions workflow `.github/workflows/sprite-trigger.yml` awaits Git remote push and repository secret setup (`SPRITE_API_TOKEN`, `TERRAAGENT_AUTOMATION_SECRET`, `SPRITE_TRIGGER_URL`) for live dispatch.
