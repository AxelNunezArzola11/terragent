"""NASA Earthdata MCP Streamable HTTP client and CMR REST fallback."""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

import httpx

from services.discovery.models import (
    BBox,
    CitationInfo,
    Collection,
    DiscoveryError,
    ErrorAudience,
    ErrorNature,
    ErrorRetryability,
    Granule,
    GranuleVerification,
    MCPToolDefinition,
    ServiceInfo,
    ToolInfo,
    Variable,
)

DEFAULT_MCP_URL = "https://cmr.earthdata.nasa.gov/mcp/v1"
DEFAULT_CMR_BASE_URL = "https://cmr.earthdata.nasa.gov/search"
MAX_CANDIDATES = 10
MAX_GRANULE_RECORDS = 1000
DEFAULT_TIMEOUT_S = 30.0

VERIFIED_DISCOVERY_TOOLS = (
    "get_keywords",
    "get_collections",
    "get_granules",
    "get_variables",
    "get_services",
    "get_tools",
    "get_citations",
)


def parse_streamable_http_payload(raw_text: str) -> dict[str, Any]:
    """Parse SSE `data:` frames or plain JSON response from MCP Streamable HTTP."""
    text = raw_text.strip()
    if not text:
        raise DiscoveryError(
            "Empty response from NASA Earthdata MCP server",
            code="mcp_empty_response",
            nature=ErrorNature.TRANSIENT,
            retryability=ErrorRetryability.RETRYABLE,
        )

    # SSE format: lines starting with `data:`
    if "data:" in text:
        frames: list[dict[str, Any]] = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("data:"):
                payload = stripped[len("data:") :].strip()
                if not payload or payload == "[DONE]":
                    continue
                try:
                    parsed = json.loads(payload)
                    if isinstance(parsed, dict):
                        frames.append(parsed)
                except json.JSONDecodeError:
                    continue
        if frames:
            # Prefer the last JSON-RPC message carrying result or error
            for frame in reversed(frames):
                if "result" in frame or "error" in frame:
                    return frame
            return frames[-1]

    try:
        parsed_json = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DiscoveryError(
            f"Malformed MCP payload: {exc}",
            code="mcp_parse_error",
            nature=ErrorNature.TRANSIENT,
            retryability=ErrorRetryability.RETRYABLE,
        ) from exc

    if not isinstance(parsed_json, dict):
        raise DiscoveryError(
            "Unexpected non-object JSON from MCP server",
            code="mcp_invalid_payload",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
        )
    return parsed_json


def _extract_tool_content(rpc_response: dict[str, Any]) -> Any:
    """Extract normalized JSON/text content from a JSON-RPC MCP tool result."""
    if "error" in rpc_response:
        err = rpc_response["error"]
        msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        raise DiscoveryError(
            f"MCP tool error: {msg}",
            code="mcp_rpc_error",
            nature=ErrorNature.TRANSIENT,
            retryability=ErrorRetryability.RETRYABLE,
        )

    result = rpc_response.get("result", {})
    if not isinstance(result, dict):
        return result

    if "structuredContent" in result and result["structuredContent"] is not None:
        return result["structuredContent"]

    content = result.get("content")
    if isinstance(content, list):
        parsed_items: list[Any] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                txt = item.get("text", "")
                try:
                    parsed_items.append(json.loads(txt))
                except json.JSONDecodeError:
                    parsed_items.append(txt)
            elif "json" in item:
                parsed_items.append(item["json"])
        if len(parsed_items) == 1:
            return parsed_items[0]
        return parsed_items
    return result


class NASAEarthdataMCPClient:
    """Async Streamable HTTP client for NASA Earthdata MCP (`tools/list` + 7 discovery tools)."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url or os.getenv("NASA_MCP_URL", DEFAULT_MCP_URL)
        self.timeout_s = timeout_s
        self._external_client = http_client
        self._session_id: str | None = None
        self._rpc_id = 0

    def _next_id(self) -> int:
        self._rpc_id += 1
        return self._rpc_id

    async def _post_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        is_notification: bool = False,
    ) -> dict[str, Any]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id

        body: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
        }
        if not is_notification:
            body["id"] = self._next_id()
        if params is not None:
            body["params"] = params

        close_after = self._external_client is None
        client = self._external_client or httpx.AsyncClient(timeout=self.timeout_s)
        try:
            resp = await client.post(self.base_url, headers=headers, json=body)
            session_header = resp.headers.get("mcp-session-id") or resp.headers.get(
                "Mcp-Session-Id"
            )
            if session_header:
                self._session_id = session_header
            if resp.status_code >= 500:
                raise DiscoveryError(
                    f"NASA MCP server returned HTTP {resp.status_code}",
                    code="mcp_server_error",
                    nature=ErrorNature.TRANSIENT,
                    retryability=ErrorRetryability.RETRYABLE,
                )
            if resp.status_code >= 400:
                raise DiscoveryError(
                    f"NASA MCP request rejected (HTTP {resp.status_code}): {resp.text[:300]}",
                    code="mcp_client_error",
                    nature=ErrorNature.TERMINAL,
                    retryability=ErrorRetryability.NON_RETRYABLE,
                    audience=ErrorAudience.OPERATOR_ONLY,
                )
            if is_notification and not resp.text.strip():
                return {}
            return parse_streamable_http_payload(resp.text)
        except httpx.TimeoutException as exc:
            raise DiscoveryError(
                f"NASA MCP request timed out after {self.timeout_s}s",
                code="mcp_timeout",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            ) from exc
        except httpx.HTTPError as exc:
            raise DiscoveryError(
                f"NASA MCP transport error: {exc}",
                code="mcp_transport_error",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            ) from exc
        finally:
            if close_after:
                await client.aclose()

    async def initialize(self) -> dict[str, Any]:
        """Perform MCP initialize + notifications/initialized handshake."""
        init_resp = await self._post_rpc(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "terraagent", "version": "0.1.0"},
            },
        )
        try:
            await self._post_rpc("notifications/initialized", {}, is_notification=True)
        except DiscoveryError:
            # Some stateless proxies do not accept notifications separately; continue.
            pass
        return init_resp

    async def list_tools(self) -> list[MCPToolDefinition]:
        """List tools advertised by the NASA MCP server."""
        if not self._session_id:
            await self.initialize()
        resp = await self._post_rpc("tools/list", {})
        result = resp.get("result", {})
        raw_tools = result.get("tools", []) if isinstance(result, dict) else []
        return [MCPToolDefinition(**t) for t in raw_tools if isinstance(t, dict)]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        """Invoke a named MCP tool, ensuring session initialization."""
        if not self._session_id:
            await self.initialize()
        resp = await self._post_rpc("tools/call", {"name": name, "arguments": arguments})
        return _extract_tool_content(resp)

    async def get_keywords(self, q: str) -> list[str]:
        """Query NASA Earthdata keywords via MCP `get_keywords`."""
        payload = await self.call_tool("get_keywords", {"query": q})
        if isinstance(payload, list):
            return [str(x) for x in payload]
        if isinstance(payload, dict):
            for key in ("keywords", "results", "items"):
                if isinstance(payload.get(key), list):
                    return [str(x) for x in payload[key]]
        return [str(payload)] if payload else []

    async def list_collections(
        self,
        keyword: str,
        limit: int = MAX_CANDIDATES,
    ) -> list[Collection]:
        """Query collections via MCP `get_collections` (capped at MAX_CANDIDATES=10)."""
        capped = max(1, min(limit, MAX_CANDIDATES))
        payload = await self.call_tool(
            "get_collections",
            {"keyword": keyword, "limit": capped},
        )
        items = _extract_list_field(payload, ("collections", "items", "results", "entries"))
        collections: list[Collection] = []
        for raw in items[:capped]:
            if not isinstance(raw, dict):
                continue
            cid = raw.get("concept_id") or raw.get("id") or raw.get("concept-id") or ""
            if not cid:
                continue
            collections.append(
                Collection(
                    concept_id=str(cid),
                    short_name=str(raw.get("short_name") or raw.get("shortName") or ""),
                    title=str(raw.get("title") or raw.get("dataset_id") or cid),
                    summary=str(raw.get("summary") or raw.get("abstract") or ""),
                    version_id=str(raw.get("version_id") or raw.get("version") or ""),
                    provider=str(raw.get("provider") or raw.get("data_center") or ""),
                    time_start=raw.get("time_start"),
                    time_end=raw.get("time_end"),
                    spatial_resolution=raw.get("spatial_resolution"),
                    temporal_resolution=raw.get("temporal_resolution"),
                    formats=list(raw.get("formats") or []),
                    has_granules=bool(raw.get("has_granules", True)),
                    cloud_hosted=bool(raw.get("cloud_hosted", False)),
                    source="mcp",
                    raw_metadata=raw,
                )
            )
        return collections

    async def list_granules(
        self,
        collection_concept_id: str,
        bbox: BBox | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = MAX_CANDIDATES,
    ) -> list[Granule]:
        """Query granules via MCP `get_granules` (enforces <= 1000 cap)."""
        capped = max(1, min(limit, MAX_GRANULE_RECORDS))
        args: dict[str, Any] = {
            "collection_concept_id": collection_concept_id,
            "limit": capped,
        }
        if bbox is not None:
            args["spatial"] = bbox.as_wkt_polygon()
        if start is not None:
            args["temporal_start"] = start.isoformat()
        if end is not None:
            args["temporal_end"] = end.isoformat()

        payload = await self.call_tool("get_granules", args)
        items = _extract_list_field(payload, ("granules", "items", "results", "entries"))
        granules: list[Granule] = []
        for raw in items[:capped]:
            if not isinstance(raw, dict):
                continue
            gid = raw.get("concept_id") or raw.get("id") or ""
            if not gid:
                continue
            granules.append(
                Granule(
                    concept_id=str(gid),
                    collection_concept_id=collection_concept_id,
                    title=str(raw.get("title") or raw.get("producer_granule_id") or gid),
                    time_start=_parse_dt(raw.get("time_start")),
                    time_end=_parse_dt(raw.get("time_end")),
                    size_mb=_safe_float(raw.get("granule_size") or raw.get("size_mb")),
                    data_urls=list(raw.get("data_urls") or raw.get("urls") or []),
                    source="mcp",
                )
            )
        return granules

    async def get_variables(self, collection_concept_id: str) -> list[Variable]:
        """Fetch variable metadata via MCP `get_variables`."""
        payload = await self.call_tool(
            "get_variables", {"collection_concept_id": collection_concept_id}
        )
        items = _extract_list_field(payload, ("variables", "items", "results"))
        variables: list[Variable] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            variables.append(
                Variable(
                    concept_id=str(raw.get("concept_id") or raw.get("id") or ""),
                    name=str(raw.get("name") or raw.get("variable_name") or ""),
                    long_name=str(raw.get("long_name") or raw.get("longName") or ""),
                    units=str(raw.get("units") or ""),
                    scale_factor=_safe_float(raw.get("scale")),
                    add_offset=_safe_float(raw.get("offset")),
                    fill_value=raw.get("fill_value"),
                    data_type=str(raw.get("data_type") or ""),
                )
            )
        return variables

    async def get_services(self, collection_concept_id: str) -> list[ServiceInfo]:
        """Passthrough to MCP `get_services`."""
        payload = await self.call_tool(
            "get_services", {"collection_concept_id": collection_concept_id}
        )
        items = _extract_list_field(payload, ("services", "items", "results"))
        return [
            ServiceInfo(
                concept_id=str(x.get("concept_id") or x.get("id") or ""),
                name=str(x.get("name") or ""),
                type=str(x.get("type") or ""),
                url=str(x.get("url") or ""),
                description=str(x.get("description") or ""),
            )
            for x in items
            if isinstance(x, dict)
        ]

    async def get_tools(self, collection_concept_id: str) -> list[ToolInfo]:
        """Passthrough to MCP `get_tools`."""
        payload = await self.call_tool(
            "get_tools", {"collection_concept_id": collection_concept_id}
        )
        items = _extract_list_field(payload, ("tools", "items", "results"))
        return [
            ToolInfo(
                concept_id=str(x.get("concept_id") or x.get("id") or ""),
                name=str(x.get("name") or ""),
                type=str(x.get("type") or ""),
                url=str(x.get("url") or ""),
                description=str(x.get("description") or ""),
            )
            for x in items
            if isinstance(x, dict)
        ]

    async def get_citations(self, collection_concept_id: str) -> list[CitationInfo]:
        """Passthrough to MCP `get_citations`."""
        payload = await self.call_tool(
            "get_citations", {"collection_concept_id": collection_concept_id}
        )
        items = _extract_list_field(payload, ("citations", "items", "results"))
        return [
            CitationInfo(
                concept_id=str(x.get("concept_id") or x.get("id") or ""),
                citation_text=str(x.get("citation") or x.get("citation_text") or ""),
                doi=str(x.get("doi") or ""),
            )
            for x in items
            if isinstance(x, dict)
        ]


class CMRRestFallbackClient:
    """Direct NASA CMR REST API client for discovery and exact `CMR-Hits` granule counts."""

    def __init__(
        self,
        base_url: str = DEFAULT_CMR_BASE_URL,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self._external_client = http_client

    async def search_collections(
        self,
        keyword: str,
        bbox: BBox | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = MAX_CANDIDATES,
    ) -> list[Collection]:
        """Search CMR collections JSON endpoint (capped at MAX_CANDIDATES=10)."""
        capped = max(1, min(limit, MAX_CANDIDATES))
        params: dict[str, Any] = {
            "keyword": keyword,
            "page_size": capped,
            "has_granules": "true",
        }
        if bbox is not None:
            params["bounding_box"] = bbox.as_cmr_string()
        if start is not None or end is not None:
            s_iso = start.strftime("%Y-%m-%dT%H:%M:%SZ") if start else ""
            e_iso = end.strftime("%Y-%m-%dT%H:%M:%SZ") if end else ""
            params["temporal"] = f"{s_iso},{e_iso}"

        close_after = self._external_client is None
        client = self._external_client or httpx.AsyncClient(timeout=self.timeout_s)
        try:
            resp = await client.get(f"{self.base_url}/collections.json", params=params)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError as exc:
            raise DiscoveryError(
                f"CMR collections search failed: {exc}",
                code="cmr_collections_error",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            ) from exc
        finally:
            if close_after:
                await client.aclose()

        entries = data.get("feed", {}).get("entry", [])
        results: list[Collection] = []
        for entry in entries[:capped]:
            cid = entry.get("id", "")
            if not cid:
                continue
            results.append(
                Collection(
                    concept_id=cid,
                    short_name=entry.get("short_name", ""),
                    title=entry.get("title", entry.get("dataset_id", cid)),
                    summary=entry.get("summary", ""),
                    version_id=entry.get("version_id", ""),
                    provider=entry.get("data_center", ""),
                    time_start=entry.get("time_start"),
                    time_end=entry.get("time_end"),
                    formats=[entry.get("original_format", "")]
                    if entry.get("original_format")
                    else [],
                    has_granules=bool(entry.get("has_granules", True)),
                    cloud_hosted=bool(entry.get("cloud_hosted", False)),
                    source="cmr_rest",
                    raw_metadata=entry,
                )
            )
        return results

    async def search_collections_by_ids(
        self,
        concept_ids: list[str],
        bbox: BBox | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Collection]:
        """Look up specific CMR collections with spatial and temporal availability filtering."""
        clean_ids = [cid.strip() for cid in concept_ids if cid and cid.strip()]
        if not clean_ids:
            return []
        params: list[tuple[str, str]] = [
            ("page_size", str(min(len(clean_ids), MAX_CANDIDATES))),
            ("has_granules", "true"),
        ]
        for cid in clean_ids[:MAX_CANDIDATES]:
            params.append(("concept_id[]", cid))
        if bbox is not None:
            params.append(("bounding_box", bbox.as_cmr_string()))
        if start is not None or end is not None:
            s_iso = start.strftime("%Y-%m-%dT%H:%M:%SZ") if start else ""
            e_iso = end.strftime("%Y-%m-%dT%H:%M:%SZ") if end else ""
            params.append(("temporal", f"{s_iso},{e_iso}"))

        close_after = self._external_client is None
        client = self._external_client or httpx.AsyncClient(timeout=self.timeout_s)
        try:
            resp = await client.get(f"{self.base_url}/collections.json", params=params)
            resp.raise_for_status()
            data = resp.json()
        except httpx.HTTPError as exc:
            raise DiscoveryError(
                f"CMR collection ID lookup failed: {exc}",
                code="cmr_collections_error",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            ) from exc
        finally:
            if close_after:
                await client.aclose()

        entries = data.get("feed", {}).get("entry", [])
        results: list[Collection] = []
        for entry in entries[:MAX_CANDIDATES]:
            cid = entry.get("id", "")
            if not cid:
                continue
            results.append(
                Collection(
                    concept_id=cid,
                    short_name=entry.get("short_name", ""),
                    title=entry.get("title", entry.get("dataset_id", cid)),
                    summary=entry.get("summary", ""),
                    version_id=entry.get("version_id", ""),
                    provider=entry.get("data_center", ""),
                    time_start=entry.get("time_start"),
                    time_end=entry.get("time_end"),
                    formats=[entry.get("original_format", "")]
                    if entry.get("original_format")
                    else [],
                    has_granules=bool(entry.get("has_granules", True)),
                    cloud_hosted=bool(entry.get("cloud_hosted", False)),
                    source="cmr_rest",
                    raw_metadata=entry,
                )
            )
        return results

    async def verify_granules(
        self,
        collection_concept_id: str,
        bbox: BBox | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        page_size: int = 20,
        max_records: int = MAX_GRANULE_RECORDS,
    ) -> GranuleVerification:
        """Verify actual granule availability and exact `CMR-Hits` count within caps."""
        capped_page = max(1, min(page_size, max_records, MAX_GRANULE_RECORDS))
        params: dict[str, Any] = {
            "collection_concept_id": collection_concept_id,
            "page_size": capped_page,
        }
        if bbox is not None:
            params["bounding_box"] = bbox.as_cmr_string()
        if start is not None or end is not None:
            s_iso = start.strftime("%Y-%m-%dT%H:%M:%SZ") if start else ""
            e_iso = end.strftime("%Y-%m-%dT%H:%M:%SZ") if end else ""
            params["temporal"] = f"{s_iso},{e_iso}"

        close_after = self._external_client is None
        client = self._external_client or httpx.AsyncClient(timeout=self.timeout_s)
        try:
            resp = await client.get(f"{self.base_url}/granules.json", params=params)
            resp.raise_for_status()
            total_hits = int(resp.headers.get("CMR-Hits", resp.headers.get("cmr-hits", "0")))
            data = resp.json()
        except httpx.HTTPError as exc:
            raise DiscoveryError(
                f"CMR granule verification failed: {exc}",
                code="cmr_granules_error",
                nature=ErrorNature.TRANSIENT,
                retryability=ErrorRetryability.RETRYABLE,
            ) from exc
        finally:
            if close_after:
                await client.aclose()

        entries = data.get("feed", {}).get("entry", [])
        granules: list[Granule] = []
        sizes: list[float] = []
        for entry in entries[:capped_page]:
            links = entry.get("links", []) or []
            urls = [
                lnk["href"]
                for lnk in links
                if isinstance(lnk, dict)
                and lnk.get("href", "").startswith(("http://", "https://", "s3://"))
                and "data#" in str(lnk.get("rel", ""))
            ]
            if not urls:
                urls = [
                    lnk["href"]
                    for lnk in links
                    if isinstance(lnk, dict) and lnk.get("href", "").startswith("https://")
                ][:2]
            size_mb = _safe_float(entry.get("granule_size"))
            if size_mb is not None:
                sizes.append(size_mb)
            granules.append(
                Granule(
                    concept_id=entry.get("id", ""),
                    collection_concept_id=collection_concept_id,
                    title=entry.get("title", entry.get("producer_granule_id", "")),
                    time_start=_parse_dt(entry.get("time_start")),
                    time_end=_parse_dt(entry.get("time_end")),
                    size_mb=size_mb,
                    data_urls=urls,
                    source="cmr_rest",
                )
            )

        truncated = total_hits > len(granules)
        est_mb: float | None = None
        if sizes and total_hits > 0:
            avg_mb = sum(sizes) / len(sizes)
            est_mb = round(avg_mb * min(total_hits, max_records), 2)

        notes: list[str] = []
        if total_hits > max_records:
            notes.append(
                f"CMR-Hits={total_hits} exceeds {max_records}-record verification cap; "
                "deepening requires explicit user confirmation."
            )
        confidence = "exact" if total_hits <= len(granules) else "cmr_hits_bounded"

        return GranuleVerification(
            collection_concept_id=collection_concept_id,
            verified_count=len(granules),
            total_hits=total_hits,
            truncated=truncated,
            estimated_total_mb=est_mb,
            granules=granules,
            confidence=confidence,
            notes=notes,
        )


def _extract_list_field(payload: Any, keys: tuple[str, ...]) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for k in keys:
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


def _parse_dt(val: Any) -> datetime | None:
    if not val or not isinstance(val, str):
        return None
    try:
        return datetime.fromisoformat(val.replace("Z", "+00:00"))
    except ValueError:
        return None


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None
