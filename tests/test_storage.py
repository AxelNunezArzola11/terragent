"""Step 6 storage abstraction (LocalHMAC + mocked Tigris S3) and reports tests."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from services.agent.app import create_app
from services.storage.abstract import AbstractStore
from services.storage.local import LocalHMACStore, verify_hmac_sig
from services.storage.reports import build_provenance, build_report
from services.storage.tigris import TigrisStore
from tests.auth_helpers import session_cookie_header


class FakeS3Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.metadata: dict[tuple[str, str], dict] = {}

    def put_object(
        self,
        Bucket: str,
        Key: str,
        Body: bytes,
        Metadata: dict | None = None,
    ) -> None:
        self.objects[(Bucket, Key)] = Body
        self.metadata[(Bucket, Key)] = Metadata or {}

    def get_object(self, Bucket: str, Key: str) -> dict[str, io.BytesIO]:
        if (Bucket, Key) not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "Not Found"}}, "GetObject")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}

    def generate_presigned_url(self, ClientMethod: str, Params: dict, ExpiresIn: int) -> str:
        return (
            f"https://t3.storage.dev/{Params['Bucket']}/{Params['Key']}?X-Amz-Expires={ExpiresIn}"
        )

    def delete_object(self, Bucket: str, Key: str) -> None:
        self.objects.pop((Bucket, Key), None)

    def head_object(self, Bucket: str, Key: str) -> dict:
        if (Bucket, Key) not in self.objects:
            raise ClientError({"Error": {"Code": "404", "Message": "Not Found"}}, "HeadObject")
        return {}


def test_tigris_store_mocked_round_trip_and_checksum() -> None:
    store = TigrisStore(bucket="test-bucket", s3_client=FakeS3Client())
    payload = b"scientific-netcdf-bytes"
    sha = hashlib.sha256(payload).hexdigest()

    key = store.put("alice", "job-1", "out.nc", payload)
    assert key == "alice/job-1/out.nc"
    assert store.exists("alice", "job-1", "out.nc") is True
    assert store.get("alice", "job-1", "out.nc") == payload
    assert store.verify_checksum("alice", "job-1", "out.nc", sha) is True

    # Cross-user access must not resolve alice's object
    assert store.exists("bob", "job-1", "out.nc") is False
    with pytest.raises(ClientError):
        store.get("bob", "job-1", "out.nc")

    signed = store.sign("alice", "job-1", "out.nc", ttl_s=900)
    assert "X-Amz-Expires=900" in signed
    capped = store.sign("alice", "job-1", "out.nc", ttl_s=3600)
    assert "X-Amz-Expires=900" in capped

    store.delete("alice", "job-1", "out.nc")
    assert store.exists("alice", "job-1", "out.nc") is False


def test_tigris_bucket_name_and_region_env_resolution(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TIGRIS_BUCKET", raising=False)
    monkeypatch.setenv("BUCKET_NAME", "terrabase")
    monkeypatch.setenv("AWS_REGION", "auto")
    monkeypatch.setenv("AWS_ENDPOINT_URL_S3", "https://t3.storage.dev")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-ak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-sk")

    assert TigrisStore.missing_env_vars() == []
    store = TigrisStore(s3_client=FakeS3Client())
    assert store.bucket == "terrabase"
    assert store.region_name == "auto"
    assert store.endpoint_url == "https://t3.storage.dev"


def test_build_key_rejects_user_and_job_traversal() -> None:
    with pytest.raises(ValueError):
        AbstractStore.build_key("../alice", "job-1", "out.nc")
    with pytest.raises(ValueError):
        AbstractStore.build_key("alice", "job-1/other", "out.nc")
    with pytest.raises(ValueError):
        AbstractStore.build_key("alice", "..", "out.nc")


def test_local_hmac_store_signing_expiry_and_traversal(tmp_path: Path) -> None:
    store = LocalHMACStore(root_dir=tmp_path, hmac_key="test-hmac-secret")
    payload = b"report-json-bytes"
    store.put("alice", "job-2", "report.json", payload)
    assert store.supports_recurring is False

    url = store.sign("alice", "job-2", "report.json", ttl_s=60)
    query = url.split("?")[1]
    params = dict(part.split("=") for part in query.split("&"))
    exp = int(params["exp"])
    sig = params["sig"]

    assert verify_hmac_sig("test-hmac-secret", "job-2", "report.json", exp, sig) is True
    assert (
        verify_hmac_sig("test-hmac-secret", "job-2", "report.json", exp, sig, now=exp + 10) is False
    )
    assert verify_hmac_sig("test-hmac-secret", "job-2", "../../etc/passwd", exp, sig) is False

    with pytest.raises(ValueError):
        store.put("alice", "job-2", "../escape.txt", b"bad")


def test_degraded_local_storage_blocks_recurring_and_serves_signed_dl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TERRAAGENT_SECRETS_FILE", str(tmp_path / "no_secrets.env"))
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    app = create_app(
        db_path=tmp_path / "app.db",
        storage_root=tmp_path / "runs",
        hmac_key="dl-secret-key",
    )
    app.state.storage.put("alice", "job-dl", "summary.json", b'{"ok": true}')
    signed_url = app.state.storage.sign("alice", "job-dl", "summary.json", ttl_s=300)

    client = TestClient(app)
    alice_hdr = session_cookie_header(app, "alice")
    bob_hdr = session_cookie_header(app, "bob")
    r_dl = client.get(signed_url, headers=alice_hdr)
    assert r_dl.status_code == 200
    assert r_dl.content == b'{"ok": true}'

    # Another user cannot fetch alice's file even with the URL
    r_other = client.get(signed_url, headers=bob_hdr)
    assert r_other.status_code == 404

    # Recurring schedule blocked on degraded local backend unless explicitly opted in
    r_sched = client.post(
        "/api/schedules",
        headers=alice_hdr,
        json={
            "name": "Daily Oaxaca",
            "collection_id": "C2565807736-LPCLOUD",
            "region_label": "Oaxaca",
            "bbox": [-98.5, 15.6, -93.8, 18.7],
            "confirmed": True,
        },
    )
    assert r_sched.status_code == 409


def test_report_and_provenance_emit(tmp_path: Path) -> None:
    rep = build_report(
        job_id="job-1",
        status="succeeded",
        coverage={"region": "Oaxaca"},
        decisions=["Selected earthaccess_local because Harmony unsupported"],
        out_path=tmp_path / "report.json",
    )
    prov = build_provenance(
        manifest_ref="manifest.json",
        collection_id="C2565807736-LPCLOUD",
        granule_ids=["G1"],
        steps=[
            {
                "tool": "vegetation_ndvi",
                "version": "0.1.0",
                "params": {},
                "at": "2026-11-27T00:00:00Z",
            }
        ],
        outputs=[{"path": "out.nc", "sha256": "abc"}],
        out_path=tmp_path / "provenance.json",
    )
    assert rep.job_id == "job-1"
    assert prov.inputs["collection_id"] == "C2565807736-LPCLOUD"
    assert (tmp_path / "report.json").exists()
    assert (tmp_path / "provenance.json").exists()
