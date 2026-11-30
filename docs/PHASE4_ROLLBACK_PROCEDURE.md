# TerraAgent — Phase 4 Deployment & Rollback Procedure

Date: 2026-11-29 UTC  
Target Environment: Existing Fly.io Sprite `terragent` (`sprite-c806a23e-ee4b-4c7b-bd00-97e04b860e63`, organization `nunez-arzola-axel`)  
Baseline Preserved Checkpoint: **`v12`** (`phase3-vnp13a3-e2e-live-verified`)  
Pre-Phase-4 Deployment Checkpoint Created: **`v20`** (`phase4-predeployment-20261129`)  
Pre-Phase-4 SQLite Consistent Backup: `/home/sprite/backups/phase4-predeploy-20261129/terraagent_state.db` (`180,224` bytes, `PRAGMA integrity_check: ok`)

---

## 1. Non-Negotiable Checkpoint Preservation Rules

1. **NEVER delete, modify, or overwrite checkpoint `v12`** (verified Phase 3 live `VNP13A3` scientific workflow + Tigris `terrabase` E2E snapshot).
2. Always create a dedicated pre-deployment checkpoint immediately before syncing any Phase 4 files:
   ```bash
   sprite checkpoint list -s terragent
   sprite checkpoint create -s terragent --comment "phase4-predeployment-$(date -u +%Y%m%d)"
   ```
3. Before modifying `/home/sprite/terraagent/runs/terraagent_state.db` on boot, back up the existing Phase 3 SQLite database (and WAL/SHM files if present):
   ```bash
   sprite exec -s terragent -- bash -lc '
     mkdir -p /home/sprite/backups &&
     cp -a /home/sprite/terraagent/runs/terraagent_state.db* /home/sprite/backups/
   '
   ```
4. Never overwrite `/home/sprite/.terraagent_secrets.env` wholesale, never inspect or alter `~/.sprites/keyring/`, and never remove Fly `url-auth: sprite`.

---

## 2. Database Upgrade Safety & Compatibility

- Phase 4 schema initialization (`StateStore._init_schema`) applies only additive, idempotent `ALTER TABLE` statements (`PRAGMA table_info`) and `CREATE TABLE IF NOT EXISTS revoked_sessions`:
  - `tasks`: adds `stage`, `stage_events`, `artifacts`, `scientific_summary`, `validation_status`, `started_at`, `completed_at`.
  - `execution_metrics`: adds `queue_delay_s`, `download_duration_s`, `validation_duration_s`, `upload_duration_s`, `planning_duration_s`.
  - `revoked_sessions`: `(jti TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)`.
- **Verified locally** against an exact clone of the live `v12` SQLite database (`conv-live-oaxaca-01`, `plan-bac8e5ea389c`, `job-vnp13a3-oaxaca-202408`) across repeated restarts with zero data loss.

---

## 3. Rollback Procedure to Checkpoint `v12`

Execute these exact commands if any post-deployment health, auth, storage, or UI check fails:

```bash
# 1. Verify v12 is present
sprite checkpoint list -s terragent

# 2. Restore the Sprite overlay cleanly to v12 (code + runtime DB/assets)
sprite restore -s terragent v12

# 3. Restart the Sprite-managed Uvicorn web service
sprite exec -s terragent -- sprite-env services restart web

# 4. Verify Phase 3 service & health recovery (single Uvicorn worker, Tigris active)
sprite exec -s terragent -- sprite-env services list
sprite exec -s terragent -- curl -sf http://127.0.0.1:8080/health
sprite exec -s terragent -- tail -n 50 /.sprite/logs/services/web.log
```

**Notes:**
- Private Tigris bucket `terrabase` (`https://t3.storage.dev`) and Fly Connector policies (`MODEL_CONNECTOR`, `OLLAMA_CONNECTOR`) live outside the Sprite overlay and remain intact across `sprite restore v12`.
- Restoring `v12` restores the exact Phase 3 code and SQLite snapshot without touching `terrabase` objects uploaded during Phase 3.
