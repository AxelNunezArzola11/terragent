"""Regression tests for conversational slot extraction, bbox validation, and orchestrator flow."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from services.agent.context import StateStore
from services.agent.tools import AgentToolset, extract_slots_from_message, run_chat_turn
from services.data.harmony_client import HarmonyCapabilities
from services.discovery.models import BBox, Collection, GranuleVerification


def _make_toolset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    recorded_bboxes: list[BBox | None] | None = None,
) -> AgentToolset:
    store = StateStore(db_path=tmp_path / "slots.db", kek="slot-test-kek")
    toolset = AgentToolset(store=store, runs_root=tmp_path / "runs")

    async def fake_discover(
        keyword: str,
        bbox: BBox | None = None,
        start: Any = None,
        end: Any = None,
        limit: int = 10,
    ) -> tuple[list[Collection], str]:
        if recorded_bboxes is not None:
            recorded_bboxes.append(bbox)
        return (
            [
                Collection(
                    concept_id="C2631828309-LPCLOUD",
                    short_name="VNP13A3",
                    title="VIIRS/NPP Vegetation Indices Monthly L3 Global 1km",
                    spatial_resolution="1 km",
                    temporal_resolution="Monthly",
                ),
                Collection(
                    concept_id="C2565807736-LPCLOUD",
                    short_name="MCD19A3CMG",
                    title="MODIS MAIAC VI Daily",
                    spatial_resolution="0.05 deg",
                    temporal_resolution="Daily",
                ),
            ],
            "cmr_rest",
        )

    async def fake_verify(
        collection_concept_id: str,
        bbox: BBox | None = None,
        start: Any = None,
        end: Any = None,
        page_size: int = 20,
    ) -> GranuleVerification:
        return GranuleVerification(
            collection_concept_id=collection_concept_id,
            verified_count=6,
            total_hits=6,
            estimated_total_mb=12.5,
        )

    async def fake_caps(collection_id: str) -> HarmonyCapabilities:
        return HarmonyCapabilities(collection_id=collection_id)

    monkeypatch.setattr(toolset, "discover_collections", fake_discover)
    monkeypatch.setattr(toolset, "verify_granules", fake_verify)
    monkeypatch.setattr(toolset.harmony, "check_capabilities", fake_caps)
    return toolset


@pytest.mark.asyncio
async def test_exact_browser_message_extracts_all_slots_and_reaches_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    msg = (
        "The Central Valleys of Oaxaca, Mexico. Use the following bounding box (WGS84): "
        "west -96.95, south 16.85, east -96.55, north 17.20. I want to analyze August 2024."
    )
    slots = extract_slots_from_message(msg, {})
    assert slots["place_name"] == "Central Valleys of Oaxaca, Mexico"
    assert slots["bbox"] == {"west": -96.95, "south": 16.85, "east": -96.55, "north": 17.20}
    assert slots["crs"] == "EPSG:4326"
    assert slots["month"] == "2024-08"
    assert slots["start_date"] == "2024-08-01"
    assert slots["end_date"] == "2024-08-31"

    captured_bboxes: list[BBox | None] = []
    toolset = _make_toolset(tmp_path, monkeypatch, captured_bboxes)
    resp = await run_chat_turn(toolset, "owner", "conv-browser-exact", msg)

    assert resp.missing_slots == []
    assert "please clarify" not in resp.reply.lower()
    assert resp.plan_card is not None
    assert resp.plan_card.confirmed is False
    assert resp.plan_card.region_label == "Central Valleys of Oaxaca, Mexico"
    assert resp.plan_card.bbox.west == pytest.approx(-96.95)
    assert resp.plan_card.bbox.south == pytest.approx(16.85)
    assert resp.plan_card.bbox.east == pytest.approx(-96.55)
    assert resp.plan_card.bbox.north == pytest.approx(17.20)
    assert resp.plan_card.coverage["crs"] == "EPSG:4326"
    assert resp.plan_card.time_start.startswith("2024-08-01")
    assert resp.plan_card.time_end.startswith("2024-08-31")
    assert len(captured_bboxes) == 1
    assert captured_bboxes[0] == resp.plan_card.bbox
    assert "discovery.discover_collections" in resp.tool_activity
    assert "discovery.verify_granules" in resp.tool_activity


def test_negative_and_hemisphere_coordinates_and_natural_language_formats() -> None:
    # Negative west & south (Andes / Patagonia)
    patagonia = extract_slots_from_message(
        "Analyze Patagonia with min_lon=-73.5, min_lat=-51.2, "
        "max_lon=-72.1, max_lat=-50.0 in 2024-02.",
        {},
    )
    assert patagonia["bbox"] == {"west": -73.5, "south": -51.2, "east": -72.1, "north": -50.0}
    assert patagonia["month"] == "2024-02"
    assert patagonia["end_date"] == "2024-02-29"  # 2024 leap year

    # Reordered cardinal labels with colons and degree symbols
    reordered = extract_slots_from_message(
        "Area: Northern California. north: 41.5°, south: 38.0°, "
        "east: -120.0°, west: -124.2° during July 2024",
        {},
    )
    assert reordered["bbox"] == {"west": -124.2, "south": 38.0, "east": -120.0, "north": 41.5}
    assert reordered["place_name"] == "Northern California"
    assert reordered["month"] == "2024-07"

    # Bracketed list format
    bracketed = extract_slots_from_message(
        "Precipitation in San Francisco Bay using bbox [-122.6, 37.2, -121.8, 38.1] for 2024-01",
        {},
    )
    assert bracketed["bbox"] == {"west": -122.6, "south": 37.2, "east": -121.8, "north": 38.1}
    assert bracketed["place_name"] == "San Francisco Bay"


def test_json_bounding_boxes_and_date_ranges() -> None:
    json_obj_msg = (
        "Search land surface temperature for Nile Delta using "
        '{"west": 29.8, "south": 30.0, "east": 32.5, "north": 31.6} '
        "from 2024-07-10 through 2024-07-25"
    )
    s1 = extract_slots_from_message(json_obj_msg, {})
    assert s1["bbox"] == {"west": 29.8, "south": 30.0, "east": 32.5, "north": 31.6}
    assert s1["start_date"] == "2024-07-10"
    assert s1["end_date"] == "2024-07-25"
    assert "month" not in s1
    assert s1["place_name"] == "Nile Delta"

    json_nested = 'Find observations for {"bbox": [-77.2, -12.2, -76.8, -11.8]} in 2024-08'
    s2 = extract_slots_from_message(json_nested, {})
    assert s2["bbox"] == {"west": -77.2, "south": -12.2, "east": -76.8, "north": -11.8}
    assert s2["month"] == "2024-08"


@pytest.mark.asyncio
async def test_place_name_without_bbox_resolves_and_reaches_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured_bboxes: list[BBox | None] = []
    toolset = _make_toolset(tmp_path, monkeypatch, captured_bboxes)

    resp = await run_chat_turn(
        toolset,
        "owner",
        "conv-place-only",
        "Analyze soil moisture over Mexico City during June 2024.",
    )
    assert resp.missing_slots == []
    assert resp.plan_card is not None
    assert "Mexico City" in resp.plan_card.region_label
    assert resp.plan_card.time_start.startswith("2024-06-01")
    assert len(captured_bboxes) == 1
    assert captured_bboxes[0] is not None


@pytest.mark.asyncio
async def test_region_correction_and_slot_persistence_and_missing_geo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured_bboxes: list[BBox | None] = []
    toolset = _make_toolset(tmp_path, monkeypatch, captured_bboxes)

    # 1. Missing geography -> genuinely asks only for region, retains August 2024
    r1 = await run_chat_turn(
        toolset,
        "owner",
        "conv-multi",
        "I want to analyze August 2024 satellite observations.",
    )
    assert r1.missing_slots == ["region"]
    assert r1.slots["month"] == "2024-08"
    assert captured_bboxes == []

    # 2. User provides exact region + bbox -> persisted & immediately discovers (no repeat prompt!)
    r2 = await run_chat_turn(
        toolset,
        "owner",
        "conv-multi",
        (
            "The Central Valleys of Oaxaca, Mexico. Use the following bounding box (WGS84): "
            "west -96.95, south 16.85, east -96.55, north 17.20."
        ),
    )
    assert r2.missing_slots == []
    assert r2.plan_card is not None
    assert len(captured_bboxes) == 1
    assert captured_bboxes[0] == BBox(west=-96.95, south=16.85, east=-96.55, north=17.20)

    # 3. User corrects region to Tokyo (without supplying Tokyo bbox) -> clears stale Oaxaca bbox
    r3 = await run_chat_turn(
        toolset,
        "owner",
        "conv-multi",
        "Actually, analyze Tokyo instead for September 2024.",
    )
    assert r3.missing_slots == []
    assert r3.plan_card is not None
    assert "Tokyo" in r3.plan_card.region_label
    assert len(captured_bboxes) == 2
    assert captured_bboxes[1] is not None
    assert captured_bboxes[1].west > 100.0  # Resolved to Tokyo, NOT stuck on Oaxaca!

    # 4. Separate conversation: bbox given first, dates given on Turn 2 -> no repeated geo ask
    r4 = await run_chat_turn(
        toolset,
        "owner",
        "conv-persist-2",
        "Region is Lima, Peru. west -77.19, south -12.22, east -76.84, north -11.84.",
    )
    assert r4.missing_slots == ["time_range"]
    assert r4.slots["bbox"] == {"west": -77.19, "south": -12.22, "east": -76.84, "north": -11.84}

    r5 = await run_chat_turn(toolset, "owner", "conv-persist-2", "Use August 2024.")
    assert r5.missing_slots == []
    assert r5.plan_card is not None
    assert r5.plan_card.bbox == BBox(west=-77.19, south=-12.22, east=-76.84, north=-11.84)


@pytest.mark.asyncio
async def test_invalid_bounding_boxes_are_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    toolset = _make_toolset(tmp_path, monkeypatch)

    with pytest.raises(ValidationError):
        BBox(west=-96.0, south=16.0, east=-97.0, north=17.0)
    with pytest.raises(ValidationError):
        BBox(west=-96.0, south=18.0, east=-95.0, north=17.0)
    with pytest.raises(ValidationError):
        BBox(west=math.nan, south=16.0, east=-95.0, north=17.0)

    bad_turn = await run_chat_turn(
        toolset,
        "owner",
        "conv-bad-bbox",
        "Use bounding box west -95.0, south 18.0, east -96.5, north 17.0 for August 2024.",
    )
    assert bad_turn.missing_slots == ["bbox"]
    assert bad_turn.plan_card is None
    assert "bbox" not in toolset.store.get_conversation_slots("owner", "conv-bad-bbox")

    oob_turn = await run_chat_turn(
        toolset,
        "owner",
        "conv-oob-bbox",
        "Use bbox [-190.0, 10.0, -170.0, 95.0] for August 2024.",
    )
    assert oob_turn.missing_slots == ["bbox"]
    assert oob_turn.plan_card is None
