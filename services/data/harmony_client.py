"""NASA Harmony capabilities checker and async job client (submit/poll/cancel)."""

from __future__ import annotations

from datetime import datetime

import httpx
from pydantic import BaseModel, Field

from services.discovery.models import (
    BBox,
    ErrorAudience,
    ErrorNature,
    ErrorRetryability,
    TerraAgentError,
)

HARMONY_BASE_URL = "https://harmony.earthdata.nasa.gov"


class HarmonyCapabilities(BaseModel):
    """Per-collection Harmony capability matrix observed at runtime."""

    collection_id: str
    supports_bbox: bool = False
    supports_temporal: bool = False
    supports_variable_subsetting: bool = False
    supports_reprojection: bool = False
    output_formats: list[str] = Field(default_factory=list)
    services: list[str] = Field(default_factory=list)

    @property
    def supports_subsetting(self) -> bool:
        return bool(
            self.supports_bbox or self.supports_temporal or self.supports_variable_subsetting
        )


class HarmonyOp(BaseModel):
    """Parameters for a Harmony transformation job."""

    bbox: BBox | None = None
    start: datetime | None = None
    end: datetime | None = None
    variables: list[str] = Field(default_factory=list)
    output_format: str | None = None


class HarmonyJob(BaseModel):
    id: str
    collection_id: str
    status: str = "queued"
    message: str = ""
    result_urls: list[str] = Field(default_factory=list)


class HarmonyClient:
    """Client for NASA Harmony capability verification and async job lifecycle."""

    def __init__(
        self,
        base_url: str = HARMONY_BASE_URL,
        timeout_s: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self._http = http_client

    async def check_capabilities(self, collection_id: str) -> HarmonyCapabilities:
        """Query Harmony `/capabilities?collectionId=<id>`; never assume support."""
        close_after = self._http is None
        client = self._http or httpx.AsyncClient(timeout=self.timeout_s)
        try:
            resp = await client.get(
                f"{self.base_url}/capabilities",
                params={"collectionId": collection_id},
            )
            if resp.status_code == 404:
                return HarmonyCapabilities(collection_id=collection_id)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError:
            return HarmonyCapabilities(collection_id=collection_id)
        finally:
            if close_after:
                await client.aclose()

        caps = (
            data.get("summary")
            or data.get("capabilities")
            or (data if isinstance(data, dict) else {})
        )
        subsetting = caps.get("subsetting", {}) if isinstance(caps, dict) else {}
        reproj_raw = caps.get("reprojection", False) if isinstance(caps, dict) else False
        supports_reproj = (
            bool(reproj_raw.get("supported", False))
            if isinstance(reproj_raw, dict)
            else bool(reproj_raw)
        )
        services_raw = data.get("services") or caps.get("services") or []
        services = [
            str(s.get("name") or s.get("href") or "") for s in services_raw if isinstance(s, dict)
        ]
        raw_formats = caps.get("outputFormats") or []
        formats: list[str] = []
        for fmt in raw_formats:
            if isinstance(fmt, dict):
                val = fmt.get("mimeType") or fmt.get("name")
                if val:
                    formats.append(str(val))
            elif fmt:
                formats.append(str(fmt))

        return HarmonyCapabilities(
            collection_id=collection_id,
            supports_bbox=bool(subsetting.get("bbox", False)),
            supports_temporal=bool(subsetting.get("temporal", False)),
            supports_variable_subsetting=bool(subsetting.get("variable", False)),
            supports_reprojection=supports_reproj,
            output_formats=formats,
            services=services,
        )

    async def submit(
        self,
        collection_id: str,
        operation: HarmonyOp,
        *,
        bearer_token: str | None = None,
    ) -> HarmonyJob:
        """Submit a bounded Harmony OGC Coverages subset job."""
        caps = await self.check_capabilities(collection_id)
        if not caps.supports_subsetting:
            raise TerraAgentError(
                f"Collection {collection_id} does not support Harmony subsetting; "
                "use local download path.",
                code="harmony_unsupported",
                nature=ErrorNature.TERMINAL,
                retryability=ErrorRetryability.NON_RETRYABLE,
                audience=ErrorAudience.USER_ACTIONABLE,
            )

        params: list[tuple[str, str]] = [("maxResults", "20")]
        if operation.bbox and caps.supports_bbox:
            params.append(("subset", f"lat({operation.bbox.south}:{operation.bbox.north})"))
            params.append(("subset", f"lon({operation.bbox.west}:{operation.bbox.east})"))
        if operation.start and operation.end and caps.supports_temporal:
            params.append(
                ("subset", f'time("{operation.start.isoformat()}":"{operation.end.isoformat()}")')
            )
        if operation.output_format:
            params.append(("format", operation.output_format))

        headers: dict[str, str] = {}
        if bearer_token:
            headers["Authorization"] = f"Bearer {bearer_token}"

        url = (
            f"{self.base_url}/{collection_id}/ogc-api-coverages/1.0.0/"
            "collections/all/coverage/rangeset"
        )
        close_after = self._http is None
        client = self._http or httpx.AsyncClient(timeout=self.timeout_s, follow_redirects=False)
        try:
            resp = await client.get(url, params=params, headers=headers)
            if resp.status_code in (401, 403):
                raise TerraAgentError(
                    "Harmony requires authenticated Earthdata Login credentials",
                    code="harmony_unauthorized",
                    nature=ErrorNature.TERMINAL,
                    retryability=ErrorRetryability.NON_RETRYABLE,
                )
            if resp.status_code in (301, 302, 303, 307):
                loc = resp.headers.get("location", "")
                job_id = loc.rstrip("/").split("/")[-1]
                return HarmonyJob(id=job_id, collection_id=collection_id, status="queued")
            resp.raise_for_status()
            data = resp.json()
            job_id = str(data.get("jobID") or data.get("id") or "")
            return HarmonyJob(
                id=job_id,
                collection_id=collection_id,
                status=str(data.get("status", "queued")),
                message=str(data.get("message", "")),
            )
        except httpx.HTTPError as exc:
            raise TerraAgentError(
                f"Harmony submit failed: {exc}",
                code="harmony_submit_error",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            ) from exc
        finally:
            if close_after:
                await client.aclose()

    async def poll(self, job_id: str, *, bearer_token: str | None = None) -> HarmonyJob:
        """Poll Harmony job status and extract result URLs."""
        headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
        close_after = self._http is None
        client = self._http or httpx.AsyncClient(timeout=self.timeout_s)
        try:
            resp = await client.get(f"{self.base_url}/jobs/{job_id}", headers=headers)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError as exc:
            raise TerraAgentError(
                f"Harmony poll failed: {exc}",
                code="harmony_poll_error",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            ) from exc
        finally:
            if close_after:
                await client.aclose()

        raw_status = str(data.get("status", "running")).lower()
        normalized = {
            "accepted": "queued",
            "running": "running",
            "successful": "succeeded",
            "succeeded": "succeeded",
            "complete_with_errors": "succeeded",
            "failed": "failed",
            "canceled": "canceled",
        }.get(raw_status, raw_status)

        links = data.get("links") or []
        result_urls = [
            str(lnk["href"])
            for lnk in links
            if isinstance(lnk, dict) and lnk.get("rel") == "data" and lnk.get("href")
        ]
        return HarmonyJob(
            id=job_id,
            collection_id=str(data.get("collection_id", "")),
            status=normalized,
            message=str(data.get("message", "")),
            result_urls=result_urls,
        )

    async def cancel(self, job_id: str, *, bearer_token: str | None = None) -> HarmonyJob:
        """Cancel a running Harmony job cleanly so no orphaned jobs remain."""
        headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
        close_after = self._http is None
        client = self._http or httpx.AsyncClient(timeout=self.timeout_s)
        try:
            resp = await client.post(f"{self.base_url}/jobs/{job_id}/cancel", headers=headers)
            resp.raise_for_status()
            data = resp.json() if resp.text else {}
            return HarmonyJob(
                id=job_id,
                collection_id=str(data.get("collection_id", "")),
                status="canceled",
                message=str(data.get("message", "Canceled")),
            )
        except httpx.HTTPError as exc:
            raise TerraAgentError(
                f"Harmony cancel failed: {exc}",
                code="harmony_cancel_error",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            ) from exc
        finally:
            if close_after:
                await client.aclose()
