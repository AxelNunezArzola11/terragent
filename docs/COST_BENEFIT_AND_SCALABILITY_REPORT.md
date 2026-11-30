# TerraAgent — Cost-Benefit and Scalability Report

Date: 2026-11-28 UTC  
Measurement Window: 2026-11-27 to 2026-11-28 UTC (`terragent` `v3`/`v8`/`v10` live probes)  
Note on Cost Separation: **Observed** costs reflect actual billed/reported telemetry from tool outputs; **Estimated** costs use official published provider rates as of late 2025/2026; **Unknown** indicates missing billing telemetry.

---

## 1. Observed Measurements (Real Tool Outputs Only)

| Metric | Observed Measurement | Source / Condition |
|---|---:|---|
| Sprite cold wake (public URL `cold` → HTTP `302`) | `738.61 ms` request / **`1,340 ms`** total wall | Measured `2026-11-28T19:47Z` on `terragent-b6zq4.sprites.app` |
| Sprite warm public URL hit (`302` auth proxy) | **`598.08 ms`** | Measured `2026-11-28T19:56Z` |
| Sprite warm internal `/health` | **`1.56 ms`** average (`[2.62, 1.62, 1.23, 1.03, 1.30] ms`) | 5 sequential calls to `127.0.0.1:8080` |
| Live `/trigger` dispatch latency | **`2.43 ms`** | Measured on `127.0.0.1:8080` (`state="succeeded"`) |
| Tigris `put` (`16,384` bytes synthetic) | **`219.86 ms`** (**`72.77 KB/s`**) | Live `terrabase` test (`tigris-smoke-cffadaec`) |
| Tigris `get` (`16,384` bytes synthetic) | **`48.42 ms`** (**`330.42 KB/s`**) | Live `terrabase` test |
| Tigris presigned HTTP `200` GET (`16,384` bytes) | **`145.68 ms`** | Live `terrabase` test |
| OpenRouter inference (`liquid/lfm-3-1.7b:free`) | **`573.05 ms`**, **`31` tokens**, **`$0.00`** observed | Live Gateway test (quality caveat: empty reply `content`) |
| Ollama Cloud inference (`gpt-oss:120b`) | Discovery `HTTP 200` (`25` models); chat **`HTTP 402` (`$0.00` spent)** | Credits not purchased per constraint |
| NASA Discovery (`tests/test_e2e_live.py` 4 tests) | **`6.11 s`** total (MCP + Harmony + EDL + Oaxaca plan) | Live read-only checks on `terragent` (`$0.00`) |
| Real NASA `VNP13A3` download (`10,492,324` B) | **`2.4371 s`** (**`4.11 MB/s`**) | Live EDL download on `terragent` (`$0.00`) |
| Real NASA `VNP13A3` E2E processing + upload | **`4.6746 s`** total (`1.0729 s` Tigris upload of `41,322` B) | Live `job-vnp13a3-oaxaca-202408` (11/11 checks passed) |

---

## 2. Component Cost Model

Official Pricing Assumptions Checked 2026-11-28:
- **Fly.io Sprites**: Pay-as-you-go compute **`~$0.0385 / CPU-hour`** + **`~$0.021875 / GB-hour` RAM**; storage **`~$0.50 / GB-month` hot** (`~$0.000683/GB-hr`) and **`~$0.02 / GB-month` cold** (`~$0.000027/GB-hr`), stopping compute charges when sleeping/cold. *(Or ~$20/mo plan allowance; exact account billing invoice not exposed in CLI.)*
- **Tigris (`terrabase`)**: Free tier includes **`5 GB` storage/mo**, **`10,000` Class A requests**, **`100,000` Class B requests**, **`$0.00` egress**. Overages: **`$0.02 / GB-month`**, `$0.0045–$0.005 / 1k Class A`, `$0.00036–$0.0005 / 1k Class B`.
- **OpenRouter**: Free `:free` tier models = **`$0.00`** per token (subject to strict upstream rate limits & variable output quality); paid frontier models billed per token beyond free models.
- **GitHub Actions (`ubuntu-latest`)**: Public repos **unlimited free**; Private repos on GitHub Free include **`2,000` Linux minutes/month** (`$12` compute allowance), rounded up per whole minute; **`$0.006 / minute`** beyond free tier.
- **NASA Earthdata / CMR / Harmony**: Free access for registered Earthdata Login users under NASA open-data policy (`$0.00` usage charges; rate-limited per EDL user).

| Component | Current Configuration | Observed Test Usage | Estimated Monthly Cost (Prototype ~10 tasks/mo) | Confidence |
|---|---|---:|---:|---|
| Fly.io Sprite (`terragent`) | 8 vCPU / 8 GiB cap, sleeps cold when idle | ~`15` min active across validation runs; <`1` GB app+DB footprint | **Unknown exact account credit/plan balance**; incremental pay-as-you-go compute **`~$0.02–$0.15/mo`** for 10 × 1-min runs + cold disk | **Medium** (rates published; account plan tier not exposed via CLI) |
| Tigris (`terrabase`) | Private bucket (`auto`, zero egress) | `16 KB` uploaded & deleted (`<10` requests) | **`$0.00`** (well inside `5 GB` / `10k A` / `100k B` free tier) | **High** |
| OpenRouter (`MODEL_CONNECTOR`) | `:free` model primary | `31` tokens (`$0.00` observed) | **`$0.00`** on `:free`; ~$0.01–$0.10/mo if upgraded to low-cost paid chat model | **High** (free) / **Medium** (paid estimate) |
| Ollama Cloud (`OLLAMA_CONNECTOR`) | No credits | `0` billed inference calls (`HTTP 402`) | **`$0.00`** (disabled for inference until funded) | **High** |
| GitHub Actions | `workflow_dispatch` only (`schedule:` off) | `0` live GHA runs triggered yet | **`$0.00`** (inside `2,000` min/mo private free tier or unlimited public) | **High** |
| NASA Earthdata (CMR / Harmony / EDL) | Standard registered EDL account | `4` discovery/auth tests (`0` granule bytes downloaded) | **`$0.00`** | **High** |

---

## 3. Cost per Completed Scientific Task (Formulas & Current Bounds)

Let a single bounded `VNP13A3` scientific task consume:
- Active Sprite runtime $T_{\text{active}} \approx 60\text{ s}$ (`0.0167 hr`) at average $2$ active vCPU cores and $1\text{ GiB}$ resident RAM (capped at $8$ vCPU / $8\text{ GiB}$ burst):
  - Compute estimate: $0.0167 \times (2 \times \$0.0385 + 1 \times \$0.021875) \approx \$0.00165\text{ / task}$ (upper bound at full 8 vCPU + 8 GiB saturation for 60s = $\$0.00805\text{ / task}$).
- Tigris storage & ops for ~`2 MB` output bundle (GeoTIFF + NetCDF + metadata, ~`14` Class A puts + ~`10` Class B gets): **`$0.00`** inside free tier; marginal overage cost above free tier $= \$0.00004\text{/mo storage} + \$0.000075\text{ requests} \approx \$0.00012\text{/task}$.
- Inference cost: **`$0.00`** on `:free` models; estimated **~$0.001–$0.003/task** using ~`5,000` total tokens on a paid small model such as `openai/gpt-4o-mini` if upgraded for reliability.

$$\text{Cost per successful task} = \frac{\text{Attributable Compute} + \text{LLM Inference} + \text{Storage Ops} + \text{Trigger Overages}}{\text{Completed Scientific Tasks}}$$

- **Current Observed Numerator/Denominator (`1` real NASA scientific task completed)**:
  - Observed external API/storage/data charges: **`$0.00`** (`0.0` OpenRouter `:free`, `0.0` NASA EDL, `0.0` Tigris within free tier).
  - Estimated attributable Fly Sprite active compute for **`4.6746 s`** (`0.0013 hr`) at 2–8 vCPU + 1–2 GiB RAM: **`~$0.00013 – $0.00046`** per run (not counting monthly baseline Sprite disk storage).
  - With a reliable paid low-cost LLM call (~5k tokens on `gpt-4o-mini` if upgraded): **`~$0.001 – $0.003`** additional per conversational task.
- **Cost per GB downloaded** (NASA EDL): **`$0.00/GB`** data fee + Sprite transient compute/disk time.
- **Cost per GB stored in Tigris**: **`$0.00/GB`** up to `5 GB`; **`$0.02/GB-month`** beyond `5 GB`.
- **Cost per scheduled execution**: **`$0.00`** within GitHub Actions free minutes (`$0.006` beyond private allowance) + Sprite wake/check runtime (`~$0.0005–$0.002` per check).

---

## 4. Time Efficiency

- **Measured Agent Discovery & Planning**: ~`1.5–6.1 s` total for conversational discovery + CMR `verify_granules` + Harmony `/capabilities` check + `PlanCard` persistence.
- **Manual Workflow Baseline**: **Not timed / unproven** — no controlled human timing study was conducted, so quantitative time savings vs manual Earthdata Search + Python/QGIS scripting remain **unproven** and should be benchmarked once Phase 3 completes.

---

## 5. Scalability Scenarios (Analytical Estimates Only — Do Not Execute)

Assuming an average `15 MB` NASA granule download, `3 MB` retained Tigris output bundle per task, and `~45 s` average Sprite active compute per task (with `60 s` cold-wake check buffer):

| Scenario | Monthly Tasks | Avg Download | Storage Growth / Mo | Est. Monthly Marginal Cost | Main Bottleneck & Paid-Upgrade Trigger |
|---|---:|---:|---:|---:|---|
| **Prototype** | 10 | `15 MB` (`0.15 GB/mo`) | `30 MB` | **`$0.02 – $0.20`** *(+ base Sprite disk; `$0` Tigris/GHA inside free tier)* | **AI reliability on `:free` OpenRouter models** (observed empty reply on `liquid/lfm-3-1.7b:free`) & cold-start sleep |
| **Small Pilot** | 100 | `15 MB` (`1.5 GB/mo`) | `300 MB` | **`$0.30 – $1.50`** *(if `:free` LLM kept)* or **`$1 – $4`** *(with reliable low-cost paid LLM)* | **`max_concurrent_tasks=2`** SQLite single-writer lock & synchronous FastAPI request timeouts; OpenRouter `:free` rate limits |
| **Expanded Pilot** | 1,000 | `25 MB` (`25 GB/mo`) | `3.0 GB` *(crosses 5 GB cumulative in Month 2)* | **`$5 – $25`** *(Sprite compute scaling + reliable paid LLM + Tigris `>5 GB` at `$0.02/GB-mo` + GHA overage only if >2,000 triggers)* | **In-process single-worker concurrency (`max_concurrent_tasks=2`), NASA EDL per-user rate limits, raster RAM spikes on 250 m / multi-tile jobs**, and Sprite capacity plan limits |

**First Likely Bottlenecks in Order**:
1. `:free` model quality/rate limits on OpenRouter (already observed returning `31` tokens with empty text content on `liquid/lfm-3-1.7b:free`).
2. `max_concurrent_tasks=2` and lack of a dedicated background worker queue (running NASA downloads inside an HTTP request risks gateway timeouts on larger subsets).
3. Cumulative Tigris storage growth past `5 GB` after Month 2 of `1,000`-task scale without lifecycle retention/expiration policies.

---

## 6. Decision Matrix & Recommendation

| Option | Criteria | Assessment |
|---|---|---|
| Continue | End-to-end NASA scientific workflow verified live | Core `VNP13A3` pipeline verified (`4.67 s`, 11/11 QC checks passed) |
| **Optimize** | **Core infrastructure & scientific E2E work, while background async wiring, `:free` LLM swap, and GHA dispatch remain** | **SELECTED** |
| Pause | Unresolvable blocker prevents progress | Rejected — Tigris, recovery, limits, scheduling, and real NASA E2E all pass |
| Scale | High-reliability multi-tenant background queue & CI proven | Premature until confirm→async runner wiring & GHA trigger verified |

### Verdict: **OPTIMIZE**
1. **Why**: End-to-end infrastructure, private Tigris storage (`terrabase`), OB-8/OB-11 controls, `/trigger` idempotency, observability metrics (`/api/admin/metrics`), and a **real NASA `VNP13A3` scientific E2E workflow (`10.49 MB` download, `371` QA-filtered pixels, `0.72998` mean NDVI, `diff = 0.0`)** all ran live at **`$0.00`** observed external charges. Choosing **OPTIMIZE** focuses immediately on closing the three concrete engineering gaps before multi-user scaling: (a) switching `OPENROUTER_MODEL` off `liquid/lfm-3-1.7b:free` (empty text reply), (b) wiring `/api/confirm` to execute `run_bounded_scientific_workflow` via an async worker, and (c) executing the external GitHub Actions manual `workflow_dispatch` test.
2. **Next Three Highest-Value Improvements**:
   1. **Update `OPENROUTER_MODEL` to a validated non-empty `:free` or low-cost structured-output model** (`$0.00` on validated `:free` route or ~$0.15/1M tokens; eliminates silent empty LLM replies).
   2. **Wire `POST /api/confirm` to dispatch `run_bounded_scientific_workflow()` asynchronously and return Tigris signed download URLs in `/api/jobs/{id}`** (`~1–2 hr` engineering, `$0.00` infra cost; completes full UI-to-Tigris loop without manual script trigger).
   3. **Push repository to GitHub with Secrets & execute 1 manual `workflow_dispatch`** (`$0.00`; verifies live external GitHub → Sprite cold-wake timing for `OB-5`).
