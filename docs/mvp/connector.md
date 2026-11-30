# OB-7 — Sprites Connector & AI Provider Verification

Date: 2026-11-27 UTC
Verdict: **PASS for OpenRouter & Gateway Architecture; Ollama Cloud Discovery PASS / Upstream Chat HTTP 402 (Quota/Credits Needed)**

## 1. Org-Level Connectors Discovered (`GET /v1/oauth/connections`)

| Provider | Connector ID | Auth Type | Policy Applied (`terragent`) | Runtime Role |
|---|---|---|---|---|
| **OpenRouter** | `pBjvOr7sRwmemYB20y7Acg` | `api_key` | `{"name_prefix": "terragent"}` | Primary LLM provider (`services/agent/router.py`) |
| **Ollama Cloud** | `HSngqlh3O2GisrCBouSNxg` | `api_key` | `{"name_prefix": "terragent"}` | Secondary/fallback provider |
| **Meta (`muse-spark-1.3`)** | `5fbCSW8eiX4Zd9mwVx-2DQ` | `api_key` | `{}` (deny-by-default retained) | Verified as Meta Model API ("Muse Spark models via the Meta Model API"); excluded from runtime routing unless explicitly enabled |

*(Note: `~/.local/bin/muse` on the local host is the local AI agent launcher/runtime, distinct from Fly.io's `meta` `muse-spark-1.3` Connector.)*

## 2. Live Gateway Verification Inside `terragent`

- `GET https://api.sprites.dev/v1/gateway/list` inside `terragent`: returned `openrouter` (`pBjvOr7sRwmemYB20y7Acg`) and `ollama` (`HSngqlh3O2GisrCBouSNxg`) in `connections` with zero tokens exposed.
- **OpenRouter Live Model List**: `GET .../openrouter/pBjvOr7sRwmemYB20y7Acg/v1/models` → **HTTP 200** (441 models, 10 `:free` models).
- **OpenRouter Live Chat**:
  - `liquid/lfm-3-1.7b:free` (`max_tokens=256`): **HTTP 200**, reply `'OK'`, `cost: 0`, 64 tokens.
  - `nvidia/nemotron-3.5-lightning:free` via `ProviderRouter`: **HTTP 200**, reply `'OK'`, `fallback_used: False`, 123 tokens, `$0.00`.
- **Ollama Cloud Live Model List**: `GET .../ollama/HSngqlh3O2GisrCBouSNxg/api/tags` → **HTTP 200** (25 models including `gpt-oss:120b`, `gpt-oss:20b`, `gemma4:31b`, `deepseek-v4.1-flash`, `kimi-k3`).
- **Ollama Cloud Live Chat**: `POST .../ollama/HSngqlh3O2GisrCBouSNxg/v1/chat/completions` (`gpt-oss:120b`) → **HTTP 402** (`Add usage credits or subscribe and save up to 66%: https://ollama.com/plans`). Gateway routing and auth succeeded; upstream Ollama Cloud account requires credits/plan for inference.
- **Provider Health State Enforcement (`services/agent/router.py`, `GET /api/providers/status`)**: `HTTP 402` is classified as `upstream_billing_required` (`TERMINAL`, `NON_RETRYABLE`, zero extra retries) and sets `inference_status="unavailable_billing"` even when `discovery_ok=True` (`GET /api/tags` returned `200`). OpenRouter remains the primary healthy provider.
