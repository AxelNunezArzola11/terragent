# TerraAgent — Execution Readiness Plan

Version: 1.0. Language: English. Scope: verification planning only — no implementation, deployment, paid resources, downloads, jobs, or credentials in this phase.

## 1. Executive summary

The EGM audit left 13 open Blockers (OB-1..OB-13), 5 open Majors (OM-1..OM-5), 2 open Nits (ON-1, ON-2), and 30 Stage 7 findings addressed but never re-audited. This plan turns each Blocker into a verifiable procedure with evidence, channel, owner step, effort, pass/fail, and MVP criticality. Read-only grounding performed in this phase confirms the official Fly.io Sprites lifecycle model (active/warm/cold, 100 GB ext4, wake on HTTP), the Tigris S3 API, the CMR REST API docs, and the Harmony docs; the claimed MCP endpoint answers HTTP 406 to a plain GET (endpoint likely exists; tool list unverified); no OpenRouter Sprites Connector listing was found (inference-capable community connectors reported, unverified). MVP go/no-go hinges on OB-7 (Connector), OB-11/OB-12 (Sprite platform), OB-13 (discovery path), and OB-10 (slice data exists). Recommended order: docs first (OB-12), then platform + Connector in parallel (OB-11, OB-7), state store (OB-8), discovery pair (OB-13, OB-9), collection (OB-10), storage (OB-6), trigger (OB-5); doc-depth items (OB-1..OB-4, OM-1) discharge progressively inside MVP steps 1-8. Nothing in this plan closes a Blocker by text alone.

## 2. Blocker matrix (all 13, original EGM wording preserved)

### OB-1 — Exact file boundary (IR2-1 Blocker + CB2-1 Major)

- Original wording (IR2-1): "Create lists still use directories/wildcards (`apps/web/src/`, service dirs, `tests/`, `schedules.*`, "remaining tests cases") instead of exact file paths. Fix: expand every entry to enumerated paths (markers, READMEs, routes, components, plugin files, test files)." (CB2-1 adds: path-less "history view", unnamed mock/helper files — test-infrastructure neglect.)
- Affected section: §8 (all steps), file boundary statement.
- Required evidence: enumerated repository-relative Create path list per step, including package markers, READMEs, route/component files, plugin files, test files, mock/helper files; no directory entries except the permitted `runs/` generated-output glob.
- Channel: documentation (authoring inside MVP step 1; no live system needed).
- Dependencies: none (first doc-depth item; values depend on OB-2 selections for step-specific files).
- Effort/cost/risk: S (2-4 h authoring). Cost $0. Risk: low; churn if OB-2 selections rename modules.
- Procedure: (1) for each §8 step, expand every directory/wildcard/`remaining` entry to explicit paths; (2) name mock/helper files beside each mocked boundary; (3) record the list in the step's `docs/mvp/` record and mirror it in §8.
- Pass/fail: PASS = a reviewer can enforce a write allowlist from the list alone with zero inferred filenames; every Create path has an explicit extension. FAIL = any directory, wildcard, or path-less view remains.
- MVP vs later: MVP implementation process gate (step 1; recurs per step as files gain detail).

### OB-2 — Executable selection criteria (IR2-2 Blocker + CB2-2 Major)

- Original wording (IR2-2): "Criteria not executable: undefined toponym set, unmeasured "smallest dependency", valueless bundle budget, threshold-less "small public collection" and provider criteria, unstated window. Fix: pre-determine each choice, or closed candidate list + exact measurement procedure, fixtures, commands, pass thresholds."
- Affected section: §8 steps 1-3, 5-7 (10 deferred selections).
- Required evidence: per selection, either a pre-decided value with rationale or a closed candidate list plus exact measurement procedure, fixtures, commands, and numeric pass thresholds.
- Channel: documentation (authoring) fed by values from live gates OB-5..OB-13; the toponym set, bundle budget, and collection thresholds are authored here, measured there.
- Dependencies: OB-5..OB-13 executions supply measured values; OB-12/OB-11 first for platform-bound thresholds.
- Effort/cost/risk: M (4-6 h across steps). Cost $0. Risk: medium; thresholds set blind must be validated or they re-open.
- Procedure: (1) define the fixed toponym set (10 named places, recorded); (2) define "smallest dependency" measure (direct-dep count + install size); (3) set bundle budget number; (4) set "small public collection" thresholds (max granules/bytes); (5) set provider scoring weights/thresholds; (6) state the wake window; (7) record each in its step's decision artifact.
- Pass/fail: PASS = two independent operators running the same procedure select the same winner. FAIL = any selection requires judgment not written down.
- MVP vs later: MVP process gate (progressive, steps 1-3, 5-7).

### OB-3 — In-scope signatures and schemas (IR2-3 Blocker)

- Original wording (IR2-3): "Function/API names without signatures, types, field sets, error codes, or taxonomy mapping; "per §3.11/§3.7" cross-refs do not reproduce schemas in scope. Fix: full signatures, dataclasses, JSON schemas, endpoint contracts, HMAC format/algorithm/keys, refusal contracts per file."
- Affected section: §8 steps 2-7 (client functions, APIs, storage, trigger, plugin contracts).
- Required evidence: full signatures with types, request/response dataclasses, manifest/report/provenance JSON schemas, endpoint paths/methods/auth headers, HMAC path format + algorithm + key handling, refusal/error contracts per file.
- Channel: documentation (authoring; key-handling design reviewed against §3.3 lifecycle, no live secrets).
- Dependencies: OB-2 selections that fix libraries/frameworks; OB-13 (MCP/Harmony shapes).
- Effort/cost/risk: M (4-6 h). Cost $0. Risk: medium; HMAC design needs a security read before use.
- Procedure: (1) write typed signatures for every §8-named function/API; (2) inline the JSON schemas (no bare cross-refs); (3) specify endpoint + HMAC + refusal contracts; (4) attach each to its step record.
- Pass/fail: PASS = an implementer codes each file without inventing a type, field, code, or header. FAIL = any signature, schema, or contract gap remains.
- MVP vs later: MVP process gate (steps 2-7).

### OB-4 — Exact probe and test procedures (IR2-4 Blocker)

- Original wording (IR2-4): "Probes described as outcomes, not steps: missing commands, fixtures, inputs, timeouts, algorithms, cost method, gate mechanics, numeric pass/fail per artifact. Fix: exact inputs, commands, fixtures, assertions per gate."
- Affected section: §8 steps 1, 2, 6-8 (all verification gates + live test).
- Required evidence: per gate, exact inputs, commands, fixtures (bytes/size), timeouts, algorithms, cost-measurement method, gate mechanics, numeric pass/fail assertions.
- Channel: documentation (authoring exact procedures); execution occurs in MVP steps under the safe test strategy (§6).
- Dependencies: OB-11/OB-12 (platform commands), OB-13/OB-10 (NASA inputs), OB-5/OB-6 (provider/fixture specifics).
- Effort/cost/risk: M (4-6 h). Cost $0. Risk: low-medium; procedures validated on first execution.
- Procedure: (1) convert every "Verify/probe/record" line in §8 into numbered steps with commands and fixtures; (2) define numeric assertions per artifact (`sprite-envelope.md`, `connector.md`, `state-store.md`, `step2-decisions.md`, `tigris.md`, `trigger.md`, `wake-budget.md`, `live-test.md`); (3) define the cost-measurement method (provider dashboards + request logs; $0 target, $1 abort ceiling).
- Pass/fail: PASS = gates are repeatable first-try by an operator who did not write them. FAIL = any gate needs improvisation.
- MVP vs later: MVP process gate (steps 1, 2, 6-8).

### OB-5 — Trigger provider + live verification (residual 1; owner step 7; originates D-4 Blocker)

- Original wording (§9): "trigger provider + live verification (step 7)". Originating D-4: core scheduling claim rests on a TBD provider with no delivery guarantees, endpoint auth, duplicate/missed-run handling, or cold-start budget.
- Affected section: §4.3, §3.12, §8 step 7.
- Required evidence: named provider + fallback with measured reliability/auth/cost/observability scores; authed endpoint contract exercised; duplicate-collapse, missed-run, and wake-budget behavior observed live.
- Channel: documentation (provider docs) + live integration test (single manual trigger firings only; never a recurring job).
- Dependencies: OB-11/OB-12 (Sprite URL, wake semantics), OB-8 (dedup/history store), OB-2 (scoring weights).
- Effort/cost/risk: M (3-6 h). Cost $0 (free tiers; single firings). Risk: medium; provider APIs churn.
- Procedure: (1) score closed candidate list per OB-2 weights from official docs; (2) configure ONE manual trigger (secret header) against a staging Sprite endpoint that only writes a deduped history row; (3) fire 3 manual triggers incl. 1 duplicate within the 24h window; (4) simulate 1 missed window (hold the Sprite cold, fire once late); (5) record wake latency per firing in `docs/mvp/trigger.md` + `wake-budget.md`; (6) delete the trigger configuration after the test.
- Pass/fail: PASS = 3/3 deliberate firings recorded exactly once (duplicate collapsed), missed window handled per policy with notice, p95 wake within the OB-2-stated window, zero silent misses, fallback documented. FAIL = any miss, double-run, unauthed acceptance, or unrecorded behavior.
- MVP vs later: MVP-CRITICAL (success criterion 4: one scheduled recurrence with history).

### OB-6 — Tigris test (residual 2; owner step 6; originates D-5 Blocker)

- Original wording (§9): "Tigris test (step 6)". Originating D-5: durable storage undecided while durability/resumability claimed.
- Affected section: §3.11, §8 step 6.
- Required evidence: write/read/sign/fetch/delete round trip from the Sprite with checksum match, recorded with endpoint, timings, and cost ($0); or a failed test pivoting to the documented degraded fallback.
- Channel: live integration test (tiny fixture, bytes not megabytes; bucket deleted after).
- Dependencies: Fly account access (operator-held); OB-11 (Sprite exists). Official docs verified this phase: `docs.fly.io/tigris`, Tigris Fly SDK guide; endpoints `https://fly.storage.tigris.dev` (older, working) / `https://t3.storage.dev`, region `auto`, `fly storage create`.
- Effort/cost/risk: S (2-3 h). Cost $0. Risk: low.
- Procedure: (1) `fly storage create` a throwaway bucket; (2) from the Sprite, write a small fixture object, read it back, sign a URL, fetch via URL, verify checksum, delete object + bucket; (3) record endpoint, timings, checksum, cost in `docs/mvp/tigris.md`; (4) on failure, record the fallback decision with degradation scope (§3.11) and re-test each release.
- Pass/fail: PASS = round trip + checksum match + signed-URL fetch, all from the Sprite, $0. FAIL = any step fails (→ fallback path activates; recurring schedules stay forbidden until a later pass).
- MVP vs later: MVP-CRITICAL for durable/scheduled operation; degraded local path allows on-demand-only progress.

### OB-7 — Connector live verification (residual 3; owner step 1; originates D-6 Blocker)

- Original wording (§9): "Connector live verification (step 1)". Originating D-6: LLM path and required Connector TBD with no credential model, availability check, or fallback.
- Affected section: §4.2, §3.6, §8 step 1. This is the MVP go/no-go gate.
- Required evidence: live catalog listing observed (Connector name + version/capabilities); credential-flow test passes; quota/cost confirmed in writing; failure behavior recorded; one minimal inference probe succeeds through the Connector (no app secrets involved).
- Channel: documentation (live catalog) + live integration test (one tiny probe; no keys in prompts/logs/reports).
- Dependencies: Fly account access; Sprite from OB-11. Grounding this phase: ~40 community connectors reported (changelog/community sources, unverified); inference-capable Nebius/Nscale/ZeroGPU connectors reported (unverified); GitHub connector existence supported only by a secondary source; NO OpenRouter Connector listing found — OpenRouter candidacy is unconfirmed.
- Effort/cost/risk: M (3-6 h incl. probe). Cost $0 target (free tier or <$1 probe inside abort ceiling). Risk: HIGH — catalog churn; absent model provider blocks all chat work by design.
- Procedure: (1) list the live Connector catalog from the account (record date, names, versions); (2) if OpenRouter is absent, evaluate reported inference alternatives (Nebius/Nscale/ZeroGPU or other) against: model access, documented credential flow, visible quota/cost; (3) run the credential-flow test per the catalog entry; (4) send one minimal inference probe (e.g., "reply with the word OK") and record latency + cost; (5) record failure behavior (revoked credential, quota exceeded); (6) write `docs/mvp/connector.md`. Secrets stay in platform stores; the report records flows and redacted metadata only.
- Pass/fail: PASS = named Connector + observed listing + passing credential flow + confirmed quota/cost + one successful minimal probe + recorded failure modes. FAIL = no suitable Connector (→ NO-GO for chat; MVP does not proceed on hard-coded keys).
- MVP vs later: MVP-CRITICAL go/no-go (blocks step 1 exit and all chat-dependent work).

### OB-8 — State-store sleep/restart verification (residual 4; owner step 1; originates D-7 Blocker)

- Original wording (§9): "state-store sleep/restart verification (step 1)". Originating D-7: persistent conversation/schedule/run state promised with no named store or crash-consistency story.
- Affected section: §3.13, §8 step 1.
- Required evidence: winning store (default SQLite vs Postgres vs Tigris objects) chosen by the sleep/restart persistence test; cold-start survival demonstrated (state readable after forced cold wake); single-writer limits + manifest backup documented.
- Channel: local experiment (schema/state-machine logic, mocked) + live integration test (sleep/restart cycles on a staging Sprite).
- Dependencies: OB-11/OB-12 (sleep/cold semantics, disk guarantees).
- Effort/cost/risk: M (4-8 h). Cost $0. Risk: medium; SQLite locking across warm resumes needs explicit testing.
- Procedure: (1) implement the §3.13 entity schema + job machine + idempotency keys in a scratch module (test harness, not app code); (2) seed records, force idle→warm→cold transitions (idle wait + documented controls), re-read after each; (3) kill mid-write once to exercise crash consistency; (4) run the persistence test per candidate store; (5) record winner + limits + backup procedure in `docs/mvp/state-store.md`.
- Pass/fail: PASS = post-cold-wake reads match pre-sleep writes byte-for-byte; idempotency replay returns existing jobs; backup restores. FAIL = any lost write, torn record, or duplicate job.
- MVP vs later: MVP-CRITICAL (all persistence, scheduling, and recovery depend on it).

### OB-9 — Gazetteer selection (residual 5; owner step 2; originates D-11 Major)

- Original wording (§9): "gazetteer selection (step 2)". Originating D-11: place-name resolution depends on an unnamed gazetteer with unhandled ambiguity.
- Affected section: §3.8, §8 step 2.
- Required evidence: winner from the closed candidate list (offline dataset vs geocoding API) by the OB-2 fixed toponym set (≥8/10), license check, and offline-capability test; ambiguity flow demonstrated on tied toponyms.
- Channel: local experiment (accuracy sample, license review) + documentation (candidate docs).
- Dependencies: OB-2 (toponym set, weights). No account needed for offline candidates; API candidates need only doc-level quota review (no paid tier).
- Effort/cost/risk: M (4-6 h). Cost $0. Risk: low-medium; API ToS changes.
- Procedure: (1) run each candidate against the 10-place fixed set; record hits/misses/ambiguities; (2) verify license + offline behavior + quota from official terms; (3) exercise the §3.8 ambiguity flow (ranked candidates + confirm; tied names asked, never guessed); (4) record decision + scores in `docs/mvp/step2-decisions.md`.
- Pass/fail: PASS = winner ≥8/10 with recorded misses, license compatible, ambiguity flow asks on all ties. FAIL = no candidate passes (→ narrow region input for MVP slice with recorded rationale).
- MVP vs later: MVP-CRITICAL for arbitrary-region support (step 2 exit).

### OB-10 — Live-test collection ID + cost (residual 6; owner step 8; originates D-14 Major)

- Original wording (§9): "live-test collection ID + cost (step 8)". Originating D-14: "optional" live test cannot satisfy demonstrable real-data MVP.
- Affected section: §7, §8 steps 4, 5, 8.
- Required evidence: recorded collection ID meeting the selection rule (small, public, Harmony-supported for step 5, single-variable math) + measured $0 cost; metadata-only discovery (no downloads in this verification).
- Channel: documentation (CMR API docs) + live integration test (metadata queries only: collection/granule counts, sizes; zero file downloads).
- Dependencies: OB-13 (discovery path known). Official CMR API docs verified this phase: `cmr.earthdata.nasa.gov/search/site/docs/search/api.html`; REST `/search/collections`, `/search/granules` (JSON).
- Effort/cost/risk: S-M (3-5 h). Cost $0 (metadata only). Risk: low; collection availability shifts (re-check at step 8).
- Procedure: (1) query CMR for candidate public collections matching the rule; (2) verify granule counts/sizes via metadata + hits estimates within §3.7 bounds; (3) confirm Harmony support via the capabilities check (OB-13); (4) record ID + evidence + $0 measured cost in `docs/mvp/live-test.md`; (5) re-verify ID freshness at step 8 start.
- Pass/fail: PASS = ID recorded with metadata evidence inside §7 bounds (<100 MB, $0 target) and Harmony support confirmed. FAIL = no qualifying collection (→ NO-GO for the live slice until one is found).
- MVP vs later: MVP-CRITICAL (needed by steps 4-5 execution, recorded finally at step 8).

### OB-11 — Sprite envelope verification (residual 7; owner step 1; originates D-15 Major)

- Original wording (§9): "Sprite envelope verification (step 1)". Originating D-15: no resource envelope stated, offload burden inverted.
- Affected section: §4.1, §8 step 1.
- Required evidence: §4.1 table filled with observed values (CPU/RAM/disk, request/trigger timeout, max job duration, persistence across sleep/restart) from live docs + probes.
- Channel: documentation (official Fly docs — lifecycle page verified this phase: active/warm/cold, ~30s idle, warm resume 100-500 ms, cold wake 1-2 s fresh, TCP dropped on pause, ext4 real disk, 100 GB no autoscale, wake on inbound HTTP, Services restart, Tasks API holds active, compute billed only while active) + live integration test (probes from §8 step 1).
- Dependencies: OB-12 (doc links recorded first). NOTE: official docs say active/warm/cold — the proposal's "running/warm/cold" (§4) must be corrected to active/warm/cold when §4 is next edited.
- Effort/cost/risk: S (2-3 h). Cost $0. Risk: low; values change per tier (record tier).
- Procedure: (1) record the live doc URLs + tier; (2) probe CPU/RAM/disk/timeout/max-duration from a staging Sprite; (3) run the sleep/restart persistence test (shared with OB-8); (4) fill the §4.1 table in `docs/mvp/sprite-envelope.md` with observed values + probe commands.
- Pass/fail: PASS = every §4.1 cell holds an observed value with a reproducible probe; persistence cell verified, not assumed. FAIL = any assumed value remains.
- MVP vs later: MVP-CRITICAL (budgets, offload rule, and all platform tests depend on it).

### OB-12 — Sprite docs link + lifecycle semantics (residual 8; owner step 1; originates C-3 Major)

- Original wording (§9): "Sprite docs link + lifecycle semantics (step 1)". Originating C-3: Sprite/Machines/lifecycle/checkpoints used but never defined, no docs link.
- Affected section: §4 intro, §8 step 1.
- Required evidence: recorded live doc URLs + verified definitions (Sprite, Machine, active/warm/cold, checkpoints, Services, Tasks API) consistent with official docs.
- Channel: documentation (read-only).
- Dependencies: none (first verification; unblocks OB-11, OB-8, OB-5).
- Effort/cost/risk: XS (1-2 h). Cost $0. Risk: negligible.
- Procedure: (1) record `https://docs.fly.io/sprites/concepts/lifecycle` (verified 200 this phase) plus the Services, Tasks API, and idle-detection pages it links (verify each loads); (2) reconcile §4 definitions against them (including the running→active correction); (3) record URLs + quotes in `docs/mvp/sprite-envelope.md`.
- Pass/fail: PASS = every §4 platform term traces to a live doc section; no understood-from-context definition remains. FAIL = any term without a doc source.
- MVP vs later: MVP-CRITICAL (foundational; first in order).

### OB-13 — MCP↔Harmony mapping (residual 9; owner step 2; originates C-5 Major)

- Original wording (§9): "MCP↔Harmony mapping (step 2)". Originating C-5: MCP transforms vs Harmony vs plugins described but never connected (parts-do-not-connect).
- Affected section: §3.4, §3.7, §8 step 2 (plus D2-5 transform-auth mechanism).
- Required evidence: recorded mapping (MCP transformation tools ≡ Harmony front-end vs separate paths) from named probe calls on one test collection; transform-auth mechanism verified (token passthrough vs Harmony-only); plan-card default confirmed.
- Channel: documentation (MCP tool docs, Harmony docs — `harmony.earthdata.nasa.gov/docs` verified this phase; harmony-py recommended; EDL required; per-dataset variance confirmed) + live integration test (metadata/options probes; one minimal transform probe only if free and tiny, else options+c capabilities evidence).
- Dependencies: OB-10 candidates (test collection), OB-2 (probe fixtures). Grounding this phase: `GET https://cmr.earthdata.nasa.gov/mcp/v1` returned HTTP 406 (endpoint likely exists; plain GET refused as expected for Streamable HTTP) — SUGGESTIVE ONLY, not a verified tool list; third-party MCP servers found in search results are NOT the claimed official endpoint and must not be substituted.
- Effort/cost/risk: M (4-8 h). Cost $0 target. Risk: medium-high; endpoint/auth behavior is the least-grounded integration.
- Procedure: (1) with an MCP client library, handshake + list tools; compare against the §3.7 asserted list; record diffs; (2) run options→submit→status→control probes on the test collection (cancel immediately; tiny subset only); (3) test credential attachment (passthrough vs Harmony-only); (4) record mapping + auth mechanism + default path in `docs/mvp/step2-decisions.md`; (5) if the endpoint or auth is unavailable, confirm the Harmony-only fallback path end-to-end instead.
- Pass/fail: PASS = mapping recorded from observed probe output + auth mechanism demonstrated + plan-card default fixed. FAIL = mapping assumed (→ Harmony-only default applies and the MCP transform path stays closed).
- MVP vs later: MVP-CRITICAL for the transform path (step 2 exit); discovery via CMR REST remains available regardless (fallback documented in OB-10).

## 3. Open Majors and Nits (original wording preserved)

- OM-1 (IR2-5 Major + CB2-3 Major): "Tests are topic phrases, not cases" / "one-liners without inputs/mocks/assertions". Needs: per-step test files with cases, inputs, mocks/stubs + interfaces, assertions, commands; definitions of green/builds/complete. Channel: documentation, progressive per step. Owner: step 8 (+1-7). Effort M (4-8 h). $0. MVP process gate. PASS = cases executable first-try by a second operator.
- OM-2 (IZO-1 Major): six-budget auto-dispatch is false precision. Opportunity: 2 caps (wall-time + spend) + documented manual fallback. Pilot-gated; post-MVP. Effort S.
- OM-3 (IZO-2 Major): 4-hop distributed cancel is speculative. Opportunity: cooperative cancel flag + best-effort abort + history. Pilot-gated; post-MVP. Effort S.
- OM-4 (IZO-3 Major): 5-breaker platform untuned. Opportunity: fail-fast + park + one notice; add DLQ/tuning after a sustained-outage pilot. Pilot-gated; post-MVP. Effort M.
- OM-5 (IZO-4 Major): bespoke HMAC parity for a temporary backend. Opportunity: session-check serving until local outlives Tigris verification. Evaluate at step 6; post-MVP acceptable. Effort S.
- ON-1 (IZO-7 Nit): move outage drill / adversarial corpus / audit-retention to the recurring-pilot gate. Post-MVP. Effort XS.
- ON-2 (IZO-9 Nit): speculative-edge bundle trim at author discretion. Post-MVP. Effort XS.

## 4. The 30 addressed-but-not-reaudited Stage 7 findings (NOT verified)

Status: author-applied in v0.3 per approval; no Round 3 exists by protocol cap. They must NOT be marked verified without a proper review. The verification review is defined here, not executed:

- Scope: D2-1..D2-6 (gate rule, credential lifecycle, token/cost budgets, offloaded cancel, MCP auth, Connector split), ST2-1 + ST2-15 (calibrations), D2-7..D2-12 + 16 style nits (mechanics/wording) — 30 items, 8 Major + 22 Nit, zero Blocker.
- Procedure (fresh-eyes verification review, documentation channel): for each item, (1) quote its Round 2 wording, (2) cite the v0.4 lines claimed to fix it, (3) re-check the fix against the original complaint (e.g., D2-1: single normative rule present in §3.6 AND §1/§7 aligned AND placeholders valued; D2-6: split present AND GitHub-as-model-provider removed), (4) record PASS/FAIL per item in `docs/mvp/stage7-r2-verification.md`.
- Pass/fail: PASS = all 8 Majors verified fixed in v0.4 text; Nits verified or explicitly waived with reason. FAIL = any Major unverifiable (→ re-open as a doc fix before its MVP step).
- Owner/timing: before MVP step 1 exit (design freeze). Effort S (2-3 h). Cost $0. Blocks: nothing yet, but unverified Majors cannot be cited as closed in any gate record.
- Corroboration noted (not verification): Stage 8 + Stage 9 R1/R2 fresh reads did not re-flag these items' complaints; that is supporting signal only.

## 5. Dependency graph and recommended order

```text
OB-12 (docs links; XS, first, no deps)
  └─> OB-11 (envelope probes) ─┬─> OB-8 (state store: needs sleep/cold semantics)
  OB-7 (Connector; parallel track)     └─> OB-5 (trigger: needs URL/wake semantics)
  OB-13 (MCP mapping) + OB-9 (gazetteer; parallel, step 2)
    └─> OB-10 (collection ID; needs discovery path + Harmony check)
OB-6 (Tigris; needs Sprite from OB-11; step 6)
OB-1..OB-4 + OM-1 (progressive doc-depth; values flow in from live gates above)
§4 verification review (30 unreaudited items; before step 1 exit)
```

Recommended order: (1) OB-12 → (2) OB-11 and OB-7 in parallel → (3) OB-8 → (4) OB-13 and OB-9 in parallel → (5) OB-10 → (6) OB-6 → (7) OB-5; OB-1..OB-4 and OM-1 discharge continuously inside their MVP steps; the §4 verification review runs before the step 1 exit gate. Total hands-on estimate: 40-60 h across steps 1-8, all at $0 target.

## 6. MVP-critical versus post-MVP classification

- MVP-CRITICAL (block build steps): OB-5, OB-6, OB-7 (go/no-go), OB-8, OB-9, OB-10, OB-11, OB-12, OB-13, OB-1..OB-4 (as per-step process gates), OM-1 (same), §4 verification review (design freeze).
- POST-MVP / PILOT-GATED (do not block the slice): OM-2..OM-5 (simplifications — revisit only with pilot measurements), ON-1 (recurring-pilot gate), ON-2 (author discretion).
- DECLINED, stays closed: IZO-5, IZO-6 (contradict mandated reliability properties; reopening them requires a requirements change, not new evidence).

## 7. Safe test strategy (binds every live procedure above)

- $0 target everywhere; $1 abort ceiling per §8 step 8; any spend above $0 needs explicit operator approval first.
- Mocked-first: every live probe is preceded by a mocked rehearsal; live calls use metadata/options endpoints before any transform/submit.
- Bounds: single manual firings only (never recurring jobs); tiny fixtures (bytes/KB for storage; metadata-only for CMR); one minimal inference probe; immediate cancel + delete after each test (buckets, triggers, jobs).
- Credentials: operator-held test identities only; no real user credentials; nothing secret enters prompts, logs, reports, or the repo — reports record flows, redacted metadata, and pass/fail only.
- Isolation: staging Sprite/bucket/trigger targets only; production names, shared buckets, and user data are out of scope.
- Approval gates: each live procedure needs explicit operator approval immediately before execution (mirrors the §3.6 every-action gate).
- Evidence rule: no service, Connector, mapping, or budget is claimed working without the named artifact (`docs/mvp/*.md`) holding observed output; doc quotes cite live URLs + access date.

## 8. Explicit go/no-go criteria

- GO (full MVP): OB-7 PASS (named Connector + probe) AND OB-11/OB-12 PASS (platform known) AND OB-13 PASS (transform path mapped) AND OB-10 PASS (slice collection exists) AND §4 verification review PASS.
- CONDITIONAL GO (steps 1-5 only): GO minus OB-5/OB-6, which may complete at their own steps; scheduling/recurring stays forbidden until OB-5 passes; durable operation stays degraded until OB-6 passes.
- NO-GO (stop, do not build): OB-7 FAIL with no fallback (no model provider — chat impossible by design); CMR REST and MCP both unreachable; no qualifying public collection (OB-10 FAIL); Sprite cannot persist across cold wake (OB-8 FAIL with no viable store).
- PROCESS GO per step: its OB-1..OB-4/OM-1 slice complete (exact files, valued criteria, signatures, exact procedures, real cases) before implementation in that step begins.

## 9. Grounding log (this phase; read-only)

- Fetched (HTTP 200): `https://docs.fly.io/sprites/concepts/lifecycle` — active/warm/cold, ~30s idle, resume/wake timings, TCP drop, ext4/SQLite, 100 GB, wake-on-HTTP, Services, Tasks API, billing while active.
- Search-verified (snippets, not fetched): `docs.fly.io/tigris` + Tigris Fly SDK guide (S3 API, `fly storage create`, endpoints, region auto); CMR Search API docs + REST `/search/collections` + `/search/granules`; `harmony.earthdata.nasa.gov/docs` (harmony-py recommended, EDL required, capabilities endpoint, per-dataset variance); Sprites connectors changelog/community (~40 community connectors; Nebius/Nscale/ZeroGPU inference reports; GitHub reachability report).
- Controlled probe executed: plain GET `https://cmr.earthdata.nasa.gov/mcp/v1` → HTTP 406 Not Acceptable. Reads as: host + TLS + path exist; plain GET refused, consistent with a Streamable HTTP endpoint requiring an MCP handshake. SUGGESTIVE ONLY — tool list, transport, and auth remain unverified (owned by OB-13).
- NOT found: any OpenRouter Sprites Connector listing (candidacy unconfirmed); any official NASA page for the claimed MCP endpoint (only third-party MCP servers found — explicitly not substitutes).
- Proposal correction queued (not applied; plan phase only): §4 "running/warm/cold" → "active/warm/cold" per official docs.

## 10. Unresolved questions (for MVP execution, not this plan)

1. Does a model-provider Connector (OpenRouter or alternative) exist in the live catalog today? (OB-7 will answer.)
2. Is `https://cmr.earthdata.nasa.gov/mcp/v1` the official NASA endpoint, and what tools/auth does it serve? (OB-13 will answer; 406 is not an answer.)
3. Which trigger provider and fallback does the operator choose? (OB-5 will answer.)
4. Does Tigris round-trip from a Sprite on the operator's account/tier? (OB-6 will answer.)
5. SQLite vs Postgres vs Tigris objects under real cold wakes? (OB-8 will answer.)
6. Which gazetteer wins the fixed-set evaluation? (OB-9 will answer.)
7. Which collection ID anchors the slice, and does its Harmony support hold at execution time? (OB-10 will answer; availability shifts.)
8. Exact Sprite envelope values on the operator's tier? (OB-11 will answer.)
