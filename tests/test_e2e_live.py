"""Opt-in live read-only integration tests against real NASA Earthdata services ($0 cost)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

from services.agent.context import StateStore
from services.agent.tools import AgentToolset, run_chat_turn
from services.data.earthaccess_client import EarthaccessClient
from services.data.harmony_client import HarmonyClient
from services.discovery.mcp_client import (
    VERIFIED_DISCOVERY_TOOLS,
    NASAEarthdataMCPClient,
)


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_nasa_mcp_tools_list() -> None:
    """Verify the live NASA Earthdata MCP endpoint advertises exactly the 7 discovery tools."""
    mcp = NASAEarthdataMCPClient()
    tools = await mcp.list_tools()
    names = [t.name for t in tools]
    assert len(names) == 7
    assert set(names) == set(VERIFIED_DISCOVERY_TOOLS)


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_harmony_capabilities_matrix() -> None:
    """Verify Harmony capability detection on real collections (metadata only, zero jobs)."""
    harmony = HarmonyClient()
    mcd = await harmony.check_capabilities("C2565807736-LPCLOUD")
    assert mcd.supports_subsetting is False

    smap = await harmony.check_capabilities("C2938664585-NSIDC_CPRD")
    assert smap.supports_subsetting is True


@pytest.mark.live
def test_live_earthaccess_login_from_dotenv() -> None:
    """Perform a minimal Earthdata Login test using .env or Sprite secrets (never printed)."""
    env_candidates = [
        Path(__file__).resolve().parent.parent / ".env",
        Path(os.getenv("TERRAAGENT_SECRETS_FILE", "/home/sprite/.terraagent_secrets.env")),
    ]
    loaded = False
    for cand in env_candidates:
        if cand.is_file():
            load_dotenv(cand, override=False)
            loaded = True
    if not loaded:
        pytest.skip("No .env or Sprite secrets file present")
    if not os.getenv("EARTHDATA_USERNAME") or not os.getenv("EARTHDATA_PASSWORD"):
        pytest.skip("EARTHDATA_USERNAME / EARTHDATA_PASSWORD not set")

    ea = EarthaccessClient()
    session = ea.login("live-test-user")
    assert session.authenticated is True


@pytest.mark.live
@pytest.mark.asyncio
async def test_live_oaxaca_august_2024_conversational_flow(tmp_path: Path) -> None:
    """End-to-end conversational discovery & PlanCard verification for Oaxaca, Mexico, Aug 2024."""
    store = StateStore(db_path=tmp_path / "live.db")
    toolset = AgentToolset(store=store)
    resp = await run_chat_turn(
        toolset,
        user_id="live-researcher",
        conversation_id="conv-oaxaca-live",
        message=(
            "Find available satellite observations for Oaxaca, Mexico, during August 2024. "
            "Compare the available collections, explain their spatial and temporal resolution, "
            "and prepare a downloadable dataset."
        ),
    )
    assert resp.plan_card is not None
    assert "Oaxaca" in resp.plan_card.region_label
    assert len(resp.plan_card.collections) >= 1
    assert any(cnt > 0 for cnt in resp.plan_card.granule_counts.values())
    assert resp.plan_card.confirmed is False
    store.close()
