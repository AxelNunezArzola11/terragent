"""Unified storage abstraction for Tigris S3 and Local HMAC fallback."""

from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from pathlib import Path


class StorageDegradedError(Exception):
    """Raised when an operation is disallowed under degraded local storage."""


class AbstractStore(ABC):
    """Unified object storage contract (§3.11 / handoff §6)."""

    backend_name: str
    supports_recurring: bool

    @abstractmethod
    def put(self, user_id: str, job_id: str, rel_path: str, data: bytes) -> str:
        """Store object bytes under user/job namespace and return object key."""

    @abstractmethod
    def get(self, user_id: str, job_id: str, rel_path: str) -> bytes:
        """Retrieve object bytes."""

    @abstractmethod
    def sign(self, user_id: str, job_id: str, rel_path: str, ttl_s: int = 900) -> str:
        """Return a time-limited signed URL (max 900s / 15 min)."""

    @abstractmethod
    def delete(self, user_id: str, job_id: str, rel_path: str) -> bool:
        """Delete an object."""

    @abstractmethod
    def exists(self, user_id: str, job_id: str, rel_path: str) -> bool:
        """Check whether an object exists."""

    def verify_checksum(
        self, user_id: str, job_id: str, rel_path: str, expected_sha256: str
    ) -> bool:
        """Verify stored object integrity via SHA-256."""
        data = self.get(user_id, job_id, rel_path)
        actual = hashlib.sha256(data).hexdigest()
        return actual.lower() == expected_sha256.lower()

    @staticmethod
    def build_key(user_id: str, job_id: str, rel_path: str) -> str:
        for segment in (user_id, job_id):
            if (
                not segment
                or segment == "."
                or "/" in segment
                or "\\" in segment
                or ".." in segment
            ):
                raise ValueError("Invalid user_id or job_id")
        clean_rel = Path(rel_path).as_posix().lstrip("/")
        if ".." in Path(clean_rel).parts:
            raise ValueError("Path traversal rejected")
        return f"{user_id}/{job_id}/{clean_rel}"
