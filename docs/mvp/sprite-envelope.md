# OB-11 / OB-12 — Fly.io Sprite Envelope & Enforceable Backend Limits

Date: 2026-11-28 UTC
Organization: `nunez-arzola-axel`
Sprite Name: `terragent` (`sprite-c806a23e-ee4b-4c7b-bd00-97e04b860e63`)
Status: **PASS (Live Sprite Envelope Verified; Enforceable Backend Limits Implemented & Tested Locally)**

## 1. Observed Sprite Envelope (`terragent`)

| Item | Observed Live Value on `terragent` |
|---|---|
| Lifecycle States | `cold` (idle) → `warm` (`0.846s` HTTP wake) → `running`/`active` (`1.37s` exec wake) |
| Kernel / Arch | `Linux terragent 6.12.119-fly #1 SMP PREEMPT_DYNAMIC x86_64` |
| CPU / RAM / Disk | `8` vCPUs, `8.0 GiB` RAM, `99G` overlay disk (`99G` available) |
| Services | `web` (`uvicorn services.agent.app:app --port 8080`, `HTTP 200` on `/health`) |
| Checkpoints | `v1`, `v2` (`pre-terraagent-mvp-deploy`), `v3` (`terraagent-mvp-live-verified`) |

## 2. Enforceable Backend Resource Limits (Priority B)

All limits are configured via `BudgetConfig.from_env()` (`services/agent/schemas.py`), exposed read-only at `GET /api/limits`, and enforced in the backend (`services/agent/tools.py`, `services/agent/router.py`, `services/agent/app.py`):

| Limit | Default | Env Var | Enforcement Location |
|---|---|---|---|
| Max wall-clock duration | `30` min | `JOB_BUDGET_WALL_MIN` | `AgentToolset.run_with_timeout` (`asyncio.wait_for`) + `enforce_plan_budget` (`HTTP 422`) |
| Max download size | `100.0` MB | `JOB_MAX_DOWNLOAD_MB` | `AgentToolset.enforce_plan_budget` (`HTTP 422`) + `EarthaccessClient.validate_fetch_bounds` (`RefusedFetch`) |
| Max files per task | `20` | `JOB_MAX_FILES` | `AgentToolset.enforce_plan_budget` (`HTTP 422`) + `EarthaccessClient.validate_fetch_bounds` |
| Max concurrent active tasks | `2` | `JOB_MAX_CONCURRENT_TASKS` | `AgentToolset.enforce_plan_budget` via `StateStore.count_active_tasks()` (`HTTP 429`) |
| Max agent iterations / tool calls | `25` / `60` | `JOB_MAX_ITERATIONS`, `JOB_MAX_TOOL_CALLS` | `ProviderRouter.check_tool_budget` (`tool_guard_exceeded`) |
| Max task tokens / spend | `500,000` / `$5.00` | `JOB_BUDGET_TOKENS`, `JOB_BUDGET_SPEND_USD` | `ProviderRouter.complete` (`budget_cap_reached`) |
| Provider timeout / retries | `30.0s` / `2` retries | `PROVIDER_TIMEOUT_S`, `PROVIDER_MAX_RETRIES` | `ProviderRouter.complete` (exponential backoff for retryable errors only; `402`/`401`/`403` never retried) |
| Scratch file cleanup | Automatic | — | `AgentToolset.cleanup_job_temp_files` called on cancel, failure, and timeout |
