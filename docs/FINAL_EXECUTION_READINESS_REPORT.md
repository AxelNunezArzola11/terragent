# TerraAgent — Final Execution Readiness Report

Date: 2026-11-27 UTC. Language: English. Method: `docs/EXECUTION_READINESS_PLAN.md` v1.0 as checklist; EGM finding IDs/severities preserved; no classification changed to manufacture a verdict.

## 1. The 13 Blockers — final status

| ID | Status | Evidence |
| --- | --- | --- |
| OB-1 (exact file boundary) | PASS | Enumerated Create lists per step in handoff §2; re-verified at each step gate |
| OB-2 (valued criteria) | PASS | Fixed toponym set + bar, bundle budget, collection thresholds, provider weights, wake window in handoff §3 |
| OB-3 (signatures/schemas) | PASS | Full Python/TS/REST signatures + JSON schemas + HMAC + idempotency in handoff §6 |
| OB-4 (exact probe procedures) | PASS | Per-gate commands/fixtures/assertions in handoff §§8-11/14; runnable ones executed (see §4) |
| OB-5 (trigger provider) | BLOCKED | GHA-schedule primary recommended with official-docs evidence; live firing needs Fly account + Sprite |
| OB-6 (Tigris test) | BLOCKED | S3 API + presigned URLs + endpoints verified in official docs; round-trip needs Fly account |
| OB-7 (Connector live) | BLOCKED | Existence + gateway model + OpenRouter managed/BYOK + quota APIs verified in official docs; listing/probe need Fly account |
| OB-8 (state-store cold-wake) | BLOCKED | SQLite WAL sanity passed locally; schema + machine specified; cold-wake proof needs a Sprite |
| OB-9 (gazetteer) | PASS | NE 10m places scored 10/10 on the locked fixed set (2026-11-27); GeoNames/Nominatim dispositioned with license/policy evidence |
| OB-10 (collection ID + cost) | PASS | `C2565807736-LPCLOUD` (MCD19A3CMG) + `C2763268451-LPCLOUD` (VIP30) recorded with metadata evidence, $0; freshness re-check at step 8 |
| OB-11 (envelope probes) | BLOCKED | Lifecycle model + values framework verified in official docs; per-tier probes need a Sprite |
| OB-12 (docs + semantics) | PASS | Live doc URLs recorded; active/warm/cold + Services/Tasks semantics verified; spec corrected to v0.5 |
| OB-13 (MCP↔Harmony mapping) | PASS* | MCP handshake + 7 tools + schemas observed; CMR REST + `CMR-Hits` observed; Harmony capabilities observed for 3 collections (1 negative, 2 positive); mapping recorded (MCP discovery-only, Harmony-only transforms). *Residual: authenticated MCP `tools/list` re-check at step 2 |

Result: 8 PASS, 5 BLOCKED (all five blocked solely on Fly-account provisioning, never on missing knowledge — procedures are written and ready).

## 2. Majors, Nits, and the 30 Stage 7 re-audits

- OM-1 (test cases): PASS — per-step cases with inputs/mocks/assertions/commands in handoff §14.
- OM-2..OM-5, ON-1, ON-2: OPEN by classification (pilot-gated simplifications; not MVP-blocking; unchanged).
- IZO-5, IZO-6: stay DECLINED (contradict mandated reliability properties).
- Stage 7 Round 2 re-audit (direct evidence-backed verification against v0.4 text + v0.5 deltas; EGM personas/standards available locally; method: quote complaint → cite fixing lines → judge; NOT a fresh Goldfish round — no Round 3 exists by protocol cap): **30/30 VERIFIED**.
  - D2-1 gate rule: §3.6 normative rule + §1/§7 aligned + §4.1 valued placeholders — VERIFIED.
  - D2-2 credential lifecycle: §3.3 lifecycle + §5 ref + step-1 gate — VERIFIED.
  - D2-3 token/cost budgets + guard: §4.1 dimensions + §3.6 guard + §5 row — VERIFIED.
  - D2-4 offloaded cancel: §3.2 extended chain — VERIFIED.
  - D2-5 MCP auth: §3.4 mechanism + Harmony-only default — VERIFIED (observation: no MCP transform tools exist, confirming the default).
  - D2-6 Connector split: §4.2 split, GitHub-as-model-provider removed — VERIFIED.
  - D2-7..D2-12 (6 nits): abstraction check, notices sentence, as-of marking, HMAC sketch, deepen cap, artifact-ID hygiene — all VERIFIED in §§3.6/3.7/3.11/5.
  - ST2-1, ST2-15 (calibrations): surveyed-tooling scope + blob-vs-row rationale — VERIFIED.
  - ST2-2..ST2-14, ST2-16..ST2-18 (16 wording nits): every replacement confirmed in v0.4 text — VERIFIED.

## 3. Services and integrations actually tested (2026-11-27 UTC, all read-only unless noted)

- MCP `https://cmr.earthdata.nasa.gov/mcp/v1`: SDK handshake + `tools/list` (7 tools) + `get_collections`/`get_granules` schemas. No auth. PASS (discovery surface).
- CMR REST: collections keyword search (MCD19A3CMG, VIP30 IDs recorded); granules query (`G3066698215-LPCLOUD`, ~31 MB, 2024-06-01); `CMR-Hits: 8` header mechanism. Metadata only, zero downloads.
- Harmony capabilities: MCD19A3CMG (all false, 0 services), ATL08 (subset true, HDF), SPL3SMP (full subset true, GeoTIFF+NETCDF-4). Metadata only, zero jobs.
- SQLite 3.41.2: WAL mode + write/read round-trip locally. PASS (sanity scope only).
- Natural Earth 10m populated places (4.9 MB fixture, /tmp only): fixed-set evaluation 10/10 (first run 5/10 with harness bug + out-of-layer query, documented and corrected transparently).
- Registries/APIs (metadata): PyPI (earthaccess 1.0.0, harmony-py 1.9.0, xarray 2026.9.0, fastapi 0.165.0, uvicorn 0.54.0, ruff 0.17.6, pydantic 2.14.4, httpx 0.29.0), npm (react 19.3.1, vite 8.4.0, typescript 7.0.2, maplibre-gl 6.19.0, eslint 10.15.0), GitHub API (10 community connector dirs listed), official docs fetched (Sprites lifecycle/connectors/services/tasks/CLI, Tigris, task-scheduling, Harmony docs, GitHub schedule event).

## 4. Tests not run, and why (nothing silently passed)

- Connector catalog listing / credential-flow test / inference probe: need a Fly account + Sprite (operator provisioning). OB-7 BLOCKED.
- Sprite envelope probes / cold-wake cycles / Services behavior: need a Sprite (operator provisioning). OB-11/OB-8 BLOCKED.
- Tigris round-trip: needs `fly storage create` on an account (operator provisioning). OB-6 BLOCKED.
- Trigger firings: need a Sprite endpoint (and must stay single-manual, never recurring, per scope). OB-5 BLOCKED.
- EDL-authenticated download / Harmony job submit: need operator-held test credentials; downloads/transforms belong to approved MVP steps, not verification. Not attempted.
- Authenticated MCP `tools/list` re-check: needs no account but was out of probe scope once the unauthenticated surface sufficed for the mapping; 5-minute residual at step 2.
- GeoNames comparative fixed-set run: dump too large for a fixture; docs-level comparison recorded instead (CC-BY, 32M names); same fixed set applies at step 2 if finer granularity is needed.
- Public Nominatim live queries: deliberately not probed (usage policy forbids bulk/scheduled probing; rejected as primary on policy grounds).

## 5. Remaining risks and assumptions

- Fly account, Sprite tier, and Connector catalog state are unverified until provisioning; catalog/MCP/envelope/collection facts must be re-verified each release (procedures written).
- Managed-OpenRouter billing lands on the Sprites invoice (DOC) — confirm the plan's AI line item before the first probe.
- MCD19A3CMG takes the download path (no Harmony); step-5 Harmony evidence must come from SPL3SMP/ATL08-class collections — recorded, not a surprise.
- Single-writer SQLite is a default with documented limits, not a proven-at-scale choice; the step-1 sleep/restart test owns the final call.
- All INITIAL/PLACEHOLDER values (budgets, thresholds, guard counts) require pilot measurement before any recurring-job beta.
- The 30 Stage 7 re-audits are direct textual verifications with cited lines, not fresh Goldfish rounds (protocol cap; skill invocation disabled) — recorded as such.

## 6. Estimated implementation complexity

Hands-on verification remaining: ~15-25 h (all BLOCKED items are procedure-ready; mostly provisioning + probe execution). MVP implementation proper (Antigravity, 8 steps + gates): rough order 3-6 engineer-weeks for the slice through demo, dominated by discovery/UI (steps 2-3), download+plugin paths (steps 4-5), and the live-test loop (step 8). Highest technical risks: Connector provisioning behavior, cold-wake edge cases, Harmony per-collection variance — each front-loaded into step-1/2/5 gates that fail fast.

## 7. MVP-critical versus post-MVP

- MVP-critical path: OB-5/6/7/8/11 (provision-gated) + OB-1..4/OM-1 slices at their gates + OB-9/10/12/13 (closed) + §4 verification review (closed: 30/30 VERIFIED).
- Post-MVP/pilot-gated: OM-2..OM-5, ON-1, ON-2, plus proposal-deferred scope (pause/resume, notifications, uploads, i18n, catalog browsers, loader generalization, weighted ranking, STAC/PROV adoption).

## 8. Final verdict: CONDITIONAL GO

Full GO requires the readiness plan's acceptance conditions (live Connector probe, envelope probes, cold-wake proof, Tigris round-trip, trigger observation) — impossible in this phase without Fly-account provisioning, so full GO is correctly out of reach and the conditions are NOT weakened. CONDITIONAL GO authorizes Antigravity to execute MVP steps 1-5 plus the specified doc slices: every contract needed there is written, and the remaining live unknowns sit behind step-1 gates that fail fast with explicit NO-GO triggers (no model provider, both discovery paths down, no qualifying collection, no survivable store). Steps 6-8 additionally require OB-6, OB-5, and OB-10 freshness at their own gates.
To reach full GO, the operator must provide: (1) a Fly account + org with Sprite access, (2) a decision on managed vs BYO-key OpenRouter, (3) a dedicated test EDL identity at step 4/5 time, (4) approval for each bounded live probe as specified. No untested dependency is classified as passed anywhere in this report.

---

## 9. Live Sprite Readiness Addendum (`2026-11-28 UTC`)

Historical Phase 0–5 results above remain preserved verbatim. Subsequent live deployment and verification on Sprite `terragent` (`sprite-c806a23e-ee4b-4c7b-bd00-97e04b860e63`, org `nunez-arzola-axel`) updated the following blocker statuses:

| Blocker | Updated Status | Supporting Evidence |
|---|---|---|
| **OB-7** (Connectors live) | **PASS** (OpenRouter primary); Ollama discovery PASS / inference `402` | OpenRouter `441` models + `:free` chat `'OK'` (`$0.00`) inside `terragent`; Ollama `25` models (`200`) + `402` (`unavailable_billing` health state) |
| **OB-11** (Execution envelope) | **PARTIAL / PASS locally & live baseline** | Live `terragent` specs verified (`8` vCPU, `8.0 GiB`, `99G`); backend caps (`wall_min`, `max_files`, `max_download_mb`, `max_concurrent_tasks`, timeouts, retries, cleanup) enforced & unit/API tested locally; pending redeploy to `terragent` |
| **OB-8** (Cold-start & recovery) | **PARTIAL (Live cold-wake PASS; crash recovery unit-tested)** | Live `terragent` observed `cold → warm` (`0.846s`, HTTP `302` auth gate) and `cold → running` (`1.37s`, `/health` `200`, 9h-old SQLite WAL slots + PlanCard intact at `2026-11-28T02:39Z`); startup interrupted-task recovery + idempotent `/api/jobs/{id}/retry` tested locally |
| **OB-6** (Tigris storage) | **BLOCKED** | Not provisioned in Fly org; `TigrisStore.validate_config()` & SHA-256 metadata hardened; `LocalHMACStore` live fallback active; activation plan documented |
| **OB-5** (Recurring GHA trigger) | **BLOCKED** | Sprite `/trigger` HTTP auth & 24h dedup live-tested (`200`/`401`); GHA `schedule:` remains disabled pending user approval & secret setup |

Verdict remains **CONDITIONAL GO**. Full details: `docs/TERRAGENT_SPRITE_DEPLOYMENT_REPORT.md` and `docs/VERIFICATION_LEDGER.md`.
