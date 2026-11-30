# TerraAgent

Autonomous conversational NASA Earth observation data discovery, scientific plan-and-confirm orchestration, bounded `earthaccess` and Harmony processing, multi-batch 5-year scalable execution, first-class scientific CSV/NetCDF/GeoTIFF exports, and private Tigris artifact delivery on Fly.io Sprites.

---

## Architecture & Tech Stack

- **Backend (`services/`)**: Python 3.11+, FastAPI, Uvicorn, Pydantic v2, SQLite WAL persistence, `earthaccess`, `harmony-py`, `mcp`, `xarray`, `rioxarray`, `h5py`, `netCDF4`, `rasterio`, `pandas`, `numpy`, and `boto3`.
- **Frontend (`apps/web/`)**: React 19, TypeScript, Vite, MapLibre GL, and Vitest + Testing Library.
- **Directory Layout**:
  - [`services/agent/`](services/agent/): FastAPI entrypoint ([`app.py`](services/agent/app.py)), SQLite WAL state & job tracking ([`context.py`](services/agent/context.py)), async batch orchestrator ([`executor.py`](services/agent/executor.py)), AI provider router ([`router.py`](services/agent/router.py)), planning plugins ([`plugins.py`](services/agent/plugins.py)), schemas, and agent tools ([`tools.py`](services/agent/tools.py)).
  - [`services/discovery/`](services/discovery/): NASA CMR & Earthdata MCP dynamic collection search and exact `CMR-Hits` granule verification.
  - [`services/geo/`](services/geo/): Spatial/temporal bounding-box extraction, CRS handling, and geospatial helpers.
  - [`services/data/`](services/data/): Bounded NASA Earthdata / Harmony granule retrieval.
  - [`services/processing/`](services/processing/): End-to-end scientific NDVI pipeline ([`scientific_runner.py`](services/processing/scientific_runner.py)), HDF5 VIIRS loader, and CSV/NetCDF/GeoTIFF/JSON/Markdown exporters.
  - [`services/storage/`](services/storage/): Private Tigris S3-compatible artifact storage with SHA-256 verification and short-lived presigned URLs ([`tigris.py`](services/storage/tigris.py)).
  - [`services/scheduler/`](services/scheduler/): Scheduled scientific monitoring jobs.
  - [`apps/web/`](apps/web/): Single-page React UI (`PlanCard`, `ResultCard`, `ProgressBar`, typed `ApiError` client).
  - [`scripts/`](scripts/): Operations utilities for owner auth provisioning, Tigris secrets, verification, and metrics export.
  - [`tests/`](tests/): Offline unit/integration suite plus opt-in `@pytest.mark.live` checks.
  - [`.github/workflows/`](.github/workflows/): Manual-only `workflow_dispatch` trigger workflow ([`sprite-trigger.yml`](.github/workflows/sprite-trigger.yml)).
  - [`docs/`](docs/): Architecture proposals, deployment guides, audits, and verification ledgers.

---

## Local Installation & Development

### Backend

```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -e ".[dev]"

# Copy placeholder environment variables and populate local values (never commit .env)
cp .env.example .env

# Run the FastAPI service locally
.venv/bin/uvicorn services.agent.app:app --reload --host 127.0.0.1 --port 8000
```

### Frontend

```bash
cd apps/web
npm ci
npm run dev
```

---

## Environment Variables & Credential Safety

All configuration keys are declared with empty or safe default values in [`.env.example`](.env.example).

> **Credential Safety**: Never commit `.env`, `.env.*` (other than `.env.example`), `.terraagent_secrets.env`, `.netrc`, API keys, passwords, session cookies, private keys, or presigned URLs to version control.

Key variable groups in [`.env.example`](.env.example):

- **Authentication & Sessions**: `TERRAAGENT_OWNER_USER_ID`, `TERRAAGENT_OWNER_PASSWORD_HASH` (PBKDF2-HMAC-SHA256), `TERRAAGENT_SESSION_SECRET`, `TERRAAGENT_SESSION_TTL_S`, `TERRAAGENT_COOKIE_SECURE`, `TERRAAGENT_REQUIRE_SIGNED_AUTH`, `CORS_ALLOW_ORIGINS`.
- **NASA Earthdata**: `NASA_MCP_URL`, `EARTHDATA_USERNAME` (authenticated runtime uses Earthdata credentials provisioned safely on host/Sprite, never checked in).
- **Tigris Object Storage**: `STORAGE_BACKEND`, `TIGRIS_BUCKET` / `BUCKET_NAME`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`.
- **AI Sprites Connector**: `MODEL_CONNECTOR`, `OLLAMA_CONNECTOR`, `AI_PROVIDER_ORDER`, `OPENROUTER_MODEL`, `OPENROUTER_FALLBACK_MODELS`, `OLLAMA_MODEL`.
- **Execution Budgets & 5-Year Limits**: `JOB_MAX_ANALYSIS_YEARS` (`5`), `JOB_MAX_DOWNLOAD_MB`, `JOB_MAX_BATCH_DOWNLOAD_MB`, `JOB_MAX_TOTAL_DOWNLOAD_MB`, `JOB_MAX_BATCHES`, `JOB_MAX_CONCURRENT_BATCHES`, `JOB_MAX_BATCH_WALL_MIN`, `JOB_MAX_AGGREGATE_STORAGE_MB`, `JOB_MAX_RETRIES_PER_BATCH`, `JOB_MAX_CONCURRENT_TASKS`, plus wall/RAM/scratch/token caps.

---

## Testing & Build Commands

```bash
# Python formatting, linting, and offline unit/integration suite
.venv/bin/ruff format --check .
.venv/bin/ruff check .
.venv/bin/pytest tests/ -m "not live" -v

# Frontend lint, unit/integration tests, and production bundle
cd apps/web
npm run lint
npm run test
npm run build
```

Note: Live NASA / Sprite integration tests are marked `@pytest.mark.live` and excluded in offline runs via `-m "not live"`.

---

## NASA Earthdata Integration

1. Conversational discovery parses study area coordinates, temporal windows (up to `JOB_MAX_ANALYSIS_YEARS=5`), and scientific parameters.
2. [`services/discovery/`](services/discovery/) queries NASA CMR / Earthdata MCP dynamically, verifies `CMR-Hits` granule availability, and ranks candidate collections.
3. [`services/agent/tools.py`](services/agent/tools.py) produces an explicit unconfirmed `PlanCard` displaying dataset metadata, expected download size, batch budget, and `adapter_supported` status.
4. No downloads, job creation, or Tigris writes occur until the authenticated user explicitly confirms the plan (`POST /api/plans/{plan_id}/confirm`), protected by SQLite `BEGIN IMMEDIATE` concurrency guards.

---

## OpenRouter & Ollama Cloud (Fly Sprites Connector)

[`services/agent/router.py`](services/agent/router.py) routes LLM inference through the Fly Sprites Connector (`OpenRouter` primary, `Ollama Cloud` fallback) so API keys do not need to be stored directly inside the Sprite application process.

- Default primary model: `particle-ai/particle-1:free`
- Default fallback model: `baidu/ernie-5.5-flash-preview:free`
- Enforces empty/malformed response rejection, per-model cooldowns, and sanitized error messages in API/UI responses.

---

## Fly.io Sprites & Private Tigris Storage Deployment

- **Owner Cookie Authentication**: Fail-closed session authentication (`POST /api/auth/login`, `GET /api/auth/session`, `POST /api/auth/logout`) using PBKDF2-HMAC-SHA256 (`260,000` iterations), `HttpOnly` / `SameSite=lax` HMAC-SHA256 cookies, IP rate limiting, and persistent `revoked_sessions` replay protection in [`services/agent/app.py`](services/agent/app.py). Provision owner auth with `.venv/bin/python scripts/set_owner_auth.py`.
- **SQLite WAL Persistence & Recovery**: Thread-safe `RLock` + `PRAGMA busy_timeout=5000`, `job_batches` incremental execution state, orphaned active-job boot recovery, and verified-artifact reconciliation in [`services/agent/context.py`](services/agent/context.py).
- **Private Tigris Bucket (`terrabase`)**: SHA-256 verification, cross-user key isolation, short-lived presigned GET links (`300 s`), and failed-validation artifact withholding in [`services/storage/tigris.py`](services/storage/tigris.py).
- **Manual GitHub Actions Trigger**: [`sprite-trigger.yml`](.github/workflows/sprite-trigger.yml) uses `workflow_dispatch` only with `contents: read`, env-isolated input validation, and strict UUID v4 idempotency.

---

## Current Scientific Capabilities & Limitations

- **Supported End-to-End NDVI Processing**: NASA VIIRS `VNP13A3 V002` (monthly) and `VNP13A2 V002` (16-day) via `VegetationNDVIPlugin` and `load_viirs_vnp13_hdf5` in [`services/processing/scientific_runner.py`](services/processing/scientific_runner.py).
- **Exported Scientific Artifacts**: First-class CSV exports (`ndvi_summary.csv`, `ndvi_time_series.csv`, `ndvi_spatial_sample.csv`), NetCDF, GeoTIFF, JSON statistics, manifest, provenance record, and Markdown report.
- **Discovery-Only Collections**: Other NASA CMR collections returned by discovery are presented in unconfirmed plans as discovery-and-planning only (`adapter_supported=false`) until dedicated scientific processing adapters are registered.
- **Bounded Scale**: Multi-year analyses are bounded to a 5-year maximum window (`JOB_MAX_ANALYSIS_YEARS=5`) and configurable per-batch / total download and batch count budgets.

---

## Documentation

- [Deployment Guide](docs/deployment.md)
- [Architecture Proposal](docs/ARCHITECTURE_PROPOSAL.md)
- [Phase 4 Final Implementation Report](docs/PHASE4_FINAL_IMPLEMENTATION_REPORT.md)
- [Phase 4 Final Deployment Readiness](docs/PHASE4_FINAL_DEPLOYMENT_READINESS.md)
- [Phase 4 Live Acceptance Report](docs/PHASE4_LIVE_ACCEPTANCE_REPORT.md)
- [Phase 4 Rollback Procedure](docs/PHASE4_ROLLBACK_PROCEDURE.md)
- [Phase 4 Predeployment Audit](docs/PHASE4_PREDEPLOYMENT_AUDIT.md)
- [Verification Ledger](docs/VERIFICATION_LEDGER.md)
