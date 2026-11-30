"""Normative per-job JSON manifest writer, reader, and SHA-256 verification."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field


class Manifest(BaseModel):
    """Handoff §6 JSON Manifest schema."""

    job_id: str
    user_id: str
    collection_id: str
    granule_ids: list[str] = Field(default_factory=list)
    tool_versions: dict[str, str] = Field(default_factory=dict)
    parameters: dict[str, object] = Field(default_factory=dict)
    checksums: dict[str, str] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def compute_sha256(path: Path) -> str:
    """Stream-compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write_manifest(path: Path, manifest: Manifest) -> Path:
    """Persist manifest JSON to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
    return path


def read_manifest(path: Path) -> Manifest:
    """Load and validate manifest JSON from disk."""
    data = json.loads(path.read_text(encoding="utf-8"))
    return Manifest.model_validate(data)
