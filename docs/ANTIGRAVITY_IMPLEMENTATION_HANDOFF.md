# TerraAgent — Antigravity Implementation Handoff

Version: 1.0. Language: English. Status: authoritative execution document for the TerraAgent MVP build.
Sources: `docs/ARCHITECTURE_PROPOSAL.md` v0.5, `docs/EXECUTION_READINESS_PLAN.md` v1.0, EGM audit artifacts at repo root, verification evidence dated 2026-11-27. Labels used below: VERIFIED (observed in this verification phase), DOC (official documentation, unfetched behavior), DECISION (authored selection with rationale — implement as specified unless its exit gate fails).

## 1. Project objective and MVP definition

Build TerraAgent: a conversational agent that, for any place on Earth and any NASA-supported date range, discovers Earthdata datasets dynamically, verifies real granule availability, explains its plan, executes only after explicit user confirmation, and delivers reproducible outputs on demand and on one scheduled recurrence — running on Fly.io Sprites. MVP done = the 5 demonstrable success criteria in proposal §1 hold end to end, the §7 live test passes inside its bounds, and every §8 exit gate is green. No fixed-domain restriction, no hardcoded catalog, chat-first UX, no paid infrastructure without explicit approval.

## 2. Repository structure and files to create or modify (OB-1: exact Create list)

All paths are Create (greenfield; no Modify/Delete). Generated-output glob: `runs/<user>/<task>/*`. No other source paths may be created without recording a rationale (write allowlist).

Step 1: `apps/web/package.json`, `apps/web/vite.config.ts`, `apps/web/tsconfig.json`, `apps/web/eslint.config.js`, `apps/web/index.html`, `apps/web/src/main.tsx`, `apps/web/src/app.tsx`, `apps/web/src/styles.css`, `apps/web/tests/setup.ts`, per service `services/{agent,discovery,geo,data,processing,storage,scheduler}/__init__.py` + `README.md`, `tests/__init__.py`, `tests/test_skeleton.py`, `.env.example`, `pyproject.toml`, `docs/mvp/README.md`, `docs/mvp/sprite-envelope.md`, `docs/mvp/connector.md`, `docs/mvp/state-store.md`.
Step 2: `services/discovery/mcp_client.py`, `services/discovery/models.py`, `services/geo/normalize.py`, `services/geo/gazetteer.py`, `services/geo/fetch_geodata.py`, `services/geo/GEODATA.md`, `tests/test_discovery.py`, `tests/test_geo.py`, `tests/fixtures/mcp_tools_list.json` (copy of the 2026-11-27 observation), `docs/mvp/step2-decisions.md`.
Step 3: `apps/web/src/routes/{chat,tasks,schedules,settings}.tsx`, `apps/web/src/components/{ChatThread,PlanCard,ProgressBar,ResultCard,MapView}.tsx`, `apps/web/src/api/{client.ts,types.ts}`, `apps/web/tests/{plancard.test.tsx,api.test.ts}`, `services/agent/{app.py,schemas.py,router.py,tools.py,context.py}`, `tests/test_api.py`.
Step 4: `services/data/earthaccess_client.py`, `services/data/manifest.py`, `tests/test_downloads.py`, `tests/fixtures/manifest.example.json`.
Step 5: `services/data/harmony_client.py`, `services/processing/base.py`, `services/processing/vegetation_ndvi/{__init__.py,manifest.json,processor.py}`, `tests/test_harmony.py`, `tests/test_plugin_ndvi.py`, `docs/mvp/harmony-matrix.md`.
Step 6: `services/storage/{abstract.py,tigris.py,local.py,reports.py}`, `tests/test_storage.py`, `docs/mvp/tigris.md`.
Step 7: `services/scheduler/{models.py,trigger.py,runner.py}`, `apps/web/src/routes/schedules.tsx` (extends step-3 routes file set; same path, first content), `apps/web/src/components/HistoryView.tsx`, `apps/web/src/api/schedules.ts`, `tests/test_scheduler.py`, `.github/workflows/sprite-trigger.yml`, `docs/mvp/trigger.md`, `docs/mvp/wake-budget.md`.
Step 8: `tests/test_e2e_live.py` (opt-in marker; never runs by default), `docs/mvp/live-test.md`, `docs/deployment.md`, `docs/cost-analysis.md`.
Modify: none in MVP (greenfield). Proposal §9 residuals are closed by executing this handoff, not by editing the proposal further.

## 3. Exact implementation sequence and dependencies (§8 committed order)

Execute steps 1→8 in order; each step's exit gate must pass before the next begins (OB-4/OM-1 detail in §14; gate table condensed here):

1. Skeleton + baselines + platform verification. Gates: ruff + eslint clean; imports/builds; `sprite-envelope.md` (OB-11), `connector.md` (OB-7), `state-store.md` (OB-8) all PASS. Blocks everything.
2. Discovery + geo against live services. Gates: mocked suites pass; live MCP collections probe succeeds; `step2-decisions.md` records gazetteer + MCP library + MCP↔Harmony mapping (OB-9, OB-13). Blocks steps 4-5.
3. Chat UI + plan-and-confirm + agent API (no downloads). Gates: UI builds; demo chat→plan→refuse-without-confirm; context persists across restart (stub). Blocks user-facing slices.
4. earthaccess downloads + manifests. Gate: one live collection downloads with manifest inside §7 bounds. Blocks step 5.
5. Harmony subset + `vegetation_ndvi` end to end. Gates: Harmony poll/cancel observed; plugin validate/refusal paths; compatibility blocks hold; live subset→plugin→outputs+report+provenance inside bounds. Blocks demo completeness.
6. Storage + reports. Gates: abstraction round-trips on BOTH backends (or fallback formally active); signed-URL and local downloads serve reports.
7. External-trigger scheduling + history UI. Gates: duplicate collapse, missed-run policy, wake budget (all observed, single manual firings). Blocks success criterion 4.
8. Suites + required live test + docs + cost. Gates: full mocked suite green; live test passed and recorded; deployment + cost docs complete.

Valued decision criteria (OB-2, DECISION — apply as written): fixed toponym set = Mexico City, São Paulo, Nairobi, Reykjavik, Ushuaia, Lima, Victoria (ambiguous), Springfield (ambiguous), Wellington, Sucre; bar ≥8/10 (reference run on NE data scored 10/10 on 2026-11-27). Smallest-dependency = fewest direct deps, tiebreak installed MB. Bundle budget = initial JS ≤500 kB gzip, map chunk lazy. Small public collection = ≤20 granules AND ≤100 MB in the requested window, public license. Provider score = reliability 40 / auth 20 / cost 20 / observability 20, pass ≥70 with reliability ≥25. Wake window = p95 ≤60 s trigger-to-first-log, zero silent misses.

## 4. Selected stack with evidence and rationale (DECISION unless marked VERIFIED)

- Python 3.11+ (local 3.11.4 observed; re-confirm on Sprite image at step 1). API: FastAPI + uvicorn (typed contracts, async polling, OpenAPI; rationale: trigger endpoint + confirm API need typed async HTTP; Flask lacks first-class async).
- TypeScript + React + Vite + MapLibre GL (rationale: mature GeoJSON editing ecosystem, BSD-licensed maps with self-hosted offline-tile path satisfying the offline-map criterion; confirm-or-override via the step-3 measured shortlist with recorded rationale).
- NASA access: `earthaccess` (VERIFIED: PyPI 1.0.0, EDL+CMR+fsspec), `harmony-py` (VERIFIED: PyPI 1.9.0, official Harmony client), MCP via `mcp` Python SDK Streamable HTTP (VERIFIED working against the live endpoint 2026-11-27), CMR REST fallback via httpx (VERIFIED: metadata probes 2026-11-27).
- Geo: geopandas/shapely (WGS84, repair-or-reject), gazetteer = layered Natural Earth offline stack (VERIFIED: admin-0/admin-1 + populated places, public domain; fixed-set 10/10) with GeoNames dump (DOC: CC-BY 4.0, 32M names) as the documented finer-granularity alternative; public Nominatim rejected as primary (DOC: 1 req/s cap, ODbL share-alike, bulk/scheduled use prohibited).
- Science: xarray stack per proposal §3.10 (xarray VERIFIED at PyPI 2026.9.0).
- State: SQLite on the Sprite volume, WAL mode (VERIFIED locally: sqlite 3.41.2, WAL read/write round-trip), single-writer + manifest backup to Tigris; Postgres/Tigris-objects are documented alternatives decided by the step-1 sleep/restart test.
- Lint: ruff (Python) + eslint (TS) per proposal §8 step 1.

## 5. Exact package dependencies and version constraints (observed 2026-11-27)

Pin majors; record exact resolved versions in lockfiles at step 1 (`uv.lock` or `requirements.lock`, `package-lock.json`) and re-verify EOLs:

Python: `earthaccess>=1.0,<2.0` (obs 1.0.0), `harmony-py>=1.9,<2.0` (obs 1.9.0), `fastapi>=0.165,<0.166` (obs 0.165.0), `uvicorn>=0.54,<0.55` (obs 0.54.0), `pydantic>=2.14,<3.0` (obs 2.14.4), `httpx>=0.28,<0.30` (obs 0.29.0; local 0.28.1), `xarray>=2026.9,<2027.0` (obs 2026.9.0), `ruff>=0.17,<0.18` (obs 0.17.6), `mcp` latest stable (Streamable HTTP handshake VERIFIED with installed build 2026-11-27; record version), `geopandas, shapely, rasterio, rioxarray, netCDF4, h5py, pandas, numpy, pystac-client, pytest, pytest-asyncio` latest stable (record versions; verify import surface at step 1).
Node: `react>=19.3,<20.0` (obs 19.3.1), `vite>=8.4,<9.0` (obs 8.4.0), `typescript>=7.0,<8.0` (obs 7.0.2), `maplibre-gl>=6.19,<7.0` (obs 6.19.0), `eslint>=10.15,<11.0` (obs 10.15.0); `engines: node>=20` (local node v22.23.3 observed).

## 6. API contracts, data models, interfaces (OB-3: implement exactly; pydantic/TS types normative)

Python (all `async def` unless noted; errors use the §3.6 taxonomy: transient/terminal × retryable/non-retryable × user-actionable/operator-only):
- `mcp_client.list_collections(keyword: str, limit: int = 10) -> list[Collection]`; `list_granules(collection_concept_id: str, bbox: BBox | None, start: datetime | None, end: datetime | None, limit: int = 10) -> list[Granule]`; `get_variables(collection_concept_id: str) -> list[Variable]`; `get_keywords(q: str) -> list[str]`; `get_services/get_tools/get_citations(...)` passthrough. Transport: MCP Streamable HTTP POST `https://cmr.earthdata.nasa.gov/mcp/v1`, headers `Accept: application/json, text/event-stream`, 30 s timeout; parse SSE `data:` frames then JSON fallback (VERIFIED pattern 2026-11-27).
- `geo.normalize.resolve_place(name: str) -> list[PlaceCandidate{name, country, admin1, lon, lat, pop, score}]`; `normalize_geometry(geojson: dict) -> Polygon` (raises `InvalidGeometry` with reason; antimeridian split to MultiPolygon); `normalize_timerange(spec: TimeSpec, tz: str) -> TimeRange`.
- `earthaccess_client.login(user_id: str) -> EDLSession` (per-user, §3.3 lifecycle); `download(session, granule: Granule, dest: Path, retries=3) -> LocalFile` (backoff+jitter, checksum verify, resume); errors: `ChecksumMismatch`, `RefusedFetch`.
- `harmony_client.submit(collection_id: str, operation: HarmonyOp, bbox, timerange, variables) -> HarmonyJob{id}`; `poll(job_id) -> JobStatus{queued|running|succeeded|failed|canceled, result_urls}`; `cancel(job_id) -> None`. HarmonyOp: `{bbox?, temporal?, variables?, output_format?}` per observed capabilities (VERIFY per collection at runtime; never assume).
- `manifest.write(path, Manifest) / .read(path)`; `storage.AbstractStore.put/get/sign/delete` (`sign(key, ttl_s=900) -> url`); `reports.build(...) -> Report`.
- `scheduler.trigger.verify(headers, body) -> TriggerEvent` (secret compare constant-time; idempotency key required); `runner.execute(event) -> RunRecord`.
- `processing.base.PluginManifest{id, version, collections: list[str], variables: list[str], inputs: list[str], outputs: list[str]}`; `validate(inputs) -> None` raising `UnsupportedInput | IncompatibleUnits | MissingQualityFlags`; `run(inputs, params, ctx) -> PluginOutputs{files, report_fragment}`.

REST (FastAPI `services/agent/app.py`): `POST /api/confirm {plan_id: str} -> {job_id: str}` (401 unauthenticated, 404 unknown plan, 409 already confirmed; unconfirmed actions refused); `GET /api/jobs/{id} -> JobStatus`; `POST /api/jobs/{id}/cancel -> {status: canceled}`; `POST /trigger {schedule_id, run_key, fired_at} + X-Trigger-Secret + X-Idempotency-Key -> {run_id, deduped: bool}` (401 bad secret, 200 replay returns existing run).
TS (`apps/web/src/api`): `proposePlan(req: PlanRequest) -> Promise<PlanCard>`; `confirmAction(plan_id: string) -> Promise<{job_id: string}>`; `getStatus(job_id) -> Promise<JobStatus>`; `listOutputs()`, `createSchedule()`, `cancelJob()` mirror §3.6 tool subset.
JSON schemas (fields required unless marked): Manifest `{job_id, user_id, collection_id, granule_ids[], tool_versions{}, parameters{}, checksums{path: sha256}, created_at}`; Report `{job_id, status, coverage{...}, decisions[], errors[]}`; Provenance `{inputs: manifest ref, steps[{tool, version, params, at}], outputs[]}`; PlanCard `{collections[], granule_counts{}, confidence, coverage, resolution, estimates{files, bytes?}, method, limitations[], execution_path}`.
HMAC local serving: `GET /dl/<job_id>/<path>?exp=<unix>&sig=<hex>`; `sig = HMAC-SHA256(key, job_id + "|" + path + "|" + exp)`; key = platform secret `LOCAL_DL_HMAC_KEY` (32+ bytes, generated at provisioning); constant-time compare; exp ≤15 min; path traversal rejected.
Idempotency: UUIDv4 keys on all mutating operations; `X-Idempotency-Key` header (trigger + confirm); 24 h dedup window for triggers; replay returns the original record, never duplicates work.

## 7. Environment variables and secret setup (names only; no values in repo)

`.env.example` keys (OB-4 complete): `NASA_MCP_URL` (= `https://cmr.earthdata.nasa.gov/mcp/v1`), `EARTHDATA_USERNAME` (per-user EDL username; password/ciphertext NEVER in env — §3.3 lifecycle), `TRIGGER_SHARED_SECRET` (service-level, platform secret store), `LOCAL_DL_HMAC_KEY` (service-level, generated), `STORAGE_BACKEND` (`tigris|local`), `TIGRIS_BUCKET` (+ `AWS_ENDPOINT_URL_S3=https://t3.storage.dev`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` set by `fly storage create`), `STATE_DB_PATH`, `MODEL_CONNECTOR` (Sprites connection id; token gateway-held, never in env), `JOB_BUDGET_WALL_MIN=30`, `JOB_BUDGET_RAM_GB=2`, `JOB_BUDGET_SCRATCH_GB=10`, `JOB_BUDGET_OUTPUT_GB=5`, `JOB_BUDGET_TOKENS=500000`, `JOB_BUDGET_SPEND_USD=5` (all INITIAL placeholders).
Setup: service-level secrets via `fly secrets set` (or Sprite env at provisioning); per-user EDL credentials enrolled in settings UI → ciphertext with per-user keys in state DB (§3.3); rotation = re-enroll; revocation = delete ciphertext + kill sessions. Gateway Playground (`Connector detail page → Send Request`) is the no-code credential-flow test.

## 8. NASA Earthdata MCP and earthaccess integration (VERIFIED behavior)

- MCP endpoint `https://cmr.earthdata.nasa.gov/mcp/v1` speaks Streamable HTTP (VERIFIED 2026-11-27: SDK handshake + `tools/list` → exactly 7 tools: `get_keywords`, `get_collections`, `get_granules`, `get_variables`, `get_services`, `get_tools`, `get_citations`). No transformation tools advertised. Discovery calls need no login. Observed bounds: up to 10 lightweight normalized results per call; `get_granules` requires `collection_concept_id`, accepts ISO temporal bounds + WKT spatial filter; keyword search uses AND logic (2-4 precise terms; phrase in escaped quotes). Fixture: record a fresh `tests/fixtures/mcp_tools_list.json` at step 2 and diff against this list; re-run `tools/list` WITH credentials and record any diff (residual).
- CMR REST fallback (VERIFIED 2026-11-27): `GET https://cmr.earthdata.nasa.gov/search/collections.json?keyword=...&page_size=N`; `GET .../search/granules.json?collection_concept_id=...&temporal=...&page_size=N`; exact counts come from the `CMR-Hits` response header (VERIFIED: 8 hits for MCD19A3CMG over 2024-06-01..08). Docs: `https://cmr.earthdata.nasa.gov/search/site/docs/search/api.html`.
- Slice collections (VERIFIED metadata-only 2026-11-27; re-check freshness at steps 4/5/8): primary `MCD19A3CMG` (`C2565807736-LPCLOUD`, MODIS/Terra+Aqua VI MAIAC Daily L3 Global 0.05Deg, e.g. granule `G3066698215-LPCLOUD` ~31 MB for 2024-06-01 — inside §7 bounds); alternative `VIP30` (`C2763268451-LPCLOUD`). MCD19A3CMG has NO Harmony support (capabilities all false — VERIFIED) → it exercises the download + local plugin path, exactly per the §3.4 selection rule.
- earthaccess: `earthaccess>=1.0,<2.0`; login per §3.3 lifecycle (never shared service account); search via CMR; download with checksum/resume per §6 signatures. No downloads in this verification phase; first download happens at step 4 inside §7 bounds with approval.

## 9. NASA Harmony integration boundaries (VERIFIED behavior + DOC)

- Use `harmony-py>=1.9,<2.0` (official client); direct REST also documented at `https://harmony.earthdata.nasa.gov/docs` (OGC Coverages + OGC EDR APIs). EDL credentials required (per-user, §3.3).
- Capabilities MUST be checked per collection before planning any transform: `GET https://harmony.earthdata.nasa.gov/capabilities?collectionId=<concept-id>` (VERIFIED pattern). Observed 2026-11-27: MCD19A3CMG → all false, zero services (download path); ATL08 (`C3565574177-NSIDC_CPRD`) → bbox/shape/temporal/variable true, 1 service, HDF output; SPL3SMP (`C2938664585-NSIDC_CPRD`, SMAP L3 soil moisture) → full subsetting true, 1 service, GEOTIFF + NETCDF-4 outputs. RECOMMENDATION (DECISION): step-5 Harmony flow uses SPL3SMP (GeoTIFF output directly consumable), tiny bbox + 1-day window.
- Jobs: `GET https://harmony.earthdata.nasa.gov/jobs` (list), per-job status, pause/resume/cancel endpoints, Workflow-UI for operators (DOC). Results: NASA S3 staging with signed URLs or temp credentials (DOC). Never assume support: unsupported collections take the download path; record the variance matrix in `docs/mvp/harmony-matrix.md`. No expensive/production transforms: every transform needs plan-card confirmation + bounds check.

## 10. Fly.io Sprites runtime and Connector integration (DOC, verified against official docs 2026-11-27)

- Lifecycle (DOC: `docs.fly.io/sprites/concepts/lifecycle`): active while in use; ~30 s idle → warm (suspended, memory frozen, resume 100–500 ms); later → cold (memory dropped, wake 1–2 s fresh). TCP connections drop on ANY pause. Disk persists (ext4, real local disk, SQLite fully supported); 100 GB, no autoscale; compute billed only while active; inbound HTTPS wakes the Sprite.
- Run the web/trigger app as a runtime-owned Service (DOC: `sprite-env services create web --cmd <bin> --args ... --http-port <port>`; exactly ONE service may hold the HTTP port; proxy auto-starts it on request; logs at `/.sprite/logs/services/<name>.log`; no systemd). Sprite URL requires auth by default — configure the documented URL auth mode; treat the endpoint as internet-facing (secret header + validation).
- Long jobs MUST register a Tasks API hold (`POST http://sprite/v1/tasks` on `/.sprite/api.sock`, max 1 h per task, heartbeat pattern with 5-min expiry refreshed each minute, delete on exit) AND persist state (§11); tasks compose with services (service launches worker, worker holds task).
- Provisioning: `sprite` CLI (`sprite org auth`, `sprite create`, `sprite exec`, `sprite url`, `sprite checkpoint create`, `sprite restore`); CI auth via `sprite auth setup --token` exists for automation. Checkpoints API (create/list/restore, NDJSON) for pre-deploy snapshots.
- Connector (DOC: `docs.fly.io/sprites/concepts/connectors.md`): gateway model — credential stored encrypted in org DB, never returned; deny-by-default access policy (name prefix / labels / allow-all + endpoint allow/block lists, block wins); Sprite calls `https://api.sprites.dev/v1/gateway/<provider>/<connection_id>/<path>` with NO Authorization header (gateway authenticates via Sprite identity). OpenRouter: bring-your-own-key OR managed one-click (usage rolls into the Sprites bill; spend strip + balance/usage APIs give quota/cost visibility). GitHub: OAuth consent flow (first-party). Custom API fallback for any token-authenticated HTTP API (base URL + token placement + test request). Setup via dashboard (Connectors → Add connection) or REST (`POST /v1/oauth/connections/...` with `$SPRITES_TOKEN`); verify end-to-end with the Gateway Playground (no code) before granting Sprite access. No Connector was provisioned or probed live in verification (needs Fly account) — OB-7 stays open until step 1 executes its checklist.

## 11. Scheduler, state store, and Tigris decisions

- Scheduler (DECISION, docs-backed): PRIMARY = GitHub Actions `schedule` → HTTPS `POST /trigger` (official docs VERIFIED: 5-field POSIX cron, optional IANA `timezone`, 5-min floor, default branch only, delays possible especially at hour starts, queued jobs may drop under load, public repos auto-disable after 60 days idle). Rationale: precise cron + timezones + free + no always-on infra; its documented weaknesses (delay/drop) are exactly what the idempotency keys + 24h dedup + missed-run policy + manual catch-up absorb. Workflow `.github/workflows/sprite-trigger.yml` sends `{schedule_id, run_key, fired_at}` + `X-Trigger-Secret` + `X-Idempotency-Key`, then polls run history (no secrets in logs). FALLBACK = Fly Cron Manager app (official, production-hardened, exact cron via `schedules.json`, one-off Machines, history + manual trigger) — costs an always-on app. REJECTED for MVP: scheduled Machines (official buckets hourly/daily/weekly/monthly, no exact time — "not for precise timing"), in-Sprite cron (cannot survive sleep by design).
- How it works asleep: trigger fires → inbound HTTPS wakes Sprite (1–2 s cold) → proxy auto-starts the `--http-port` service → service verifies secret + dedups → registers Task hold → executes → persists history → releases hold → Sprite pauses. Missed window → skip + history entry + in-app notice + manual catch-up action (never silent bulk catch-up).
- State store (DECISION): SQLite on the Sprite volume, WAL mode (local sanity VERIFIED: sqlite 3.41.2, WAL write/read round-trip). Schema (DDL at step 1): `conversations(user_id, id, slots JSON, updated_at)`; `tasks(id, user_id, definition JSON, state, idempotency_key UNIQUE, created_at)`; `schedules(id, user_id, definition JSON, tz, version, updated_at)`; `runs(id, schedule_id, run_key UNIQUE, state, attempt, history JSON, created_at)`; `manifest_index(job_id, path, checksum)`. Job machine: queued→running→succeeded/failed/canceled; single writer per task; optimistic locking on schedules (`version` check); retention per §3.13; manifest backup to Tigris after each run. Alternatives (Postgres/Tigris-objects) decided ONLY by the step-1 sleep/restart test; cold-wake survival still to be demonstrated live (OB-8 open).
- Tigris (DOC, verified docs 2026-11-27): S3 API; `fly storage create` (+ secrets `BUCKET_NAME`, `AWS_ENDPOINT_URL_S3`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`); canonical endpoint `https://t3.storage.dev` for new code; private buckets default; presigned URLs supported (AWS S3 semantics + `tigris presign`); manage via flyctl (lifecycle), Tigris CLI, or S3 SDKs. Round-trip test (step 6): write fixture → read → sign → fetch via URL → checksum → delete object + bucket; $0. If it fails, the §3.11 degraded local fallback activates (on-demand only, no recurring) — OB-6 stays open until the live test runs (needs Fly account).

## 12. Scientific processing requirements

- Plugin contract (§6 signatures normative): manifest + `validate()` + refusal taxonomy + `run()`; planning-time refusal excludes datasets with plan-visible reasons; runtime refusal fails the job with a report entry. Compatibility checks (units/CRS/resolution) run in `propose_plan` BEFORE confirmation; incompatible inputs are never silently combined.
- `vegetation_ndvi` v0.1 (slice vehicle, NOT a domain restriction): inputs MCD19A3CMG EVI-class variables (verify variable names from `get_variables` at step 5); outputs NetCDF/GeoTIFF + JSON summary; full dependency pins recorded at step 5.
- Fidelity: record per run input dataset, variables, units, scale/offset, fill values, quality flags, CRS, temporal aggregation, parameters, limitations; preserve originals byte-identical on request; emit manifest + report + provenance per §6 schemas; STAC/PROV alignment evaluated (adopt/defer with reason) at step 6.
- Arbitrary-domain preservation: discovery stays dynamic (MCP + CMR REST, never a hardcoded catalog); refusal contract — not a product list — is what keeps new domains safe.

## 13. Security requirements

- Platform identity for app auth (choice recorded step 1); per-user isolation via scoping keys + user-prefixed storage + signed-URL scoping (15-min initial expiry); per-user EDL credentials via §3.3 lifecycle only (never env, prompts, logs, or repo); service secrets in platform store.
- Trigger endpoint: secret header (constant-time compare) + validation + idempotency; rate limits (INITIAL values, tuned by pilot); geometry/date/upload validation against defined rejection lists; download-size + §4 budget caps enforced at planner AND fetcher.
- Untrusted-input parsing: allowlisted loaders only (xarray/netCDF4, h5py, rasterio/rioxarray, geopandas vetted paths); forbidden: unrestricted pickle, macro-enabled docs, XML without XXE hardening, unbounded decompression. Nothing downloaded is executed.
- Audit logging to the manifest store with retention policy; crash recovery verified against the storage abstraction (complete ⟺ objects exist + checksums verify). Adversarial isolation tests before any multi-user exposure (step 8).

## 14. Test plan with executable acceptance criteria (OM-1: run exactly; all green required per gate)

Commands: `ruff check . && ruff format --check .` • `pytest tests/ -m "not live"` • `cd apps/web && npm run lint && npm run test && npm run build`. Live marker: `pytest tests/test_e2e_live.py -m live` (opt-in only, approval gate, §7 bounds).
- Step 1: layout-exists (assert every §2 step-1 path); configs-parse (ruff + eslint exit 0); env-keys (all §7 names present, no values); decision artifacts exist with PASS (OB-11/7/8 records).
- Step 2: mocked-MCP candidates (fixture `mcp_tools_list.json`; assert 7 tools + evidence fields); pagination-cap (assert page_size honored, 1000-record cutover); ambiguity-asks (Victoria/Springfield fixtures → multi-candidate, no auto-pick); geometry (antimeridian MultiPolygon; invalid → `InvalidGeometry`); live MCP collections probe (1 call, assert non-empty).
- Step 3: plan-card renders evidence fields (§6 schema); confirm-blocked (unconfirmed submit → 409/refused); context-persists (restart stub, slots intact); UI builds (`npm run build` exit 0; bundle ≤500 kB gzip asserted).
- Step 4: checksum-mismatch fails job; violating-fetch refused (global download attempt → `RefusedFetch`); manifest round-trips against §6 schema; live: 1 collection downloads with manifest inside bounds.
- Step 5: Harmony poll/cancel transitions observed (mocked); plugin validate/refusal paths (unsupported-input fixture refused with reason); units-mismatch blocked pre-confirm; live: subset→plugin→outputs+report+provenance inside bounds.
- Step 6: abstraction round-trips on tigris AND local backends (mocked S3 + tmpfs); fallback degradation enforced (recurring refused under local); signed URLs expire (exp honored; traversal rejected).
- Step 7: duplicate trigger collapses (same run_key → 1 run, `deduped: true`); missed run skips + notices + manual catch-up; breaker-parked skips retries; live: 1 manual firing executes with history (single firing, then config deleted).
- Step 8: full suite green; live e2e (recorded collection → discover→verify→confirm→download→plugin→outputs; assert manifest+report+provenance complete; ID + $0 cost recorded); deployment + cost docs exist and complete.

## 15. Local development and deployment instructions

- Local dev: Python 3.11+ venv + `pip install -r requirements.lock`; Node 20+ + `npm ci`; `cp .env.example .env` (fill non-secret placeholders only); run API with `uvicorn services.agent.app:app --reload` and UI with `npm run dev`; mocked NASA layer default (`NASA_MCP_URL` pointed at fixtures unless explicitly live).
- Sprite provisioning (needs Fly account — Antigravity step 1 with operator): `sprite org auth` → `sprite create` → record URL → deploy code → `sprite-env services create web --cmd <server> --http-port <port>` → configure URL auth → Connector setup per §10 → checkpoint (`sprite checkpoint create`) before each deploy.
- Deployment order: app → service → connector policy (deny-by-default, labels) → trigger workflow (step 7) → smoke (plan→refuse-without-confirm) → live bounds tests. Rollback = `sprite restore` + connector policy intact (policies live in org, not Sprite).

## 16. Expected deliverables and demonstration scenario

- Deliverables: repo per §2 with all gates green; `docs/mvp/*.md` evidence set (11 artifacts); deployment + cost docs; passing suite + recorded live test.
- Demo (10 min, all inside §7 bounds): (1) chat "NDVI over Mexico City, June 2024" → ranked candidates with granule evidence; (2) plan card with estimates + limitations → explicit confirm; (3) execution → outputs + manifest + report + provenance shown; (4) create one daily schedule → manual trigger firing → history entry; (5) cancel a running job → canceled state + partial report. No recurring job left running after the demo.

## 17. Known limitations, unresolved decisions, post-MVP backlog

- OPEN Blockers carried into build (close at their steps): OB-5 (trigger live), OB-6 (Tigris live), OB-7 (Connector live — go/no-go), OB-8 (cold-wake proof), OB-11 (envelope probes). OB-1..OB-4/OM-1 close progressively as their slices land (this handoff IS their content — verify each slice at its gate).
- CLOSED in verification: OB-9 (NE 10/10 + procedure), OB-10 (MCD19A3CMG + VIP30 recorded), OB-12 (docs + semantics), OB-13 (mapping observed; residual: authenticated MCP tools re-check at step 2).
- Pilot-gated (do not implement now): OM-2..OM-5 simplifications, ON-1 (recurring-pilot gate), ON-2 (edge trims). Declined (stay closed): IZO-5, IZO-6.
- Deferred per proposal: pause/resume/edit, push notifications, uploads, i18n, catalog browsers, plugin loader generalization (plugin two), weighted ranking, hash-tuning, STAC/PROV adoption (evaluation at step 6 only).
- Assumptions flagged for re-verification each release: Connector catalog, MCP tool list, Sprite envelope values, collection availability, cost numbers.

## 18. Explicit go/no-go decision

CONDITIONAL GO — proceed with steps 1-5 (skeleton, discovery, UI, downloads, Harmony/plugin) plus the §2/§6/§14 doc slices, because every contract needed there is specified and the live unknowns that remain (Connector, envelope, cold-wake) are front-loaded into step-1 gates that fail fast. Escalate to full GO only when OB-7, OB-11, OB-8 pass live; steps 6-8 additionally need OB-6, OB-5, OB-10 freshness. NO-GO triggers (stop and report): no model-provider Connector and no fallback; CMR REST and MCP both unreachable; no qualifying public collection; state cannot survive cold wake under any candidate store. Conditions are NOT weakened: no Blocker is marked passed without its named evidence artifact.
