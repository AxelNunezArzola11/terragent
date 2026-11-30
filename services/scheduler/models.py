"""Pydantic models for external-trigger scheduling and run history."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum

from pydantic import BaseModel, Field


class ScheduleState(str, Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    PARKED = "parked"
    CANCELED = "canceled"


class Cadence(str, Enum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    CUSTOM = "custom"


class ScheduleDefinition(BaseModel):
    schedule_id: str | None = None
    name: str
    collection_id: str
    region_label: str
    bbox: list[float]
    cadence: Cadence = Cadence.DAILY
    cron: str = "0 6 * * *"
    timezone: str = "UTC"
    variables: list[str] = Field(default_factory=list)
    output_formats: list[str] = Field(default_factory=lambda: ["netcdf", "json"])
    confirmed: bool = False


class TriggerPayload(BaseModel):
    schedule_id: str
    run_key: str
    fired_at: datetime


class TriggerEvent(BaseModel):
    schedule_id: str
    run_key: str
    fired_at: datetime
    idempotency_key: str


class RunRecord(BaseModel):
    run_id: str
    schedule_id: str
    user_id: str
    run_key: str
    state: str
    attempt: int = 1
    deduped: bool = False
    missed_window: bool = False
    notice: str | None = None
    new_granules: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
