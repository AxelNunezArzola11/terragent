# TerraAgent — Phase 4 Conversational Execution Report

Date: 2026-11-28 UTC  
Phase 4 Implementation Status: **Implemented and Locally Verified (Pending User Deployment Authorization to `terragent`)**  
Existing Baseline Preserved: Sprite `terragent` checkpoint `v12` (`phase3-vnp13a3-e2e-live-verified`)

---

## 1. Architecture Changes

Phase 4 connects TerraAgent's conversational plan-and-confirm workflow directly to the verified `run_bounded_scientific_workflow()` pipeline ([scientific_runner.py](file:///home/axelnez/Documentos/13semestre/hacksgiving/services/processing/scientific_runner.py)) through an asynchronous non-blocking background dispatcher ([executor.py](file:///home/axelnez/Documentos/13semestre/hacksgiving/services/agent/executor.py)) — zero duplicate scientific runners were introduced.

```
POST /api/chat ──► PlanCard (verified CMR granules + adapter_supported metadata)
                        │
        (Explicit user click: Confirm & Run)
                        ▼
POST /api/confirm ─► StateStore.confirm_plan() + create_task(state="queued")
                        │  returns immediately with job_id (<2s)
                        ▼
               JobExecutor.enqueue()
                        │  checks adapter support + asyncio.to_thread(run_bounded_scientific_workflow)
                        ▼
               Honest Stage Progression:
               accepted ─► granule_validation ─► nasa_download ─►
               scientific_processing ─► quality_validation ─►
               artifact_upload ─► finalized (succeeded / failed)
                        │
                        ▼
GET /api/jobs, GET /api/jobs/{id}, GET /api/jobs/{id}/artifacts,
GET /api/jobs/{id}/artifacts/{label}/download (authorized presigned URL, ttl=300s)
```

---

## 2. Job State Machine & Honest Stages

- **Persistent States (`JobState` in `services/agent/schemas.py`)**:
  - Active states: `queued`, `running`, `validating`, `uploading` (all counted in `StateStore.count_active_tasks()` for OB-11 concurrency caps).
  - Terminal states: `succeeded`, `failed`, `canceled`.
- **Stage Timeline (`tasks.stage` & `tasks.stage_events`)**:
  1. `accepted` (`queued`) — Job accepted and persisted.
  2. `granule_validation` (`running`) — Granule & adapter support verified; unadapted CMR collections fail cleanly with `unsupported_processing_adapter` instead of inventing output.
  3. `nasa_download` (`running`) — Bounded Earthdata authenticated download.
  4. `scientific_processing` (`running`) — Reprojection, scale/offset/fill, QA masking, and NetCDF/GeoTIFF/JSON/GeoJSON export.
  5. `quality_validation` (`validating`) — 11-point `validate_scientific_outputs()` check.
  6. `artifact_upload` (`uploading`) — Upload to `TigrisStore` / `LocalHMACStore` + SHA-256 verification.
  7. `finalized` (`succeeded` / `failed`) — Summary, provenance references, and artifact metadata saved.
- In the React UI ([ProgressBar.tsx](file:///home/axelnez/Documentos/13semestre/hacksgiving/apps/web/src/components/ProgressBar.tsx)), active `0%` states omit `value` on native `<progress>` (indeterminate) instead of faking percentages.

---

## 3. API Contracts Extended

All routes require `X-User-Id` authentication and scope queries strictly to `(user_id, job_id)`:

| Method & Path | Purpose | Security / Semantics |
|---|---|---|
| `POST /api/confirm` | Atomically confirm plan, enqueue async execution, return `ConfirmResponse` promptly | Requires `X-Idempotency-Key` / `idempotency_key` for replay; duplicate confirm returns existing `job_id` (`deduped: true`) without starting a second job |
| `GET /api/jobs` | List persisted jobs for `user_id` | Hydrated automatically on UI mount for page-refresh recovery; polled every `2s` while any job is active |
| `GET /api/jobs/{job_id}` | Full `JobStatus` including `stage`, `stage_events`, `artifacts`, `scientific_summary`, `validation_status`, `started_at`, `completed_at` | `404` on cross-user access; never exposes internal storage keys or raw signed URLs |
| `GET /api/jobs/{job_id}/artifacts` | List validated artifact metadata (`label`, `filename`, `bytes`, `sha256`, `verified`) | `401` unauthenticated, `404` cross-user |
| `GET /api/jobs/{job_id}/artifacts/{label}/download` | Verify object existence & generate short-lived presigned URL (`expires_in_s=300`) | Owner-authorized on demand; never exposes bucket credentials |
| `POST /api/jobs/{job_id}/retry` | Idempotently re-queue `failed` job and re-dispatch via `JobExecutor` | Rejects non-failed states (`409`) |

---

## 4. Granular Phase I Metrics Extensions

`execution_metrics` (`services/agent/context.py`) adds `queue_delay_s`, `download_duration_s`, `validation_duration_s`, `upload_duration_s`, and `planning_duration_s` (idempotently altered onto existing SQLite databases via `PRAGMA table_info` + `ALTER TABLE`). `summarize_metrics()` continues separating `planned` / `awaiting_confirmation` rows from `completed_scientific_tasks`.

---

## 5. Verification Status

- **Implemented and locally verified**:
  - `tests/test_phase4_conversational_and_ai.py::test_phase4_async_confirm_stages_artifacts_auth_and_metrics` (injected synthetic NetCDF workflow, real HTTP async client, full stage progression, `401`/`404`/`200` artifact auth, Phase I metrics).
  - `tests/test_phase4_conversational_and_ai.py::test_phase4_unsupported_adapter_fails_cleanly_without_fabricating_data`.
  - `apps/web/tests/execution_flow.test.tsx` (`vitest`: planning display, explicit confirmation, async refresh/poll recovery, failure + retry button, validated scientific metrics display, and authorized artifact download).
- **Not yet deployed to `terragent`**: Held locally pending explicit user deployment approval (`terragent` remains stable at checkpoint `v12`).
