"""External HTTPS trigger verification with constant-time secret compare and idempotency."""

from __future__ import annotations

import hmac
import json
import os
import uuid
from typing import Mapping

from services.discovery.models import (
    ErrorAudience,
    ErrorNature,
    ErrorRetryability,
    TerraAgentError,
)
from services.scheduler.models import TriggerEvent, TriggerPayload


class TriggerAuthError(TerraAgentError):
    def __init__(self, message: str = "Invalid or missing X-Trigger-Secret") -> None:
        super().__init__(
            message,
            code="trigger_unauthorized",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
            audience=ErrorAudience.OPERATOR_ONLY,
        )


class TriggerValidationError(TerraAgentError):
    def __init__(self, message: str) -> None:
        super().__init__(
            message,
            code="trigger_invalid",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
            audience=ErrorAudience.OPERATOR_ONLY,
        )


def verify(
    headers: Mapping[str, str],
    body: bytes | str,
    *,
    expected_secret: str | None = None,
) -> TriggerEvent:
    """Verify X-Trigger-Secret (constant-time), X-Idempotency-Key (UUIDv4), and payload."""
    norm_headers = {k.lower(): v for k, v in headers.items()}
    secret = expected_secret or os.getenv("TRIGGER_SHARED_SECRET", "")
    provided_secret = norm_headers.get("x-trigger-secret", "")
    if not secret or not provided_secret or not hmac.compare_digest(secret, provided_secret):
        raise TriggerAuthError()

    idem_key = norm_headers.get("x-idempotency-key", "").strip()
    if not idem_key:
        raise TriggerValidationError("Missing required X-Idempotency-Key header")
    try:
        parsed_uuid = uuid.UUID(idem_key)
        if parsed_uuid.version != 4:
            raise ValueError("must be UUIDv4")
    except ValueError as exc:
        raise TriggerValidationError(f"X-Idempotency-Key must be a valid UUIDv4: {exc}") from exc

    try:
        raw_str = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body
        payload = TriggerPayload.model_validate(json.loads(raw_str))
    except Exception as exc:
        raise TriggerValidationError(f"Malformed trigger body: {exc}") from exc

    return TriggerEvent(
        schedule_id=payload.schedule_id,
        run_key=payload.run_key,
        fired_at=payload.fired_at,
        idempotency_key=idem_key,
    )
