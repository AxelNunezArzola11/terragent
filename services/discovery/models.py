"""Typed Pydantic models and §3.6 error taxonomy for NASA Earthdata discovery."""

from __future__ import annotations

import math
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, model_validator


class ErrorNature(str, Enum):
    TRANSIENT = "transient"
    TERMINAL = "terminal"


class ErrorRetryability(str, Enum):
    RETRYABLE = "retryable"
    NON_RETRYABLE = "non_retryable"


class ErrorAudience(str, Enum):
    USER_ACTIONABLE = "user_actionable"
    OPERATOR_ONLY = "operator_only"


class TerraAgentError(Exception):
    """Base structured error matching Architecture Proposal §3.6 taxonomy."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "terra_error",
        nature: ErrorNature = ErrorNature.TERMINAL,
        retryability: ErrorRetryability = ErrorRetryability.NON_RETRYABLE,
        audience: ErrorAudience = ErrorAudience.USER_ACTIONABLE,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.nature = nature
        self.retryability = retryability
        self.audience = audience
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "nature": self.nature.value,
            "retryability": self.retryability.value,
            "audience": self.audience.value,
            "details": self.details,
        }


class DiscoveryError(TerraAgentError):
    """Error raised during MCP or CMR discovery."""


class BBox(BaseModel):
    """WGS84 bounding box [west, south, east, north]."""

    west: float = Field(..., ge=-180.0, le=180.0)
    south: float = Field(..., ge=-90.0, le=90.0)
    east: float = Field(..., ge=-180.0, le=180.0)
    north: float = Field(..., ge=-90.0, le=90.0)

    @model_validator(mode="after")
    def _validate_bounds(self) -> BBox:
        coords = (self.west, self.south, self.east, self.north)
        if not all(math.isfinite(c) for c in coords):
            raise ValueError("Bounding box coordinates must be finite numbers.")
        if self.west >= self.east:
            raise ValueError(
                f"Bounding box invalid: west ({self.west}) must be < east ({self.east})."
            )
        if self.south >= self.north:
            raise ValueError(
                f"Bounding box invalid: south ({self.south}) must be < north ({self.north})."
            )
        return self

    def as_cmr_string(self) -> str:
        """Return CMR bounding_box string: west,south,east,north."""
        return f"{self.west},{self.south},{self.east},{self.north}"

    def as_wkt_polygon(self) -> str:
        """Return WKT POLYGON in counter-clockwise exterior ring order."""
        return (
            f"POLYGON(({self.west} {self.south}, {self.east} {self.south}, "
            f"{self.east} {self.north}, {self.west} {self.north}, "
            f"{self.west} {self.south}))"
        )


class Collection(BaseModel):
    """NASA CMR collection metadata summary."""

    concept_id: str
    short_name: str = ""
    title: str
    summary: str = ""
    version_id: str = ""
    provider: str = ""
    time_start: str | None = None
    time_end: str | None = None
    spatial_resolution: str | None = None
    temporal_resolution: str | None = None
    formats: list[str] = Field(default_factory=list)
    has_granules: bool = True
    cloud_hosted: bool = False
    access_constraints: str = "Earthdata Login required for data download"
    source: str = "mcp"
    raw_metadata: dict[str, Any] = Field(default_factory=dict)


class Granule(BaseModel):
    """Verified NASA CMR granule metadata summary."""

    concept_id: str
    collection_concept_id: str
    title: str
    time_start: datetime | None = None
    time_end: datetime | None = None
    size_mb: float | None = None
    bbox: list[float] | None = None
    data_urls: list[str] = Field(default_factory=list)
    checksum: str | None = None
    source: str = "cmr"


class GranuleVerification(BaseModel):
    """Result of verifying granules for a collection over an extent."""

    collection_concept_id: str
    verified_count: int
    total_hits: int
    truncated: bool = False
    estimated_total_mb: float | None = None
    granules: list[Granule] = Field(default_factory=list)
    confidence: str = "exact"
    notes: list[str] = Field(default_factory=list)


class Variable(BaseModel):
    """UMM-Var variable metadata."""

    concept_id: str = ""
    name: str
    long_name: str = ""
    units: str = ""
    scale_factor: float | None = None
    add_offset: float | None = None
    fill_value: float | str | None = None
    data_type: str = ""


class ServiceInfo(BaseModel):
    """CMR associated service metadata."""

    concept_id: str = ""
    name: str
    type: str = ""
    url: str = ""
    description: str = ""


class ToolInfo(BaseModel):
    """CMR associated tool metadata."""

    concept_id: str = ""
    name: str
    type: str = ""
    url: str = ""
    description: str = ""


class CitationInfo(BaseModel):
    """Collection citation metadata."""

    concept_id: str = ""
    citation_text: str = ""
    doi: str = ""


class MCPToolDefinition(BaseModel):
    """Tool metadata reported by MCP tools/list."""

    name: str
    description: str = ""
    inputSchema: dict[str, Any] = Field(default_factory=dict)
