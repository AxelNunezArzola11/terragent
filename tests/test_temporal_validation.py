"""Regression tests for Phase B general temporal range validation (up to 5 years)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from services.agent.app import create_app
from services.agent.tools import extract_slots_from_message
from services.discovery.models import Collection, GranuleVerification
from services.geo.normalize import InvalidTimeSpec, TimeSpec, normalize_timerange
from tests.auth_helpers import session_cookie_header


def test_valid_two_day_month_multi_month_leap_and_five_year_ranges() -> None:
    # 2-day window
    tr_2d = normalize_timerange(TimeSpec(start="2024-08-01", end="2024-08-02"))
    assert tr_2d.start.date().isoformat() == "2024-08-01"
    assert tr_2d.end.date().isoformat() == "2024-08-02"

    # Leap-year February month (2024 has Feb 29)
    tr_feb = normalize_timerange(TimeSpec(month="2024-02"))
    assert tr_feb.start.date().isoformat() == "2024-02-01"
    assert tr_feb.end.date().isoformat() == "2024-02-29"

    # Multi-month range across year boundary
    tr_multi = normalize_timerange(TimeSpec(start="2023-11-15", end="2024-03-10"))
    assert tr_multi.start.date().isoformat() == "2023-11-15"
    assert tr_multi.end.date().isoformat() == "2024-03-10"

    # 1-year range
    tr_1y = normalize_timerange(TimeSpec(start="2024-01-01", end="2024-12-31"))
    assert tr_1y.start.year == 2024 and tr_1y.end.year == 2024

    # 5-year calendar boundary (2020-01-01 .. 2024-12-31)
    tr_5y = normalize_timerange(TimeSpec(start="2020-01-01", end="2024-12-31"))
    assert tr_5y.start.date().isoformat() == "2020-01-01"
    assert tr_5y.end.date().isoformat() == "2024-12-31"

    # 5-year leap-day start (2020-02-29 .. 2025-02-28)
    tr_leap_5y = normalize_timerange(TimeSpec(start="2020-02-29", end="2025-02-28"))
    assert tr_leap_5y.start.date().isoformat() == "2020-02-29"
    assert tr_leap_5y.end.date().isoformat() == "2025-02-28"


@pytest.mark.parametrize(
    "spec",
    [
        TimeSpec(start="2020-01-01", end="2025-01-02"),
        TimeSpec(start="2019-01-01", end="2025-01-01"),
        TimeSpec(start="2020-02-29", end="2025-03-01"),
        TimeSpec(
            trailing_days=1900,
            reference_now=datetime(2025, 1, 1, tzinfo=UTC),
        ),
    ],
)
def test_rejects_requests_exceeding_five_years_without_truncation(spec: TimeSpec) -> None:
    with pytest.raises(InvalidTimeSpec) as exc_info:
        normalize_timerange(spec)
    assert "5-year maximum" in exc_info.value.message


@pytest.mark.parametrize(
    ("spec", "tz"),
    [
        (TimeSpec(start="2024-09-01", end="2024-08-01"), "UTC"),
        (TimeSpec(start="2024-02-30", end="2024-03-05"), "UTC"),
        (TimeSpec(month="2024-13"), "UTC"),
        (TimeSpec(month="2024-08"), "Not/ATimezone"),
    ],
)
def test_rejects_invalid_or_reversed_date_ranges(spec: TimeSpec, tz: str) -> None:
    with pytest.raises(InvalidTimeSpec):
        normalize_timerange(spec, tz=tz)


def test_chat_and_plan_extract_and_enforce_five_year_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    slots = extract_slots_from_message(
        "Analyze NDVI for Oaxaca, Mexico from 2020-01-01 to 2024-12-31", {}
    )
    assert slots["start_date"] == "2020-01-01"
    assert slots["end_date"] == "2024-12-31"

    app = create_app(
        db_path=tmp_path / "temporal.db",
        storage_root=tmp_path / "runs",
        hmac_key="hmac-secret-key",
    )

    async def fake_discover(*args, **kwargs):
        return (
            [
                Collection(
                    concept_id="C2631828309-LPCLOUD",
                    short_name="VNP13A3",
                    title="VIIRS Monthly Vegetation Indices NDVI",
                    temporal_resolution="Monthly",
                )
            ],
            "cmr_rest",
        )

    async def fake_verify(cid: str, **kwargs):
        return GranuleVerification(
            collection_concept_id=cid, verified_count=20, total_hits=60, estimated_total_mb=900.0
        )

    monkeypatch.setattr(app.state.toolset, "discover_collections", fake_discover)
    monkeypatch.setattr(app.state.toolset, "verify_granules", fake_verify)

    client = TestClient(app)
    headers = session_cookie_header(app, "researcher-1")

    # Exceeding 5 years via /api/plan returns 400 with explanation
    r_over = client.post(
        "/api/plan",
        headers=headers,
        json={
            "place_name": "Oaxaca, Mexico",
            "start_date": "2018-01-01",
            "end_date": "2024-12-31",
            "scientific_intent": "NDVI vegetation",
        },
    )
    assert r_over.status_code == 400
    assert "5-year maximum" in r_over.json()["detail"]

    # Exceeding 5 years via /api/chat returns helpful explanation asking to narrow date range
    r_chat_over = client.post(
        "/api/chat",
        headers=headers,
        json={"message": ("Analyze NDVI for Oaxaca, Mexico from 2018-01-01 to 2024-12-31.")},
    )
    assert r_chat_over.status_code == 200
    body_over = r_chat_over.json()
    assert body_over["plan_card"] is None
    assert "time_range" in body_over["missing_slots"]
    assert "5-year maximum" in body_over["reply"]
