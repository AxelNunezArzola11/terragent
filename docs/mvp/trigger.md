# OB-5 — External Trigger Provider & Recurring Scheduling Plan

Date: 2026-11-28 UTC
Primary Provider: **GitHub Actions → Sprite HTTPS `POST /trigger`** (`.github/workflows/sprite-trigger.yml`)
Status: **PARTIAL / BLOCKED ON EXTERNAL RECURRING FIRING (Local & Sprite `/trigger` LIVE PASS; GHA `schedule:` Disabled Pending Approval)**

## 1. Verified Capabilities & Hardened Controls

- **Auth & Secret Handling**: `POST /trigger` verifies `X-Trigger-Secret` via constant-time `hmac.compare_digest` (`401` on invalid/missing). Because `terragent` uses `url-auth: sprite` (`HTTP 302` without Fly token), `.github/workflows/sprite-trigger.yml` supports `Authorization: Bearer ${{ secrets.SPRITE_API_TOKEN }}` in addition to `X-Trigger-Secret` and `X-Idempotency-Key`.
- **Idempotency & Retries**: `curl --retry 3 --retry-delay 5 --retry-all-errors` reuses the exact same UUIDv4 `IDEM_KEY` and `RUN_KEY="gha-${GITHUB_RUN_ID}-${SCHEDULE_ID}"` so cold-wake retries never duplicate work inside the 24-hour dedup window.
- **Timezone & Missed-Run Policy**: `ScheduleRunner` interprets schedule cadences in the schedule's IANA timezone and converts `next_run_at` to UTC; runs arriving >30 min late are marked `missed_skipped` with an observable notice and manual catch-up option (never silent bulk catch-up).
- **Lifecycle Endpoints (`services/agent/app.py`)**: Added optimistic-locked `POST /api/schedules/{id}/pause`, `POST /api/schedules/{id}/resume`, `PATCH /api/schedules/{id}`, and `POST /api/schedules/{id}/cancel`.

## 2. Proposed Recurring Schedule Configuration (Currently Commented Out)

```yaml
# Disabled until explicit user approval and Tigris provisioning:
# schedule:
#   - cron: "0 6 * * *"   # Daily at 06:00 UTC (~30 runs/month; GitHub Actions free tier covers standard public/private quotas within limits)
```

- **Why Still Blocked**: (1) User approval required to activate recurring `schedule:` and set GitHub repository secrets (`SPRITE_TRIGGER_URL`, `TRIGGER_SHARED_SECRET`, `SPRITE_API_TOKEN`) + `vars.DEFAULT_SCHEDULE_ID`; (2) `LocalHMACStore` blocks recurring schedules (`HTTP 409`) until Tigris (OB-6) is provisioned or explicit degraded override is authorized; (3) No live GitHub Actions `schedule` event has fired yet.
