# TerraAgent — Architecture Proposal (for independent review)

Version: 0.5 (verification corrections: Sprite active/warm/cold per official Fly docs; MCP 7-tool observation 2026-11-27; execution residuals still open, see §9). Language: English throughout the project.

## 1. Problem Statement

Researchers, analysts, and educators who need Earth-observation answers for arbitrary places and date ranges must today master specialist systems: NASA's Common Metadata Repository (CMR) discovery interfaces, Earthdata Login, download tooling such as earthaccess, and server-side processing such as NASA Harmony. Verifying which collections actually have granules for an exact region and time window, then chaining discovery, access approval, download or subsetting, scientific processing, and reproducible packaging, is manual, slow, and error-prone for non-specialists.

Existing tooling exposes mechanisms, not task completion: Earthdata Search, Harmony jobs, and library clients assume the operator already knows which collection, variables, formats, and processing steps apply. None of the surveyed NASA/Earthdata paths (Earthdata Search, Harmony jobs, library clients) provides a conversational flow that discovers candidates dynamically, verifies availability with evidence, explains a plan with limitations, waits for approval, executes on demand or on schedule, and delivers provenance-bearing outputs.

MVP success criteria (demonstrable): (1) a chat request with an arbitrary region and date range returns ranked candidate collections with verified granule evidence; (2) a plan-and-confirm card with explicit user confirmation precedes every download, transform, or schedule (no auto-approval in the MVP); (3) a confirmed execution delivers outputs plus manifest, report, and provenance for one collection through one processing plugin; (4) one scheduled recurrence runs with history; (5) the mandatory live test in §7 passes against real NASA services.

## 2. Goals & Non-Goals

Goal: a conversational autonomous agent that, for any place on Earth and any date range supported by NASA Earthdata, discovers suitable datasets, verifies granule availability for the exact requested extent, explains its plan, and executes after user authorization. It delivers reproducible scientific outputs on demand and on a recurring schedule, running on Fly.io Sprites.

Non-goals for the MVP:

- No fixed-domain restriction (not NDVI-only, agriculture-only, or Mexico-only); domain logic lives in processing plugins.
- No hardcoded dataset catalog; CMR (Common Metadata Repository, NASA's Earthdata metadata catalog) discovery is dynamic per request.
- No GIS-form-first UX; chat is primary, maps and tables support it.
- No paid infrastructure is created without explicit user approval.

## 3. Proposed Architecture

Components below are in-process modules and packages inside one Sprite runtime with typed module interfaces, not separate network services. A module is promoted to a separate runtime only on measured need (latency, fault isolation, or resource contention demonstrated in the pilot).

Dialogue state, the HTTPS trigger endpoint, and scheduling records stay on the Sprite. Processing steps that exceed the per-job budgets in §4 dispatch to a bounded out-of-process worker pool, or to ephemeral Fly Machines, behind the persisted job queue; workers are stateless and replaceable, and all progress survives in persisted state.

```text
User (browser chat UI)
  |
  v
Web app (chat + tasks/outputs + schedules + settings; module apps/web)
  |
  v
Agent orchestrator (conversational loop, tool router, context store; module services/agent)
  |        |               |                 |
  v        v               v                 v
Discovery  Data access   Processing      Scheduling + Storage
(MCP/CMR)  (earthaccess  (plugins,       (external trigger,
            + Harmony)    xarray stack)   Tigris/S3, manifests)
```

### 3.1 Data model

- Collection: a curated, versioned dataset series in CMR (e.g., one instrument product).
- Granule: one spatiotemporal file unit of a collection (one observation or time step as archived).
- Variable: one measured quantity within a granule (with units, scale, offset, fill values).
- File: granule bytes as received, or derived product bytes.
- Dataset: loose term, avoided in normative text; use collection or granule.

### 3.2 End-to-end flows

On-demand: chat request → slot filling (region, time, intent, formats, original-vs-derived) → discover_collections → verify_granules → propose_plan (plan-and-confirm card with evidence, coverage, estimates, limitations) → explicit user confirmation → submit_job or submit_transformation → progress + completion notices → outputs with manifest, report, provenance. Scheduled: create_schedule (same slots + recurrence + time zone) → explicit authorization → external trigger per run → new-granule check → execute → history. Pause/resume/edit and push/external user notifications are deferred until a recurring pilot exists; in-app notices (missed runs, cancellation reports, degraded mode) are mandatory, as is history.

Cancellation propagates orchestrator → download manager (abort transfers) → queue cancel for offloaded steps (worker job-cancel, or Machine destroy-or-abandon with timeout) → Harmony job control call → job state marked canceled with partial-artifact report covering local, offloaded, and server-side steps.

### 3.3 Ecosystem and credential ownership

| External system | Use | Auth |
| --- | --- | --- |
| NASA Earthdata MCP server (unauthenticated discovery) | get_keywords/collections/granules/variables/services/tools/citations, transformation options | none |
| CMR via MCP or earthaccess search | collection/granule metadata | none for search |
| Earthdata Login + earthaccess downloads | authenticated search, download, cloud/streaming access | per-user credentials |
| NASA Harmony | server-side subset/reproject/reformat async jobs | per-user credentials |
| Fly.io Sprite + Tigris | runtime, trigger endpoint, durable objects | platform identity + secrets |
| Model provider via Sprites Connector | LLM inference for the conversational loop | Connector credential model (§4) |

Earthdata credentials are per-user and never shared across users. Lifecycle: enrollment in settings; storage as ciphertext with per-user keys in persisted state; refresh by re-prompt or stored refresh where the provider allows; revocation deletes ciphertext and kills sessions. The platform secret store holds only service-level secrets and key-encryption keys. A shared service account is explicitly rejected (see §6). Lifecycle verified in MVP step 1 alongside the auth-mechanism choice.

### 3.4 Execution-path selection

- submit_transformation: asynchronous server-side transform (MCP transformation tools or Harmony) with job-ID persistence, status polling, error handling, result-URL retrieval, explicit cancellation.
- submit_job: queued local execution (earthaccess downloads plus plugin processing in §3.9-3.10).
- Selection rule: use a server-side transform when the collection verifiably supports the needed operation; otherwise download and process locally.
- Transform auth: per-user credentials attach via user-token passthrough to MCP transformation calls if the server supports it; otherwise authenticated transforms go Harmony-only. The mechanism is verified in MVP step 2; until verified, plan cards default to the Harmony-only authenticated path.
- Observed mapping (2026-11-27): MCP serves discovery only (7 tools listed in §3.7); it advertises no transformation tools, so the operative authenticated transform path is Harmony-only and the plan card names it. The MCP↔Harmony separate-paths treatment stands; re-run tools/list with credentials in MVP step 2 and record any diff.

### 3.5 Frontend (`apps/web`, module)

- MVP sections: chat, tasks/outputs (runs, downloads, generated datasets, reports in one view), schedules, settings. Separate catalog and per-artifact browsers are deferred until two pilot users request them.
- Chat renders agent summaries, discovery activity, candidate datasets with verified availability, plan-and-confirm cards, progress bars, result cards, error/recovery notices, and maps for geographic requests.
- No internal chain-of-thought is exposed; the UI shows decisions, evidence, tool activity, and methodology summaries.
- Proposed stack: TypeScript with a component framework shortlisted in MVP step 3 on bundle size, GeoJSON editing, and offline-map support. Maps render bounding boxes, polygons, and GeoJSON. All strings are plain English; extraction to locale files happens only when a second locale is committed.

### 3.6 Agent orchestrator (`services/agent`, module)

- Maintains persistent conversation and task context (per user): answered questions are never re-asked; region, time range, collections, variables, formats, and schedule persist across turns.
- Slot-filling dialogue: region, temporal extent, scientific intent, output formats, original-vs-derived data (original = plugin-stage inputs, downloaded or server-subset bytes preserved byte-identical on request; derived = plugin outputs and aggregations), and (for schedules) recurrence/time zone.
- Plan-and-confirm gate (normative for the MVP): every external-effect action — download, transform, schedule — requires explicit confirmation before execution. Budget-based auto-approval is post-pilot only. Before confirmation the agent presents selected collections, verified granule counts, coverage, resolution, estimated file count and size (when available), processing method, and limitations, then waits.
- Tool router with typed tools. MVP-subset contracts committed now: `discover_collections`, `verify_granules`, `propose_plan`, `submit_job`, `submit_transformation`, `check_job_status`, `cancel_job`, `create_schedule`, `list_outputs`. `pause_schedule` and `resume_schedule` are implemented with pause/resume support post-MVP.
- Shared tool error taxonomy: transient vs terminal; retryable vs non-retryable; user-actionable vs operator-only. Retries, cancellation, and chat error notices all follow this taxonomy. The router enforces a max-iteration / max-tool-call guard per task (INITIAL: 25 iterations, 60 tool calls); on breach it pauses and asks the user, showing spend so far.
- LLM access goes through a planned Sprites Connector model provider (candidates: OpenRouter; verification checklist in §4; MVP step 1), never with secrets in prompts; tool results reference artifacts by ID so signed URLs stay out of LLM context. Chat is blocked until a Connector verifies.

### 3.7 Discovery client (`services/discovery`, unauthenticated, module)

- Queries the NASA-hosted Earthdata MCP (Model Context Protocol) server (`https://cmr.earthdata.nasa.gov/mcp/v1`, Streamable HTTP transport; endpoint and tool list observed as of this writing, re-verified in MVP step 2; client library chosen in MVP step 2) using its observed tools (verified by MCP handshake 2026-11-27; re-check with credentials in MVP step 2): `get_keywords`, `get_collections`, `get_granules`, `get_variables`, `get_services`, `get_tools`, `get_citations`. No transformation tools were advertised; server-side transforms go through Harmony (§3.4).
- Discovery needs no Earthdata Login; every download/transform path does.
- Candidate ranking inputs: variable match, spatial/temporal coverage, resolution, latency, quality flags, units, formats, and access method. Weighted-ranking tuning is deferred; MVP ranks by CMR relevance with verified granule checks.
- Verification bounds (INITIAL): at most 10 ranked candidates per request; granule pagination capped per collection (1000 records, then CMR hits-estimate); per-collection timeout with partial results labeled. Declared coverage is never trusted alone: granules are verified for the exact requested extent within these bounds before a plan is shown; when exact counts are infeasible, the plan shows estimates with confidence and offers explicit opt-in to deepen verification within a stated record cap after showing a cost estimate.

### 3.8 Geo/temporal normalization (`services/geo`, module)

- Accepts country/state/municipality/city names (resolved via a gazetteer chosen in MVP step 2: offline dataset vs geocoding API, decided on offline capability, licensing, accuracy, and ambiguity UX), coordinates, bounding boxes, polygons, and GeoJSON. Uploaded boundary files are deferred post-MVP.
- Ambiguity flow: ranked candidates with map preview and explicit confirmation; unresolved or tied toponyms are asked, never guessed.
- Validates WGS84 ranges, normalizes polygons (geopandas/shapely; invalid geometry repaired by a stated rule or rejected with reason), handles antimeridian crossing explicitly, and never silently alters the requested region; any interpretation is shown to the user for confirmation.
- Time model: exact dates, ranges, relative periods (trailing N days anchored at run time), and repeating windows for schedules, each with explicit time zone handling.

### 3.9 Data-access engine (`services/data`, authenticated, Python module)

- `earthaccess` for Earthdata Login, collection/granule search, downloads, and cloud/streaming access where supported.
- NASA Harmony for server-side subsetting, reprojection, and reformatting, only after checking observed per-collection capabilities; async jobs persist job IDs, poll status, handle errors, retrieve result URLs, and support explicit cancellation.
- Download manager: retries with backoff (3 attempts, exponential backoff with jitter, INITIAL), timeouts per operation, checksum verification when available, resume of partial downloads, duplicate detection via content identity (collection, granule ID, checksum when available, byte size), per-job manifests, disk-space monitoring with thresholds (INITIAL), and bounded concurrency (INITIAL). Hash-tuning across reruns is deferred. Global datasets are never bulk-downloaded when a spatial subset suffices; the planner rejects violating plans and the download manager refuses violating fetches.
- Per-dependency circuit breakers (MCP/CMR, earthaccess, Harmony, gazetteer, Tigris) with INITIAL thresholds tuned in the pilot: bounded fallback queues, dead-letter routing, and backpressure into the scheduler (park or fuse failing schedules, collapse duplicate wake-ups). Sustained degradation surfaces an explicit degraded mode in chat instead of silent per-run retries.

### 3.10 Processing engine (`services/processing`, plugin-based Python module)

- MVP ships one processor behind the declared interface seam; the registry/loader is generalized when the second plugin is implemented. The initial target and further products are identified through CMR discovery.
- Plugin manifest: id, version, required collections/variables, accepted input/output formats. Entry point `validate()` plus error taxonomy: unsupported-input, incompatible-units, missing-quality-flags. A plugin declares required collections/variables and refuses datasets it does not support: planning-time refusal excludes the dataset with a plan-visible reason; runtime refusal fails the job with a report entry. No universal calculation is assumed.
- Compatibility checks (units, CRS, resolution) run in `propose_plan` before confirmation. Every run records input dataset, variables, units, scale/offset, fill values, quality flags, CRS, temporal aggregation, parameters, and limitations. Incompatible units or resolutions are never silently combined.
- Core stack summary: xarray, rasterio/rioxarray, geopandas/shapely, pandas/numpy, netCDF4, h5py, httpx, pystac-client; full dependency list is an MVP step 5 implementation note.

### 3.11 Outputs and storage (`services/storage`, module)

- Initial formats: source-native plus NetCDF/GeoTIFF for raster outputs and JSON/CSV for tabular summaries; further formats are added on plugin demand. Originals are preserved on request; multidimensional data is never forced into CSV.
- Required per-job records: processed data, metadata, download manifest, processing report, provenance; coverage summary and citations when available. Manifest, report, and provenance are JSON with defined field sets (inputs, collection/granule IDs, tool versions, parameters, checksums, timestamps, decisions); STAC/PROV alignment is an evaluation target in MVP step 6.
- Primary durable store: Tigris (S3-compatible), pending the MVP step 6 verification test (write/read/signed-URL round trip from the Sprite). Fallback: local filesystem with explicit degradation (on-demand jobs only, no recurring schedules, capacity cap, documented migration path to Tigris). Both backends implement one storage-abstraction interface (object operations plus signed-URL-equivalent serving; locally via HMAC-signed time-limited paths served by the Sprite HTTPS endpoint) so the fallback cannot fork serving, isolation, or recovery semantics. Served via signed URLs (15-minute initial expiry).

### 3.12 Scheduling (`services/scheduler`, module)

- Two modes: on-demand (chat request, confirm, execute) and scheduled (daily/weekly/monthly/quarterly/custom cron, conversationally defined).
- A schedule persists definition, time zone, region, collections, variables, parameters, formats, last success, next run, and full execution history.
- MVP lifecycle: create, run, history, cancel, plus retries. Pause/resume/edit and user notifications are deferred until a recurring pilot exists.
- The Sprite never depends on an internal cron surviving sleep: wake-ups come from an external trigger invoking the Sprite's HTTPS endpoint (contract in §4; provider chosen in MVP step 7).
- Runs detect new granules only, skip duplicates by content identity, keep incremental state, retry transient failures per the taxonomy, log history, and support cancel. Runs under an open circuit breaker are parked, not retried. Recurring tasks exceeding per-job budgets always need explicit authorization first.

### 3.13 Task and conversation state

- Entities: conversations (slots, turns), tasks/jobs (definition, attempts, artifacts), schedules (definition, runs, history), manifest index. Every record carries a per-user scoping key; no cross-user reads.
- Job state machine: queued → running → succeeded/failed/canceled, with idempotency keys on all mutating operations (replayed submissions return the existing job, never duplicate work).
- Concurrency: single writer per task; optimistic locking on schedule edits. Retention: raw payloads bounded by quota; manifests and history retained per policy in MVP step 1. Cold-start survival: everything above lives in persisted state; nothing is assumed from memory.
- Store options: SQLite on the Sprite volume (single-writer, fewest moving parts) vs managed Postgres vs state objects in Tigris; decided in MVP step 1 on persistence guarantees, concurrency, and operational cost. Default: SQLite with documented single-writer limits and manifest backup to Tigris. Verified under Sprite sleep/restart semantics in MVP step 1.

## 4. Deployment

The Sprite hosts the agent runtime: web app, orchestrator, Python engine, tools, filesystem, and task context in one persistent environment. Platform definitions (verified against official Fly.io docs, `https://docs.fly.io/sprites/concepts/lifecycle`, 2026-11-27): a Sprite is a persistent agent runtime environment (Firecracker microVM, ext4 disk, 100 GB); a Fly Machine is an ephemeral VM; active/warm/cold are the Sprite lifecycle states (warm resumes in 100–500 ms with processes frozen; cold drops memory and wakes in 1–2 s; TCP connections drop on any pause); checkpoints are platform filesystem snapshots. Long jobs hold the Sprite active via the Tasks API; the trigger endpoint runs as a runtime-owned Service.

- Sprite persistent filesystem holds working state; checkpoints (where supported) preserve long task context; the Sprite HTTPS endpoint serves the UI/API and receives external schedule triggers.
- The agent tolerates Sprite active/warm/cold transitions: jobs are resumable from persisted state, never from in-memory assumptions.

### 4.1 Resource envelope (assumed; every value UNVERIFIED until MVP step 1)

| Item | Assumed budget | Verification |
| --- | --- | --- |
| Sprite CPU/RAM/disk | recorded in MVP step 1 | live docs + probe |
| Request/trigger timeout | recorded in MVP step 1 | probe |
| Max job duration on-Sprite | recorded in MVP step 1 | probe |
| Filesystem persistence across sleep/restart | survives; verified, not assumed | sleep/restart test |

Per-job budgets (INITIAL placeholders, calibrated in MVP step 1): max wall time 30 min, peak RAM 2 GB, scratch disk 10 GB, output 5 GB, max tokens per task 500k, max model spend per task $5. Any step exceeding its budget, or any workload meeting the offload rule (sustained memory/CPU contention with the trigger endpoint or UI), dispatches to the bounded worker pool or ephemeral Machines via the persisted queue. Heavy isolated workloads may move to separate Fly Machines only with a documented justification; the default is Sprite-local execution to control cost and complexity.

### 4.2 Sprites Connector

A Connector is a platform-managed integration that supplies credentials and access to an external service. At least one genuine Connector is integrated: genuine = listed in the live Connector catalog and exercised end-to-end. The model-provider Connector (OpenRouter or a named catalog-verified alternative) is the go/no-go gate. Any additional genuine Connector (e.g., GitHub) counts only for operations its catalog entry verifiably supports. Required properties: model access for the conversational loop, documented credential flow, visible quota/cost. Verification checklist (MVP step 1): catalog listing observed, credential-flow test passes, quota/cost confirmed, failure behavior recorded. The NASA MCP server is external and is not counted as a Connector. If no suitable Connector verifies, chat is blocked and the MVP does not proceed on hard-coded keys; this is a go/no-go gate.

### 4.3 Schedule triggers

- Endpoint auth: secret header or platform mechanism, verified in MVP step 7.
- Idempotency: trigger carries an idempotency key; 24-hour dedup window; duplicate deliveries collapse to one run.
- Missed runs: skip with history entry and user-visible notice plus manual catch-up action; no silent automatic bulk catch-up.
- Cold start: assumed wake budget recorded and probed in MVP step 7; runs that miss their window follow the missed-run policy.
- Provider candidates (options, not selection): managed cron/scheduler service, Fly scheduled Machines, or repository-scheduled workflows; chosen in MVP step 7 on reliability, auth support, cost, and missed-run observability, with a documented fallback provider.

## 5. Risks & Mitigations

Controls (mechanisms + INITIAL values, tuned by pilot measurement): per-user authentication via the platform identity mechanism (concrete choice verified in MVP step 1); per-user data isolation via scoping keys, user-prefixed storage layout, and signed-URL scoping; secret handling via environment variables or the platform secret store for service-level secrets (per-user Earthdata credentials follow the §3.3 lifecycle); no secrets in code, prompts, logs, reports, or the repo. Signed download URLs (15-minute initial expiry); rate limiting (per-user chat and job rates, INITIAL); geometry/date/upload validation against defined rejection lists; download-size and resource caps per §4 budgets; cancellation; idempotent job operations per §3.13; audit logging to the manifest store with retention policy; crash recovery verified against the storage abstraction (a job is complete only when outputs exist and verify: object existence plus checksum on either backend).

Downloaded files and external metadata are untrusted input: parsed with allowlisted loaders per format (xarray/netCDF4, h5py, rasterio/rioxarray, geopandas vetted paths); explicitly forbidden: unrestricted pickle, macro-enabled documents, XML without XXE hardening, unbounded decompression. Nothing downloaded is executed as code.

| Risk | Impact | Mitigation | Residual / verification |
| --- | --- | --- | --- |
| Connector catalog churn | chat/model path breaks | checklist + go/no-go gate (§4.2) | re-verify each release |
| Scheduler provider outage | missed runs | missed-run policy + fallback provider (§4.3) | simulated-outage drill in the pilot |
| Harmony per-collection variance | transforms fail per dataset | observed-capability checks + graceful degradation paths | matrix in MVP step 5 |
| Gazetteer ambiguity | wrong region processed | ranked candidates + map confirm (§3.8) | accuracy sample in MVP step 2 |
| Sprite sleep mid-job | partial work lost | persisted state + resumable jobs (§3.13) | sleep/restart test |
| Quota/cost overrun | cost overrun | per-job token+spend caps + approval gates + pause-and-ask + audit | measured pilot numbers |
| Malicious uploads/artifacts | parser exploit, poisoning | loader allowlist + validation lists | adversarial samples |
| Tigris unverified | durability gap | degraded local fallback, no recurring (§3.11) | MVP step 6 test |
| Retry storms during NASA outage | self-inflicted load | breakers + park/fuse + degraded mode (§3.9) | threshold tuning |

## 6. Alternatives Considered

- Sprite-local default vs Machines-per-job: rejected per-job Machines for the MVP; concrete rationale: queue + worker orchestration cost exceeds contention evidence at one-plugin scale, while the §4 offload rule preserves the fallback path.
- Tigris primary vs local-only vs managed Postgres for objects: rejected local-only (contradicts durability for schedules) and Postgres-for-objects (multi-GB blobs with range reads and no joins fit object storage, not relational rows); Tigris pending verification, local exists only as degraded fallback.
- External trigger vs internal cron: rejected internal cron; concrete rationale: cron cannot be shown to survive Sprite sleep, while HTTPS triggers have no such dependency.
- Chat-first vs GIS-form-first UX: rejected form-first; concrete rationale: the task is open-ended discovery dialogue, and maps/tables remain as supporting views.
- xarray stack vs server-side-only processing: rejected server-only; concrete rationale: per-collection Harmony variance cannot cover arbitrary plugin logic, so local processing stays with server-side preferred where verified.
- Dynamic CMR discovery vs hardcoded catalog: rejected hardcoded catalog; concrete rationale: fixed catalogs contradict arbitrary-product support and become stale on every collection change.
- Per-user vs shared service-account Earthdata credentials: rejected service account; concrete rationale: shared credentials break per-user isolation, quota attribution, and audit.

## 7. Testing Strategy

Principle: mocked NASA services for unit/integration breadth, plus one MANDATORY small real-data end-to-end test. The live test bounds: under 100 MB, $0 target, explicit approval gate; it covers MCP discovery, earthaccess auth plus download, one plugin run, and manifest/report/provenance emission. Collection ID and measured cost are recorded in MVP step 8.

Per-subsystem acceptance criteria: discovery returns ranked candidates with evidence; geo resolves or asks (never guesses); plan-and-confirm blocks unconfirmed execution; downloads verify checksums and refuse violating fetches; Harmony jobs show observed status transitions, honor cancellation, and leave no orphaned jobs; storage round-trips through the abstraction on both backends; scheduler deduplicates triggers and records history; isolation holds across users in adversarial tests; chat context persists across turns and restarts.

The mocked-suite scenario backlog is tracked under MVP step 8 (see §8), which enumerates cases with inputs, assertions, and mocks/live boundaries. Every download, transform, deployment, and recurring job never runs without explicit approval in the MVP (budget-based auto-approval post-pilot only).

## 8. MVP Slice (committed build order)

Order is COMMITTED: deviations need a recorded rationale. All paths below are Create (greenfield; no Modify/Delete). Generated-output glob: `runs/<user>/<task>/*` (manifests, artifacts, reports). Verification records live under `docs/mvp/`. Implementation of a step is blocked until its listed verification gates pass.

### Step 1 — Skeleton, baselines, platform verification

- Create: `apps/web/package.json`, `apps/web/src/`, `apps/web/tests/`, `services/agent/`, `services/discovery/`, `services/geo/`, `services/data/`, `services/processing/`, `services/storage/`, `services/scheduler/` (each with package marker + `README.md`), `tests/`, `.env.example`, `pyproject.toml` (ruff config), `apps/web/eslint.config.js`, `docs/mvp/`.
- Lint selected: ruff for Python (config `pyproject.toml`, pycodestyle + pyflakes baseline) and eslint for TypeScript (config `apps/web/eslint.config.js`, recommended set).
- `.env.example` key names (no values): `NASA_MCP_URL`, `EARTHDATA_USERNAME`, `TRIGGER_SHARED_SECRET`, `STORAGE_BACKEND`, `STATE_DB_PATH`, `MODEL_CONNECTOR`, `JOB_BUDGET_WALL_MIN`, `JOB_BUDGET_RAM_GB`, `JOB_BUDGET_SCRATCH_GB`, `JOB_BUDGET_OUTPUT_GB`, `JOB_BUDGET_TOKENS`, `JOB_BUDGET_SPEND_USD`.
- Verify (probe + artifact + pass): Sprite docs/envelope → read live docs + probe CPU/RAM/disk/timeout/persistence (artifact `docs/mvp/sprite-envelope.md`; pass = §4.1 table filled with observed values); Connector checklist → §4.2 (artifact `docs/mvp/connector.md`); state-store choice → sleep/restart persistence test wins (artifact `docs/mvp/state-store.md`); platform identity mechanism → available-identity criteria (same artifact); credential lifecycle → §3.3 enrollment/storage/refresh/revocation exercised (same artifact).
- Tests: `tests/test_skeleton.py` (layout exists; configs parse). Exit gate: both linters clean, skeleton imports/builds, all five step-1 artifacts recorded with pass.

### Step 2 — Discovery + geo (live MCP server)

- Create: `services/discovery/mcp_client.py` (`list_keywords`, `list_collections`, `list_granules`, `get_variables`, `get_services`, `get_tools`, `get_citations` over the observed MCP tools; request/response dataclasses; 30s timeout INITIAL; §3.7 pagination caps). Transform submit/status/control live in `services/data/harmony_client.py` (step 5); no MCP transform functions exist per the 2026-11-27 tools observation., `services/geo/normalize.py` (`resolve_place(name)`, `normalize_geometry(geojson)`, `normalize_timerange(spec, tz)`), `services/geo/gazetteer.py` (adapter + chosen backend), `tests/test_discovery.py`, `tests/test_geo.py`.
- Select via deterministic criteria (artifact `docs/mvp/step2-decisions.md`): gazetteer (accuracy sample ≥ 8/10 on fixed toponym set wins; license + offline-capability checked); MCP client library (Streamable HTTP + tool calls supported; smallest dependency wins); MCP↔Harmony mapping (probe sequence options→submit→status→control on one test collection; mapping recorded or separate-paths confirmed).
- Tests: ranked candidates with evidence (mocked MCP); pagination cap honored; ambiguity asks, never guesses; antimeridian + invalid geometry repair-or-reject. Exit gate: tests pass; live MCP collections probe succeeds; decisions recorded.

### Step 3 — Chat UI + plan-and-confirm (no downloads yet)

- Create: `apps/web/src/routes/` (chat, tasks, schedules, settings), `apps/web/src/components/` (ChatThread, PlanCard, ProgressBar, ResultCard, MapView), `apps/web/src/api/client.ts` (`proposePlan`, `confirmAction`, `getStatus`), `apps/web/tests/`.
- Select: component framework + map library via criteria (bundle ≤ budget, GeoJSON editing, offline-map support; measured 2-candidate shortlist; recorded selection).
- Plan-card contract: fields (collections, granule counts + confidence, coverage, resolution, estimates, method, limitations, execution path) + confirm API (`POST /api/confirm {plan_id}` returns job id; unconfirmed actions refused with reason).
- Tests: plan card renders evidence; confirm blocked without user action; context persists across turns + restart (backend stub). Exit gate: UI builds; demo chat→plan→refuse-without-confirm works.

### Step 4 — earthaccess downloads + manifests

- Create: `services/data/earthaccess_client.py` (`login(user)`, `download(granule, dest)`, `resume(transfer)`), `services/data/manifest.py` (manifest JSON read/write per §3.11 field set), `tests/test_downloads.py`.
- Collection via selection rule (small public collection; ID recorded in `docs/mvp/live-test.md`): retry 3 with backoff+jitter, per-op timeouts, checksum verify, resume, content-identity dedup, manifest path `runs/<user>/<task>/manifest.json`.
- Tests: checksum mismatch fails job; violating fetch refused (subset-first); manifest round-trips. Exit gate: one live collection downloads with manifest inside §7 bounds.

### Step 5 — Harmony subset + first plugin end-to-end

- Create: `services/data/harmony_client.py` (`submit`, `poll`, `cancel`, result URLs), `services/processing/base.py` (manifest schema, `validate()`, refusal taxonomy), `services/processing/vegetation_ndvi/` (plugin id `vegetation_ndvi` v0.1, entry points, files), `tests/test_harmony.py`, `tests/test_plugin_ndvi.py`.
- `vegetation_ndvi` is the vertical-slice vehicle, explicitly not a domain restriction; the §3.10 refusal contract covers all other datasets.
- Harmony operation + collection via selection rule (small public collection, verified Harmony support, single-variable math; ID recorded); variance matrix rows (`collection, operation, supported, notes`) stored in `docs/mvp/harmony-matrix.md`; dependency pins recorded.
- Tests: Harmony poll/cancel transitions observed; plugin validate/refusal paths; compatibility check blocks mismatched units. Exit gate: subset→plugin→outputs+report+provenance runs live within bounds.

### Step 6 — Storage (Tigris-or-fallback) + reports

- Create: `services/storage/abstract.py` (`put/get/sign/delete`, signed-URL-equivalent), `services/storage/tigris.py`, `services/storage/local.py` (HMAC paths via Sprite endpoint), `services/storage/reports.py` (report JSON per §3.11 field set), `tests/test_storage.py`.
- Tigris verification test (exact steps): write fixture → read back → sign URL → fetch via URL → delete; pass = round trip + checksum match (artifact `docs/mvp/tigris.md`); on fail, local fallback with §3.11 degradation applies.
- STAC/PROV alignment evaluation recorded (adopt vs defer with reason).
- Tests: abstraction round-trips on both backends; fallback degradation enforced (recurring refused). Exit gate: signed-URL and local downloads serve reports.

### Step 7 — External-trigger scheduling + history UI

- Create: `services/scheduler/models.py` (schedule/run schemas), `services/scheduler/trigger.py` (HTTPS endpoint, auth check, idempotency keys, 24h dedup), `services/scheduler/runner.py` (new-granule check, execute, history), `apps/web/src/routes/schedules.*` + history view, `tests/test_scheduler.py`.
- Select provider via deterministic criteria (reliability evidence, auth support, cost, missed-run observability; fallback required; artifact `docs/mvp/trigger.md`); record wake budget (`docs/mvp/wake-budget.md`: cold-start latency distribution + missed-window rate; pass = p95 wake within stated window, zero silent misses).
- Tests: duplicate trigger collapses to one run; missed run skips + notices + manual catch-up; parked-under-breaker skips retries. Exit gate: one live recurrence runs with history.

### Step 8 — Suites, required live test, docs, cost

- Create: remaining `tests/` cases for the backlog (MCP connection, collection discovery, spatial/temporal search, granule verification, auth, downloads, Harmony jobs, format handling, large-download behavior, missing data, invalid geometry, scheduling, duplicates, recovery, storage, isolation, chat-context persistence — each with inputs, assertions, mocks/live boundary), `docs/mvp/live-test.md`, `docs/deployment.md`, `docs/cost-analysis.md`.
- Required live smoke test procedure: recorded collection → discover→verify→confirm→download→plugin→outputs within bounds (<100 MB, $0 target, abort ceiling $1, approval gate) → assert manifest+report+provenance complete; record ID + measured cost in `docs/mvp/live-test.md`.
- Exit gate: full mocked suite green; live test passed and recorded; deployment docs + cost analysis complete.

## 9. Open Risks for Reviewers

Risks accepted into the MVP with gates: Connector catalog/API instability (gated by §4.2); external scheduler choice (decided in MVP step 7 with fallback); gazetteer choice (decided in MVP step 2); Harmony per-collection variance (matrix in MVP step 5); cost guardrails stay closed until pilot numbers are measured; no recurring-job beta before that.

Residual-open audit items (each with owner step and verification test; none closed by text alone):

- trigger provider + live verification (step 7)
- Tigris test (step 6)
- Connector live verification (step 1)
- state-store sleep/restart verification (step 1)
- gazetteer selection (step 2)
- live-test collection ID + cost (step 8)
- Sprite envelope verification (step 1)
- Sprite docs link + lifecycle semantics (step 1)
- MCP↔Harmony mapping (step 2)
