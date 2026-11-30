# TerraAgent — Infrastructure and Storage Report

Date: 2026-11-28 UTC  
Sprite: `terragent` (`sprite-c806a23e-ee4b-4c7b-bd00-97e04b860e63`, org `nunez-arzola-axel`)  
Public URL: `https://terragent-b6zq4.sprites.app` (`url-auth: sprite`)  
Active Checkpoint: `v10` (`tigris-terrabase-live-verified`)

---

## 1. Sprite Configuration & Checkpoints

| Property | Observed Value |
|---|---|
| Organization | `nunez-arzola-axel` |
| Sprite Name & ID | `terragent` / `sprite-c806a23e-ee4b-4c7b-bd00-97e04b860e63` |
| Runtime Service | `web` (`uvicorn services.agent.app:app --host 0.0.0.0 --port 8080`, `http_port: 8080`) |
| Secrets File | `/home/sprite/.terraagent_secrets.env` (`chmod 600`, `sprite:sprite`, 19 keys) |
| Checkpoints Preserved | `v1` (`initial checkpoint`), `v2` (`pre-terraagent-mvp-deploy`), `v3` (`terraagent-mvp-live-verified`), `v8` (`pre-tigris-terrabase-code`), `v10` (`tigris-terrabase-live-verified`) |
| Scientific Libraries on Sprite | `pyproj 3.8.0`, `netCDF4 1.7.5.1.post1`, `h5py 3.16.0`, `rasterio 1.5.2`, `rioxarray 0.25.1`, `xarray 2026.9.0` (plus `earthaccess 1.0.0`, `boto3 1.43.117`) |

- System keyring hardening for `~/.sprites/keyring/` was untouched per explicit directive and remains queued for final pre-production hardening.

---

## 2. Tigris (`terrabase`) Integration & Fallback Policy

- **Bucket Status**: Confirmed via `flyctl storage status terrabase`: `Status: created`, `Public: False`.
- **S3 Configuration**:
  - Bucket resolved from `TIGRIS_BUCKET` or `BUCKET_NAME` (`terrabase`).
  - Region resolved from `AWS_REGION` (`auto`).
  - Endpoint resolved from `AWS_ENDPOINT_URL_S3` (configured to `https://fly.storage.tigris.dev` in Sprite runtime from `.env`; canonical default `https://t3.storage.dev` also supported).
  - Signature version enforced as AWS SigV4 (`Config(signature_version="s3v4")`).
- **Security & Integrity Controls (`services/storage/tigris.py` & `services/storage/abstract.py`)**:
  - `AbstractStore.build_key()` enforces `<user_id>/<job_id>/<rel_path>` namespacing and rejects empty segments, `.`, `/`, `\`, or `..` traversal in `user_id`, `job_id`, or `rel_path`.
  - Every `put()` attaches `Metadata={"sha256": <hex>}` and `verify_checksum()` streams SHA-256 verification on `get()`.
  - `sign()` caps presigned URL TTL strictly to `1..900` seconds (`15` min).
  - `cleanup_job()` deletes artifacts under user/job prefixes cleanly.
- **Explicit Fallback Policy (No Silent Cloud Pretense)**:
  - `select_storage_backend()` selects `TigrisStore` ONLY when `STORAGE_BACKEND=tigris` and `TigrisStore.missing_env_vars()` is empty and S3 client init succeeds.
  - Otherwise it selects `LocalHMACStore` (`storage_backend="local_hmac"`, `supports_recurring=False`), which visibly surfaces degraded status on `/health` and rejects `POST /api/schedules` with HTTP `409` (`StorageDegradedError`) unless `allow_local_degraded=true` is explicitly requested.

---

## 3. Live `terrabase` Storage Verification Results (2026-11-28 UTC)

Tested directly from inside `terragent` (`v10`) using synthetic job `tigris-smoke-cffadaec` (`16,384`-byte object `probe.bin` + `cleanup.txt`, fully deleted at completion; no signed URLs or credentials logged):

| Verification Step | Observed Measurement / Verdict |
|---|---|
| `/health` endpoint | `{"status":"ok","storage_backend":"tigris","supports_recurring":true}` (HTTP `200`) |
| Upload (`put`) | **PASS** — `16,384` bytes in **`219.86 ms`** (**`72.77 KB/s`**) |
| Retrieve (`get`) | **PASS** — `16,384` bytes exact match in **`48.42 ms`** (**`330.42 KB/s`**) |
| SHA-256 & S3 Metadata | **PASS** — `verify_checksum()` `True`; `head_object` `Metadata["sha256"]` matched (`17b708bb630f98bd...`) |
| Presigned URL generation & TTL cap | **PASS** — `sign(..., ttl_s=3600)` capped at `X-Amz-Expires=900` |
| Authorized retrieval via signed URL | **PASS** — HTTP **`200`** in **`145.68 ms`**, downloaded SHA-256 matched uploaded bytes |
| Unauthenticated direct bucket URL | **PASS (Rejected)** — HTTP **`403`** (private bucket confirmed) |
| Tampered signature URL | **PASS (Rejected)** — HTTP **`403`** |
| Expired presigned URL (`ttl_s=1` + `2.5s` wait) | **PASS (Rejected)** — HTTP **`403`** |
| Cross-user isolation & namespace traversal | **PASS** — `exists("tigris-smoke-user-b", ...)` is `False`; `get()` raised `ClientError`; `../` `job_id` raised `ValueError` |
| Object deletion & job cleanup | **PASS** — `delete()` `True`, `cleanup_job()` deleted `1`, `exists()` `False`, post-delete signed GET returned HTTP **`404`** |

---

## 4. Recovery & Execution Limits Validation (`terragent` `v10`)

Verified live against `http://127.0.0.1:8080` (with isolated temporary DB test for startup crash simulation, followed by full cleanup preserving `conv-live-oaxaca-01` and `plan-bac8e5ea389c`):

- **`GET /api/limits`**: Exposed `wall_min: 30`, `max_files_per_task: 20`, `max_download_mb: 100.0`, `max_concurrent_tasks: 2`, `provider_timeout_s: 30.0`, `provider_max_retries: 2`, `max_tokens: 500000`, `max_spend_usd: 5.0`.
- **Budget Enforcement (`POST /api/confirm`)**: Over files (`25 > 20`) → **`422`**; over download MB (`125 > 100`) → **`422`**; over wall min (`40 > 30`) → **`422`**.
- **Concurrency & Idempotency**: Confirming 2 valid plans succeeded (`200`, `200`); 3rd concurrent confirm rejected with HTTP **`429`**; replay of confirm with same `X-Idempotency-Key` returned `200` with `deduped: true` and same `job_id`.
- **Cancel Temp Scratch Cleanup**: Canceling job 1 (`POST /api/jobs/{id}/cancel`) removed synthetic scratch `runs/.../tmp/partial.h5.part` and freed the concurrency slot so the 3rd plan confirmed (`200`).
- **Startup Interrupted-Task Recovery & Retry**: Seeding a `running` task into SQLite and calling `create_app()` recovered `1` task (`state="failed"`, error code `interrupted_on_restart`); two sequential calls to `POST /api/jobs/{id}/retry` returned HTTP `200` (`state="queued"`) with `total_jobs_after_retries=1`.
- **Provider Timeout & Retries**: Verified locally in unit tests (`test_ob11_wall_timeout_enforced_and_cleans_temp_files` `0.05s` timeout + scratch deletion; `test_priority_e_ollama_402_billing_state_and_retry_limits` max 1 retry on 429 and 0 retries on 402). Not triggered artificially against OpenRouter upstream so no unnecessary upstream latency/rate hits occurred.
