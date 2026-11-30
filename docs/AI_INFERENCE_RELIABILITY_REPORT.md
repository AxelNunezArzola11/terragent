# TerraAgent — AI Inference Reliability Report

Date: 2026-11-28 UTC  
Status: **Live Probe Verified on OpenRouter Candidate Models; Hardened Router Implemented & Locally Verified (Pending Deployment Approval)**

---

## 1. Root Cause Found on Prior Default (`liquid/lfm-3-1.7b:free`)

During Phase 1–3 validation, `OpenRouterConnectorProvider` treated any non-4xx/5xx `HTTP 200` JSON response as valid output. The previous default `liquid/lfm-3-1.7b:free` returned `HTTP 200` with `tokens_used=31` and an empty `content=""` string, then later returned transient `HTTP 429`.

---

## 2. Live Candidate Model Benchmark on OpenRouter Connector (2026-11-28 UTC, `$0.00`)

Measured directly from inside `terragent` against the existing OpenRouter Sprites Connector gateway with prompt `"Reply with the single word READY."`:

| Candidate Model (`:free`) | HTTP / Status | Content Non-Empty? | Tokens | Latency (ms) | Decision |
|---|---|---|---:|---:|---|
| `nvidia/nemotron-3.5-super-vl:free` | `200 OK` (`"READY"`) | **Yes** (`5` chars) | `62` | **`703.5`** | **Selected Primary Default** |
| `particle-ai/particle-1:free` | `200 OK` (`"READY"`) | **Yes** (`5` chars) | `94` | **`306.2`** | **Fallback #1** |
| `recursive/flint-v1.0:free` | `200 OK` (`"READY"`) | **Yes** (`5` chars) | `40` | **`820.3`** | **Fallback #2** |
| `baidu/ernie-5.5-flash-preview:free` | `200 OK` (`"READY"`) | **Yes** (`5` chars) | `62` | `1893.8` | Reserve candidate |
| `google/gemma-4-26b-a4b-it:free` | `HTTP 429` (rate limit) | No | — | `321.8` | Excluded from defaults |
| `liquid/lfm-3-1.7b:free` | `HTTP 429` *(and prior empty `200`)* | No | — | `166.0` | **Retired** |

---

## 3. Hardened Inference Adapter (`services/agent/router.py`)

`_post_openai_compatible()` and `OpenRouterConnectorProvider` now enforce:
1. **Strict Payload Validation**:
   - Invalid/non-object JSON raises `ProviderError(code="malformed_response")`.
   - Missing/empty `choices` or missing `message` dict raises `ProviderError(code="missing_assistant_message")`.
   - Empty or whitespace-only `message.content` raises `ProviderError(code="empty_assistant_content")` — **HTTP `200` alone is never accepted**.
2. **Bounded Multi-Model Fallback & Cooldown**:
   - `ProviderConfig.from_env()` defaults to `OPENROUTER_MODEL=nvidia/nemotron-3.5-super-vl:free` and `OPENROUTER_FALLBACK_MODELS=particle-ai/particle-1:free,recursive/flint-v1.0:free`.
   - On failure (`empty_assistant_content`, `malformed_response`, `missing_assistant_message`, timeout, `429`, `5xx`), `OpenRouterConnectorProvider.complete()` records `unhealthy_cooldown_s=120.0`s for that model and advances to the next healthy fallback candidate within bounded attempts.
   - `ProviderResult` captures `input_tokens`, `output_tokens`, `tokens_used`, `fallback_used`, `fallback_reason`, and `attempted_models`.
   - `health_snapshot()` surfaces `active_model`, `fallback_models`, and `unhealthy_models` safely on `GET /api/providers/status` (no secrets).
3. **Ollama Cloud Remains Optional**: `OllamaCloudConnectorProvider` stays non-blocking and optional (`unavailable_billing` on `HTTP 402`, zero retries, zero credits purchased).

---

## 4. Verification Results

- **Mocked AI Failure Matrix (`tests/test_phase4_conversational_and_ai.py`)**: Verified HTTP `200` empty-content rejection, malformed JSON rejection, missing assistant message rejection, timeout recovery, cooldown skipping on consecutive calls, fallback model success, and controlled exception when all candidates fail (**PASS**).
- **Live OpenRouter Probe**: Real prompt verified non-empty `"READY"` responses on 4 `:free` models at `$0.00` upstream cost.
- **Note**: `/home/sprite/.terraagent_secrets.env` still retains the prior `OPENROUTER_MODEL` setting until approved deployment/config update.
