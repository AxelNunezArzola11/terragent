# TerraAgent Deployment Guide (Fly.io Sprites)

## 1. Prerequisites
- Existing Fly.io organization (`nunez-arzola-axel`) and existing Sprite `terragent` (`sprite info -s terragent` — do **NOT** create another Sprite).
- Local `sprite` CLI authenticated (`sprite login`). Keep `url-auth: sprite` enabled (`sprite info` -> `Auth: sprite`).
- Dedicated owner authentication provisioned privately in `/home/sprite/.terraagent_secrets.env` (`chmod 600`) via `.venv/bin/python scripts/set_owner_auth.py`.
- NASA Earthdata Login account (per-user enrollment via UI Settings or `POST /api/settings/edl`).

## 2. Secure Environment & Secret Setup
Never commit `.env`, never embed secrets in Dockerfiles, prompts, or source files, and never use raw `X-User-Id` without a verified HttpOnly HMAC session cookie.

Required secret and config keys in `/home/sprite/.terraagent_secrets.env` (`chmod 600`):
- `TERRAAGENT_OWNER_USER_ID` (owner identity bound to signed session cookies)
- `TERRAAGENT_OWNER_PASSWORD_HASH` (PBKDF2-HMAC-SHA256 hash generated locally via `scripts/set_owner_auth.py`)
- `TERRAAGENT_SESSION_SECRET` (random 32-byte hex secret for HMAC-SHA256 session cookies)
- `TERRAAGENT_REQUIRE_SIGNED_AUTH=true`
- `TERRAAGENT_COOKIE_SECURE=true`
- `CORS_ALLOW_ORIGINS=https://terragent-b6zq4.sprites.app`
- `OPENROUTER_MODEL=particle-ai/particle-1:free`
- `OPENROUTER_FALLBACK_MODELS=baidu/ernie-5.5-flash-preview:free`
- `TRIGGER_SHARED_SECRET` (random 32+ byte secret for `POST /trigger` & fallback admin secret)
- `ADMIN_METRICS_SECRET` (optional separate secret for `GET /api/admin/metrics`)
- `LOCAL_DL_HMAC_KEY` (random 32+ byte key for local HMAC links and per-user EDL KEK)
- `MODEL_CONNECTOR` (OpenRouter Sprites Connector ID) and `OLLAMA_CONNECTOR` (if configured)
- `STORAGE_BACKEND=tigris`, `BUCKET_NAME=terrabase`, `TIGRIS_BUCKET=terrabase`, `AWS_ENDPOINT_URL_S3=https://t3.storage.dev`, `AWS_REGION=auto`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`

## 3. Pre-Deployment Checkpoint, Backup, Build & Service Order
```bash
# 1. Verify v12 exists and create a new pre-Phase-4 checkpoint + SQLite backup
sprite checkpoint list -s terragent
sprite checkpoint create -s terragent --comment "phase4-predeployment-$(date -u +%Y%m%d)"
sprite exec -s terragent -- bash -lc 'mkdir -p /home/sprite/backups && cp -a /home/sprite/terraagent/runs/terraagent_state.db* /home/sprite/backups/'

# 2. Sync updated application directories (`services/`, `scripts/`, `tests/`, `apps/web/`, `.env.example`, `.github/`)
#    NEVER overwrite `/home/sprite/terraagent/runs/` or `/home/sprite/.terraagent_secrets.env`

# 3. Build frontend production bundle inside the Sprite
sprite exec -s terragent -- bash -lc 'cd /home/sprite/terraagent/apps/web && npm ci && npm run build'

# 4. Restart the single-worker Uvicorn service (additive DB migration runs automatically on boot)
sprite exec -s terragent -- sprite-env services restart web

# 5. Verify service status, single worker (--workers unset == 1), health, and logs
sprite exec -s terragent -- sprite-env services list
sprite exec -s terragent -- curl -sf http://127.0.0.1:8080/health
sprite exec -s terragent -- tail -n 50 /.sprite/logs/services/web.log
```

Note: Do NOT add `--workers > 1` to `uvicorn`: `JobExecutor` coordinates in-process background tasks and concurrency guards inside the single Uvicorn worker.

## 4. Rollback
```bash
sprite restore -s terragent v12
sprite exec -s terragent -- sprite-env services restart web
```
See [PHASE4_ROLLBACK_PROCEDURE.md](file:///home/axelnez/Documentos/13semestre/hacksgiving/docs/PHASE4_ROLLBACK_PROCEDURE.md) for complete verification steps. Fly Connector access policies and private `terrabase` objects remain intact across Sprite restores.
