"""Report and provenance JSON builders per handoff §6 schemas."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class Report(BaseModel):
    """Handoff §6 JSON Report schema."""

    job_id: str
    status: str
    coverage: dict[str, Any] = Field(default_factory=dict)
    decisions: list[str] = Field(default_factory=list)
    errors: list[dict[str, Any]] = Field(default_factory=list)
    execution_path: str = "earthaccess_local"
    storage_backend: str = "local_hmac"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ProvenanceStep(BaseModel):
    tool: str
    version: str
    params: dict[str, Any] = Field(default_factory=dict)
    at: str


class Provenance(BaseModel):
    """Handoff §6 JSON Provenance schema."""

    inputs: dict[str, Any]
    steps: list[ProvenanceStep] = Field(default_factory=list)
    outputs: list[dict[str, Any]] = Field(default_factory=list)
    stac_prov_note: str = (
        "STAC/PROV-O full catalog emission deferred post-MVP per handoff §11; "
        "normative JSON provenance schema emitted."
    )


def build_report(
    *,
    job_id: str,
    status: str,
    coverage: dict[str, Any],
    decisions: list[str],
    errors: list[dict[str, Any]] | None = None,
    execution_path: str = "earthaccess_local",
    storage_backend: str = "local_hmac",
    out_path: Path | None = None,
) -> Report:
    report = Report(
        job_id=job_id,
        status=status,
        coverage=coverage,
        decisions=decisions,
        errors=errors or [],
        execution_path=execution_path,
        storage_backend=storage_backend,
    )
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return report


def build_provenance(
    *,
    manifest_ref: str,
    collection_id: str,
    granule_ids: list[str],
    steps: list[dict[str, Any]],
    outputs: list[dict[str, Any]],
    out_path: Path | None = None,
) -> Provenance:
    prov = Provenance(
        inputs={
            "manifest_ref": manifest_ref,
            "collection_id": collection_id,
            "granule_ids": granule_ids,
        },
        steps=[ProvenanceStep(**s) for s in steps],
        outputs=outputs,
    )
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(prov.model_dump(mode="json"), indent=2), encoding="utf-8")
    return prov
