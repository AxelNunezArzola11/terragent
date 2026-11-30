# TerraAgent Cost Analysis (MVP Baseline)

Date: 2026-11-27 UTC

## 1. Per-Component Cost Model

| Component | Pricing / Tier Baseline | MVP Verification Cost | Operational Guardrails |
|---|---|---|---|
| **NASA Earthdata MCP & CMR REST** | Free, unauthenticated metadata APIs | **$0.00** | Max 10 collections/query, 1000-record verification cap |
| **NASA Earthdata (`earthaccess` / Harmony)** | Free with Earthdata Login account | **$0.00** | Subset-first guard (`RefusedFetch`), max 20 granules / 100 MB per job |
| **Fly.io Sprite** | Billed only while active (pauses warm ~30s idle, cold later); 100 GB ext4 TRIM-friendly storage | Pending live Sprite verification | Tasks API holds active only during confirmed runs |
| **OpenRouter Connector** | Managed (billed to Sprites invoice) or BYOK | Blocked until Connector live check | Per-task cap: 500,000 tokens / $5.00 USD (`JOB_BUDGET_SPEND_USD=5`) |
| **Ollama Cloud Connector** | Org-configured Connector | Blocked until Connector live check | Explicit fallback only; model & tokens logged in `ProviderResult` |
| **Tigris Storage** | Free tier / pay-per-GB; no bucket created without approval | **$0.00** (local HMAC fallback active) | Explicit approval required before `fly storage create` |
| **GitHub Actions Trigger** | Free on standard GitHub Actions runners (`workflow_dispatch` only by default) | **$0.00** | `schedule:` disabled by default until user approval |

## 2. Live Verification Ceiling
All live verification probes in this phase stay strictly within the **$0.00 target / $1.00 abort ceiling** (metadata queries, read-only capability probes, single minimal EDL login verification; zero bulk downloads and zero paid AI calls without approval).
