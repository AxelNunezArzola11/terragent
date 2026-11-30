"""Step 4 earthaccess download guard, checksum, resume, and manifest tests."""

from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest

from services.data.earthaccess_client import (
    ChecksumMismatch,
    EarthaccessClient,
    EDLSession,
    RefusedFetch,
)
from services.data.manifest import read_manifest, write_manifest
from services.discovery.models import Granule

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_manifest_round_trip(tmp_path: Path) -> None:
    sample = read_manifest(FIXTURES / "manifest.example.json")
    out = tmp_path / "manifest.json"
    write_manifest(out, sample)
    reloaded = read_manifest(out)
    assert reloaded == sample


def test_refuses_global_unsubsetted_or_oversized_fetch(tmp_path: Path) -> None:
    ea = EarthaccessClient(max_granules_per_job=2, max_total_mb=50.0)
    session = EDLSession(user_id="u1", authenticated=True)
    g = Granule(
        concept_id="G1",
        collection_concept_id="C1",
        title="Global granule",
        size_mb=10.0,
        data_urls=["https://example.org/global.hdf"],
    )
    with pytest.raises(RefusedFetch):
        ea.download(session, g, tmp_path, is_global_unsubsetted=True)

    big_granule = Granule(
        concept_id="G2",
        collection_concept_id="C1",
        title="Big granule",
        size_mb=150.0,
        data_urls=["https://example.org/big.hdf"],
    )
    with pytest.raises(RefusedFetch):
        ea.download(session, big_granule, tmp_path)


def test_checksum_mismatch_fails_and_cleans_file(tmp_path: Path) -> None:
    payload = b"corrupted-granule-bytes"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        ea = EarthaccessClient(http_client=http)
        session = EDLSession(user_id="u1", authenticated=True)
        g = Granule(
            concept_id="G-bad",
            collection_concept_id="C1",
            title="Bad checksum",
            size_mb=0.01,
            data_urls=["https://example.org/data.hdf"],
            checksum="0" * 64,
        )
        with pytest.raises(ChecksumMismatch):
            ea.download(session, g, tmp_path)
        assert not (tmp_path / "data.hdf").exists()


def test_download_retries_resume_and_dedup(tmp_path: Path) -> None:
    full_bytes = b"hello-earthdata-granule"
    expected_sha = hashlib.sha256(full_bytes).hexdigest()
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, text="transient")
        return httpx.Response(200, content=full_bytes)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        ea = EarthaccessClient(http_client=http)
        session = EDLSession(user_id="u1", authenticated=True)
        g = Granule(
            concept_id="G-ok",
            collection_concept_id="C1",
            title="Good granule",
            size_mb=0.01,
            data_urls=["https://example.org/good.hdf"],
            checksum=expected_sha,
        )
        res = ea.download(session, g, tmp_path, sleep_fn=lambda _: None)
        assert res.sha256 == expected_sha
        assert attempts["count"] == 2

        # Second call deduplicates by content identity without HTTP call
        res2 = ea.download(session, g, tmp_path)
        assert res2.deduped is True
        assert attempts["count"] == 2
