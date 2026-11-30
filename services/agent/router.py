"""AI provider abstraction routing via Fly.io Sprites Connectors (OpenRouter & Ollama Cloud)."""

from __future__ import annotations

import asyncio
import os
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from services.agent.schemas import BudgetConfig, ProviderResult
from services.discovery.models import (
    ErrorAudience,
    ErrorNature,
    ErrorRetryability,
    TerraAgentError,
)

SPRITES_GATEWAY_BASE = "https://api.sprites.dev/v1/gateway"


class ProviderError(TerraAgentError):
    """Structured error from an AI provider Connector."""


@dataclass(frozen=True)
class ProviderConfig:
    """Externalized provider configuration (no hardcoded API keys)."""

    openrouter_connector_id: str
    openrouter_model: str
    openrouter_fallback_models: tuple[str, ...]
    ollama_connector_id: str
    ollama_provider_slug: str
    ollama_model: str
    provider_order: tuple[str, ...]
    timeout_s: float = 30.0
    max_tokens_per_request: int = 2048

    @classmethod
    def from_env(cls) -> ProviderConfig:
        raw_order = os.getenv("AI_PROVIDER_ORDER", "openrouter,ollama_cloud")
        order = tuple(p.strip() for p in raw_order.split(",") if p.strip())
        raw_fallbacks = os.getenv(
            "OPENROUTER_FALLBACK_MODELS",
            "baidu/ernie-5.5-flash-preview:free",
        )
        fallbacks = tuple(m.strip() for m in raw_fallbacks.split(",") if m.strip())
        return cls(
            openrouter_connector_id=os.getenv("MODEL_CONNECTOR", "").strip(),
            openrouter_model=os.getenv("OPENROUTER_MODEL", "particle-ai/particle-1:free").strip(),
            openrouter_fallback_models=fallbacks,
            ollama_connector_id=os.getenv("OLLAMA_CONNECTOR", "").strip(),
            ollama_provider_slug=os.getenv("OLLAMA_PROVIDER_SLUG", "ollama").strip(),
            ollama_model=os.getenv("OLLAMA_MODEL", "gpt-oss:120b").strip(),
            provider_order=order or ("openrouter", "ollama_cloud"),
        )


class LLMProvider(ABC):
    """Abstract base class for Sprite-Connector-backed LLM providers."""

    name: str
    model: str
    connector_id: str
    inference_status: str = "configured_untested"
    discovery_ok: bool | None = None
    last_error_code: str | None = None
    last_error_detail: str | None = None

    def health_snapshot(self) -> dict[str, Any]:
        """Return non-secret provider health distinguishing discovery from inference."""
        return {
            "configured": bool(getattr(self, "connector_id", "")),
            "model": getattr(self, "model", ""),
            "discovery_ok": self.discovery_ok,
            "inference_status": self.inference_status,
            "last_error_code": self.last_error_code,
            "last_error_detail": self.last_error_detail,
        }

    @abstractmethod
    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> ProviderResult:
        """Execute a chat completion request."""

    @abstractmethod
    async def list_models(self) -> list[str]:
        """List available model identifiers from the Connector gateway."""


class OpenRouterConnectorProvider(LLMProvider):
    """Calls OpenRouter through the Sprites Connector gateway (no API key in Sprite)."""

    name = "openrouter"

    def __init__(
        self,
        connector_id: str,
        model: str = "particle-ai/particle-1:free",
        timeout_s: float = 30.0,
        gateway_base: str = SPRITES_GATEWAY_BASE,
        http_client: httpx.AsyncClient | None = None,
        fallback_models: tuple[str, ...] = (),
        unhealthy_cooldown_s: float = 120.0,
    ) -> None:
        self.connector_id = connector_id
        self.model = model
        self.active_model = model
        self.fallback_models = tuple(m for m in fallback_models if m and m != model)
        self.unhealthy_cooldown_s = unhealthy_cooldown_s
        self._unhealthy_until: dict[str, float] = {}
        self.timeout_s = timeout_s
        self.gateway_base = gateway_base.rstrip("/")
        self._http = http_client

    def health_snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        snap = super().health_snapshot()
        snap.update(
            {
                "active_model": self.active_model,
                "fallback_models": list(self.fallback_models),
                "unhealthy_models": sorted(
                    m for m, until in self._unhealthy_until.items() if until > now
                ),
            }
        )
        return snap

    def _candidate_models(self) -> list[str]:
        ordered = [self.model, *self.fallback_models]
        now = time.monotonic()
        healthy = [m for m in ordered if self._unhealthy_until.get(m, 0.0) <= now]
        return healthy or ordered

    async def list_models(self) -> list[str]:
        if not self.connector_id:
            return []
        url = f"{self.gateway_base}/openrouter/{self.connector_id}/v1/models"
        data = await _get_gateway_json(url, self.name, self.timeout_s, self._http)
        self.discovery_ok = True
        items = data.get("data") or []
        return [str(m.get("id")) for m in items if isinstance(m, dict) and m.get("id")]

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> ProviderResult:
        if not self.connector_id:
            self.inference_status = "unconfigured"
            self.last_error_code = "connector_unconfigured"
            raise ProviderError(
                "OpenRouter Connector ID (MODEL_CONNECTOR) is not configured",
                code="connector_unconfigured",
                nature=ErrorNature.TERMINAL,
                retryability=ErrorRetryability.NON_RETRYABLE,
                audience=ErrorAudience.OPERATOR_ONLY,
            )

        url = f"{self.gateway_base}/openrouter/{self.connector_id}/v1/chat/completions"
        attempted: list[str] = []
        model_errors: list[str] = []
        last_exc: ProviderError | None = None

        for candidate in self._candidate_models():
            attempted.append(candidate)
            payload = {
                "model": candidate,
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature,
            }
            try:
                res = await _post_openai_compatible(
                    url=url,
                    provider_name=self.name,
                    model=candidate,
                    payload=payload,
                    timeout_s=self.timeout_s,
                    http_client=self._http,
                )
                self._unhealthy_until.pop(candidate, None)
                self.active_model = candidate
                self.inference_status = "healthy"
                self.last_error_code = None
                self.last_error_detail = None
                res.attempted_models = attempted
                if candidate != self.model or len(attempted) > 1:
                    res.fallback_used = True
                    if model_errors:
                        res.fallback_reason = "; ".join(model_errors)
                return res
            except ProviderError as exc:
                last_exc = exc
                self._unhealthy_until[candidate] = time.monotonic() + self.unhealthy_cooldown_s
                model_errors.append(f"{candidate}: {exc.code}")
                if exc.code in ("connector_auth_denied", "upstream_billing_required"):
                    self._record_provider_error(exc)
                    raise

        assert last_exc is not None
        self._record_provider_error(last_exc)
        raise last_exc

    def _record_provider_error(self, exc: ProviderError) -> None:
        self.last_error_code = exc.code
        self.last_error_detail = exc.message
        if exc.code == "upstream_billing_required":
            self.inference_status = "unavailable_billing"
        else:
            self.inference_status = "degraded"


class OllamaCloudConnectorProvider(LLMProvider):
    """Calls Ollama Cloud through a Sprites Connector gateway (no API key in Sprite)."""

    name = "ollama_cloud"

    def __init__(
        self,
        connector_id: str,
        provider_slug: str = "ollama",
        model: str = "gpt-oss:120b",
        timeout_s: float = 30.0,
        gateway_base: str = SPRITES_GATEWAY_BASE,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.connector_id = connector_id
        self.provider_slug = provider_slug
        self.model = model
        self.timeout_s = timeout_s
        self.gateway_base = gateway_base.rstrip("/")
        self._http = http_client

    async def list_models(self) -> list[str]:
        if not self.connector_id:
            return []
        url = f"{self.gateway_base}/{self.provider_slug}/{self.connector_id}/api/tags"
        data = await _get_gateway_json(url, self.name, self.timeout_s, self._http)
        # Model discovery succeeding never marks chat inference healthy
        self.discovery_ok = True
        items = data.get("models") or []
        return [
            str(m.get("name") or m.get("model"))
            for m in items
            if isinstance(m, dict) and (m.get("name") or m.get("model"))
        ]

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 1024,
        temperature: float = 0.2,
    ) -> ProviderResult:
        if not self.connector_id:
            self.inference_status = "unconfigured"
            self.last_error_code = "connector_unconfigured"
            raise ProviderError(
                "Ollama Cloud Connector ID (OLLAMA_CONNECTOR) is not configured",
                code="connector_unconfigured",
                nature=ErrorNature.TERMINAL,
                retryability=ErrorRetryability.NON_RETRYABLE,
                audience=ErrorAudience.OPERATOR_ONLY,
            )

        url = f"{self.gateway_base}/{self.provider_slug}/{self.connector_id}/v1/chat/completions"
        payload = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        try:
            res = await _post_openai_compatible(
                url=url,
                provider_name=self.name,
                model=self.model,
                payload=payload,
                timeout_s=self.timeout_s,
                http_client=self._http,
            )
            self.inference_status = "healthy"
            self.last_error_code = None
            self.last_error_detail = None
            return res
        except ProviderError as exc:
            self.last_error_code = exc.code
            self.last_error_detail = exc.message
            if exc.code == "upstream_billing_required":
                self.inference_status = "unavailable_billing"
            else:
                self.inference_status = "degraded"
            raise


async def _get_gateway_json(
    url: str,
    provider_name: str,
    timeout_s: float,
    http_client: httpx.AsyncClient | None,
) -> dict[str, Any]:
    close_after = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout_s)
    try:
        resp = await client.get(url)
        if resp.status_code in (401, 403):
            raise ProviderError(
                f"{provider_name} Connector denied access (HTTP {resp.status_code}).",
                code="connector_auth_denied",
                nature=ErrorNature.TERMINAL,
                retryability=ErrorRetryability.NON_RETRYABLE,
                audience=ErrorAudience.OPERATOR_ONLY,
            )
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}
    except httpx.TimeoutException as exc:
        raise ProviderError(
            f"{provider_name} Connector timed out after {timeout_s}s",
            code="connector_timeout",
            nature=ErrorNature.TRANSIENT,
            retryability=ErrorRetryability.RETRYABLE,
        ) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(
            f"{provider_name} Connector HTTP error ({type(exc).__name__})",
            code="connector_http_error",
            nature=ErrorNature.TRANSIENT,
            retryability=ErrorRetryability.RETRYABLE,
        ) from exc
    finally:
        if close_after:
            await client.aclose()


async def _post_openai_compatible(
    *,
    url: str,
    provider_name: str,
    model: str,
    payload: dict[str, Any],
    timeout_s: float,
    http_client: httpx.AsyncClient | None,
) -> ProviderResult:
    t0 = time.monotonic()
    close_after = http_client is None
    client = http_client or httpx.AsyncClient(timeout=timeout_s)
    try:
        # Sprites Connector gateway authenticates using Sprite identity — NO Authorization header.
        resp = await client.post(
            url,
            headers={"Content-Type": "application/json"},
            json=payload,
        )
        latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if resp.status_code in (401, 403):
            raise ProviderError(
                f"{provider_name} Connector denied access (HTTP {resp.status_code}). "
                "Verify Sprite Connector policy and gateway availability.",
                code="connector_auth_denied",
                nature=ErrorNature.TERMINAL,
                retryability=ErrorRetryability.NON_RETRYABLE,
                audience=ErrorAudience.OPERATOR_ONLY,
            )
        if resp.status_code == 402:
            raise ProviderError(
                f"{provider_name} upstream billing/credits required (HTTP 402).",
                code="upstream_billing_required",
                nature=ErrorNature.TERMINAL,
                retryability=ErrorRetryability.NON_RETRYABLE,
                audience=ErrorAudience.OPERATOR_ONLY,
            )
        if resp.status_code >= 500 or resp.status_code == 429:
            raise ProviderError(
                f"{provider_name} Connector transient failure (HTTP {resp.status_code})",
                code="connector_transient_error",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(
                f"{provider_name} returned malformed JSON response",
                code="malformed_response",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            ) from exc
        if not isinstance(data, dict):
            raise ProviderError(
                f"{provider_name} returned non-object JSON payload",
                code="malformed_response",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            )
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ProviderError(
                f"{provider_name} response missing assistant choice message",
                code="missing_assistant_message",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            )
        msg = choices[0].get("message")
        if not isinstance(msg, dict):
            raise ProviderError(
                f"{provider_name} choice missing assistant message object",
                code="missing_assistant_message",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            )
        content = str(msg.get("content") or "")
        if not content.strip():
            raise ProviderError(
                f"{provider_name} returned HTTP {resp.status_code} with empty assistant content",
                code="empty_assistant_content",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            )
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        in_toks = usage.get("prompt_tokens")
        out_toks = usage.get("completion_tokens")
        tokens = int(usage.get("total_tokens") or 0)
        return ProviderResult(
            provider=provider_name,
            model=str(data.get("model") or model),
            content=content,
            fallback_used=False,
            input_tokens=int(in_toks) if in_toks is not None else None,
            output_tokens=int(out_toks) if out_toks is not None else None,
            tokens_used=tokens,
            estimated_cost_usd=0.0,
            latency_ms=latency_ms,
        )
    except httpx.TimeoutException as exc:
        raise ProviderError(
            f"{provider_name} Connector timed out after {timeout_s}s",
            code="connector_timeout",
            nature=ErrorNature.TRANSIENT,
            retryability=ErrorRetryability.RETRYABLE,
        ) from exc
    except httpx.HTTPError as exc:
        raise ProviderError(
            f"{provider_name} Connector HTTP error ({type(exc).__name__})",
            code="connector_http_error",
            nature=ErrorNature.TRANSIENT,
            retryability=ErrorRetryability.RETRYABLE,
        ) from exc
    finally:
        if close_after:
            await client.aclose()


class ProviderRouter:
    """Explicitly ordered multi-provider router with budget caps and transparent fallback."""

    def __init__(
        self,
        providers: dict[str, LLMProvider],
        order: tuple[str, ...] = ("openrouter", "ollama_cloud"),
        budget: BudgetConfig | None = None,
        sleep_fn: Callable[[float], Any] | None = None,
    ) -> None:
        self.providers = providers
        self.order = order
        self.budget = budget or BudgetConfig.from_env()
        self._sleep_fn = sleep_fn or asyncio.sleep
        self.total_tokens = 0
        self.total_spend_usd = 0.0
        self.tool_calls = 0
        self.iterations = 0

    @classmethod
    def from_env(
        cls,
        http_client: httpx.AsyncClient | None = None,
        budget: BudgetConfig | None = None,
    ) -> ProviderRouter:
        cfg = ProviderConfig.from_env()
        eff_budget = budget or BudgetConfig.from_env()
        timeout_s = eff_budget.provider_timeout_s or cfg.timeout_s
        providers: dict[str, LLMProvider] = {
            "openrouter": OpenRouterConnectorProvider(
                connector_id=cfg.openrouter_connector_id,
                model=cfg.openrouter_model,
                fallback_models=cfg.openrouter_fallback_models,
                timeout_s=timeout_s,
                http_client=http_client,
            ),
            "ollama_cloud": OllamaCloudConnectorProvider(
                connector_id=cfg.ollama_connector_id,
                provider_slug=cfg.ollama_provider_slug,
                model=cfg.ollama_model,
                timeout_s=timeout_s,
                http_client=http_client,
            ),
        }
        return cls(providers=providers, order=cfg.provider_order, budget=eff_budget)

    def check_tool_budget(self, *, iterations: int = 0, calls: int = 0) -> None:
        """Enforce §3.6 tool-router iteration/call guards (25 iterations / 60 tool calls)."""
        self.iterations += iterations
        self.tool_calls += calls
        if (
            self.iterations > self.budget.max_iterations
            or self.tool_calls > self.budget.max_tool_calls
        ):
            raise ProviderError(
                f"Task guard exceeded (iterations={self.iterations}/{self.budget.max_iterations}, "
                f"tool_calls={self.tool_calls}/{self.budget.max_tool_calls}). "
                "Pausing for confirmation.",
                code="tool_guard_exceeded",
                nature=ErrorNature.TERMINAL,
                retryability=ErrorRetryability.NON_RETRYABLE,
                audience=ErrorAudience.USER_ACTIONABLE,
            )

    async def complete(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int = 1024,
        allow_fallback: bool = True,
    ) -> ProviderResult:
        if (
            self.total_tokens >= self.budget.max_tokens
            or self.total_spend_usd >= self.budget.max_spend_usd
        ):
            raise ProviderError(
                "Task LLM budget cap reached",
                code="budget_cap_reached",
                nature=ErrorNature.TERMINAL,
                retryability=ErrorRetryability.NON_RETRYABLE,
                audience=ErrorAudience.USER_ACTIONABLE,
            )

        errors: list[str] = []
        max_attempts = max(1, 1 + self.budget.provider_max_retries)
        for idx, name in enumerate(self.order):
            provider = self.providers.get(name)
            if not provider:
                continue
            for attempt in range(max_attempts):
                try:
                    res = await provider.complete(messages, max_tokens=max_tokens)
                    self.total_tokens += res.tokens_used
                    self.total_spend_usd += res.estimated_cost_usd
                    if idx > 0:
                        res.fallback_used = True
                        res.fallback_reason = "; ".join(errors)
                    return res
                except ProviderError as exc:
                    is_retryable = exc.retryability == ErrorRetryability.RETRYABLE
                    if is_retryable and attempt + 1 < max_attempts:
                        delay = 0.25 * (2**attempt)
                        maybe_coro = self._sleep_fn(delay)
                        if asyncio.iscoroutine(maybe_coro):
                            await maybe_coro
                        continue
                    errors.append(f"{name}: {exc.message}")
                    if not allow_fallback:
                        raise
                    break

        raise ProviderError(
            "All configured AI provider Connectors failed or are unconfigured: "
            + " | ".join(errors),
            code="all_providers_failed",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
            audience=ErrorAudience.OPERATOR_ONLY,
        )
