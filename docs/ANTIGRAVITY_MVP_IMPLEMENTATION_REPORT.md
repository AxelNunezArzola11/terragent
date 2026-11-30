# TerraAgent — Antigravity MVP Implementation Report

Date: 2026-11-27 UTC
Overall Verdict: **CONDITIONAL GO** (local codebase, mocked/unit suite, frontend build, and live read-only NASA integrations verified; Fly.io Sprite runtime, Connectors, cold-wake, Tigris, and external trigger probes remain **BLOCKED** pending local `sprite` CLI installation and browser OAuth login).

---

## 1. Existing Sprite Identity and Verified Status

- **Status**: **BLOCKED — Requires User Action** (not created, reset, deleted, or guessed).
- Local environment checks confirmed `sprite`, `fly`, and `flyctl` CLIs are absent, `~/.sprites` / `~/.config/sprites` do not exist, and no `SPRITES_TOKEN` or `FLY_API_TOKEN` environment variable is set.
- Per `https://fly.io/sprites/agent-ready.md`, installing `sprite` and running `sprite login` requires operator approval and browser OAuth.
- No new Sprite was created and no Sprite name/ID was guessed. See §14 for the exact discovery commands.

## 2. Fly.io Organization and Runtime Configuration

- **Reported Organization**: `nunez-arzola-axel` (live org verification pending `sprite login`).
- **Official Lifecycle & Envelope Baseline** (`https://docs.fly.io/sprites/concepts/lifecycle.md`, fetched 2026-11-27):
  - States: `active` → `warm` (~30 s idle, 100–500 ms resume, memory frozen) → `cold` (memory dropped, 1–2 s fresh wake; TCP connections drop on pause).
  - Resources: **8 vCPUs**, platform-managed autoscaling memory, **100 GB** persistent ext4 filesystem (NVMe cache + durable object storage sync).
  - Services: runtime-owned HTTP server via `sprite-env services create web ... --http-port 8080` (logs at `/.sprite/logs/services/web.log`).
  - Long jobs: Tasks API (`http://sprite/v1/tasks` on `/.sprite/api.sock`, max 1 h per task with heartbeat).

## 3. Connector Verification Evidence

- **Official Documentation Verified**: `https://docs.fly.io/sprites/concepts/connectors.md` (fetched 2026-11-27).
- **Gateway Pattern**: `https://api.sprites.dev/v1/gateway/<provider>/<connection_id>/<path>` with **no `Authorization` header** (authenticated by Sprite identity, deny-by-default org policies).
- **Live Probe Status**: **BLOCKED** — calling `https://api.sprites.dev/v1/gateway/list` outside an authenticated Sprite returns `401 unauthorized` by design. Live verification must run via `sprite exec` inside the existing Sprite.

## 4. OpenRouter and Ollama Cloud Test Results

- **Provider Abstraction Implemented**: `services/agent/router.py` (`LLMProvider`, `OpenRouterConnectorProvider`, `OllamaCloudConnectorProvider`, `ProviderRouter`).
  - Externalized configuration via env vars (`MODEL_CONNECTOR`, `OLLAMA_CONNECTOR`, `AI_PROVIDER_ORDER`, `OPENROUTER_MODEL`, `OLLAMA_MODEL`).
  - Zero hardcoded API keys; omits `Authorization` headers on Sprite gateway calls.
  - Explicit non-silent fallback recording `provider`, `model`, `fallback_used`, `fallback_reason`, `tokens_used`, and `estimated_cost_usd` in `ProviderResult`.
  - Enforces timeouts (`30s`), token/spend caps (`500,000` tokens / `$5.00`), and tool-router guards (`25` iterations / `60` tool calls).
- **Test Results**:
  - Mocked unit test (`test_provider_router_explicit_fallback_and_auth_header_omission`): **PASS** (verified OpenRouter 503 → explicit fallback to Ollama Cloud `llama3.2`, no `Authorization` header sent).
  - Live OpenRouter / Ollama Cloud gateway inference tests: **BLOCKED** (require `sprite exec` inside the existing Sprite; zero paid API calls run).

## 5. Muse Integration Classification

- **Verified Identity**: Inspected local host filesystem (`~/.local/bin/muse`, `~/.local/bin/muse-bin-1.4.25-R9361.1`, workspace `.muse` placeholder directory, and `docs/VERIFICATION_LEDGER.md`).
- **Classification**: `muse` is the local AI coding agent launcher/runtime environment on the operator's Linux machine — **NOT a Fly.io Sprites runtime Connector** and not a cloud LLM provider.
- **Runtime Decision**: Excluded from TerraAgent's runtime LLM provider routing (`services/agent/router.py`).

## 6. NASA Earthdata Authentication Result

- **Local `.env` Inspection**: Confirmed `.env` exists (`chmod 600`) and defines `EARTHDATA_USERNAME` and `EARTHDATA_PASSWORD` (values never printed, logged, or committed).
- **Git Exclusion**: Created `.gitignore` excluding `.env`, `.env.*` (except `.env.example`), `.venv/`, `runs/`, and `*.db*`. (Note: workspace is not currently a Git repository; `.gitignore` is ready for `git init`.)
- **Live Authentication Test** (`test_live_earthaccess_login_from_dotenv`): **LIVE PASS** — `earthaccess.login(strategy="environment")` returned `authenticated: True` using `.env` loaded strictly in-memory, with zero bulk downloads and zero secret output.
- **Per-User Sprite Storage**: Implemented §3.3 encrypted credential lifecycle in `services/agent/context.py` (`enroll_edl_credentials`, `get_edl_credentials`, `revoke_edl_credentials` using Fernet derived from platform KEK + per-user random salt) and `/api/settings/edl` endpoints.

## 7. NASA MCP and Harmony Verification

- **NASA Earthdata MCP (`https://cmr.earthdata.nasa.gov/mcp/v1`)**: **LIVE PASS** (`tests/test_e2e_live.py::test_live_nasa_mcp_tools_list`).
  - Verified Streamable HTTP handshake + `tools/list` returns exactly the **7 discovery tools**: `get_citations`, `get_collections`, `get_granules`, `get_keywords`, `get_services`, `get_tools`, `get_variables`.
  - Confirmed **0 transformation tools** advertised; saved live payload to `tests/fixtures/mcp_tools_list.json`.
- **NASA Harmony Capabilities (`https://harmony.earthdata.nasa.gov/capabilities`)**: **LIVE PASS** (`tests/test_e2e_live.py::test_live_harmony_capabilities_matrix`).
  - `C2565807736-LPCLOUD` (`MCD19A3CMG`): all subsetting false, 0 services → routes to `earthaccess_local`.
  - `C2938664585-NSIDC_CPRD` (`SPL3SMP`): bbox/temporal/variable/reprojection true, `GEOTIFF` (`image/tiff`) & `NETCDF-4` (`application/netcdf`), service `sds/HOSS-regridder-reformatter` → routes to `harmony_server`.
  - `C3565574177-NSIDC_CPRD` (`ATL08`): bbox/temporal/variable true, `HDF` (`application/x-hdf`), service `sds/trajectory-subsetter` → routes to `harmony_server`.
  - Recorded in `docs/mvp/harmony-matrix.md`.

## 8. Implemented Modules and Created Files

All historical EGM reports (`./*.md`), `docs/PHASE0_AUDIT.md`, `docs/ARCHITECTURE_PROPOSAL.md`, `docs/EXECUTION_READINESS_PLAN.md`, `docs/FINAL_EXECUTION_READINESS_REPORT.md`, `docs/ANTIGRAVITY_IMPLEMENTATION_HANDOFF.md`, and `elephant-goldfish-model/` were preserved intact.

- **Root & Environment**: `.gitignore`, `pyproject.toml`, `requirements.lock`, `.env.example`, `.github/workflows/sprite-trigger.yml`
- **Discovery (`services/discovery/`)**: `__init__.py`, `README.md`, `models.py`, `mcp_client.py`
- **Geo/Temporal (`services/geo/`)**: `__init__.py`, `README.md`, `gazetteer.py`, `normalize.py`, `fetch_geodata.py`, `GEODATA.md`
- **Agent & API (`services/agent/`)**: `__init__.py`, `README.md`, `schemas.py`, `context.py`, `router.py`, `tools.py`, `app.py`
- **Data Access (`services/data/`)**: `__init__.py`, `README.md`, `manifest.py`, `earthaccess_client.py`, `harmony_client.py`
- **Processing (`services/processing/`)**: `__init__.py`, `README.md`, `base.py`, `vegetation_ndvi/{__init__.py,manifest.json,processor.py}`
- **Storage & Reports (`services/storage/`)**: `__init__.py`, `README.md`, `abstract.py`, `tigris.py`, `local.py`, `reports.py`
- **Scheduler (`services/scheduler/`)**: `__init__.py`, `README.md`, `models.py`, `trigger.py`, `runner.py`
- **Frontend (`apps/web/`)**: `package.json`, `vite.config.ts`, `tsconfig.json`, `eslint.config.js`, `index.html`, `src/{main.tsx,app.tsx,styles.css}`, `src/api/{types.ts,client.ts,schedules.ts}`, `src/components/{ChatThread,PlanCard,ProgressBar,ResultCard,MapView,HistoryView}.tsx`, `src/routes/{chat,tasks,schedules,settings}.tsx`, `tests/{setup.ts,plancard.test.tsx,api.test.ts}`
- **Tests & Fixtures (`tests/`)**: `__init__.py`, `test_skeleton.py`, `test_discovery.py`, `test_geo.py`, `test_api.py`, `test_downloads.py`, `test_harmony.py`, `test_plugin_ndvi.py`, `test_storage.py`, `test_scheduler.py`, `test_e2e_live.py`, `fixtures/{mcp_tools_list.json,manifest.example.json}`
- **Documentation (`docs/`)**: `deployment.md`, `cost-analysis.md`, `ANTIGRAVITY_MVP_IMPLEMENTATION_REPORT.md`, `VERIFICATION_LEDGER.md` (addendum), `mvp/{README,sprite-envelope,connector,state-store,step2-decisions,harmony-matrix,tigris,trigger,wake-budget,live-test}.md`

## 9. Test Results and Exact Counts

- **Python Lint & Format**: `.venv/bin/ruff format --check .` and `.venv/bin/ruff check .` → **0 errors** (74 files formatted/checked).
- **Python Unit & Mocked Integration Suite** (`.venv/bin/pytest tests/ -m "not live" -v`): **34 passed, 0 failed** (4 live tests deselected).
- **Python Live Read-Only NASA Integration Suite** (`.venv/bin/pytest tests/test_e2e_live.py -m live -v`): **4 passed, 0 failed**.
- **Frontend Lint, Tests, and Build** (`apps/web`):
  - `npm run lint` (`eslint .`): **0 errors**.
  - `npm run test` (`vitest run`): **2 test files passed, 2 tests passed**.
  - `npm run build` (`tsc -b && vite build`): **Succeeded**; initial JS bundle `index-bwhDcLki.js` = **237.02 kB raw / 73.74 kB gzip** (73,737 bytes, well under the 500 kB gzip OB-2 budget); `maplibre-gl` lazy-loaded in separate chunk (`285.42 kB gzip`).

## 10. Live Integrations vs. Mocks vs. Blocked

| Capability | Classification | Evidence / Notes |
|---|---|---|
| NASA MCP `tools/list` (7 tools) | **Live Integration Test** | `test_live_nasa_mcp_tools_list` + `tests/fixtures/mcp_tools_list.json` |
| NASA Harmony `/capabilities` (3 collections) | **Live Integration Test** | `test_live_harmony_capabilities_matrix` + `docs/mvp/harmony-matrix.md` |
| `earthaccess` EDL authentication | **Live Integration Test** | `test_live_earthaccess_login_from_dotenv` (`authenticated: True`) |
| Oaxaca, Mexico (Aug 2024) discovery → `PlanCard` | **Live Integration Test** | `test_live_oaxaca_august_2024_conversational_flow` (live CMR + Harmony, unconfirmed plan) |
| Offline gazetteer (10/10 OB-2 set), WGS84/antimeridian geo, timezones | **Unit Test** | `tests/test_geo.py` (6/6 passed) |
| SQLite WAL persistence, per-user EDL encryption, plan-confirm 401/404/409, idempotency | **Unit / API Test** | `tests/test_api.py` (4/4 passed) |
| `vegetation_ndvi` plugin, scale/offset/QA/CRS/units, NetCDF/GeoTIFF/JSON/CSV/GeoJSON/Zarr | **Unit Test** | `tests/test_plugin_ndvi.py` (2/2 passed) |
| Local HMAC signed URLs, expiry, traversal rejection, report/provenance JSON | **Unit Test** | `tests/test_storage.py` (3 local/report tests passed) |
| Trigger secret constant-time verify, UUIDv4, 24h dedup, missed-run, breaker parking | **Unit / API Test** | `tests/test_scheduler.py` (3/3 passed) |
| ProviderRouter OpenRouter → Ollama Cloud fallback | **Mock Test** | `test_provider_router_explicit_fallback_and_auth_header_omission` |
| `earthaccess` download retry, resume, checksum mismatch, `RefusedFetch` | **Mock Test** | `tests/test_downloads.py` (4/4 passed) |
| Harmony submit/poll/cancel transitions | **Mock Test** | `tests/test_harmony.py` (2/2 passed) |
| Tigris S3 put/get/presign/delete round-trip | **Mock Test** | `test_tigris_store_mocked_round_trip_and_checksum` (`FakeS3Client`) |
| Sprite identity/envelope, Connector live inference, Sprite cold-wake, live Tigris, live GHA trigger | **Blocked / Not Executed** | Pending local `sprite login` + operator approval |

## 11. Storage and Scheduling Status

- **Storage**: `LocalHMACStore` is active as the documented degraded fallback (`supports_recurring = False`). `TigrisStore` is implemented and mock-tested, with zero paid buckets created. Recurring schedules are blocked (`HTTP 409`) under degraded local storage unless explicitly overridden for controlled tests.
- **Scheduling**: `POST /trigger`, `ScheduleRunner`, and `.github/workflows/sprite-trigger.yml` are implemented and verified locally. The GitHub Actions `schedule:` block is commented out (`workflow_dispatch` only) so **zero recurring jobs are active**.

## 12. Security Verification

- `.env` excluded via `.gitignore`; zero `.env` secrets printed, logged, or committed.
- Per-user EDL credentials encrypted at rest in SQLite using Fernet with platform KEK + per-user salt (`services/agent/context.py`).
- Per-user query isolation (`user_id` scoping on conversations, plans, tasks, schedules, runs, manifests, EDL creds, and signed downloads).
- HMAC-SHA256 signed download URLs (`exp <= 900s`, constant-time verify, path-traversal rejection).
- Constant-time `X-Trigger-Secret` verification + UUIDv4 `X-Idempotency-Key` 24h dedup on `POST /trigger`.
- Subset-first download guard (`RefusedFetch` blocks global unsubsetted or >100 MB downloads) and allowlisted scientific file loaders only (no `pickle`, no execution of downloaded files).

## 13. Remaining Blockers

| Blocker | Status | Reason |
|---|---|---|
| OB-5 (Trigger live firing) | **BLOCKED** | Requires Sprite HTTPS URL + `TRIGGER_SHARED_SECRET` + single manual firing |
| OB-6 (Tigris live round-trip) | **BLOCKED** | Requires Fly account + approval for `fly storage create` |
| OB-7 (Connectors live probe) | **BLOCKED** | Requires `sprite exec` inside existing Sprite for `https://api.sprites.dev/v1/gateway/list` |
| OB-8 (SQLite WAL cold-wake) | **BLOCKED** | Requires sleep/cold-wake test on existing Sprite |
| OB-11 (Sprite envelope probes) | **BLOCKED** | Requires `sprite` CLI auth to inspect existing Sprite in org `nunez-arzola-axel` |

## 14. Required User Actions

Run these commands locally (do **not** create a new Sprite):

```bash
# 1. Install official Fly.io Sprites CLI
curl https://sprites.dev/install.sh | bash

# 2. Authenticate via browser OAuth (choose org: nunez-arzola-axel)
sprite login

# 3. Identify and select your already-created Sprite
sprite list
sprite use <EXISTING_SPRITE_NAME>
sprite info

# 4. Probe Sprite runtime envelope and Connectors inside the existing Sprite
sprite exec -- bash -c "uname -a && nproc && free -h && df -h / /home/sprite"
sprite exec -- curl -s https://api.sprites.dev/v1/gateway/list
```

## 15. Known or Potential Infrastructure / Model Costs

- **Incurred in this session**: **$0.00** (all NASA probes were free metadata/auth; zero downloads, zero buckets, zero paid LLM calls).
- **Future operational costs**: Fly.io Sprite compute when active (free starter credit / monthly free allowance per `agent-ready.md`), managed OpenRouter Connector usage (capped at `JOB_BUDGET_SPEND_USD=5.00` per task), and optional Tigris storage above free tier.

## 16. Next Recommended Implementation Step

Authenticate the `sprite` CLI (`sprite login`), verify the existing Sprite and its OpenRouter / Ollama Cloud Connectors via `sprite info` and `sprite exec -- curl -s https://api.sprites.dev/v1/gateway/list`, deploy the verified codebase onto the existing Sprite behind a `sprite checkpoint create`, and run the OB-11 / OB-7 / OB-8 live Sprite probes before requesting explicit approval for one bounded (<100 MB, $0) single-granule download + `vegetation_ndvi` run.

---

## 17. Live Sprite Deployment & Validation Update (`terragent`, 2026-11-27 UTC)

Following user authentication of `sprite` CLI (`2026-11-03`) in organization `nunez-arzola-axel` (temporary dev keyring arrangement retained untouched; encrypted system keyring hardening deferred pre-production), TerraAgent was deployed and validated live on the pre-existing `terragent` Sprite (`sprite-c806a23e-ee4b-4c7b-bd00-97e04b860e63`, `https://terragent-b6zq4.sprites.app`):

- **OB-11 (Sprite Envelope)**: **PASS** — 8 vCPUs, 8.0 GiB RAM, 99G overlay disk, Python 3.13.17, Node v24.22.1, runtime-owned `web` service on port 8080 (`HTTP 200` on `/health`, `/`, `/api/providers/status`), external proxy `HTTP 302` (`url-auth: sprite`).
- **OB-7 (Connectors)**: **PASS for OpenRouter & Gateway** — authorized `terragent` (`name_prefix: terragent`) on OpenRouter (`pBjvOr7sRwmemYB20y7Acg`: 441 models, `:free` chat returned `'OK'` at `$0.00`) and Ollama Cloud (`HSngqlh3O2GisrCBouSNxg`: 25 models listed `HTTP 200`; chat returned upstream `HTTP 402` credits required). Also documented org Meta Connector (`5fbCSW8eiX4Zd9mwVx-2DQ`, `muse-spark-1.3`, left deny-by-default) vs local `~/.local/bin/muse`.
- **OB-8 (State Store)**: **PASS for SQLite WAL restart** (`sprite-env services restart web` preserved Oaxaca conversation slots & PlanCard); full idle-to-cold sleep soak remains NOT TESTED.
- **OB-6 (Tigris)** & **OB-5 (External GHA Schedule)**: remain **BLOCKED** pending user approval for paid Tigris provisioning and enabling recurring external schedules (`LocalHMACStore` and `POST /trigger` HTTP contract both verified **LIVE PASS** on `terragent`).
- **Sprite Test Suites**: Inside `terragent`, `ruff` passed (`0` errors across 76 files), `pytest tests/ -m "not live"` passed (**35/35**), and `pytest tests/test_e2e_live.py -m live` passed (**4/4**). Full details in `docs/TERRAGENT_SPRITE_DEPLOYMENT_REPORT.md`.
