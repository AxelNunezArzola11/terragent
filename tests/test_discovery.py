"""Step 2 discovery tests (mocked MCP + CMR REST pagination & caps)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from services.discovery.mcp_client import (
    MAX_CANDIDATES,
    MAX_GRANULE_RECORDS,
    VERIFIED_DISCOVERY_TOOLS,
    CMRRestFallbackClient,
    NASAEarthdataMCPClient,
    parse_streamable_http_payload,
)
from services.discovery.models import BBox, DiscoveryError

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_parse_sse_streamable_http_payload() -> None:
    raw = (
        "event: message\n"
        'data: {"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"get_collections"}]}}\n\n'
    )
    parsed = parse_streamable_http_payload(raw)
    assert parsed["result"]["tools"][0]["name"] == "get_collections"


def test_mcp_tools_fixture_matches_verified_seven_tools() -> None:
    fixture_path = FIXTURES / "mcp_tools_list.json"
    assert fixture_path.exists()
    data = json.loads(fixture_path.read_text(encoding="utf-8"))
    names = [t["name"] for t in data["tools"]]
    assert len(names) == 7
    assert set(names) == set(VERIFIED_DISCOVERY_TOOLS)
    # Confirm zero server-side transformation tools are advertised
    assert not any("transform" in n or "subset" in n for n in names)


@pytest.mark.asyncio
async def test_mcp_mocked_collections_and_granules_caps() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        method = body["method"]
        if method == "initialize":
            return httpx.Response(
                200,
                headers={"mcp-session-id": "sess-123"},
                json={
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {"protocolVersion": "2024-11-05"},
                },
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/call":
            tool_name = body["params"]["name"]
            if tool_name == "get_collections":
                items = [
                    {
                        "concept_id": f"C{i}-LPCLOUD",
                        "short_name": f"PROD{i}",
                        "title": f"Dataset {i}",
                        "spatial_resolution": "0.05 deg",
                        "temporal_resolution": "Daily",
                    }
                    for i in range(15)
                ]
                rpc = {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"collections": items})}]
                    },
                }
                return httpx.Response(200, text=f"data: {json.dumps(rpc)}\n\n")
            if tool_name == "get_granules":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(
                                        {
                                            "granules": [
                                                {
                                                    "concept_id": "G1-LPCLOUD",
                                                    "title": "Granule 1",
                                                    "granule_size": 31.2,
                                                }
                                            ]
                                        }
                                    ),
                                }
                            ]
                        },
                    },
                )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = NASAEarthdataMCPClient(http_client=http)
        cols = await client.list_collections("vegetation", limit=50)
        assert len(cols) == MAX_CANDIDATES
        assert cols[0].concept_id == "C0-LPCLOUD"

        grans = await client.list_granules(
            "C0-LPCLOUD",
            bbox=BBox(west=-98.6, south=15.6, east=-93.8, north=18.7),
        )
        assert len(grans) == 1
        assert grans[0].size_mb == 31.2


@pytest.mark.asyncio
async def test_cmr_rest_pagination_cap_and_hits_header() -> None:
    seen_page_sizes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/granules.json"):
            seen_page_sizes.append(request.url.params.get("page_size", ""))
            return httpx.Response(
                200,
                headers={"CMR-Hits": "2450"},
                json={
                    "feed": {
                        "entry": [
                            {
                                "id": f"G{i}-LPCLOUD",
                                "title": f"Granule {i}",
                                "granule_size": "25.0",
                                "links": [
                                    {
                                        "rel": "http://esipfed.org/ns/fedsearch/1.1/data#",
                                        "href": f"https://data.lpdaac.earthdatacloud.nasa.gov/g{i}.hdf",
                                    }
                                ],
                            }
                            for i in range(5)
                        ]
                    }
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        cmr = CMRRestFallbackClient(http_client=http)
        ver = await cmr.verify_granules("C2565807736-LPCLOUD", page_size=5000)
        assert int(seen_page_sizes[0]) == MAX_GRANULE_RECORDS
        assert ver.total_hits == 2450
        assert ver.truncated is True
        assert ver.confidence == "cmr_hits_bounded"
        assert "exceeds 1000-record verification cap" in ver.notes[0]


@pytest.mark.asyncio
async def test_mcp_error_taxonomy_on_server_failure() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = NASAEarthdataMCPClient(http_client=http)
        with pytest.raises(DiscoveryError) as exc_info:
            await client.initialize()
        assert exc_info.value.nature.value == "transient"
        assert exc_info.value.retryability.value == "retryable"
