"""Local Sprite filesystem fallback store with HMAC-SHA256 signed URLs (§3.11 degraded mode)."""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from pathlib import Path
from urllib.parse import quote

from services.storage.abstract import AbstractStore

MAX_TTL_S = 900


def compute_hmac_sig(hmac_key: str, job_id: str, rel_path: str, exp: int) -> str:
    """Compute HMAC-SHA256(key, job_id + '|' + path + '|' + exp) per handoff §6."""
    message = f"{job_id}|{rel_path}|{exp}".encode("utf-8")
    return hmac.new(hmac_key.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_hmac_sig(
    hmac_key: str,
    job_id: str,
    rel_path: str,
    exp: int,
    sig: str,
    *,
    now: int | None = None,
) -> bool:
    """Constant-time HMAC verification enforcing expiration and non-traversal."""
    if ".." in Path(rel_path).parts or rel_path.startswith("/"):
        return False
    current = now if now is not None else int(time.time())
    if exp < current or exp - current > MAX_TTL_S + 5:
        return False
    expected = compute_hmac_sig(hmac_key, job_id, rel_path, exp)
    return hmac.compare_digest(expected, sig)


class LocalHMACStore(AbstractStore):
    """Degraded local filesystem store: on-demand only (`supports_recurring = False`)."""

    backend_name = "local_hmac"
    supports_recurring = False

    def __init__(
        self,
        root_dir: str | Path = "runs",
        hmac_key: str | None = None,
        base_url: str = "",
    ) -> None:
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.hmac_key = (
            hmac_key or os.getenv("LOCAL_DL_HMAC_KEY") or "dev-ephemeral-hmac-key-change-in-prod"
        )
        self.base_url = base_url.rstrip("/")

    def _resolve_path(self, user_id: str, job_id: str, rel_path: str) -> Path:
        key = self.build_key(user_id, job_id, rel_path)
        target = (self.root_dir / key).resolve()
        base = self.root_dir.resolve()
        if base not in target.parents and target != base:
            raise ValueError("Path escapes storage root")
        return target

    def put(self, user_id: str, job_id: str, rel_path: str, data: bytes) -> str:
        target = self._resolve_path(user_id, job_id, rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return self.build_key(user_id, job_id, rel_path)

    def get(self, user_id: str, job_id: str, rel_path: str) -> bytes:
        target = self._resolve_path(user_id, job_id, rel_path)
        if not target.exists():
            raise FileNotFoundError(rel_path)
        return target.read_bytes()

    def sign(self, user_id: str, job_id: str, rel_path: str, ttl_s: int = 900) -> str:
        clean_rel = Path(rel_path).as_posix().lstrip("/")
        if ".." in Path(clean_rel).parts:
            raise ValueError("Path traversal rejected")
        capped_ttl = max(1, min(ttl_s, MAX_TTL_S))
        exp = int(time.time()) + capped_ttl
        sig = compute_hmac_sig(self.hmac_key, job_id, clean_rel, exp)
        encoded_path = quote(clean_rel, safe="/")
        return f"{self.base_url}/dl/{job_id}/{encoded_path}?exp={exp}&sig={sig}"

    def delete(self, user_id: str, job_id: str, rel_path: str) -> bool:
        target = self._resolve_path(user_id, job_id, rel_path)
        if target.exists():
            target.unlink()
            return True
        return False

    def exists(self, user_id: str, job_id: str, rel_path: str) -> bool:
        target = self._resolve_path(user_id, job_id, rel_path)
        return target.is_file()
