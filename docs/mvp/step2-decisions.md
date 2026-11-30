# Step 2 Decisions — Gazetteer, MCP Client, and MCP↔Harmony Mapping (OB-9 / OB-13)

Date: 2026-11-27 UTC

## 1. Gazetteer Selection (OB-9)
- **Selected**: Offline Natural Earth–aligned built-in gazetteer (`services/geo/gazetteer.py`) with optional Natural Earth GeoJSON extension loader (`services/geo/fetch_geodata.py`).
- **Benchmark**: 10/10 on the locked OB-2 fixed toponym set (`Mexico City`, `São Paulo`, `Nairobi`, `Reykjavik`, `Ushuaia`, `Lima`, `Victoria`, `Springfield`, `Wellington`, `Sucre`).
- **Ambiguity UX**: `resolve_place_with_ambiguity` explicitly flags ties (`Victoria`, `Springfield`) and returns ranked candidates instead of auto-picking.
- **License & Offline**: Public domain / CC0, zero external API dependency. Public Nominatim rejected as primary (1 req/s rate limit, ODbL share-alike, bulk/scheduled prohibition).

## 2. MCP Client Selection
- **Selected**: Lightweight `httpx` Streamable HTTP JSON-RPC + SSE parser (`services/discovery/mcp_client.py`), supplemented by the `mcp` Python SDK (`mcp>=1.2.0`).
- **Transport**: POST `https://cmr.earthdata.nasa.gov/mcp/v1` with `Accept: application/json, text/event-stream`, 30 s timeout, `Mcp-Session-Id` tracking.
- **Fallback**: `CMRRestFallbackClient` querying `https://cmr.earthdata.nasa.gov/search/collections.json` and `granules.json`, reading exact `CMR-Hits` header, enforcing max 10 candidates and 1000-record verification cap.

## 3. MCP ↔ Harmony Mapping (OB-13)
- **Verified**: Live `tools/list` from `https://cmr.earthdata.nasa.gov/mcp/v1` returns exactly 7 discovery tools (`get_keywords`, `get_collections`, `get_granules`, `get_variables`, `get_services`, `get_tools`, `get_citations`) and **zero transformation tools** (saved in `tests/fixtures/mcp_tools_list.json`).
- **Consequence**: Discovery stays unauthenticated via MCP/CMR REST; authenticated server-side transforms go exclusively through NASA Harmony (`services/data/harmony_client.py`), only when per-collection `GET https://harmony.earthdata.nasa.gov/capabilities?collectionId=<id>` confirms support. Unsupported collections take the `earthaccess` download + local plugin path.
