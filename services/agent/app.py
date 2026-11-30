"""FastAPI application for TerraAgent chat, plan-and-confirm, jobs, and downloads."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from services.agent.context import OptimisticLockError, StateStore
from services.agent.executor import JobExecutor
from services.agent.router import ProviderRouter
from services.agent.schemas import (
    BudgetConfig,
    ChatRequest,
    ChatResponse,
    ConfirmRequest,
    ConfirmResponse,
    EDLEnrollRequest,
    ExecutionPath,
    JobState,
    JobStatus,
    OwnerLoginRequest,
    PlanCard,
    PlanRequest,
    SchedulePatchRequest,
    SessionResponse,
)
from services.agent.tools import (
    AgentToolset,
    BudgetLimitExceeded,
    ConcurrencyLimitExceeded,
    run_chat_turn,
)
from services.discovery.models import TerraAgentError
from services.geo.normalize import InvalidTimeSpec
from services.scheduler.models import Cadence, ScheduleDefinition, ScheduleState
from services.scheduler.runner import ScheduleRunner, compute_next_run
from services.scheduler.trigger import (
    TriggerAuthError,
    TriggerValidationError,
)
from services.scheduler.trigger import (
    verify as verify_trigger,
)
from services.storage.abstract import StorageDegradedError
from services.storage.local import LocalHMACStore, verify_hmac_sig
from services.storage.tigris import select_storage_backend

SESSION_COOKIE_NAME = "terraagent_session"
DEFAULT_SESSION_TTL_S = 43200
PBKDF2_ITERATIONS = 260_000


def hash_owner_password(password: str, *, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Create a PBKDF2-HMAC-SHA256 password verifier suitable for secret storage."""
    if not password:
        raise ValueError("Password must not be empty")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    digest_b64 = base64.urlsafe_b64encode(digest).decode("ascii")
    return f"pbkdf2_sha256${iterations}${salt_b64}${digest_b64}"


def verify_owner_password(password: str, encoded: str) -> bool:
    """Verify owner password against encoded PBKDF2-HMAC-SHA256 hash in constant time."""
    if not password or not encoded:
        return False
    parts = encoded.strip().split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = base64.urlsafe_b64decode(parts[2].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[3].encode("ascii"))
    except (ValueError, TypeError):
        return False
    if iterations < 100_000 or not salt or not expected:
        return False
    computed = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    return hmac.compare_digest(computed, expected)


def _derive_session_signing_key(explicit_session_secret: str | None, hmac_key: str) -> str:
    """Use dedicated session signing secret when provided, or domain-separated key derivation."""
    cleaned = (explicit_session_secret or "").strip()
    if cleaned:
        return cleaned
    return hmac.new(
        hmac_key.encode("utf-8"),
        b"terraagent-session-signing-v1",
        hashlib.sha256,
    ).hexdigest()


def sign_session_token(
    user_id: str,
    secret: str,
    ttl_s: int = DEFAULT_SESSION_TTL_S,
    *,
    jti: str | None = None,
) -> str:
    """Create a short-lived HMAC-SHA256 session token bound to user_id and unique jti."""
    now = int(time.time())
    exp = now + max(1, ttl_s)
    claims = {
        "sub": user_id,
        "jti": jti or secrets.token_hex(16),
        "iat": now,
        "exp": exp,
    }
    payload_b64 = base64.urlsafe_b64encode(
        json.dumps(claims, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_session_token_claims(
    token: str, secret: str, *, now: int | None = None
) -> dict[str, Any] | None:
    """Verify HMAC-SHA256 session token and return claims dict {'sub','jti','exp'} or None."""
    if not token or "." not in token:
        return None
    payload_b64, sig = token.rsplit(".", 1)
    expected = hmac.new(
        secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return None
    try:
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        sub = str(claims.get("sub") or "").strip()
        jti = str(claims.get("jti") or "").strip()
        exp = int(claims.get("exp") or 0)
    except (ValueError, TypeError):
        return None
    current = now if now is not None else int(time.time())
    if not sub or exp < current:
        return None
    return {"sub": sub, "jti": jti, "exp": exp}


def verify_session_token(token: str, secret: str, *, now: int | None = None) -> str | None:
    """Verify HMAC-SHA256 signed session token and return authenticated subject or None."""
    claims = verify_session_token_claims(token, secret, now=now)
    return str(claims["sub"]) if claims else None


def create_app(
    *,
    db_path: str | Path | None = None,
    storage_root: str | Path = "runs",
    hmac_key: str | None = None,
    session_secret: str | None = None,
    owner_password_hash: str | None = None,
    owner_user_id: str | None = None,
    cookie_secure: bool | None = None,
    trigger_secret: str | None = None,
    web_dist_dir: str | Path | None = None,
    workflow_fn: Callable[..., dict[str, Any]] | None = None,
) -> FastAPI:
    secrets_file = os.getenv("TERRAAGENT_SECRETS_FILE", "/home/sprite/.terraagent_secrets.env")
    if secrets_file and Path(secrets_file).is_file():
        load_dotenv(secrets_file, override=False)

    app = FastAPI(title="TerraAgent API", version="0.1.0")
    raw_origins = os.getenv(
        "CORS_ALLOW_ORIGINS",
        "https://terragent-b6zq4.sprites.app,http://localhost:5173",
    )
    allowed_origins = [o.strip() for o in raw_origins.split(",") if o.strip() and o.strip() != "*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "X-Idempotency-Key",
            "X-Session-Token",
        ],
    )

    @app.middleware("http")
    async def security_headers_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.url.path.startswith("/api/") or request.url.path.startswith("/dl/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    resolved_hmac = (
        hmac_key or os.getenv("LOCAL_DL_HMAC_KEY") or "dev-ephemeral-hmac-key-change-in-prod"
    )
    resolved_session_secret = _derive_session_signing_key(
        session_secret or os.getenv("TERRAAGENT_SESSION_SECRET"),
        resolved_hmac,
    )
    resolved_owner_id = (
        owner_user_id or os.getenv("TERRAAGENT_OWNER_USER_ID") or "owner"
    ).strip() or "owner"
    resolved_owner_hash = (
        owner_password_hash or os.getenv("TERRAAGENT_OWNER_PASSWORD_HASH") or ""
    ).strip()
    resolved_owner_key = os.getenv("TERRAAGENT_OWNER_ACCESS_KEY", "").strip()
    session_ttl_s = max(60, int(os.getenv("TERRAAGENT_SESSION_TTL_S", str(DEFAULT_SESSION_TTL_S))))

    budget = BudgetConfig.from_env()
    store = StateStore(db_path=db_path, kek=resolved_hmac)
    storage = select_storage_backend(storage_root=storage_root, hmac_key=resolved_hmac)
    recovered_on_boot = store.recover_interrupted_tasks(object_store=storage)
    toolset = AgentToolset(store=store, budget=budget, runs_root=storage_root)
    provider_router = ProviderRouter.from_env(budget=budget)
    runner = ScheduleRunner(store=store)
    executor = JobExecutor(
        store=store,
        toolset=toolset,
        object_store=storage,
        workflow_fn=workflow_fn,
    )

    app.state.store = store
    app.state.budget = budget
    app.state.recovered_on_boot = recovered_on_boot
    app.state.toolset = toolset
    app.state.provider_router = provider_router
    app.state.storage = storage
    app.state.executor = executor
    app.state.hmac_key = resolved_hmac
    app.state.session_secret = resolved_session_secret
    app.state.owner_user_id = resolved_owner_id
    app.state.trigger_secret = trigger_secret

    _login_failures: dict[str, list[float]] = {}

    def _should_set_secure_cookie(request: Request) -> bool:
        if cookie_secure is not None:
            return cookie_secure
        env_flag = os.getenv("TERRAAGENT_COOKIE_SECURE", "").lower().strip()
        if env_flag == "true":
            return True
        if env_flag == "false":
            return False
        forwarded = request.headers.get("x-forwarded-proto", "").lower()
        return request.url.scheme == "https" or forwarded == "https"

    def _client_ip(request: Request) -> str:
        forwarded_for = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded_for:
            return forwarded_for
        return request.client.host if request.client else "unknown"

    def _extract_session_claims(
        request: Request,
        x_session_token: str | None = None,
    ) -> dict[str, Any] | None:
        raw_token = request.cookies.get(SESSION_COOKIE_NAME) or x_session_token
        if not raw_token:
            return None
        claims = verify_session_token_claims(raw_token, resolved_session_secret)
        if not claims:
            return None
        jti = str(claims.get("jti") or "")
        if jti and store.is_session_revoked(jti):
            return None
        return claims

    def get_user_id(
        request: Request,
        x_user_id: str | None = Header(default=None, alias="X-User-Id"),
        x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
    ) -> str:
        claims = _extract_session_claims(request, x_session_token)
        if not claims:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=(
                    "Authentication required: valid session cookie or signed token missing/expired"
                ),
            )
        sub = str(claims["sub"])
        if x_user_id and x_user_id.strip() and x_user_id.strip() != sub:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Authenticated session subject does not match X-User-Id",
            )
        return sub

    @app.get("/api/auth/config")
    async def auth_config_endpoint() -> dict[str, Any]:
        return {
            "owner_auth_configured": bool(resolved_owner_hash or resolved_owner_key),
            "auth_mode": "owner_cookie_hmac",
        }

    @app.get("/api/auth/session", response_model=SessionResponse)
    async def auth_session_endpoint(
        request: Request,
        x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
    ) -> SessionResponse:
        claims = _extract_session_claims(request, x_session_token)
        if not claims:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not authenticated",
            )
        return SessionResponse(
            authenticated=True,
            user_id=str(claims["sub"]),
            expires_at=int(claims["exp"]),
        )

    @app.post("/api/auth/login", response_model=SessionResponse)
    async def auth_login_endpoint(
        req: OwnerLoginRequest,
        request: Request,
        response: Response,
    ) -> SessionResponse:
        ip = _client_ip(request)
        now_mono = time.monotonic()
        recent_fails = [t for t in _login_failures.get(ip, []) if now_mono - t < 300.0]
        _login_failures[ip] = recent_fails
        if len(recent_fails) >= 10:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts; retry after cooldown.",
            )

        if not resolved_owner_hash and not resolved_owner_key:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Owner authentication is not configured on this server.",
            )

        verified = False
        if resolved_owner_hash:
            verified = verify_owner_password(req.password, resolved_owner_hash)
        elif resolved_owner_key:
            verified = hmac.compare_digest(
                req.password.encode("utf-8"), resolved_owner_key.encode("utf-8")
            )

        if not verified:
            recent_fails.append(now_mono)
            _login_failures[ip] = recent_fails
            store.record_audit(resolved_owner_id, "owner_login_failed", {"ip": ip})
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid owner credentials",
            )

        _login_failures.pop(ip, None)
        token = sign_session_token(resolved_owner_id, resolved_session_secret, ttl_s=session_ttl_s)
        claims = verify_session_token_claims(token, resolved_session_secret)
        assert claims is not None
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            secure=_should_set_secure_cookie(request),
            samesite="lax",
            path="/",
            max_age=session_ttl_s,
        )
        store.record_audit(resolved_owner_id, "owner_login_succeeded", {"ip": ip})
        return SessionResponse(
            authenticated=True,
            user_id=resolved_owner_id,
            expires_at=int(claims["exp"]),
        )

    @app.post("/api/auth/logout", response_model=SessionResponse)
    async def auth_logout_endpoint(
        request: Request,
        response: Response,
        x_session_token: str | None = Header(default=None, alias="X-Session-Token"),
    ) -> SessionResponse:
        claims = _extract_session_claims(request, x_session_token)
        if claims:
            jti = str(claims.get("jti") or "")
            exp = int(claims.get("exp") or (int(time.time()) + session_ttl_s))
            if jti:
                store.revoke_session(jti, exp)
            store.record_audit(str(claims["sub"]), "owner_logout", {})
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            path="/",
            httponly=True,
            samesite="lax",
            secure=_should_set_secure_cookie(request),
        )
        return SessionResponse(authenticated=False)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "storage_backend": app.state.storage.backend_name,
            "supports_recurring": app.state.storage.supports_recurring,
        }

    @app.get("/api/providers/status")
    async def providers_status() -> dict[str, Any]:
        router = app.state.provider_router
        return {
            "order": list(router.order),
            "providers": {name: prov.health_snapshot() for name, prov in router.providers.items()},
        }

    @app.get("/api/limits")
    async def get_limits() -> dict[str, Any]:
        return app.state.budget.model_dump()

    @app.get("/api/admin/metrics")
    async def admin_metrics_endpoint(
        x_admin_secret: str | None = Header(default=None, alias="X-Admin-Secret"),
    ) -> dict[str, Any]:
        expected = (
            os.getenv("ADMIN_METRICS_SECRET")
            or app.state.trigger_secret
            or os.getenv("TRIGGER_SHARED_SECRET")
            or ""
        ).strip()
        if (
            not expected
            or not x_admin_secret
            or not hmac.compare_digest(x_admin_secret.encode("utf-8"), expected.encode("utf-8"))
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized admin metrics request",
            )
        return {
            "summary": store.summarize_metrics(),
            "records": store.list_metrics(limit=100),
        }

    @app.post("/api/chat", response_model=ChatResponse)
    async def chat_endpoint(
        req: ChatRequest,
        user_id: str = Depends(get_user_id),
    ) -> ChatResponse:
        conv_id = req.conversation_id or f"conv-{uuid.uuid4().hex[:10]}"
        return await run_chat_turn(
            app.state.toolset,
            user_id=user_id,
            conversation_id=conv_id,
            message=req.message,
            timezone=req.timezone,
        )

    @app.post("/api/plan", response_model=PlanCard)
    async def propose_plan_endpoint(
        req: PlanRequest,
        user_id: str = Depends(get_user_id),
    ) -> PlanCard:
        try:
            return await app.state.toolset.propose_plan(user_id, req)
        except InvalidTimeSpec as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc
        except (ValueError, TerraAgentError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/confirm", response_model=ConfirmResponse)
    async def confirm_endpoint(
        req: ConfirmRequest,
        user_id: str = Depends(get_user_id),
        x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
    ) -> ConfirmResponse:
        plan = store.get_plan(user_id, req.plan_id)
        if not plan:
            raise HTTPException(status_code=404, detail=f"Unknown plan '{req.plan_id}'")

        idem_key = x_idempotency_key or req.idempotency_key or str(uuid.uuid4())
        if plan.get("confirmed") and not x_idempotency_key and not req.idempotency_key:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Plan '{req.plan_id}' was already confirmed "
                    f"(job {plan.get('confirmed_job_id')})"
                ),
            )

        try:
            task, deduped = toolset.submit_confirmed_job(user_id, req.plan_id, idem_key)
        except ConcurrencyLimitExceeded as exc:
            raise HTTPException(status_code=429, detail=exc.message) from exc
        except BudgetLimitExceeded as exc:
            raise HTTPException(status_code=422, detail=exc.message) from exc
        if plan.get("confirmed") and not deduped:
            raise HTTPException(status_code=409, detail="Plan already confirmed")

        if not deduped:
            executor.enqueue(user_id, task["job_id"], plan)

        return ConfirmResponse(
            job_id=task["job_id"],
            plan_id=req.plan_id,
            state=JobState(task["state"]),
            execution_path=ExecutionPath(plan["execution_path"]),
            deduped=deduped,
        )

    def _task_to_job_status(task: dict[str, Any]) -> JobStatus:
        sanitized_artifacts = [
            {
                "label": a.get("label"),
                "filename": a.get("filename"),
                "bytes": a.get("bytes"),
                "sha256": a.get("sha256"),
                "verified": a.get("verified", True),
            }
            for a in (task.get("artifacts") or [])
            if isinstance(a, dict)
        ]
        coverage = (task.get("definition") or {}).get("coverage") or {}
        workload = coverage.get("workload_plan") if isinstance(coverage, dict) else None
        strategy_hint = workload.get("strategy") if isinstance(workload, dict) else None
        batch_summary = store.get_job_batch_summary(
            task["user_id"], task["job_id"], strategy=strategy_hint
        )
        return JobStatus(
            job_id=task["job_id"],
            user_id=task["user_id"],
            plan_id=task["plan_id"],
            conversation_id=task.get("conversation_id"),
            state=JobState(task["state"]),
            execution_path=ExecutionPath(
                task["definition"].get("execution_path", ExecutionPath.EARTHACCESS_LOCAL.value)
            ),
            stage=task.get("stage", "accepted"),
            stage_events=task.get("stage_events") or [],
            progress_pct=task["progress_pct"],
            message=task["message"],
            result_urls=task["result_urls"],
            artifacts=sanitized_artifacts,
            scientific_summary=task.get("scientific_summary"),
            validation_status=task.get("validation_status", "unverified"),
            manifest_path=task["manifest_path"],
            report_path=task["report_path"],
            provenance_path=task["provenance_path"],
            batch_summary=batch_summary,
            errors=task["errors"],
            started_at=task.get("started_at"),
            completed_at=task.get("completed_at"),
            created_at=task["created_at"],
            updated_at=task["updated_at"],
        )

    @app.get("/api/jobs/{job_id}", response_model=JobStatus)
    async def get_job_status(job_id: str, user_id: str = Depends(get_user_id)) -> JobStatus:
        task = toolset.check_job_status(user_id, job_id)
        if not task:
            raise HTTPException(status_code=404, detail="Job not found")
        return _task_to_job_status(task)

    @app.get("/api/jobs/{job_id}/artifacts")
    async def list_job_artifacts(
        job_id: str, user_id: str = Depends(get_user_id)
    ) -> dict[str, Any]:
        task = toolset.check_job_status(user_id, job_id)
        if not task:
            raise HTTPException(status_code=404, detail="Job not found")
        return {
            "job_id": job_id,
            "state": task["state"],
            "validation_status": task.get("validation_status", "unverified"),
            "artifacts": [
                {
                    "label": a.get("label"),
                    "filename": a.get("filename"),
                    "bytes": a.get("bytes"),
                    "sha256": a.get("sha256"),
                    "verified": a.get("verified", True),
                }
                for a in (task.get("artifacts") or [])
                if isinstance(a, dict)
            ],
        }

    @app.get("/api/jobs/{job_id}/artifacts/{label}/download")
    async def get_artifact_download_link(
        job_id: str,
        label: str,
        user_id: str = Depends(get_user_id),
    ) -> dict[str, Any]:
        task = toolset.check_job_status(user_id, job_id)
        if not task:
            raise HTTPException(status_code=404, detail="Job not found")
        if task.get("validation_status") == "failed":
            raise HTTPException(
                status_code=409,
                detail="Artifacts withheld because scientific validation failed.",
            )
        match = next(
            (
                a
                for a in (task.get("artifacts") or [])
                if isinstance(a, dict) and a.get("label") == label
            ),
            None,
        )
        if not match or not match.get("rel_path"):
            raise HTTPException(status_code=404, detail=f"Artifact '{label}' not found")
        rel_path = str(match["rel_path"])
        if not app.state.storage.exists(user_id, job_id, rel_path):
            raise HTTPException(status_code=404, detail=f"Artifact '{label}' missing from storage")
        ttl_s = 300
        signed = app.state.storage.sign(user_id, job_id, rel_path, ttl_s=ttl_s)
        return {
            "job_id": job_id,
            "label": label,
            "filename": match.get("filename"),
            "bytes": match.get("bytes"),
            "sha256": match.get("sha256"),
            "download_url": signed,
            "expires_in_s": ttl_s,
        }

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel_job_endpoint(
        job_id: str, user_id: str = Depends(get_user_id)
    ) -> dict[str, str]:
        updated = toolset.cancel_job(user_id, job_id)
        if not updated:
            raise HTTPException(status_code=404, detail="Job not found")
        return {"status": updated["state"], "job_id": job_id}

    @app.post("/api/jobs/{job_id}/retry")
    async def retry_job_endpoint(
        job_id: str, user_id: str = Depends(get_user_id)
    ) -> dict[str, Any]:
        try:
            retried = store.retry_interrupted_task(
                user_id,
                job_id,
                max_concurrent_tasks=budget.max_concurrent_tasks,
                object_store=storage,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            if str(exc).startswith("concurrency_limit_exceeded"):
                raise HTTPException(
                    status_code=429,
                    detail=(
                        "Concurrent task limit reached; wait for active tasks to finish "
                        "or cancel one first."
                    ),
                ) from exc
            raise
        if not retried:
            raise HTTPException(status_code=404, detail="Job not found")
        if retried["state"] == JobState.QUEUED.value:
            executor.enqueue(user_id, job_id, retried.get("definition") or {})
        return {
            "job_id": retried["job_id"],
            "state": retried["state"],
            "message": retried["message"],
        }

    @app.get("/api/jobs", response_model=list[JobStatus])
    async def list_jobs_endpoint(user_id: str = Depends(get_user_id)) -> list[JobStatus]:
        return [_task_to_job_status(t) for t in store.list_tasks(user_id)]

    @app.get("/api/outputs")
    async def list_outputs_endpoint(user_id: str = Depends(get_user_id)) -> list[dict[str, Any]]:
        return toolset.list_outputs(user_id)

    @app.post("/api/schedules")
    async def create_schedule_endpoint(
        defn: ScheduleDefinition,
        user_id: str = Depends(get_user_id),
        allow_local_degraded: bool = Query(default=False),
    ) -> dict[str, Any]:
        if not defn.confirmed:
            raise HTTPException(
                status_code=409,
                detail="Schedules require explicit user confirmation (confirmed=true).",
            )
        if not app.state.storage.supports_recurring and not allow_local_degraded:
            raise HTTPException(
                status_code=409,
                detail=str(
                    StorageDegradedError(
                        "Recurring schedules are blocked while running on degraded local storage; "
                        "provision Tigris first."
                    )
                ),
            )
        sid = defn.schedule_id or f"sched-{uuid.uuid4().hex[:10]}"
        from datetime import UTC, datetime

        next_run = compute_next_run(defn.cadence, datetime.now(UTC), defn.timezone)
        created = store.create_schedule(
            sid,
            user_id,
            defn.model_dump(mode="json"),
            defn.timezone,
            next_run_at=next_run.isoformat(),
        )
        store.record_audit(
            user_id, "schedule_created", {"schedule_id": sid, "cadence": defn.cadence.value}
        )
        return created

    @app.get("/api/schedules")
    async def list_schedules_endpoint(user_id: str = Depends(get_user_id)) -> dict[str, Any]:
        return {
            "schedules": store.list_schedules(user_id),
            "runs": store.list_runs(user_id),
        }

    @app.post("/api/schedules/{schedule_id}/pause")
    async def pause_schedule_endpoint(
        schedule_id: str,
        user_id: str = Depends(get_user_id),
        expected_version: int = Query(..., ge=1),
    ) -> dict[str, Any]:
        try:
            updated = store.update_schedule(
                user_id,
                schedule_id,
                expected_version,
                state=ScheduleState.PAUSED.value,
            )
            store.record_audit(user_id, "schedule_paused", {"schedule_id": schedule_id})
            return updated
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Schedule not found") from exc
        except OptimisticLockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/schedules/{schedule_id}/resume")
    async def resume_schedule_endpoint(
        schedule_id: str,
        user_id: str = Depends(get_user_id),
        expected_version: int = Query(..., ge=1),
    ) -> dict[str, Any]:
        try:
            updated = store.update_schedule(
                user_id,
                schedule_id,
                expected_version,
                state=ScheduleState.ACTIVE.value,
            )
            store.record_audit(user_id, "schedule_resumed", {"schedule_id": schedule_id})
            return updated
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Schedule not found") from exc
        except OptimisticLockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.patch("/api/schedules/{schedule_id}")
    async def modify_schedule_endpoint(
        schedule_id: str,
        patch: SchedulePatchRequest,
        user_id: str = Depends(get_user_id),
    ) -> dict[str, Any]:
        current = store.get_schedule(user_id, schedule_id)
        if not current:
            raise HTTPException(status_code=404, detail="Schedule not found")
        defn = dict(current["definition"])
        if patch.cadence is not None:
            defn["cadence"] = Cadence(patch.cadence).value
        if patch.cron is not None:
            defn["cron"] = patch.cron
        if patch.timezone is not None:
            defn["timezone"] = patch.timezone
        if patch.output_formats is not None:
            defn["output_formats"] = patch.output_formats
        try:
            updated = store.update_schedule(
                user_id,
                schedule_id,
                patch.expected_version,
                definition=defn,
            )
            store.record_audit(user_id, "schedule_modified", {"schedule_id": schedule_id})
            return updated
        except OptimisticLockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/schedules/{schedule_id}/cancel")
    async def cancel_schedule_endpoint(
        schedule_id: str,
        user_id: str = Depends(get_user_id),
        expected_version: int = Query(..., ge=1),
    ) -> dict[str, Any]:
        try:
            return store.update_schedule(
                user_id,
                schedule_id,
                expected_version,
                state=ScheduleState.CANCELED.value,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Schedule not found") from exc
        except OptimisticLockError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/trigger")
    async def trigger_endpoint(request: Request) -> dict[str, Any]:
        body = await request.body()
        try:
            event = verify_trigger(
                request.headers,
                body,
                expected_secret=app.state.trigger_secret,
            )
        except TriggerAuthError as exc:
            raise HTTPException(status_code=401, detail=exc.message) from exc
        except TriggerValidationError as exc:
            raise HTTPException(status_code=400, detail=exc.message) from exc

        try:
            record = runner.execute(event)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="Unknown schedule_id") from exc

        return {
            "run_id": record.run_id,
            "schedule_id": event.schedule_id,
            "deduped": record.deduped,
            "state": record.state,
            "notice": record.notice,
        }

    @app.get("/dl/{job_id}/{rel_path:path}")
    async def download_signed(
        job_id: str,
        rel_path: str,
        exp: int = Query(...),
        sig: str = Query(...),
        user_id: str = Depends(get_user_id),
    ) -> FileResponse:
        if not verify_hmac_sig(app.state.hmac_key, job_id, rel_path, exp, sig):
            raise HTTPException(status_code=403, detail="Invalid or expired signed download URL")
        if not isinstance(app.state.storage, LocalHMACStore):
            raise HTTPException(
                status_code=400, detail="Local download endpoint inactive under Tigris"
            )
        target = app.state.storage._resolve_path(user_id, job_id, rel_path)
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Artifact not found")
        return FileResponse(path=target, filename=target.name)

    @app.post("/api/settings/edl")
    async def enroll_edl(
        req: EDLEnrollRequest,
        user_id: str = Depends(get_user_id),
    ) -> dict[str, str]:
        store.enroll_edl_credentials(user_id, req.username, req.password)
        return {"status": "enrolled", "username": req.username}

    @app.get("/api/settings/edl")
    async def get_edl_status(user_id: str = Depends(get_user_id)) -> dict[str, Any]:
        username = store.has_edl_credentials(user_id)
        return {"enrolled": username is not None, "username": username}

    @app.delete("/api/settings/edl")
    async def revoke_edl(user_id: str = Depends(get_user_id)) -> dict[str, bool]:
        revoked = store.revoke_edl_credentials(user_id)
        return {"revoked": revoked}

    dist_root = (
        Path(web_dist_dir)
        if web_dist_dir is not None
        else Path(__file__).resolve().parents[2] / "apps" / "web" / "dist"
    )
    assets_dir = dist_root / "assets"
    index_html = dist_root / "index.html"
    if assets_dir.is_dir() and index_html.is_file():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

        @app.get("/")
        async def serve_index() -> FileResponse:
            return FileResponse(path=index_html, media_type="text/html")

    return app


app = create_app()
