# OB-10 — Live NASA Earthdata Verification & Cost Record (Local + `terragent` Sprite)

Date: 2026-11-27 UTC
Measured Cost: **$0.00** (target $0.00; abort ceiling $1.00)

## 1. Live Checks Executed Inside `terragent`

| Check | Endpoint / Method | Result | Evidence |
|---|---|---|---|
| Earthdata Login (`earthaccess`) | `earthaccess.login(strategy="environment")` via `/home/sprite/.terraagent_secrets.env` | **LIVE PASS** | `EDL_CONFIGURED: True`, `SPRITE_EDL_AUTH_SUCCESS: True` (`2026-11-27T17:45:05Z`, zero secrets printed) |
| NASA MCP `tools/list` | `POST https://cmr.earthdata.nasa.gov/mcp/v1` | **LIVE PASS** | 7 discovery tools (`get_citations`, `get_collections`, `get_granules`, `get_keywords`, `get_services`, `get_tools`, `get_variables`), 0 transform tools |
| Harmony `/capabilities` | `GET https://harmony.earthdata.nasa.gov/capabilities` | **LIVE PASS** | `C2565807736-LPCLOUD` (`MCD19A3CMG`) unsupported → `earthaccess_local`; `C2938664585-NSIDC_CPRD` (`SPL3SMP`) & `C3565574177-NSIDC_CPRD` (`ATL08`) supported |
| Oaxaca, Mexico (Aug 2024) Chat Scenario | `POST http://127.0.0.1:8080/api/chat` | **LIVE PASS** | Resolved Oaxaca (`[-98.5527, 15.6572, -93.8674, 18.6697]`), discovered `MOD09GA` (`62` granules), `MOD09GQ` (`62` granules), `MYD09GA` (`57` granules), emitted unconfirmed `PlanCard` (`plan-bac8e5ea389c`, `confirmed: False`), refused unauthenticated/unknown confirm (`401`/`404`) |
