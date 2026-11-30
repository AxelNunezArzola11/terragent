# TerraAgent — GitHub Actions Manual Automation Report

Date: 2026-11-28 UTC  
Workflow Path: [sprite-trigger.yml](file:///home/axelnez/Documentos/13semestre/hacksgiving/.github/workflows/sprite-trigger.yml)  
Status: **Implemented & YAML-Validated Locally; Live External GHA Dispatch Not Executed (No GitHub Repo/Secrets Configured Yet)**

---

## 1. Workflow Architecture & Guardrails

- **Manual Trigger Only**: Uses `on: workflow_dispatch:` with **no** `schedule:` block (`assert "schedule" not in on_block`). Recurring execution remains disabled until explicit user approval of cadence, workload, and cost.
- **Least Privilege**: `permissions: { contents: read }`, `timeout-minutes: 5`, strict choice/regex input validation:
  - `task_type`: `health_check` *(default)* or `trigger_schedule`.
  - `schedule_id`: validated against `^[A-Za-z0-9_-]{1,64}$` only when `task_type == "trigger_schedule"` (never passed into arbitrary shell eval).
  - `idempotency_key`: optional UUID v4 (generated once per workflow run and reused across every retry).
- **Cold-Wake Readiness & Idempotent Trigger**:
  1. Wakes `https://terragent-b6zq4.sprites.app` (`SPRITE_TRIGGER_URL`) and polls `GET /health` up to `6` attempts (`5s` interval) expecting `"status":"ok"`.
  2. When `task_type == "trigger_schedule"`, calls `POST /trigger` (`--retry 3 --retry-delay 5 --retry-all-errors`) with `X-Trigger-Secret` and fixed `X-Idempotency-Key` + `run_key="gha-${GITHUB_RUN_ID}-${SCHEDULE_ID}"`, verifies non-empty `run_id` JSON, and records sanitized `Accepted run_id=...` into `$GITHUB_STEP_SUMMARY`.
  3. Fails clearly if Sprite readiness times out, `401` is returned on invalid secret, or `404` on unknown `schedule_id`.

---

## 2. Required GitHub Repository Secrets (Names Only — Never Values)

| Secret Name | Purpose |
|---|---|
| `SPRITE_API_TOKEN` *(or `FLY_API_TOKEN`)* | Bearer token to pass `url-auth: sprite` proxy on `terragent-b6zq4.sprites.app` |
| `TERRAAGENT_AUTOMATION_SECRET` *(or `TRIGGER_SHARED_SECRET`)* | Shared secret matching `TRIGGER_SHARED_SECRET` in `/home/sprite/.terraagent_secrets.env` for `/trigger` HMAC verification |
| `SPRITE_TRIGGER_URL` *(optional override)* | Defaults cleanly to `https://terragent-b6zq4.sprites.app` |

---

## 3. Cold-Start & Error Scenario Matrix

| Scenario | Verified Mechanism | Where Verified |
|---|---|---|
| Sprite sleeping (`cold` → `warm`/`running`) | Live `302` cold wake measured at `738.61 ms` (`1.34 s` wall); workflow retries `/health` up to `30s` (`6 × 5s`) | Host→Sprite curl + workflow step inspect |
| Sprite already running | Immediate `/health` `200 {"status":"ok",...}` on attempt `1` | Live on `terragent` `v12` |
| Invalid automation secret | `POST /trigger` returns `HTTP 401`, `curl --fail-with-body` fails step cleanly | Live `/trigger` on `terragent` + unit test |
| Invalid `schedule_id` or missing input | Regex/input validation aborts before HTTP POST; unknown ID returns `HTTP 404` | Local GHA YAML check + live `/trigger` |
| Repeated workflow / retry invocation | Single `IDEM_KEY` + `RUN_KEY` collapses duplicates (`deduped: true`, `run_id` unchanged) | Live `/trigger` + unit tests |
| External GitHub-hosted runner execution | **Not executed live** (workspace is non-Git local folder without configured GitHub repo/secrets) | Blocked pending GitHub push & secrets |
