"""Live synthetic smoke verification for TerraAgent Tigris S3 integration (`terrabase`).

Run inside the `terragent` Sprite using the project's virtualenv:
  /home/sprite/terraagent/.venv/bin/python scripts/verify_tigris_live.py

Outputs structured JSON with test verdicts and non-secret metadata only.
Never prints credentials or signed URL query strings.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import httpx
from botocore.exceptions import ClientError
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.storage.tigris import TigrisStore, select_storage_backend  # noqa: E402


def _tamper_signature(signed_url: str) -> str:
    parsed = urlparse(signed_url)
    params = parse_qs(parsed.query, keep_blank_values=True)
    sig = params.get("X-Amz-Signature", [""])[0]
    if not sig:
        raise RuntimeError("Presigned URL did not contain X-Amz-Signature")
    flipped = ("0" if sig[-1] != "0" else "1") if sig else "0"
    params["X-Amz-Signature"] = [sig[:-1] + flipped]
    new_query = urlencode(params, doseq=True)
    return urlunparse(parsed._replace(query=new_query))


def main() -> int:
    secrets_file = Path(
        os.getenv("TERRAAGENT_SECRETS_FILE", "/home/sprite/.terraagent_secrets.env")
    )
    if secrets_file.is_file():
        load_dotenv(secrets_file, override=False)

    store = select_storage_backend()
    if not isinstance(store, TigrisStore):
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": f"Expected TigrisStore, got {type(store).__name__}",
                    "missing_env_vars": TigrisStore.missing_env_vars(),
                },
                indent=2,
            )
        )
        return 1

    job_id = f"tigris-smoke-{uuid.uuid4().hex[:8]}"
    user_a = "tigris-smoke-user-a"
    user_b = "tigris-smoke-user-b"
    payload = f"terraagent-tigris-synthetic-probe-{job_id}".encode("utf-8")
    expected_sha = hashlib.sha256(payload).hexdigest()

    results: dict[str, object] = {
        "bucket": store.bucket,
        "endpoint_url": store.endpoint_url,
        "region_name": store.region_name,
        "supports_recurring": store.supports_recurring,
        "job_id": job_id,
    }

    uploaded_probe = False
    uploaded_cleanup = False
    try:
        # 1. Upload synthetic objects
        probe_key = store.put(user_a, job_id, "probe.txt", payload)
        uploaded_probe = True
        cleanup_key = store.put(user_a, job_id, "cleanup.txt", b"cleanup-probe-bytes")
        uploaded_cleanup = True
        assert probe_key == f"{user_a}/{job_id}/probe.txt"
        assert cleanup_key == f"{user_a}/{job_id}/cleanup.txt"
        results["upload_ok"] = True

        # 2. Retrieve object
        fetched = store.get(user_a, job_id, "probe.txt")
        assert fetched == payload, "Retrieved bytes did not match uploaded payload"
        results["retrieve_ok"] = True

        # 3. SHA-256 checksum & S3 metadata verification
        assert store.verify_checksum(user_a, job_id, "probe.txt", expected_sha) is True
        head = store._s3.head_object(Bucket=store.bucket, Key=probe_key)
        head_sha = head.get("Metadata", {}).get("sha256", "")
        assert head_sha == expected_sha, f"Expected metadata sha256 {expected_sha}, got {head_sha}"
        results["sha256_verified"] = True

        # 4. Signed URL generation + TTL cap enforcement
        signed_url = store.sign(user_a, job_id, "probe.txt", ttl_s=60)
        capped_url = store.sign(user_a, job_id, "probe.txt", ttl_s=3600)
        capped_qs = parse_qs(urlparse(capped_url).query)
        assert capped_qs.get("X-Amz-Expires") == ["900"], "TTL must be capped at 900s"
        results["signed_url_ttl_capped_900s"] = True

        # 5. Authorized retrieval via signed URL
        with httpx.Client(timeout=20.0) as client:
            auth_resp = client.get(signed_url)
            assert auth_resp.status_code == 200, (
                f"Authorized fetch returned {auth_resp.status_code}"
            )
            assert hashlib.sha256(auth_resp.content).hexdigest() == expected_sha
            results["authorized_signed_get_status"] = auth_resp.status_code

            # 6a. Direct unauthenticated bucket URL rejected (private bucket)
            direct_url = f"{store.endpoint_url.rstrip('/')}/{store.bucket}/{probe_key}"
            direct_resp = client.get(direct_url)
            assert direct_resp.status_code in (401, 403), (
                f"Private bucket URL unexpectedly returned {direct_resp.status_code}"
            )
            results["unauthenticated_direct_get_status"] = direct_resp.status_code

            # 6b. Tampered presigned URL rejected
            tampered_resp = client.get(_tamper_signature(signed_url))
            assert tampered_resp.status_code == 403, (
                f"Tampered signature unexpectedly returned {tampered_resp.status_code}"
            )
            results["tampered_signed_get_status"] = tampered_resp.status_code

            # 6c. Expired presigned URL rejected
            short_url = store.sign(user_a, job_id, "probe.txt", ttl_s=1)
            time.sleep(2.5)
            expired_resp = client.get(short_url)
            assert expired_resp.status_code == 403, (
                f"Expired signed URL unexpectedly returned {expired_resp.status_code}"
            )
            results["expired_signed_get_status"] = expired_resp.status_code

        # 6d. Cross-user isolation & namespace traversal rejection
        assert store.exists(user_b, job_id, "probe.txt") is False
        cross_user_rejected = False
        try:
            store.get(user_b, job_id, "probe.txt")
        except ClientError:
            cross_user_rejected = True
        assert cross_user_rejected, "Cross-user get did not raise ClientError"

        traversal_rejected = False
        try:
            store.get(user_b, f"../{user_a}/{job_id}", "probe.txt")
        except ValueError:
            traversal_rejected = True
        assert traversal_rejected, "Namespace traversal did not raise ValueError"
        results["cross_user_isolated"] = True
        results["traversal_rejected"] = True

        # 7. Delete objects (single delete + job cleanup)
        assert store.delete(user_a, job_id, "probe.txt") is True
        uploaded_probe = False
        assert store.cleanup_job(user_a, job_id, ["cleanup.txt"]) == 1
        uploaded_cleanup = False
        results["delete_ok"] = True

        # 8. Verify deletion
        assert store.exists(user_a, job_id, "probe.txt") is False
        assert store.exists(user_a, job_id, "cleanup.txt") is False
        with httpx.Client(timeout=20.0) as client:
            post_del_resp = client.get(signed_url)
            assert post_del_resp.status_code in (403, 404), (
                f"Post-delete fetch returned {post_del_resp.status_code}"
            )
            results["post_delete_signed_get_status"] = post_del_resp.status_code

        results["ok"] = True
        print(json.dumps(results, indent=2))
        return 0
    finally:
        if uploaded_probe:
            store.delete(user_a, job_id, "probe.txt")
        if uploaded_cleanup:
            store.delete(user_a, job_id, "cleanup.txt")


if __name__ == "__main__":
    raise SystemExit(main())
