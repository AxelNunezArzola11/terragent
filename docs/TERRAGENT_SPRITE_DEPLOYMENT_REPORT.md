# TerraAgent — Fly.io Sprite Deployment & Live Validation Report

Date: 2026-11-27 UTC
Overall Verdict: **CONDITIONAL GO (MVP Deployed & Running Live on `terragent`; Tigris & Recurring External Schedule Pending Approval)**

---

## 1. Sprite Name and Organization

- **Sprite Name**: `terragent` (pre-existing Sprite; no replacement Sprite created)
- **Organization**: `nunez-arzola-axel` (authenticated via Fly.io login)
- **Live Sprite URL**: `https://terragent-b6zq4.sprites.app`

## 2. Sprite Identity and Lifecycle Verification

- **Stable ID**: `sprite-c806a23e-ee4b-4c7b-bd00-97e04b860e63`
- **Created**: `2026-11-27T17:23:49Z`
- **URL Auth Mode**: `sprite` (token/org-member authenticated; private-access: `admins`)
- **Lifecycle**: Verified initial `cold` state via `sprite info -s terragent`; `sprite exec` woke the Sprite to `running`/`active` automatically.
- **Checkpoints**: `v1` (`initial checkpoint`), `v2` (`pre-terraagent-mvp-deploy`), `v3` (`terraagent-mvp-live-verified`).

## 3. Runtime Configuration

- **OS / Kernel**: `Linux terragent 6.12.119-fly #1 SMP PREEMPT_DYNAMIC Wed Nov 25 20:10:41 UTC 2026 x86_64`
- **Compute & Disk**: `8` vCPUs (`nproc`), `8.0 GiB` memory (`free -h`), `99G` available overlay filesystem (`df -h`)
- **Runtimes Installed on Sprite**: Python `3.13.17` (`/.sprite/bin/python3`), `uv` (`/.sprite/bin/uv`), Node.js `v24.22.1`, npm `12.0.2`
- **Application Environment**:
  - Clean virtual environment at `/home/sprite/terraagent/.venv` (123 packages installed via `uv`, including `earthaccess==1.0.0`, `harmony-py==1.9.0`, `mcp==1.30.0`, `fastapi==0.165.0`, `xarray==2026.9.0`, `rasterio==1.5.2`, `rioxarray==0.25.1`, `geopandas==1.2.0`, `shapely==2.2.0`, `zarr==3.4.2`).
  - Secrets stored strictly in `/home/sprite/.terraagent_secrets.env` (`chmod 600`), loaded in-process via `TERRAAGENT_SECRETS_FILE` so no secret values appear in `sprite-env services list`, shell args, or logs.

## 4. Deployment Procedure

1. Created pre-deploy checkpoint `v2` (`sprite checkpoint create -s terragent --comment "pre-terraagent-mvp-deploy"`).
2. Updated `services/agent/router.py` (corrected OpenRouter gateway path to `/v1/chat/completions`, added `list_models()`, updated default Ollama model to `gpt-oss:120b`) and `services/agent/app.py` (added `TERRAAGENT_SECRETS_FILE` loading, `GET /api/providers/status`, and static serving of `apps/web/dist/`).
3. Streamed repository tarball (excluding `.env`, local `.venv`, `node_modules`, `runs`, caches) to `/home/sprite/terraagent` and synced `.env.example`.
4. Built Python `.venv` via `uv` and built React/Vite frontend (`apps/web/dist/`) inside `terragent` (`index-bwhDcLki.js`: `73.74 kB` gzip; lazy-loaded `maplibre-gl`: `285.42 kB` gzip).
5. Transferred `EARTHDATA_USERNAME` and `EARTHDATA_PASSWORD` securely via stdin to `/home/sprite/.terraagent_secrets.env` (`chmod 600`), alongside generated 32-byte `LOCAL_DL_HMAC_KEY` and `TRIGGER_SHARED_SECRET`.
6. Registered runtime-owned HTTP service `web`:
   `sprite-env services create web --dir /home/sprite/terraagent --cmd /home/sprite/terraagent/.venv/bin/uvicorn --args services.agent.app:app,--host,0.0.0.0,--port,8080 --http-port 8080 --env TERRAAGENT_SECRETS_FILE=/home/sprite/.terraagent_secrets.env`
7. Created post-validation checkpoint `v3` (`terraagent-mvp-live-verified`).

## 5. Live Application URL

- **URL**: `https://terragent-b6zq4.sprites.app`
- **Access Control**: `url-auth: sprite` retained (no public exposure enabled without authorization). External `HEAD https://terragent-b6zq4.sprites.app/health` returned `HTTP/2 302` redirecting to `https://sprites.dev/auth/sprite?...` via Fly.io proxy (`fly-request-id: 01M8F1SCSR5BRMVERDTZZQ97XH-dfw`).

## 6. Backend and Frontend Health-Check Results

- `GET http://127.0.0.1:8080/health` (inside `terragent`): **HTTP 200** — `{"status":"ok","storage_backend":"local_hmac","supports_recurring":false}`
- `GET http://127.0.0.1:8080/api/providers/status`: **HTTP 200** — `{"order":["openrouter","ollama_cloud"],"providers":{"openrouter":{"configured":true,"model":"liquid/lfm-3-1.7b:free"},"ollama_cloud":{"configured":true,"model":"gpt-oss:120b"}}}`
- `GET http://127.0.0.1:8080/`: **HTTP 200** — serves `TerraAgent — NASA Earthdata Conversational Agent` HTML shell.
- `GET http://127.0.0.1:8080/assets/index-bwhDcLki.js`: **HTTP 200**.
- Service restart persistence: executed `sprite-env services restart web`, confirmed `GET /health` HTTP 200 and verified persisted Oaxaca conversation slots remained intact in SQLite WAL (`runs/terraagent_state.db`).

## 7. OpenRouter Test Results

- **Connector ID**: `pBjvOr7sRwmemYB20y7Acg` (`provider: openrouter`, `connection_type: api_key`).
- **Policy**: Least-privilege `{"access_policy": {"name_prefix": "terragent"}}` applied via `PUT /v1/oauth/connections/pBjvOr7sRwmemYB20y7Acg` and verified inside `terragent` via `GET https://api.sprites.dev/v1/gateway/list`.
- **Model Discovery**: `GET .../gateway/openrouter/pBjvOr7sRwmemYB20y7Acg/v1/models` inside `terragent` → **HTTP 200** (`441` models, `10` `:free` models).
- **Minimal Live Inference Tests Inside `terragent`**:
  - `liquid/lfm-3-1.7b:free` (`max_tokens=256`): **HTTP 200**, reply `'OK'`, `64` tokens, `cost: 0`.
  - `nvidia/nemotron-3.5-lightning:free` via `ProviderRouter`: **HTTP 200**, reply `'OK'`, `fallback_used: False`, `123` tokens, `estimated_cost_usd: 0.0`, `latency_ms: 4045.41`.
  - *(Note: free-tier upstream endpoints occasionally return transient HTTP 429 under shared rate limits, which `ProviderRouter` classifies as `transient` / `retryable`.)*

## 8. Ollama Cloud Test Results

- **Connector ID**: `HSngqlh3O2GisrCBouSNxg` (`provider: ollama`, `connection_type: api_key`).
- **Policy**: Least-privilege `{"access_policy": {"name_prefix": "terragent"}}` applied via `PUT /v1/oauth/connections/HSngqlh3O2GisrCBouSNxg` and verified inside `terragent` via `GET https://api.sprites.dev/v1/gateway/list`.
- **Model Discovery**: `GET .../gateway/ollama/HSngqlh3O2GisrCBouSNxg/api/tags` inside `terragent` → **HTTP 200** (`25` models including `gpt-oss:120b`, `gpt-oss:20b`, `gemma4:31b`, `deepseek-v4.1-flash`, `kimi-k3`).
- **Minimal Live Inference Test Inside `terragent`**: `POST .../gateway/ollama/HSngqlh3O2GisrCBouSNxg/v1/chat/completions` (`gpt-oss:120b`) returned **HTTP 402** (`Add usage credits or subscribe and save up to 66%: https://ollama.com/plans`). Connector gateway authentication and routing succeeded; the upstream Ollama Cloud account has zero inference credits.
- **Note on Meta / Muse**: Org Connector `5fbCSW8eiX4Zd9mwVx-2DQ` (`provider: meta`, `"Muse Spark models via the Meta Model API"`, model `muse-spark-1.3`) was observed in `/v1/oauth/connections` with `access_policy: {}` (deny-by-default left untouched). Local `~/.local/bin/muse` remains the local AI agent launcher/runtime.

## 9. NASA Earthdata Authentication Result

- **Credentials Configured**: `True` (`EARTHDATA_USERNAME` and `EARTHDATA_PASSWORD` transferred securely into `/home/sprite/.terraagent_secrets.env`, `chmod 600`; `.env` excluded via `.gitignore`).
- **Test Timestamp**: `2026-11-27T17:45:05.110086+00:00`
- **Result Inside `terragent`**: `SPRITE_EDL_AUTH_SUCCESS: True` (`earthaccess.login(strategy="environment")`), zero datasets downloaded, zero secret values logged.

## 10. NASA MCP and Harmony Results

- **MCP (`https://cmr.earthdata.nasa.gov/mcp/v1`)**: **LIVE PASS** inside `terragent` (`test_live_nasa_mcp_tools_list`) — verified exact 7 discovery tools (`get_citations`, `get_collections`, `get_granules`, `get_keywords`, `get_services`, `get_tools`, `get_citations` / `get_variables`), zero transformation tools.
- **Harmony (`https://harmony.earthdata.nasa.gov/capabilities`)**: **LIVE PASS** inside `terragent` (`test_live_harmony_capabilities_matrix`) — `MCD19A3CMG` (`C2565807736-LPCLOUD`) unsupported (`earthaccess_local`); `SPL3SMP` (`C2938664585-NSIDC_CPRD`) and `ATL08` (`C3565574177-NSIDC_CPRD`) supported (`harmony_server`).

## 11. Scientific End-to-End Scenario

Executed live read-only conversational query against `POST http://127.0.0.1:8080/api/chat` inside `terragent`:
> *"Find available satellite observations for Oaxaca, Mexico, during August 2024. Compare the available collections, explain their spatial and temporal resolution, and prepare a data acquisition plan."*

Observed output:
- **Geographic Resolution**: `Oaxaca, Oaxaca, Mexico`, bbox `[-98.5527, 15.6572, -93.8674, 18.6697]`
- **Date Range**: `2024-08-01T00:00:00+00:00` to `2024-08-31T23:59:59+00:00`
- **Discovered Collections & Real Verified Granule Counts (`CMR-Hits`)**:
  - `C2202497474-LPCLOUD` (`MOD09GA`, `500x500 Meters`, `1 Day`): **62** granules
  - `C2343115666-LPCLOUD` (`MOD09GQ`, `250x250 Meters`, `1 Day`): **62** granules
  - `C2202498116-LPCLOUD` (`MYD09GA`, `500x500 Meters`, `1 Day`): **57** granules
- **Execution Path & Plan Gate**: `plan_id: plan-bac8e5ea389c`, `selected_collection_id: C2202497474-LPCLOUD`, `execution_path: earthaccess_local`, `confirmed: False`.
- **Approval Gate Verification**: Unauthenticated `POST /api/confirm` returned `401`; unknown plan returned `404`; no download or Harmony job executed.

## 12. Storage and Scheduling Status

- **Tigris**: Not provisioned in Fly org or Sprite env (`supports_recurring: false`). No paid bucket created.
- **LocalHMACStore**: Active and **LIVE PASS** inside `terragent` (`GET /dl/...` valid `200`, tampered `403`, cross-user `404`).
- **Scheduling (`POST /trigger`)**: **LIVE PASS** inside `terragent` (`401` on invalid `X-Trigger-Secret`, `200` with `deduped: false` on first firing, `200` with `deduped: true` on duplicate replay; temporary probe rows cleaned up). `.github/workflows/sprite-trigger.yml` remains `workflow_dispatch` only (`schedule:` commented out; zero recurring schedules active).

## 13. Test Results & Strict Classification

| Check / Suite | Environment | Classification | Exact Result |
|---|---|---|---|
| `ruff format --check . && ruff check .` | Local & `terragent` | **UNIT PASS** | 76 files formatted, 0 lint errors |
| `pytest tests/ -m "not live" -v` | Local (Py 3.11.4) | **UNIT / MOCK PASS** | **35 passed, 0 failed** (4 live deselected) |
| `pytest tests/ -m "not live" -v` | `terragent` (Py 3.13.17) | **UNIT / MOCK PASS** | **35 passed, 0 failed** (4 live deselected) |
| `pytest tests/test_e2e_live.py -m live -v` | `terragent` (Py 3.13.17) | **LIVE PASS** | **4 passed, 0 failed** (MCP, Harmony, EDL, Oaxaca PlanCard) |
| `apps/web` `npm run lint` & `npm run test` | Local | **UNIT PASS** | 0 lint errors; **2/2** Vitest tests passed |
| `apps/web` `npm run build` | Local & `terragent` | **UNIT PASS** | Succeeded; initial JS `73.74 kB` gzip (`<= 500 kB`) |
| Sprite identity, runtime, `web` service, `/health`, `/`, restart persistence, `/dl`, `/trigger`, Oaxaca `/api/chat` | `terragent` | **LIVE PASS** | All HTTP checks `200`/`401`/`403`/`404` as specified; external URL `302` (`url-auth: sprite`) |
| OpenRouter Connector (`v1/models` + `:free` chat) | `terragent` | **LIVE PASS** | `441` models; `liquid/lfm-3-1.7b:free` & `nvidia/nemotron-3.5-lightning:free` returned `'OK'` (`$0.00`) |
| Ollama Cloud Connector (`api/tags` discovery) | `terragent` | **LIVE PASS** | `25` models listed (`HTTP 200`) |
| Ollama Cloud Connector (`v1/chat/completions`) | `terragent` | **BLOCKED (Upstream 402)** | Gateway auth passed; upstream returned HTTP 402 (credits/subscription needed) |
| Full Sprite idle-to-cold-sleep cycle | `terragent` | **NOT TESTED** | Service restart persistence verified; multi-minute cold sleep idle wait not executed |
| Tigris S3 live round-trip (OB-6) | Fly org | **BLOCKED** | Not provisioned; requires paid bucket approval |
| External GitHub Actions live schedule firing (OB-5) | GitHub → Sprite | **BLOCKED** | Requires user approval to enable schedule + configure `url-auth` / token |

## 14. Remaining Blockers

1. **OB-6 (Tigris Live)**: Not provisioned; awaiting approval for `fly storage create`.
2. **OB-5 (External GitHub Actions Trigger Live)**: `.github/workflows/sprite-trigger.yml` `schedule:` remains disabled pending approval and external auth setup (`url-auth: sprite` currently gates inbound HTTP).
3. **Ollama Cloud Inference Credits**: Connector `HSngqlh3O2GisrCBouSNxg` returns HTTP 402 on chat completions until Ollama Cloud credits/plan are added.
4. **Full Cold-Sleep Soak (OB-8 residual)**: Service restart persistence on SQLite WAL is verified; a multi-minute idle-to-cold sleep cycle should be verified before enabling recurring schedules.

## 15. Known Costs or Pending Resource Approvals

- **Session Spend**: **$0.00** (`liquid/lfm-3-1.7b:free` and `nvidia/nemotron-3.5-lightning:free` reported `cost: 0`; NASA MCP/CMR/Harmony/EDL auth are free; no Tigris bucket or bulk downloads executed).
- **Pending Approvals**:
  - `fly storage create` (Tigris bucket) if durable multi-run object storage and recurring schedules are desired.
  - Adding Ollama Cloud credits if Ollama Cloud fallback inference is required in production.
  - Enabling `.github/workflows/sprite-trigger.yml` recurring `schedule:` and configuring Sprite URL auth/secrets for external webhook delivery.
  - Explicit user confirmation inside the UI/API before running a real granule download + `vegetation_ndvi` execution job.

## 16. Deferred Security Task

- **Deferred Pre-Production Hardening**: Configure an encrypted system keyring (e.g., GNOME Keyring / Secret Service / OS keychain) for Fly.io CLI credentials currently stored unencrypted in `~/.sprites/keyring/` before final production hardening. Do **not** leave unencrypted local CLI credentials on shared or production operator machines.

---

## 17. Infrastructure Readiness & Hardening Update (`2026-11-28 UTC`)

- **Cold-Start & Wake Lifecycle Verified on `terragent`**:
  - Pre-wake (`02:39:04Z`, ~9h idle): `Status: cold`, checkpoints `v1`/`v2`/`v3` preserved.
  - Public URL probe (`02:39:16Z`): `https://terragent-b6zq4.sprites.app/health` → `HTTP/2 302` (`0.846s`, transitioning Sprite `cold → warm`).
  - Wake + exec (`02:39:38Z`–`02:39:39Z`, `1.37s`): `web` service `running`, `GET http://127.0.0.1:8080/health` → `HTTP 200`, SQLite WAL mode active, 9h-old `conv-live-oaxaca-01` slots + `plan-bac8e5ea389c` intact.
  - Post-hardening check (`02:44:03Z`): `web` `running`, `/health` `HTTP 200`, public URL `HTTP/2 302` (`url-auth: sprite`).
- **Local Hardening Patch (Awaiting Approved Redeploy to `terragent`)**:
  - Added startup `recover_interrupted_tasks()` + idempotent `POST /api/jobs/{id}/retry` (`services/agent/context.py`, `app.py`).
  - Enforced backend `BudgetConfig` limits (`422` files/MB/wall-min, `429` concurrency, `run_with_timeout`, `cleanup_job_temp_files`, `GET /api/limits`) (`schemas.py`, `tools.py`, `app.py`).
  - Separated Ollama Cloud `discovery_ok` from `inference_status="unavailable_billing"` (`HTTP 402` zero-retry) and added exponential backoff retries for transient errors (`router.py`, `/api/providers/status`).
  - Added `TigrisStore.validate_config()`, SHA-256 `Metadata`, `select_storage_backend()`, schedule pause/resume/modify endpoints, and hardened `.github/workflows/sprite-trigger.yml` (`schedule:` still commented out).
  - Local verification after final code edit: `ruff format --check . && ruff check .` (`0` errors), `.venv/bin/pytest tests/ -m "not live" -v` (**42 passed**), YAML syntax valid.
