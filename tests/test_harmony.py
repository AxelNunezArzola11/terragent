"""Step 5 NASA Harmony capabilities, submit/poll/cancel tests."""

from __future__ import annotations

import httpx
import pytest

from services.data.harmony_client import HarmonyClient, HarmonyOp
from services.discovery.models import BBox, TerraAgentError


@pytest.mark.asyncio
async def test_harmony_capabilities_selection_and_refusal() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        cid = request.url.params.get("collectionId", "")
        if cid == "C2565807736-LPCLOUD":
            return httpx.Response(
                200,
                json={
                    "collectionId": cid,
                    "capabilities": {
                        "subsetting": {"bbox": False, "temporal": False, "variable": False},
                        "services": [],
                    },
                },
            )
        if cid == "C2938664585-NSIDC_CPRD":
            return httpx.Response(
                200,
                json={
                    "collectionId": cid,
                    "capabilities": {
                        "subsetting": {"bbox": True, "temporal": True, "variable": True},
                        "outputFormats": ["image/tiff", "application/x-netcdf4"],
                        "services": [{"name": "harmony/netcdf-to-zarr"}],
                    },
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = HarmonyClient(http_client=http)
        mcd_caps = await client.check_capabilities("C2565807736-LPCLOUD")
        assert mcd_caps.supports_subsetting is False

        smap_caps = await client.check_capabilities("C2938664585-NSIDC_CPRD")
        assert smap_caps.supports_subsetting is True
        assert "image/tiff" in smap_caps.output_formats

        with pytest.raises(TerraAgentError) as exc_info:
            await client.submit("C2565807736-LPCLOUD", HarmonyOp())
        assert exc_info.value.code == "harmony_unsupported"


@pytest.mark.asyncio
async def test_harmony_submit_poll_and_cancel_transitions() -> None:
    poll_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/capabilities"):
            return httpx.Response(
                200,
                json={
                    "capabilities": {
                        "subsetting": {"bbox": True, "temporal": True, "variable": True},
                        "outputFormats": ["image/tiff"],
                    }
                },
            )
        if "coverage/rangeset" in request.url.path:
            return httpx.Response(200, json={"jobID": "hjob-999", "status": "accepted"})
        if request.url.path == "/jobs/hjob-999":
            poll_count["n"] += 1
            if poll_count["n"] == 1:
                return httpx.Response(200, json={"status": "running", "message": "In progress"})
            return httpx.Response(
                200,
                json={
                    "status": "successful",
                    "links": [
                        {"rel": "data", "href": "https://harmony.earthdata.nasa.gov/res/out.tif"}
                    ],
                },
            )
        if request.url.path == "/jobs/hjob-999/cancel":
            return httpx.Response(200, json={"status": "canceled", "message": "User canceled"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = HarmonyClient(http_client=http)
        job = await client.submit(
            "C2938664585-NSIDC_CPRD",
            HarmonyOp(bbox=BBox(west=-97.0, south=16.5, east=-96.5, north=17.2)),
            bearer_token="test-token",
        )
        assert job.id == "hjob-999"

        st1 = await client.poll("hjob-999")
        assert st1.status == "running"
        st2 = await client.poll("hjob-999")
        assert st2.status == "succeeded"
        assert len(st2.result_urls) == 1

        canceled = await client.cancel("hjob-999")
        assert canceled.status == "canceled"
