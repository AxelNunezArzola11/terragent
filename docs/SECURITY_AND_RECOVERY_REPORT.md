# TerraAgent — Security and Recovery Report

Date: 2026-11-28 UTC  
Scope: Authorization, Secrets Governance, Resource Bounds, Storage Security, and Restart Recovery

---

## 1. Access Control & Secrets Hygiene

- **API User Isolation**: Every job, plan, chat, output, schedule, and artifact download endpoint enforces `X-User-Id` (`HTTP 401` if absent) and filters SQLite queries by `(user_id, id)`, returning `HTTP 404` on cross-user lookups.
- **Artifact Presigned URL Authorization**: `JobExecutor` stores only sanitized artifact metadata (`label`, `filename`, `rel_path`, `bytes`, `sha256`, `verified`) in SQLite; `GET /api/jobs/{job_id}` strips internal storage keys (`rel_path`), and `GET /api/jobs/{job_id}/artifacts/{label}/download` generates a short-lived `300s` presigned URL on demand **only** after verifying ownership and object existence.
- **Admin Endpoint Protection**: `GET /api/admin/metrics` validates `X-Admin-Secret` with constant-time `hmac.compare_digest` against `ADMIN_METRICS_SECRET` / trigger secret (`401` if missing, invalid, or unconfigured); SQLite `execution_metrics` hashes `user_id` (`tenant_hash`, 16 hex chars) and never stores secrets or raw user identifiers.
- **Private Bucket & Keyring Deferral**: Private Tigris bucket `terrabase` (`Public: False`) rejected direct unauthenticated access (`HTTP 403`), tampered presigned signatures (`HTTP 403`), and expired URLs (`HTTP 403`). `/home/sprite/.terraagent_secrets.env` remains `chmod 600` and unmodified in Phase 4; `~/.sprites/keyring/` hardening remains explicitly deferred to the final pre-production security phase.

---

## 2. Resource Governance & Failure Safety

- **Backend Caps (`BudgetConfig` / OB-11)**: `max_files_per_task=20`, `max_download_mb=100.0`, `wall_min=30`, `max_concurrent_tasks=2` (counting `queued`, `running`, `validating`, `uploading`), `provider_timeout_s=30.0`, `provider_max_retries=2`.
- **Download & Processing Guards**: `EarthaccessClient` rejects global unsubsetted downloads, oversized requests, HTML login redirects (`edl_auth_redirect`), and SHA-256 mismatches; `VegetationNDVIPlugin` + `scientific_runner` refuse unadapted NASA collections (`unsupported_processing_adapter`) cleanly instead of inventing outputs.
- **Scratch Cleanup**: `AgentToolset.run_with_timeout()`, `cancel_job()`, and `run_bounded_scientific_workflow()` `except:`/`finally:` blocks remove `runs/<user_id>/<job_id>/tmp` directories so partial/failed downloads do not exhaust disk.

---

## 3. Restart Recovery & Artifact Reconciliation (`StateStore.recover_interrupted_tasks`)

On application startup (`create_app`), `StateStore.recover_interrupted_tasks(object_store=storage)` inspects any job stranded in `running`, `validating`, or `uploading`:
1. **Reconciliation Path**: If artifact metadata includes `manifest` or `provenance` and `object_store.exists(...)` confirms every recorded artifact exists in Tigris/local storage, the task reconciles cleanly to `state="succeeded"`, `stage="finalized"`, `validation_status="passed"` (audit: `task_reconciled_from_artifacts`) — preventing redundant NASA re-downloads or uploads.
2. **Recoverable Failure Path**: Otherwise, the task transitions to `state="failed"` with `error.code="interrupted_on_restart"` (`recoverable: True`), preserving any partial metadata so the user can trigger an idempotent `POST /api/jobs/{id}/retry` explicitly.
3. **Duplicate Prevention**: Both `plans.confirmed` atomic SQL update + unique `tasks.idempotency_key` + `JobExecutor._active_jobs` guarantee a plan cannot launch twice across retries or concurrent HTTP calls.
