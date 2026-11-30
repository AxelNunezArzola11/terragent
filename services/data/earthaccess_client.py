"""Authenticated NASA earthaccess client with backoff, checksums, resume, and subset guards."""

from __future__ import annotations

import hashlib
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import earthaccess
import httpx
import requests

from services.discovery.models import (
    ErrorAudience,
    ErrorNature,
    ErrorRetryability,
    Granule,
    TerraAgentError,
)


class ChecksumMismatch(TerraAgentError):
    """Raised when a downloaded file fails SHA-256 verification."""

    def __init__(self, path: Path, expected: str, actual: str) -> None:
        super().__init__(
            f"Checksum mismatch for {path.name}: expected {expected}, got {actual}",
            code="checksum_mismatch",
            nature=ErrorNature.TRANSIENT,
            retryability=ErrorRetryability.RETRYABLE,
            audience=ErrorAudience.OPERATOR_ONLY,
            details={"file": str(path), "expected": expected, "actual": actual},
        )


class RefusedFetch(TerraAgentError):
    """Raised when a download violates subset-first or per-job budget bounds."""

    def __init__(self, reason: str) -> None:
        super().__init__(
            f"Refused fetch: {reason}",
            code="refused_fetch",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
            audience=ErrorAudience.USER_ACTIONABLE,
            details={"reason": reason},
        )


@dataclass
class EDLSession:
    """Per-user authenticated Earthdata Login session."""

    user_id: str
    authenticated: bool
    auth_obj: Any = None


@dataclass
class LocalFile:
    """Downloaded granule record with verified SHA-256 and byte count."""

    granule_id: str
    path: Path
    sha256: str
    bytes_written: int
    resumed: bool = False
    deduped: bool = False


class CircuitBreaker:
    """Simple per-dependency circuit breaker (open/half-open/closed)."""

    def __init__(self, failure_threshold: int = 3, recovery_s: float = 60.0) -> None:
        self.failure_threshold = failure_threshold
        self.recovery_s = recovery_s
        self.failures = 0
        self.opened_at: float | None = None

    def is_open(self) -> bool:
        if self.opened_at is None:
            return False
        if time.monotonic() - self.opened_at >= self.recovery_s:
            return False
        return True

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.opened_at = time.monotonic()


class EarthaccessClient:
    """Safe per-user earthaccess login and bounded granule downloader."""

    def __init__(
        self,
        max_granules_per_job: int = 20,
        max_total_mb: float = 100.0,
        timeout_s: float = 60.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.max_granules_per_job = max_granules_per_job
        self.max_total_mb = max_total_mb
        self.timeout_s = timeout_s
        self._http = http_client
        self.breaker = CircuitBreaker()

    def login(
        self,
        user_id: str,
        username: str | None = None,
        password: str | None = None,
    ) -> EDLSession:
        """Authenticate a specific user via earthaccess environment strategy (no secrets logged)."""
        prev_u = os.environ.get("EARTHDATA_USERNAME")
        prev_p = os.environ.get("EARTHDATA_PASSWORD")
        try:
            if username is not None and password is not None:
                os.environ["EARTHDATA_USERNAME"] = username
                os.environ["EARTHDATA_PASSWORD"] = password
            auth = earthaccess.login(strategy="environment")
            ok = bool(getattr(auth, "authenticated", False))
            if not ok:
                raise TerraAgentError(
                    "Earthdata Login authentication failed",
                    code="edl_auth_failed",
                    nature=ErrorNature.TERMINAL,
                    retryability=ErrorRetryability.NON_RETRYABLE,
                    audience=ErrorAudience.USER_ACTIONABLE,
                )
            return EDLSession(user_id=user_id, authenticated=True, auth_obj=auth)
        finally:
            if username is not None and password is not None:
                if prev_u is None:
                    os.environ.pop("EARTHDATA_USERNAME", None)
                else:
                    os.environ["EARTHDATA_USERNAME"] = prev_u
                if prev_p is None:
                    os.environ.pop("EARTHDATA_PASSWORD", None)
                else:
                    os.environ["EARTHDATA_PASSWORD"] = prev_p

    def validate_fetch_bounds(
        self,
        granules: list[Granule],
        *,
        is_global_unsubsetted: bool = False,
    ) -> None:
        """Reject unsubsetted global downloads and oversized requests before fetching bytes."""
        if is_global_unsubsetted:
            raise RefusedFetch(
                "Bulk global unsubsetted download refused; "
                "specify a regional bounding box or subset."
            )
        if len(granules) > self.max_granules_per_job:
            raise RefusedFetch(
                f"Requested {len(granules)} granules exceeds job cap "
                f"of {self.max_granules_per_job}."
            )
        known_mb = sum(g.size_mb for g in granules if g.size_mb is not None)
        if known_mb > self.max_total_mb:
            raise RefusedFetch(
                f"Estimated download {known_mb:.1f} MB exceeds cap of {self.max_total_mb:.1f} MB."
            )

    def download(
        self,
        session: EDLSession,
        granule: Granule,
        dest_dir: Path,
        *,
        retries: int = 3,
        is_global_unsubsetted: bool = False,
        sleep_fn: Any = time.sleep,
    ) -> LocalFile:
        """Download one granule with subset guard, backoff+jitter, resume, and checksum."""
        if not session.authenticated:
            raise TerraAgentError(
                "Unauthenticated EDLSession",
                code="edl_unauthenticated",
                nature=ErrorNature.TERMINAL,
                retryability=ErrorRetryability.NON_RETRYABLE,
            )
        if self.breaker.is_open():
            raise TerraAgentError(
                "earthaccess circuit breaker is open due to repeated upstream failures",
                code="breaker_open",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            )
        self.validate_fetch_bounds([granule], is_global_unsubsetted=is_global_unsubsetted)
        if not granule.data_urls:
            raise RefusedFetch(f"Granule {granule.concept_id} has no downloadable data URLs")

        url = granule.data_urls[0]
        dest_dir.mkdir(parents=True, exist_ok=True)
        filename = Path(url.split("?")[0]).name or f"{granule.concept_id}.bin"
        target_path = dest_dir / filename

        # Content-identity deduplication if already downloaded & checksum matches
        if target_path.exists() and granule.checksum:
            existing_hash = _sha256_file(target_path)
            if existing_hash.lower() == granule.checksum.lower():
                return LocalFile(
                    granule_id=granule.concept_id,
                    path=target_path,
                    sha256=existing_hash,
                    bytes_written=target_path.stat().st_size,
                    deduped=True,
                )

        last_exc: Exception | None = None
        for attempt in range(retries):
            try:
                resumed = False
                headers: dict[str, str] = {}
                mode = "wb"
                if target_path.exists() and target_path.stat().st_size > 0:
                    existing_size = target_path.stat().st_size
                    headers["Range"] = f"bytes={existing_size}-"
                    mode = "ab"
                    resumed = True

                if self._http is None and session.auth_obj is not None:
                    req_sess = (
                        session.auth_obj.get_session()
                        if hasattr(session.auth_obj, "get_session")
                        else earthaccess.get_requests_https_session()
                    )
                    with req_sess.get(
                        url,
                        headers=headers,
                        stream=True,
                        allow_redirects=True,
                        timeout=self.timeout_s,
                    ) as resp:
                        if resp.status_code == 416:
                            resumed = True
                        else:
                            resp.raise_for_status()
                            ctype = resp.headers.get("Content-Type", "").lower()
                            if ctype.startswith("text/html"):
                                raise TerraAgentError(
                                    f"NASA EDL redirected to HTML login instead of data for {url}",
                                    code="edl_auth_redirect",
                                    nature=ErrorNature.TERMINAL,
                                    retryability=ErrorRetryability.NON_RETRYABLE,
                                    audience=ErrorAudience.USER_ACTIONABLE,
                                )
                            if resp.status_code == 200 and mode == "ab":
                                mode = "wb"
                                resumed = False
                            with target_path.open(mode) as fh:
                                for chunk in resp.iter_content(chunk_size=65536):
                                    if chunk:
                                        fh.write(chunk)
                else:
                    close_after = self._http is None
                    client = self._http or httpx.Client(
                        timeout=self.timeout_s, follow_redirects=True
                    )
                    try:
                        resp = client.get(url, headers=headers)
                        if resp.status_code == 416:
                            # Already complete on disk
                            resumed = True
                        else:
                            resp.raise_for_status()
                            if resp.status_code == 200 and mode == "ab":
                                mode = "wb"
                                resumed = False
                            with target_path.open(mode) as fh:
                                fh.write(resp.content)
                    finally:
                        if close_after:
                            client.close()

                actual_sha = _sha256_file(target_path)
                if granule.checksum and actual_sha.lower() != granule.checksum.lower():
                    target_path.unlink(missing_ok=True)
                    raise ChecksumMismatch(target_path, granule.checksum, actual_sha)

                self.breaker.record_success()
                return LocalFile(
                    granule_id=granule.concept_id,
                    path=target_path,
                    sha256=actual_sha,
                    bytes_written=target_path.stat().st_size,
                    resumed=resumed,
                )
            except ChecksumMismatch:
                self.breaker.record_failure()
                raise
            except (httpx.HTTPError, requests.RequestException, OSError) as exc:
                last_exc = exc
                self.breaker.record_failure()
                if attempt + 1 < retries:
                    delay = (0.5 * (2**attempt)) + random.uniform(0.0, 0.25)
                    sleep_fn(delay)

        raise TerraAgentError(
            f"Download failed after {retries} attempts: {last_exc}",
            code="download_failed",
            nature=ErrorNature.TRANSIENT,
            retryability=ErrorRetryability.RETRYABLE,
        )


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()
