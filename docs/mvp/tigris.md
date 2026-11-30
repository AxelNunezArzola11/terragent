# OB-6 — Tigris Object Storage Verification & Activation Plan

Date: 2026-11-28 UTC
Status: **BLOCKED (Not Provisioned; Awaiting User Approval for Paid Bucket Creation)**
Verified Active Fallback: **`LocalHMACStore` (`services/storage/local.py`)**

## 1. Current State & Code Hardening

- Live inspection on `terragent` (`2026-11-28T02:39Z`) confirmed no `TIGRIS_BUCKET`, `AWS_ENDPOINT_URL_S3`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, or `tigris` Connector exists.
- `services/storage/tigris.py` now includes:
  - `TigrisStore.missing_env_vars()` and `TigrisStore.validate_config()` (`TigrisConfigError`).
  - SHA-256 integrity metadata attached on every `put()` (`Metadata={"sha256": ...}`).
  - Collision-safe user/job namespace keys (`<user_id>/<job_id>/<rel_path>`) with path-traversal rejection.
  - `cleanup_job(user_id, job_id, rel_paths)` helper and `select_storage_backend()` safe fallback to `LocalHMACStore`.

## 2. Complete Tigris Activation Plan (Requires Explicit User Approval)

1. **Exact Resource Required**: One private Fly.io Tigris S3-compatible bucket (e.g., `terraagent-artifacts-prod`) in organization `nunez-arzola-axel` (endpoint `https://t3.storage.dev`, region `auto`).
2. **Expected Cost / Free-Tier Conditions**: Tigris offers a free tier for small storage/egress footprints and pay-as-you-go billing beyond free limits (exact current Fly.io Tigris pricing must be confirmed on the Fly dashboard before provisioning; $0 incurred while unprovisioned).
3. **Required Credentials & Config Variables**: `STORAGE_BACKEND=tigris`, `TIGRIS_BUCKET`, `AWS_ENDPOINT_URL_S3=https://t3.storage.dev`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (stored strictly in `/home/sprite/.terraagent_secrets.env`, `chmod 600`, or Fly organization Tigris Connector).
4. **Exact Provisioning Commands (after approval)**:
   ```bash
   fly storage create --name terraagent-artifacts --org nunez-arzola-axel
   # Transfer generated TIGRIS_BUCKET / AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY securely via stdin into /home/sprite/.terraagent_secrets.env (chmod 600)
   # Set STORAGE_BACKEND=tigris and restart Sprite `web` service
   ```
5. **Security Implications**: Bucket must remain private (never public-read); all downloads use presigned S3v4 URLs capped at `ttl_s <= 900`s (`15` min) with per-user key prefixes (`<user_id>/<job_id>/...`).
6. **Rollback Procedure**: Set `STORAGE_BACKEND=local` in `/home/sprite/.terraagent_secrets.env` and restart `web`; optionally destroy the staging bucket via `fly storage destroy <bucket>` if unused.
7. **Post-Activation Tests**: Execute small fixture `put → get → sign → HTTP fetch via presigned URL → SHA-256 verify → delete` from inside `terragent`, plus cross-user isolation and recurring schedule creation (`supports_recurring=True`).
