# TerraAgent — Phase 4 Live Acceptance Report

Date: 2026-11-29 UTC  
Target Sprite: `terragent` (`sprite-c806a23e-ee4b-4c7b-bd00-97e04b860e63`, organization `nunez-arzola-axel`)  
Public URL: `https://terragent-b6zq4.sprites.app` (`Auth: sprite`)  
Pre-Deployment Checkpoint: **`v20`** (`phase4-predeployment-20261129`, created `2026-11-29 18:07:59 UTC`)  
Preserved Baseline Checkpoint: **`v12`** (`phase3-vnp13a3-e2e-live-verified`, created `2026-11-29 01:10:12 UTC`)  
Final Verdict: **`DEPLOYED — PARTIALLY VERIFIED`** *(all server/API/AI/Tigris/recovery/suite checks verified live after deploy; interactive browser login with the operator's private passphrase remains for human sign-in verification so no credential enters automation logs or screenshots)*

---

## 1. Provisioning, Checkpoints & Database Backup Evidence

- **Secrets Verification (`/home/sprite/.terraagent_secrets.env`, `mode 0o600`, values never printed)**:
  - All required keys present and non-empty: `TERRAAGENT_OWNER_PASSWORD_HASH` (`pbkdf2_sha256$...`), `TERRAAGENT_SESSION_SECRET`, `TERRAAGENT_OWNER_USER_ID` (`nunez-arzola-axel`), `TERRAAGENT_COOKIE_SECURE=true`, `TERRAAGENT_REQUIRE_SIGNED_AUTH=true`, `CORS_ALLOW_ORIGINS=https://terragent-b6zq4.sprites.app`, `OPENROUTER_MODEL=particle-ai/particle-1:free`, `OPENROUTER_FALLBACK_MODELS=baidu/ernie-5.5-flash-preview:free`, plus preserved `EARTHDATA_*`, `AWS_*`/`BUCKET_NAME`/`TIGRIS_BUCKET`, `MODEL_CONNECTOR`, `OLLAMA_CONNECTOR`, `TRIGGER_SHARED_SECRET`, `LOCAL_DL_HMAC_KEY`.
- **SQLite Pre-Deployment Backup**:
  - Created via `sqlite3.Connection.backup()` to `/home/sprite/backups/phase4-predeploy-20261129/terraagent_state.db` (`180,224` bytes, `PRAGMA integrity_check: ok`, `journal_mode: wal`).
  - Pre-deploy row counts: `audit_log: 1`, `conversations: 1`, `execution_metrics: 1`, `manifest_index: 1`, `plans: 1`.
- **Post-Deployment Additive Schema Verification (`/home/sprite/terraagent/runs/terraagent_state.db`)**:
  - `journal_mode: wal`, `revoked_sessions` table created, new `tasks` + `execution_metrics` columns added cleanly, historical `conv-live-oaxaca-01`, `plan-bac8e5ea389c`, and `job-vnp13a3-oaxaca-202408` metric row preserved intact.

---

## 2. Deployment, Build & Automated Test Evidence on `terragent`

- **Code Sync & UI Build on Sprite**: Synced application directories via `tar` over `sprite exec --stdin` (excluding `.env`, `runs/`, `.venv/`, `node_modules/`). Built React bundle on Sprite in `4.86 s` (`dist/index.html` `0.43 kB`, `assets/index-CLrBDfvm.css` `2.13 kB`, `assets/index-CWlw5bGq.js` `247.87 kB` / `76.50 kB` gzip, `assets/maplibre-gl-DpDwK6EA.js` `1,055.14 kB` / `285.43 kB` gzip; `CLEAN_DIST_GREP`).
- **Live Sprite Pytest Suite**: `.venv/bin/pytest /home/sprite/terraagent/tests/ -m "not live" -v` — **`62 passed, 4 deselected` (`5.37 s`)**. (4 deselected `-m live` tests in `tests/test_e2e_live.py` skipped by design to avoid unnecessary external NASA runs.)

---

## 3. Live Acceptance Results (`terragent`)

| Domain | Check | Observed Result | Status |
|---|---|---|---|
| **Infrastructure** | `sprite info -s terragent` & services | `ID: sprite-c806a23e-ee4b-4c7b-bd00-97e04b860e63`, `URL: https://terragent-b6zq4.sprites.app`, `Auth: sprite`, single-worker Uvicorn `PID 11868` (`--workers` unset) after restart | **VERIFIED LIVE** |
| **Edge Auth & Health** | Public `/health`, local `/health`, `/` + assets | Public `https://terragent-b6zq4.sprites.app/health` -> `302` (Fly `url-auth: sprite`); local `/health` -> `200` (`tigris`, `supports_recurring: true`); `/`, `index-CWlw5bGq.js`, `index-CLrBDfvm.css` -> `200` | **VERIFIED LIVE** |
| **Authentication & Security** | Auth config, unauth, login, session, spoof, revoke, CORS, headers | `/api/auth/config` -> `200` (`owner_auth_configured: true`); unauth `/api/auth/session` & `/api/jobs` -> `401`; raw `X-User-Id` -> `401`; bad passphrase -> `401`; signed session `/api/auth/session` -> `200` (`nunez-arzola-axel`); `/api/jobs` -> `200`; spoofed `X-User-Id: attacker` -> `403`; tampered cookie -> `401`; `/api/auth/logout` -> `200` with `HttpOnly`, `Secure`, `SameSite=lax`, `Path=/`; replay of revoked session cookie -> `401`; allowed `CORS` origin echoed with `allow-credentials: true`, disallowed omitted; `nosniff`, `DENY`, `no-store` present | **VERIFIED LIVE (API)** |
| **Live AI (OpenRouter `$0.00`)** | Primary & fallback JSON extraction | `particle-ai/particle-1:free` -> `200` (`982.51 ms`, `232` tokens, `$0.0`, valid 4-key JSON); `baidu/ernie-5.5-flash-preview:free` -> `200` (`1166.3 ms`, `67` tokens, valid JSON); zero credential leaks | **VERIFIED LIVE** |
| **Scientific Discovery Chat** | Authenticated `POST /api/chat` (CMR live) | `200` (`1268.9 ms`), `plan_id: plan-302f1ca940c9`, `confirmed: false`, `C1748066515-LPCLOUD` (`6` hits), `C2565788901-LPCLOUD` (`6` hits), `C2327962326-LPCLOUD` (`2` hits), `earthaccess_local` | **VERIFIED LIVE** |
| **Admin Metrics Preservation** | `GET /api/admin/metrics` | Unauth -> `401`; Auth -> `200`; historical `job-vnp13a3-oaxaca-202408` present (`10,492,324` B downloaded, `41,322` B output, `$0.0`) | **VERIFIED LIVE** |
| **Historical Tigris (`terrabase`)** | `terraagent-e2e-oaxaca/job-vnp13a3-oaxaca-202408/out/manifest.json` | Exists (`840` B, SHA-256 `ca1af5893a45faec00d596fabf20127a6f014add08adf03d13fc050497eecdb6`); unsigned direct S3 -> `403`; presigned GET -> `200` (SHA-256 match) | **VERIFIED LIVE** |
| **Isolated Phase 4 Async E2E + Real `terrabase` + Recovery/Retry** | Confirm -> async `JobExecutor` -> `terrabase` upload/download -> crash & retry reconciliation (`/tmp` DB + temp Tigris prefix) | Initial `queued` (`200`) -> `7` stage events -> `succeeded` (`validation_status: passed`, NDVI mean `0.72`, `7` artifacts); authorized `/download` -> `200`, cross-user -> `404`, unauth -> `401`; real `terrabase` presigned GET -> `200` (SHA-256 match), direct unsigned -> `403`; failed validation check -> `409` artifacts withheld; simulated boot recovery -> `succeeded`; simulated failed retry reconciliation -> `succeeded`; deleted `7` temporary `terrabase` test objects cleanly | **VERIFIED LIVE (Isolated Prefix / Synthetic NetCDF Fixture)** |
| **Interactive Browser Sign-In UI** | Human login with private owner passphrase at `https://terragent-b6zq4.sprites.app` | Intentionally not automated to keep passphrase out of browser logs & screenshots | **NOT VERIFIED LIVE (Human Action)** |
