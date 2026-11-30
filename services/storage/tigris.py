"""Tigris S3-compatible object storage adapter (canonical endpoint https://t3.storage.dev)."""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from typing import Any

import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from services.storage.abstract import AbstractStore
from services.storage.local import LocalHMACStore

logger = logging.getLogger(__name__)


class TigrisConfigError(ValueError):
    """Raised when Tigris storage is selected without required bucket/credential env vars."""


class TigrisStore(AbstractStore):
    """S3-compatible storage backend targeting Fly.io Tigris."""

    backend_name = "tigris"
    supports_recurring = True

    @staticmethod
    def resolve_bucket(bucket: str | None = None) -> str:
        """Resolve bucket name from explicit argument, TIGRIS_BUCKET, or BUCKET_NAME."""
        return (bucket or os.getenv("TIGRIS_BUCKET") or os.getenv("BUCKET_NAME") or "").strip()

    @staticmethod
    def missing_env_vars(*, bucket: str | None = None) -> list[str]:
        """Return missing required Tigris environment variable names (never values)."""
        missing: list[str] = []
        if not TigrisStore.resolve_bucket(bucket):
            missing.append("TIGRIS_BUCKET (or BUCKET_NAME)")
        for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
            if not os.getenv(name, "").strip():
                missing.append(name)
        return missing

    @classmethod
    def validate_config(cls, *, bucket: str | None = None) -> None:
        missing = cls.missing_env_vars(bucket=bucket)
        if missing:
            raise TigrisConfigError(
                f"Tigris configuration incomplete; missing env vars: {', '.join(missing)}"
            )

    def __init__(
        self,
        bucket: str | None = None,
        endpoint_url: str | None = None,
        region_name: str | None = None,
        s3_client: Any = None,
    ) -> None:
        self.bucket = self.resolve_bucket(bucket)
        self.endpoint_url = (
            endpoint_url or os.getenv("AWS_ENDPOINT_URL_S3") or "https://t3.storage.dev"
        ).strip()
        self.region_name = (region_name or os.getenv("AWS_REGION") or "auto").strip()
        if s3_client is not None:
            self._s3 = s3_client
        else:
            self.validate_config(bucket=self.bucket or None)
            self._s3 = boto3.client(
                "s3",
                endpoint_url=self.endpoint_url,
                aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
                aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
                region_name=self.region_name,
                config=Config(signature_version="s3v4"),
            )

    def put(self, user_id: str, job_id: str, rel_path: str, data: bytes) -> str:
        key = self.build_key(user_id, job_id, rel_path)
        sha256_hex = hashlib.sha256(data).hexdigest()
        self._s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            Metadata={"sha256": sha256_hex},
        )
        return key

    def get(self, user_id: str, job_id: str, rel_path: str) -> bytes:
        key = self.build_key(user_id, job_id, rel_path)
        resp = self._s3.get_object(Bucket=self.bucket, Key=key)
        return resp["Body"].read()

    def sign(self, user_id: str, job_id: str, rel_path: str, ttl_s: int = 900) -> str:
        capped_ttl = max(1, min(ttl_s, 900))
        key = self.build_key(user_id, job_id, rel_path)
        return self._s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=capped_ttl,
        )

    def delete(self, user_id: str, job_id: str, rel_path: str) -> bool:
        key = self.build_key(user_id, job_id, rel_path)
        self._s3.delete_object(Bucket=self.bucket, Key=key)
        return True

    def exists(self, user_id: str, job_id: str, rel_path: str) -> bool:
        key = self.build_key(user_id, job_id, rel_path)
        try:
            self._s3.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError:
            return False

    def cleanup_job(self, user_id: str, job_id: str, rel_paths: list[str]) -> int:
        """Delete a set of job artifacts under user/job prefix."""
        deleted = 0
        for rel in rel_paths:
            if self.delete(user_id, job_id, rel):
                deleted += 1
        return deleted


def select_storage_backend(
    *,
    storage_root: str | Path = "runs",
    hmac_key: str | None = None,
) -> AbstractStore:
    """Select Tigris only when explicitly enabled and configured; otherwise LocalHMACStore."""
    backend_name = os.getenv("STORAGE_BACKEND", "local").lower().strip()
    if backend_name == "tigris" and not TigrisStore.missing_env_vars():
        try:
            return TigrisStore()
        except Exception as exc:
            logger.warning(
                "Tigris backend initialization failed (%s); falling back to LocalHMACStore",
                type(exc).__name__,
            )
    return LocalHMACStore(root_dir=storage_root, hmac_key=hmac_key)
