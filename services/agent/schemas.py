"""Normative Pydantic contracts for TerraAgent orchestrator API and state."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from services.discovery.models import BBox, Collection, GranuleVerification


class JobState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    VALIDATING = "validating"
    UPLOADING = "uploading"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"


class ExecutionPath(str, Enum):
    HARMONY_SERVER = "harmony_server"
    EARTHACCESS_LOCAL = "earthaccess_local"


class PlanRequest(BaseModel):
    """Request to discover collections, verify granules, and propose a plan."""

    conversation_id: str | None = None
    place_name: str | None = None
    bbox: BBox | None = None
    geojson: dict[str, Any] | None = None
    start_date: str | None = None
    end_date: str | None = None
    month: str | None = None
    timezone: str = "UTC"
    scientific_intent: str = ""
    output_formats: list[str] = Field(default_factory=lambda: ["netcdf", "json"])
    preserve_originals: bool = True
    collection_id: str | None = None


class PlanEstimates(BaseModel):
    files: int
    estimated_mb: float | None = None
    estimated_wall_min: float = 2.0
    estimated_cost_usd: float = 0.0


class PlanCard(BaseModel):
    """Normative Plan-and-Confirm card presented before any download, transform, or schedule."""

    plan_id: str
    conversation_id: str
    user_id: str
    region_label: str
    bbox: BBox
    time_start: str
    time_end: str
    collections: list[Collection]
    selected_collection_id: str
    granule_counts: dict[str, int]
    granule_verifications: dict[str, GranuleVerification] = Field(default_factory=dict)
    confidence: str
    coverage: dict[str, Any]
    resolution: dict[str, Any]
    estimates: PlanEstimates
    method: str
    limitations: list[str] = Field(default_factory=list)
    execution_path: ExecutionPath
    output_formats: list[str] = Field(default_factory=lambda: ["netcdf", "json"])
    confirmed: bool = False
    confirmed_job_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ConfirmRequest(BaseModel):
    plan_id: str
    idempotency_key: str | None = None


class ConfirmResponse(BaseModel):
    job_id: str
    plan_id: str
    state: JobState
    execution_path: ExecutionPath
    deduped: bool = False


class JobStatus(BaseModel):
    job_id: str
    user_id: str
    plan_id: str | None = None
    conversation_id: str | None = None
    state: JobState
    execution_path: ExecutionPath = ExecutionPath.EARTHACCESS_LOCAL
    stage: str = "accepted"
    stage_events: list[dict[str, Any]] = Field(default_factory=list)
    progress_pct: int = Field(default=0, ge=0, le=100)
    message: str = ""
    result_urls: list[str] = Field(default_factory=list)
    artifacts: list[dict[str, Any]] = Field(default_factory=list)
    scientific_summary: dict[str, Any] | None = None
    validation_status: str = "unverified"
    manifest_path: str | None = None
    report_path: str | None = None
    provenance_path: str | None = None
    batch_summary: dict[str, Any] | None = None
    errors: list[dict[str, Any]] = Field(default_factory=list)
    started_at: str | None = None
    completed_at: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: str | None = None
    timezone: str = "UTC"


class ProviderResult(BaseModel):
    """Explicit LLM inference telemetry; never hides fallback or model identity."""

    provider: str
    model: str
    content: str
    fallback_used: bool = False
    fallback_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    tokens_used: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0
    attempted_models: list[str] = Field(default_factory=list)


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    slots: dict[str, Any] = Field(default_factory=dict)
    missing_slots: list[str] = Field(default_factory=list)
    candidates: list[Collection] = Field(default_factory=list)
    plan_card: PlanCard | None = None
    provider_meta: ProviderResult | None = None
    tool_activity: list[str] = Field(default_factory=list)


class BudgetConfig(BaseModel):
    wall_min: int = 30
    ram_gb: float = 2.0
    scratch_gb: float = 10.0
    output_gb: float = 5.0
    max_tokens: int = 500_000
    max_spend_usd: float = 5.0
    max_iterations: int = 25
    max_tool_calls: int = 60
    max_files_per_task: int = 20
    max_download_mb: float = 100.0
    max_batch_download_mb: float | None = None
    max_total_download_mb: float = 1000.0
    max_batches: int = 60
    max_concurrent_batches: int = 1
    max_batch_wall_min: int = 10
    max_aggregate_storage_mb: float = 1024.0
    max_retries_per_batch: int = 2
    max_analysis_years: int = 5
    max_concurrent_tasks: int = 2
    provider_timeout_s: float = 30.0
    provider_max_retries: int = 2

    @property
    def effective_batch_download_mb(self) -> float:
        """Per-batch download cap (preserves max_download_mb compatibility)."""
        if self.max_batch_download_mb is not None:
            return float(self.max_batch_download_mb)
        return float(self.max_download_mb)

    @classmethod
    def from_env(cls) -> BudgetConfig:
        import os

        max_dl = float(os.getenv("JOB_MAX_DOWNLOAD_MB", "100.0"))
        raw_batch_dl = os.getenv("JOB_MAX_BATCH_DOWNLOAD_MB", "").strip()
        return cls(
            wall_min=int(os.getenv("JOB_BUDGET_WALL_MIN", "30")),
            ram_gb=float(os.getenv("JOB_BUDGET_RAM_GB", "2.0")),
            scratch_gb=float(os.getenv("JOB_BUDGET_SCRATCH_GB", "10.0")),
            output_gb=float(os.getenv("JOB_BUDGET_OUTPUT_GB", "5.0")),
            max_tokens=int(os.getenv("JOB_BUDGET_TOKENS", "500000")),
            max_spend_usd=float(os.getenv("JOB_BUDGET_SPEND_USD", "5.0")),
            max_iterations=int(os.getenv("JOB_MAX_ITERATIONS", "25")),
            max_tool_calls=int(os.getenv("JOB_MAX_TOOL_CALLS", "60")),
            max_files_per_task=int(os.getenv("JOB_MAX_FILES", "20")),
            max_download_mb=max_dl,
            max_batch_download_mb=float(raw_batch_dl) if raw_batch_dl else max_dl,
            max_total_download_mb=float(os.getenv("JOB_MAX_TOTAL_DOWNLOAD_MB", "1000.0")),
            max_batches=int(os.getenv("JOB_MAX_BATCHES", "60")),
            max_concurrent_batches=int(os.getenv("JOB_MAX_CONCURRENT_BATCHES", "1")),
            max_batch_wall_min=int(os.getenv("JOB_MAX_BATCH_WALL_MIN", "10")),
            max_aggregate_storage_mb=float(os.getenv("JOB_MAX_AGGREGATE_STORAGE_MB", "1024.0")),
            max_retries_per_batch=int(
                os.getenv("JOB_MAX_RETRIES_PER_BATCH") or os.getenv("JOB_MAX_BATCH_RETRIES") or "2"
            ),
            max_analysis_years=int(os.getenv("JOB_MAX_ANALYSIS_YEARS", "5")),
            max_concurrent_tasks=int(os.getenv("JOB_MAX_CONCURRENT_TASKS", "2")),
            provider_timeout_s=float(os.getenv("PROVIDER_TIMEOUT_S", "30.0")),
            provider_max_retries=int(os.getenv("PROVIDER_MAX_RETRIES", "2")),
        )


class SchedulePatchRequest(BaseModel):
    expected_version: int = Field(..., ge=1)
    cadence: str | None = None
    cron: str | None = None
    timezone: str | None = None
    output_formats: list[str] | None = None


class EDLEnrollRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)


class AuditEvent(BaseModel):
    id: str
    user_id: str
    event_type: str
    payload: dict[str, Any]
    created_at: datetime


class OwnerLoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class SessionResponse(BaseModel):
    authenticated: bool
    user_id: str | None = None
    expires_at: int | None = None
