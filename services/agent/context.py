"""SQLite WAL state store and §3.3 per-user EDL credential encryption."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from services.agent.schemas import JobState

METRIC_STATUSES = (
    "planned",
    "awaiting_confirmation",
    "running",
    "completed",
    "failed",
    "cancelled",
)


def _derive_user_fernet(kek_bytes: bytes, salt_b64: str) -> Fernet:
    """Derive a per-user Fernet key from platform KEK + per-user random salt."""
    salt = base64.urlsafe_b64decode(salt_b64.encode("ascii"))
    digest = hashlib.pbkdf2_hmac("sha256", kek_bytes, salt, 100_000, dklen=32)
    return Fernet(base64.urlsafe_b64encode(digest))


class OptimisticLockError(Exception):
    """Raised when a schedule update hits a stale version number."""


class StateStore:
    """SQLite WAL state store enforcing per-user isolation and idempotency."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        kek: str | None = None,
    ) -> None:
        resolved = db_path or os.getenv("STATE_DB_PATH", "runs/terraagent_state.db")
        self.db_path = Path(resolved)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        raw_kek = kek or os.getenv("LOCAL_DL_HMAC_KEY") or "dev-ephemeral-kek-change-in-prod"
        self._kek_bytes = raw_kek.encode("utf-8")
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self._conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA synchronous=NORMAL;")
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA busy_timeout=5000;")
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                user_id TEXT NOT NULL,
                id TEXT NOT NULL,
                slots TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, id)
            );

            CREATE TABLE IF NOT EXISTS plans (
                plan_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                conversation_id TEXT NOT NULL,
                payload TEXT NOT NULL,
                confirmed INTEGER NOT NULL DEFAULT 0,
                confirmed_job_id TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                plan_id TEXT,
                definition TEXT NOT NULL,
                state TEXT NOT NULL,
                idempotency_key TEXT UNIQUE NOT NULL,
                progress_pct INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL DEFAULT '',
                result_urls TEXT NOT NULL DEFAULT '[]',
                manifest_path TEXT,
                report_path TEXT,
                provenance_path TEXT,
                errors TEXT NOT NULL DEFAULT '[]',
                stage TEXT NOT NULL DEFAULT 'accepted',
                stage_events TEXT NOT NULL DEFAULT '[]',
                artifacts TEXT NOT NULL DEFAULT '[]',
                scientific_summary TEXT,
                validation_status TEXT NOT NULL DEFAULT 'unverified',
                started_at TEXT,
                completed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS schedules (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                definition TEXT NOT NULL,
                tz TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'active',
                version INTEGER NOT NULL DEFAULT 1,
                last_run_at TEXT,
                next_run_at TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY,
                schedule_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                run_key TEXT UNIQUE NOT NULL,
                state TEXT NOT NULL,
                attempt INTEGER NOT NULL DEFAULT 1,
                history TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS manifest_index (
                job_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                path TEXT NOT NULL,
                checksum TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS edl_credentials (
                user_id TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                encrypted_password TEXT NOT NULL,
                salt TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS execution_metrics (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                tenant_hash TEXT NOT NULL,
                provider TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                collection_id TEXT NOT NULL DEFAULT '',
                granule_ids TEXT NOT NULL DEFAULT '[]',
                started_at TEXT NOT NULL,
                finished_at TEXT,
                start_type TEXT NOT NULL DEFAULT 'unknown',
                input_tokens INTEGER,
                output_tokens INTEGER,
                total_tokens INTEGER,
                downloaded_bytes INTEGER NOT NULL DEFAULT 0,
                output_bytes INTEGER NOT NULL DEFAULT 0,
                processing_duration_s REAL,
                inference_duration_s REAL,
                retry_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL CHECK (status IN (
                    'planned', 'awaiting_confirmation', 'running',
                    'completed', 'failed', 'cancelled'
                )),
                error_category TEXT,
                storage_backend TEXT NOT NULL DEFAULT 'local_hmac',
                observed_cost_usd REAL,
                estimated_cost_usd REAL,
                scientific_validation_status TEXT NOT NULL DEFAULT 'unverified',
                queue_delay_s REAL,
                download_duration_s REAL,
                validation_duration_s REAL,
                upload_duration_s REAL,
                planning_duration_s REAL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS revoked_sessions (
                jti TEXT PRIMARY KEY,
                expires_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS job_batches (
                job_id TEXT NOT NULL,
                batch_index INTEGER NOT NULL,
                batch_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                collection_id TEXT NOT NULL,
                time_start TEXT NOT NULL,
                time_end TEXT NOT NULL,
                granule_ids TEXT NOT NULL DEFAULT '[]',
                state TEXT NOT NULL DEFAULT 'queued',
                attempts INTEGER NOT NULL DEFAULT 0,
                downloaded_bytes INTEGER NOT NULL DEFAULT 0,
                output_bytes INTEGER NOT NULL DEFAULT 0,
                artifacts TEXT NOT NULL DEFAULT '[]',
                scientific_summary TEXT,
                checksum_map TEXT NOT NULL DEFAULT '{}',
                error_message TEXT NOT NULL DEFAULT '',
                started_at TEXT,
                completed_at TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (job_id, batch_index)
            );
            """
        )
        self._ensure_column("tasks", "stage", "TEXT NOT NULL DEFAULT 'accepted'")
        self._ensure_column("tasks", "stage_events", "TEXT NOT NULL DEFAULT '[]'")
        self._ensure_column("tasks", "artifacts", "TEXT NOT NULL DEFAULT '[]'")
        self._ensure_column("tasks", "scientific_summary", "TEXT")
        self._ensure_column("tasks", "validation_status", "TEXT NOT NULL DEFAULT 'unverified'")
        self._ensure_column("tasks", "started_at", "TEXT")
        self._ensure_column("tasks", "completed_at", "TEXT")
        self._ensure_column("execution_metrics", "queue_delay_s", "REAL")
        self._ensure_column("execution_metrics", "download_duration_s", "REAL")
        self._ensure_column("execution_metrics", "validation_duration_s", "REAL")
        self._ensure_column("execution_metrics", "upload_duration_s", "REAL")
        self._ensure_column("execution_metrics", "planning_duration_s", "REAL")
        self._conn.commit()

    def _ensure_column(self, table: str, column: str, ddl_type: str) -> None:
        cols = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()

    # ---- Conversations ----

    def get_conversation_slots(self, user_id: str, conversation_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT slots FROM conversations WHERE user_id = ? AND id = ?",
                (user_id, conversation_id),
            ).fetchone()
            if not row:
                return {}
            return json.loads(row["slots"])

    def upsert_conversation_slots(
        self, user_id: str, conversation_id: str, slots: dict[str, Any]
    ) -> None:
        with self._lock:
            now = self._now()
            self._conn.execute(
                """
                INSERT INTO conversations (user_id, id, slots, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, id) DO UPDATE SET
                    slots = excluded.slots,
                    updated_at = excluded.updated_at
                """,
                (user_id, conversation_id, json.dumps(slots), now),
            )
            self._conn.commit()

    # ---- Plans (plan-and-confirm gate) ----

    def save_plan(
        self,
        plan_id: str,
        user_id: str,
        conversation_id: str,
        payload: dict[str, Any],
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO plans (
                    plan_id, user_id, conversation_id, payload, confirmed, created_at
                )
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (plan_id, user_id, conversation_id, json.dumps(payload), self._now()),
            )
            self._conn.commit()

    def get_plan(self, user_id: str, plan_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM plans WHERE plan_id = ? AND user_id = ?",
                (plan_id, user_id),
            ).fetchone()
            if not row:
                return None
            data = json.loads(row["payload"])
            data["confirmed"] = bool(row["confirmed"])
            data["confirmed_job_id"] = row["confirmed_job_id"]
            return data

    def confirm_plan(self, user_id: str, plan_id: str, job_id: str) -> tuple[bool, str | None]:
        """Atomically mark a plan confirmed. Returns (newly_confirmed, existing_job_id)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT confirmed, confirmed_job_id FROM plans WHERE plan_id = ? AND user_id = ?",
                (plan_id, user_id),
            ).fetchone()
            if not row:
                raise KeyError(plan_id)
            if row["confirmed"]:
                return False, row["confirmed_job_id"]
            self._conn.execute(
                "UPDATE plans SET confirmed = 1, confirmed_job_id = ? "
                "WHERE plan_id = ? AND user_id = ?",
                (job_id, plan_id, user_id),
            )
            self._conn.commit()
            return True, job_id

    def confirm_and_create_task_atomic(
        self,
        *,
        user_id: str,
        plan_id: str,
        definition: dict[str, Any],
        idempotency_key: str,
        max_concurrent_tasks: int,
        job_id: str | None = None,
    ) -> tuple[dict[str, Any], bool, int | None]:
        """Atomically enforce concurrency cap, confirm plan, and insert task in one transaction."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                plan_row = cur.execute(
                    "SELECT confirmed, confirmed_job_id FROM plans "
                    "WHERE plan_id = ? AND user_id = ?",
                    (plan_id, user_id),
                ).fetchone()
                if not plan_row:
                    raise KeyError(plan_id)

                if plan_row["confirmed"] and plan_row["confirmed_job_id"]:
                    existing = cur.execute(
                        "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                        (plan_row["confirmed_job_id"], user_id),
                    ).fetchone()
                    if existing and existing["idempotency_key"] == idempotency_key:
                        self._conn.rollback()
                        return self._row_to_task(existing), True, None
                    self._conn.rollback()
                    raise RuntimeError("plan_already_confirmed")

                dup_row = cur.execute(
                    "SELECT * FROM tasks WHERE idempotency_key = ? AND user_id = ?",
                    (idempotency_key, user_id),
                ).fetchone()
                if dup_row:
                    self._conn.rollback()
                    return self._row_to_task(dup_row), True, None

                active_row = cur.execute(
                    "SELECT COUNT(*) AS cnt FROM tasks WHERE state IN (?, ?, ?, ?)",
                    (
                        JobState.QUEUED.value,
                        JobState.RUNNING.value,
                        JobState.VALIDATING.value,
                        JobState.UPLOADING.value,
                    ),
                ).fetchone()
                active_cnt = int(active_row["cnt"]) if active_row else 0
                if active_cnt >= max_concurrent_tasks:
                    self._conn.rollback()
                    return {}, False, active_cnt

                tid = job_id or f"job-{uuid.uuid4().hex[:12]}"
                now = self._now()
                initial_events = [
                    {
                        "stage": "accepted",
                        "state": JobState.QUEUED.value,
                        "message": "Queued",
                        "at": now,
                    }
                ]
                cur.execute(
                    "UPDATE plans SET confirmed = 1, confirmed_job_id = ? "
                    "WHERE plan_id = ? AND user_id = ?",
                    (tid, plan_id, user_id),
                )
                cur.execute(
                    """
                    INSERT INTO tasks (
                        id, user_id, plan_id, definition, state, idempotency_key,
                        progress_pct, message, stage, stage_events, artifacts,
                        validation_status, created_at, updated_at
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, 0, 'Queued', 'accepted', ?, '[]', 'unverified', ?, ?
                    )
                    """,
                    (
                        tid,
                        user_id,
                        plan_id,
                        json.dumps(definition),
                        JobState.QUEUED.value,
                        idempotency_key,
                        json.dumps(initial_events),
                        now,
                        now,
                    ),
                )
                self._conn.commit()
                created = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
                return self._row_to_task(created), False, None
            except Exception:
                if self._conn.in_transaction:
                    self._conn.rollback()
                raise

    # ---- Tasks / Jobs ----

    def create_task(
        self,
        user_id: str,
        definition: dict[str, Any],
        idempotency_key: str,
        *,
        plan_id: str | None = None,
        job_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Create a task with idempotency dedup. Returns (task_dict, deduped)."""
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM tasks WHERE idempotency_key = ? AND user_id = ?",
                (idempotency_key, user_id),
            ).fetchone()
            if existing:
                return self._row_to_task(existing), True

            tid = job_id or f"job-{uuid.uuid4().hex[:12]}"
            now = self._now()
            initial_events = [
                {
                    "stage": "accepted",
                    "state": JobState.QUEUED.value,
                    "message": "Queued",
                    "at": now,
                }
            ]
            self._conn.execute(
                """
                INSERT INTO tasks (
                    id, user_id, plan_id, definition, state, idempotency_key,
                    progress_pct, message, stage, stage_events, artifacts,
                    validation_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, 'Queued', 'accepted', ?, '[]', 'unverified', ?, ?)
                """,
                (
                    tid,
                    user_id,
                    plan_id,
                    json.dumps(definition),
                    JobState.QUEUED.value,
                    idempotency_key,
                    json.dumps(initial_events),
                    now,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
            return self._row_to_task(row), False

    def get_task(self, user_id: str, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                (job_id, user_id),
            ).fetchone()
            return self._row_to_task(row) if row else None

    def list_tasks(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tasks WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
            return [self._row_to_task(r) for r in rows]

    def count_active_tasks(self, user_id: str | None = None) -> int:
        """Count tasks currently queued, running, validating, or uploading."""
        with self._lock:
            active_states = (
                JobState.QUEUED.value,
                JobState.RUNNING.value,
                JobState.VALIDATING.value,
                JobState.UPLOADING.value,
            )
            if user_id is not None:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS cnt FROM tasks WHERE user_id = ? AND state IN (?, ?, ?, ?)",
                    (user_id, *active_states),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS cnt FROM tasks WHERE state IN (?, ?, ?, ?)",
                    active_states,
                ).fetchone()
            return int(row["cnt"]) if row else 0

    @staticmethod
    def _has_reconcilable_artifacts(
        user_id: str,
        job_id: str,
        artifacts: list[dict[str, Any]],
        object_store: Any | None,
    ) -> bool:
        """Return True if manifest/provenance and all recorded artifacts exist in object storage."""
        if object_store is None or not artifacts:
            return False
        labels = {a.get("label") for a in artifacts if isinstance(a, dict)}
        rel_paths = [str(a.get("rel_path", "")) for a in artifacts if isinstance(a, dict)]
        return (
            ("manifest" in labels or "provenance" in labels)
            and bool(rel_paths)
            and all(bool(rp) for rp in rel_paths)
            and all(object_store.exists(user_id, job_id, rp) for rp in rel_paths)
        )

    def recover_interrupted_tasks(self, object_store: Any | None = None) -> list[dict[str, Any]]:
        """Reconcile interrupted jobs against stored artifacts or mark recoverable failures."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tasks WHERE state IN (?, ?, ?, ?)",
                (
                    JobState.QUEUED.value,
                    JobState.RUNNING.value,
                    JobState.VALIDATING.value,
                    JobState.UPLOADING.value,
                ),
            ).fetchall()
            recovered: list[dict[str, Any]] = []
            for row in rows:
                task = self._row_to_task(row)
                artifacts = task.get("artifacts") or []
                reconciled = self._has_reconcilable_artifacts(
                    task["user_id"], task["job_id"], artifacts, object_store
                )

                if reconciled:
                    updated = self.append_task_stage(
                        task["user_id"],
                        task["job_id"],
                        stage="finalized",
                        state=JobState.SUCCEEDED,
                        message=(
                            "Reconciled on restart; verified persisted outputs in object storage."
                        ),
                        validation_status="passed",
                        completed_at=self._now(),
                    )
                    if updated:
                        self.record_audit(
                            task["user_id"],
                            "task_reconciled_from_artifacts",
                            {"job_id": task["job_id"], "artifact_count": len(artifacts)},
                        )
                        recovered.append(updated)
                    continue

                errs = list(task["errors"])
                errs.append(
                    {
                        "code": "interrupted_on_restart",
                        "message": (
                            "Task was interrupted by runtime sleep/restart before completion."
                        ),
                        "recoverable": True,
                    }
                )
                updated = self.update_task(
                    task["user_id"],
                    task["job_id"],
                    state=JobState.FAILED,
                    message="Interrupted by runtime restart; eligible for idempotent retry.",
                    errors=errs,
                )
                self._conn.execute(
                    """
                    UPDATE job_batches
                    SET state = ?, error_message = ?, updated_at = ?
                    WHERE job_id = ? AND user_id = ? AND state IN (?, ?, ?)
                    """,
                    (
                        JobState.FAILED.value,
                        "Interrupted by runtime sleep/restart before batch completion.",
                        self._now(),
                        task["job_id"],
                        task["user_id"],
                        JobState.RUNNING.value,
                        JobState.VALIDATING.value,
                        JobState.UPLOADING.value,
                    ),
                )
                self._conn.commit()
                if updated:
                    self.record_audit(
                        task["user_id"],
                        "task_interrupted_recovered",
                        {"job_id": task["job_id"], "plan_id": task["plan_id"]},
                    )
                    recovered.append(updated)
            return recovered

    def retry_interrupted_task(
        self,
        user_id: str,
        job_id: str,
        *,
        max_concurrent_tasks: int | None = None,
        object_store: Any | None = None,
    ) -> dict[str, Any] | None:
        """Atomically reconcile or re-queue a failed task while enforcing concurrency bounds."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("BEGIN IMMEDIATE")
            try:
                row = cur.execute(
                    "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                    (job_id, user_id),
                ).fetchone()
                if not row:
                    self._conn.rollback()
                    return None
                current = self._row_to_task(row)
                if current["state"] in (
                    JobState.QUEUED.value,
                    JobState.RUNNING.value,
                    JobState.VALIDATING.value,
                    JobState.UPLOADING.value,
                ):
                    self._conn.rollback()
                    return current
                if current["state"] != JobState.FAILED.value:
                    self._conn.rollback()
                    raise ValueError(
                        f"Task '{job_id}' in state '{current['state']}' cannot be retried"
                    )

                artifacts = current.get("artifacts") or []
                now = self._now()
                events = list(current.get("stage_events") or [])
                if self._has_reconcilable_artifacts(user_id, job_id, artifacts, object_store):
                    msg = (
                        "Reconciled on retry; verified persisted outputs already exist in "
                        "object storage."
                    )
                    events.append(
                        {
                            "stage": "finalized",
                            "state": JobState.SUCCEEDED.value,
                            "message": msg,
                            "at": now,
                        }
                    )
                    cur.execute(
                        """
                        UPDATE tasks SET
                            state = ?, stage = ?, stage_events = ?, message = ?,
                            validation_status = 'passed', completed_at = ?, updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (
                            JobState.SUCCEEDED.value,
                            "finalized",
                            json.dumps(events),
                            msg,
                            now,
                            now,
                            job_id,
                            user_id,
                        ),
                    )
                    self._conn.commit()
                    self.record_audit(
                        user_id,
                        "task_reconciled_on_retry",
                        {"job_id": job_id, "artifact_count": len(artifacts)},
                    )
                    return self.get_task(user_id, job_id)

                if max_concurrent_tasks is not None:
                    active_row = cur.execute(
                        "SELECT COUNT(*) AS cnt FROM tasks WHERE state IN (?, ?, ?, ?)",
                        (
                            JobState.QUEUED.value,
                            JobState.RUNNING.value,
                            JobState.VALIDATING.value,
                            JobState.UPLOADING.value,
                        ),
                    ).fetchone()
                    active_cnt = int(active_row["cnt"]) if active_row else 0
                    if active_cnt >= max_concurrent_tasks:
                        self._conn.rollback()
                        raise RuntimeError(
                            f"concurrency_limit_exceeded:{active_cnt}:{max_concurrent_tasks}"
                        )

                retry_msg = "Re-queued for recovery retry"
                events.append(
                    {
                        "stage": "accepted",
                        "state": JobState.QUEUED.value,
                        "message": retry_msg,
                        "at": now,
                    }
                )
                cur.execute(
                    """
                    UPDATE tasks SET
                        state = ?, stage = ?, stage_events = ?, message = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        JobState.QUEUED.value,
                        "accepted",
                        json.dumps(events),
                        retry_msg,
                        now,
                        job_id,
                        user_id,
                    ),
                )
                self._conn.commit()
                self.record_audit(user_id, "task_retry_queued", {"job_id": job_id})
                return self.get_task(user_id, job_id)
            except Exception:
                if self._conn.in_transaction:
                    self._conn.rollback()
                raise

    def append_task_stage(
        self,
        user_id: str,
        job_id: str,
        *,
        stage: str,
        state: JobState,
        message: str,
        progress_pct: int | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        scientific_summary: dict[str, Any] | None = None,
        validation_status: str | None = None,
        started_at: str | None = None,
        completed_at: str | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """Append a persisted stage transition without fabricating intermediate progress."""
        with self._lock:
            current = self.get_task(user_id, job_id)
            if not current:
                return None
            events = list(current.get("stage_events") or [])
            events.append(
                {"stage": stage, "state": state.value, "message": message, "at": self._now()}
            )
            return self.update_task(
                user_id,
                job_id,
                state=state,
                stage=stage,
                stage_events=events,
                progress_pct=progress_pct,
                message=message,
                artifacts=artifacts,
                scientific_summary=scientific_summary,
                validation_status=validation_status,
                started_at=started_at,
                completed_at=completed_at,
                errors=errors,
            )

    def update_task(
        self,
        user_id: str,
        job_id: str,
        *,
        state: JobState | None = None,
        progress_pct: int | None = None,
        message: str | None = None,
        result_urls: list[str] | None = None,
        manifest_path: str | None = None,
        report_path: str | None = None,
        provenance_path: str | None = None,
        errors: list[dict[str, Any]] | None = None,
        stage: str | None = None,
        stage_events: list[dict[str, Any]] | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        scientific_summary: dict[str, Any] | None = None,
        validation_status: str | None = None,
        started_at: str | None = None,
        completed_at: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            current = self.get_task(user_id, job_id)
            if not current:
                return None
            new_state = state.value if state else current["state"]
            new_pct = progress_pct if progress_pct is not None else current["progress_pct"]
            new_msg = message if message is not None else current["message"]
            new_urls = json.dumps(
                result_urls if result_urls is not None else current["result_urls"]
            )
            new_manifest = manifest_path if manifest_path is not None else current["manifest_path"]
            new_report = report_path if report_path is not None else current["report_path"]
            new_prov = (
                provenance_path if provenance_path is not None else current["provenance_path"]
            )
            new_errors = json.dumps(errors if errors is not None else current["errors"])
            new_stage = stage if stage is not None else current["stage"]
            new_events = json.dumps(
                stage_events if stage_events is not None else current["stage_events"]
            )
            new_artifacts = json.dumps(artifacts if artifacts is not None else current["artifacts"])
            new_summary = (
                json.dumps(scientific_summary)
                if scientific_summary is not None
                else (
                    json.dumps(current["scientific_summary"])
                    if current["scientific_summary"] is not None
                    else None
                )
            )
            new_val_status = (
                validation_status if validation_status is not None else current["validation_status"]
            )
            new_started = started_at if started_at is not None else current["started_at"]
            new_completed = completed_at if completed_at is not None else current["completed_at"]
            self._conn.execute(
                """
                UPDATE tasks SET
                    state = ?, progress_pct = ?, message = ?, result_urls = ?,
                    manifest_path = ?, report_path = ?, provenance_path = ?, errors = ?,
                    stage = ?, stage_events = ?, artifacts = ?, scientific_summary = ?,
                    validation_status = ?, started_at = ?, completed_at = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    new_state,
                    new_pct,
                    new_msg,
                    new_urls,
                    new_manifest,
                    new_report,
                    new_prov,
                    new_errors,
                    new_stage,
                    new_events,
                    new_artifacts,
                    new_summary,
                    new_val_status,
                    new_started,
                    new_completed,
                    self._now(),
                    job_id,
                    user_id,
                ),
            )
            self._conn.commit()
            return self.get_task(user_id, job_id)

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        definition = json.loads(row["definition"])
        raw_summary = row["scientific_summary"] if "scientific_summary" in keys else None
        return {
            "job_id": row["id"],
            "user_id": row["user_id"],
            "plan_id": row["plan_id"],
            "conversation_id": definition.get("conversation_id")
            if isinstance(definition, dict)
            else None,
            "definition": definition,
            "state": row["state"],
            "idempotency_key": row["idempotency_key"],
            "progress_pct": row["progress_pct"],
            "message": row["message"],
            "result_urls": json.loads(row["result_urls"]),
            "manifest_path": row["manifest_path"],
            "report_path": row["report_path"],
            "provenance_path": row["provenance_path"],
            "errors": json.loads(row["errors"]),
            "stage": row["stage"] if "stage" in keys else "accepted",
            "stage_events": json.loads(row["stage_events"])
            if "stage_events" in keys and row["stage_events"]
            else [],
            "artifacts": json.loads(row["artifacts"])
            if "artifacts" in keys and row["artifacts"]
            else [],
            "scientific_summary": json.loads(raw_summary) if raw_summary else None,
            "validation_status": row["validation_status"]
            if "validation_status" in keys
            else "unverified",
            "started_at": row["started_at"] if "started_at" in keys else None,
            "completed_at": row["completed_at"] if "completed_at" in keys else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ---- Schedules & Runs (with optimistic locking + 24h dedup) ----

    def create_schedule(
        self,
        schedule_id: str,
        user_id: str,
        definition: dict[str, Any],
        tz: str,
        next_run_at: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            now = self._now()
            self._conn.execute(
                """
                INSERT INTO schedules (
                    id, user_id, definition, tz, state, version, next_run_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'active', 1, ?, ?)
                """,
                (schedule_id, user_id, json.dumps(definition), tz, next_run_at, now),
            )
            self._conn.commit()
            return self.get_schedule(user_id, schedule_id)  # type: ignore[return-value]

    def get_schedule(self, user_id: str, schedule_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM schedules WHERE id = ? AND user_id = ?",
                (schedule_id, user_id),
            ).fetchone()
            return self._row_to_schedule(row) if row else None

    def get_schedule_by_id(self, schedule_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM schedules WHERE id = ?",
                (schedule_id,),
            ).fetchone()
            return self._row_to_schedule(row) if row else None

    def list_schedules(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM schedules WHERE user_id = ? ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
            return [self._row_to_schedule(r) for r in rows]

    def update_schedule(
        self,
        user_id: str,
        schedule_id: str,
        expected_version: int,
        *,
        definition: dict[str, Any] | None = None,
        state: str | None = None,
        last_run_at: str | None = None,
        next_run_at: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            current = self.get_schedule(user_id, schedule_id)
            if not current:
                raise KeyError(schedule_id)
            if current["version"] != expected_version:
                raise OptimisticLockError(
                    f"Schedule {schedule_id} version mismatch: "
                    f"expected {expected_version}, found {current['version']}"
                )
            new_def = json.dumps(definition if definition is not None else current["definition"])
            new_state = state if state is not None else current["state"]
            new_last = last_run_at if last_run_at is not None else current["last_run_at"]
            new_next = next_run_at if next_run_at is not None else current["next_run_at"]
            cur = self._conn.execute(
                """
                UPDATE schedules SET
                    definition = ?, state = ?, last_run_at = ?, next_run_at = ?,
                    version = version + 1, updated_at = ?
                WHERE id = ? AND user_id = ? AND version = ?
                """,
                (
                    new_def,
                    new_state,
                    new_last,
                    new_next,
                    self._now(),
                    schedule_id,
                    user_id,
                    expected_version,
                ),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                raise OptimisticLockError("Concurrent schedule modification")
            return self.get_schedule(user_id, schedule_id)  # type: ignore[return-value]

    def record_schedule_run(
        self,
        schedule_id: str,
        user_id: str,
        run_key: str,
        state: str,
        history: dict[str, Any],
        *,
        dedup_window_hours: int = 24,
    ) -> tuple[dict[str, Any], bool]:
        """Record a schedule run, collapsing duplicates inside the 24h window."""
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM runs WHERE run_key = ?",
                (run_key,),
            ).fetchone()
            if existing:
                created = datetime.fromisoformat(existing["created_at"])
                if datetime.now(UTC) - created <= timedelta(hours=dedup_window_hours):
                    return self._row_to_run(existing), True

            run_id = f"run-{uuid.uuid4().hex[:12]}"
            now = self._now()
            self._conn.execute(
                """
                INSERT INTO runs (
                    id, schedule_id, user_id, run_key, state, attempt, history, created_at
                )
                VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (run_id, schedule_id, user_id, run_key, state, json.dumps(history), now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            return self._row_to_run(row), False

    def list_runs(self, user_id: str, schedule_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if schedule_id:
                rows = self._conn.execute(
                    "SELECT * FROM runs WHERE user_id = ? AND schedule_id = ? "
                    "ORDER BY created_at DESC",
                    (user_id, schedule_id),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM runs WHERE user_id = ? ORDER BY created_at DESC",
                    (user_id,),
                ).fetchall()
            return [self._row_to_run(r) for r in rows]

    @staticmethod
    def _row_to_schedule(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "definition": json.loads(row["definition"]),
            "tz": row["tz"],
            "state": row["state"],
            "version": row["version"],
            "last_run_at": row["last_run_at"],
            "next_run_at": row["next_run_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "run_id": row["id"],
            "schedule_id": row["schedule_id"],
            "user_id": row["user_id"],
            "run_key": row["run_key"],
            "state": row["state"],
            "attempt": row["attempt"],
            "history": json.loads(row["history"]),
            "created_at": row["created_at"],
        }

    # ---- Manifest Index ----

    def index_manifest(self, job_id: str, user_id: str, path: str, checksum: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO manifest_index (job_id, user_id, path, checksum, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    path = excluded.path,
                    checksum = excluded.checksum
                """,
                (job_id, user_id, path, checksum, self._now()),
            )
            self._conn.commit()

    def list_manifests(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM manifest_index WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ---- Per-user EDL Credentials (§3.3 lifecycle) ----

    def enroll_edl_credentials(self, user_id: str, username: str, password: str) -> None:
        with self._lock:
            salt_b64 = base64.urlsafe_b64encode(secrets.token_bytes(16)).decode("ascii")
            fernet = _derive_user_fernet(self._kek_bytes, salt_b64)
            ciphertext = fernet.encrypt(password.encode("utf-8")).decode("ascii")
            self._conn.execute(
                """
                INSERT INTO edl_credentials (
                    user_id, username, encrypted_password, salt, updated_at
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    encrypted_password = excluded.encrypted_password,
                    salt = excluded.salt,
                    updated_at = excluded.updated_at
                """,
                (user_id, username, ciphertext, salt_b64, self._now()),
            )
            self.record_audit(user_id, "edl_enrolled", {"username": username})

    def get_edl_credentials(self, user_id: str) -> tuple[str, str] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT username, encrypted_password, salt FROM edl_credentials WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if not row:
                return None
            fernet = _derive_user_fernet(self._kek_bytes, row["salt"])
            try:
                plaintext = fernet.decrypt(row["encrypted_password"].encode("ascii")).decode(
                    "utf-8"
                )
            except InvalidToken:
                return None
            return row["username"], plaintext

    def has_edl_credentials(self, user_id: str) -> str | None:
        """Return enrolled EDL username without decrypting password."""
        with self._lock:
            row = self._conn.execute(
                "SELECT username FROM edl_credentials WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            return row["username"] if row else None

    def revoke_edl_credentials(self, user_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM edl_credentials WHERE user_id = ?", (user_id,))
            self._conn.commit()
            if cur.rowcount > 0:
                self.record_audit(user_id, "edl_revoked", {})
                return True
            return False

    # ---- Audit log (no secrets) ----

    def record_audit(self, user_id: str, event_type: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_log (id, user_id, event_type, payload, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    f"aud-{uuid.uuid4().hex[:12]}",
                    user_id,
                    event_type,
                    json.dumps(payload),
                    self._now(),
                ),
            )
            self._conn.commit()

    def list_audit_events(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM audit_log WHERE user_id = ? ORDER BY created_at DESC",
                (user_id,),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "user_id": r["user_id"],
                    "event_type": r["event_type"],
                    "payload": json.loads(r["payload"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    # ---- Execution & Cost Observability Metrics (§7; no PII or secrets) ----

    @staticmethod
    def _hash_tenant(user_id: str) -> str:
        return hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:16]

    def record_metric(
        self,
        *,
        task_id: str,
        user_id: str,
        status: str,
        provider: str = "",
        model: str = "",
        collection_id: str = "",
        granule_ids: list[str] | None = None,
        started_at: str | None = None,
        finished_at: str | None = None,
        start_type: str = "unknown",
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        total_tokens: int | None = None,
        downloaded_bytes: int = 0,
        output_bytes: int = 0,
        processing_duration_s: float | None = None,
        inference_duration_s: float | None = None,
        retry_count: int = 0,
        error_category: str | None = None,
        storage_backend: str = "local_hmac",
        observed_cost_usd: float | None = None,
        estimated_cost_usd: float | None = None,
        scientific_validation_status: str = "unverified",
        queue_delay_s: float | None = None,
        download_duration_s: float | None = None,
        validation_duration_s: float | None = None,
        upload_duration_s: float | None = None,
        planning_duration_s: float | None = None,
        metric_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist or update one execution metric row without storing raw user IDs or secrets."""
        if status not in METRIC_STATUSES:
            raise ValueError(f"Invalid metric status '{status}'; expected one of {METRIC_STATUSES}")
        mid = metric_id or f"met-{task_id}"
        now = self._now()
        started = started_at or now
        tenant_hash = self._hash_tenant(user_id)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO execution_metrics (
                    id, task_id, tenant_hash, provider, model, collection_id, granule_ids,
                    started_at, finished_at, start_type, input_tokens, output_tokens, total_tokens,
                    downloaded_bytes, output_bytes, processing_duration_s, inference_duration_s,
                    retry_count, status, error_category, storage_backend,
                    observed_cost_usd, estimated_cost_usd, scientific_validation_status,
                    queue_delay_s, download_duration_s, validation_duration_s, upload_duration_s,
                    planning_duration_s, created_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                ON CONFLICT(id) DO UPDATE SET
                    provider = excluded.provider,
                    model = excluded.model,
                    collection_id = excluded.collection_id,
                    granule_ids = excluded.granule_ids,
                    finished_at = excluded.finished_at,
                    start_type = excluded.start_type,
                    input_tokens = excluded.input_tokens,
                    output_tokens = excluded.output_tokens,
                    total_tokens = excluded.total_tokens,
                    downloaded_bytes = excluded.downloaded_bytes,
                    output_bytes = excluded.output_bytes,
                    processing_duration_s = excluded.processing_duration_s,
                    inference_duration_s = excluded.inference_duration_s,
                    retry_count = excluded.retry_count,
                    status = excluded.status,
                    error_category = excluded.error_category,
                    storage_backend = excluded.storage_backend,
                    observed_cost_usd = excluded.observed_cost_usd,
                    estimated_cost_usd = excluded.estimated_cost_usd,
                    scientific_validation_status = excluded.scientific_validation_status,
                    queue_delay_s = COALESCE(
                        excluded.queue_delay_s, execution_metrics.queue_delay_s
                    ),
                    download_duration_s = COALESCE(
                        excluded.download_duration_s, execution_metrics.download_duration_s
                    ),
                    validation_duration_s = COALESCE(
                        excluded.validation_duration_s, execution_metrics.validation_duration_s
                    ),
                    upload_duration_s = COALESCE(
                        excluded.upload_duration_s, execution_metrics.upload_duration_s
                    ),
                    planning_duration_s = COALESCE(
                        excluded.planning_duration_s, execution_metrics.planning_duration_s
                    )
                """,
                (
                    mid,
                    task_id,
                    tenant_hash,
                    provider,
                    model,
                    collection_id,
                    json.dumps(granule_ids or []),
                    started,
                    finished_at,
                    start_type,
                    input_tokens,
                    output_tokens,
                    total_tokens,
                    downloaded_bytes,
                    output_bytes,
                    processing_duration_s,
                    inference_duration_s,
                    retry_count,
                    status,
                    error_category,
                    storage_backend,
                    observed_cost_usd,
                    estimated_cost_usd,
                    scientific_validation_status,
                    queue_delay_s,
                    download_duration_s,
                    validation_duration_s,
                    upload_duration_s,
                    planning_duration_s,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM execution_metrics WHERE id = ?", (mid,)
            ).fetchone()
            return self._row_to_metric(row)

    def list_metrics(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM execution_metrics ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._row_to_metric(r) for r in rows]

    def summarize_metrics(self) -> dict[str, Any]:
        """Compute aggregate task, duration, data, and cost metrics without inflating plans."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM execution_metrics").fetchall()
        counts = {s: 0 for s in METRIC_STATUSES}
        proc_durs: list[float] = []
        inf_durs: list[float] = []
        total_tokens = 0
        downloaded_bytes = 0
        output_bytes = 0
        observed_cost = 0.0
        estimated_cost = 0.0
        unknown_cost_records = 0

        for r in rows:
            st = r["status"]
            if st in counts:
                counts[st] += 1
            if r["processing_duration_s"] is not None:
                proc_durs.append(float(r["processing_duration_s"]))
            if r["inference_duration_s"] is not None:
                inf_durs.append(float(r["inference_duration_s"]))
            if r["total_tokens"] is not None:
                total_tokens += int(r["total_tokens"])
            downloaded_bytes += int(r["downloaded_bytes"] or 0)
            output_bytes += int(r["output_bytes"] or 0)
            if r["observed_cost_usd"] is not None:
                observed_cost += float(r["observed_cost_usd"])
            if r["estimated_cost_usd"] is not None:
                estimated_cost += float(r["estimated_cost_usd"])
            if r["observed_cost_usd"] is None and r["estimated_cost_usd"] is None:
                unknown_cost_records += 1

        terminal = counts["completed"] + counts["failed"] + counts["cancelled"]
        plans_only = counts["planned"] + counts["awaiting_confirmation"]
        return {
            "total_records": len(rows),
            "counts_by_status": counts,
            "plans_only_count": plans_only,
            "completed_scientific_tasks": counts["completed"],
            "terminal_tasks_count": terminal,
            "completion_rate": round(counts["completed"] / terminal, 4) if terminal > 0 else None,
            "avg_processing_duration_s": round(sum(proc_durs) / len(proc_durs), 4)
            if proc_durs
            else None,
            "avg_inference_duration_s": round(sum(inf_durs) / len(inf_durs), 4)
            if inf_durs
            else None,
            "total_tokens_reported": total_tokens,
            "total_downloaded_bytes": downloaded_bytes,
            "total_output_bytes": output_bytes,
            "observed_cost_usd_total": round(observed_cost, 6),
            "estimated_cost_usd_total": round(estimated_cost, 6),
            "unknown_cost_records": unknown_cost_records,
        }

    @staticmethod
    def _row_to_metric(row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        return {
            "id": row["id"],
            "task_id": row["task_id"],
            "tenant_hash": row["tenant_hash"],
            "provider": row["provider"],
            "model": row["model"],
            "collection_id": row["collection_id"],
            "granule_ids": json.loads(row["granule_ids"]),
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "start_type": row["start_type"],
            "input_tokens": row["input_tokens"],
            "output_tokens": row["output_tokens"],
            "total_tokens": row["total_tokens"],
            "downloaded_bytes": row["downloaded_bytes"],
            "output_bytes": row["output_bytes"],
            "processing_duration_s": row["processing_duration_s"],
            "inference_duration_s": row["inference_duration_s"],
            "retry_count": row["retry_count"],
            "status": row["status"],
            "error_category": row["error_category"],
            "storage_backend": row["storage_backend"],
            "observed_cost_usd": row["observed_cost_usd"],
            "estimated_cost_usd": row["estimated_cost_usd"],
            "scientific_validation_status": row["scientific_validation_status"],
            "queue_delay_s": row["queue_delay_s"] if "queue_delay_s" in keys else None,
            "download_duration_s": row["download_duration_s"]
            if "download_duration_s" in keys
            else None,
            "validation_duration_s": row["validation_duration_s"]
            if "validation_duration_s" in keys
            else None,
            "upload_duration_s": row["upload_duration_s"] if "upload_duration_s" in keys else None,
            "planning_duration_s": row["planning_duration_s"]
            if "planning_duration_s" in keys
            else None,
            "created_at": row["created_at"],
        }

    # ---- Revoked Sessions ----

    def revoke_session(self, jti: str, expires_at: int) -> None:
        """Persist revoked session identifier until expiry and prune expired entries."""
        if not jti:
            return
        with self._lock:
            now_s = int(time.time())
            self._conn.execute(
                "INSERT OR IGNORE INTO revoked_sessions (jti, expires_at) VALUES (?, ?)",
                (jti, int(expires_at)),
            )
            self._conn.execute("DELETE FROM revoked_sessions WHERE expires_at < ?", (now_s,))
            self._conn.commit()

    def is_session_revoked(self, jti: str) -> bool:
        """Return True when session identifier jti has been explicitly logged out."""
        if not jti:
            return False
        with self._lock:
            now_s = int(time.time())
            row = self._conn.execute(
                "SELECT expires_at FROM revoked_sessions WHERE jti = ?",
                (jti,),
            ).fetchone()
            return bool(row and int(row["expires_at"]) >= now_s)

    # ---- Incremental Job Batches ----

    @staticmethod
    def _row_to_batch(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "job_id": row["job_id"],
            "batch_index": int(row["batch_index"]),
            "batch_id": row["batch_id"],
            "user_id": row["user_id"],
            "collection_id": row["collection_id"],
            "time_start": row["time_start"],
            "time_end": row["time_end"],
            "granule_ids": json.loads(row["granule_ids"]),
            "state": row["state"],
            "attempts": int(row["attempts"]),
            "downloaded_bytes": int(row["downloaded_bytes"]),
            "output_bytes": int(row["output_bytes"]),
            "artifacts": json.loads(row["artifacts"]),
            "scientific_summary": (
                json.loads(row["scientific_summary"]) if row["scientific_summary"] else None
            ),
            "checksum_map": json.loads(row["checksum_map"]),
            "error_message": row["error_message"],
            "started_at": row["started_at"],
            "completed_at": row["completed_at"],
            "updated_at": row["updated_at"],
        }

    def init_job_batches(
        self,
        *,
        user_id: str,
        job_id: str,
        collection_id: str,
        batches: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Persist planned sequential batches idempotently without overwriting completed ones."""
        with self._lock:
            now = self._now()
            for item in batches:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO job_batches (
                        job_id, batch_index, batch_id, user_id, collection_id,
                        time_start, time_end, granule_ids, state, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job_id,
                        int(item["batch_index"]),
                        str(item["batch_id"]),
                        user_id,
                        collection_id,
                        str(item["time_start"]),
                        str(item["time_end"]),
                        json.dumps(item.get("granule_ids") or []),
                        JobState.QUEUED.value,
                        now,
                    ),
                )
            self._conn.commit()
            return self.list_job_batches(user_id, job_id)

    def list_job_batches(self, user_id: str, job_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM job_batches WHERE job_id = ? AND user_id = ? "
                "ORDER BY batch_index ASC",
                (job_id, user_id),
            ).fetchall()
            return [self._row_to_batch(r) for r in rows]

    def update_job_batch(
        self,
        user_id: str,
        job_id: str,
        batch_index: int,
        *,
        state: JobState | str | None = None,
        attempts: int | None = None,
        downloaded_bytes: int | None = None,
        output_bytes: int | None = None,
        artifacts: list[dict[str, Any]] | None = None,
        scientific_summary: dict[str, Any] | None = None,
        checksum_map: dict[str, str] | None = None,
        error_message: str | None = None,
        started_at: str | None = None,
        completed_at: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM job_batches WHERE job_id = ? AND user_id = ? AND batch_index = ?",
                (job_id, user_id, int(batch_index)),
            ).fetchone()
            if not row:
                return None
            new_state = state.value if isinstance(state, JobState) else (state or row["state"])
            self._conn.execute(
                """
                UPDATE job_batches SET
                    state = ?,
                    attempts = ?,
                    downloaded_bytes = ?,
                    output_bytes = ?,
                    artifacts = ?,
                    scientific_summary = ?,
                    checksum_map = ?,
                    error_message = ?,
                    started_at = COALESCE(?, started_at),
                    completed_at = COALESCE(?, completed_at),
                    updated_at = ?
                WHERE job_id = ? AND user_id = ? AND batch_index = ?
                """,
                (
                    new_state,
                    int(attempts) if attempts is not None else int(row["attempts"]),
                    int(downloaded_bytes)
                    if downloaded_bytes is not None
                    else int(row["downloaded_bytes"]),
                    int(output_bytes) if output_bytes is not None else int(row["output_bytes"]),
                    json.dumps(artifacts) if artifacts is not None else row["artifacts"],
                    json.dumps(scientific_summary)
                    if scientific_summary is not None
                    else row["scientific_summary"],
                    json.dumps(checksum_map) if checksum_map is not None else row["checksum_map"],
                    error_message if error_message is not None else row["error_message"],
                    started_at,
                    completed_at,
                    self._now(),
                    job_id,
                    user_id,
                    int(batch_index),
                ),
            )
            self._conn.commit()
            updated = self._conn.execute(
                "SELECT * FROM job_batches WHERE job_id = ? AND user_id = ? AND batch_index = ?",
                (job_id, user_id, int(batch_index)),
            ).fetchone()
            return self._row_to_batch(updated) if updated else None

    def get_job_batch_summary(
        self,
        user_id: str,
        job_id: str,
        *,
        strategy: str | None = None,
    ) -> dict[str, Any] | None:
        batches = self.list_job_batches(user_id, job_id)
        if not batches:
            return None
        completed = sum(1 for b in batches if b["state"] == JobState.SUCCEEDED.value)
        failed = sum(1 for b in batches if b["state"] == JobState.FAILED.value)
        pending = len(batches) - completed - failed
        return {
            "total_batches": len(batches),
            "completed_batches": completed,
            "failed_batches": failed,
            "pending_batches": pending,
            "strategy": strategy or "incremental",
            "batches": [
                {
                    "batch_index": b["batch_index"],
                    "batch_id": b["batch_id"],
                    "time_start": b["time_start"],
                    "time_end": b["time_end"],
                    "state": b["state"],
                    "attempts": b["attempts"],
                }
                for b in batches
            ],
        }

    def append_task_artifacts(
        self,
        user_id: str,
        job_id: str,
        new_artifacts: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Safely register supplemental artifacts without mutating state or existing records."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                (job_id, user_id),
            ).fetchone()
            if not row:
                return None
            current_artifacts = json.loads(row["artifacts"] or "[]")
            existing_labels = {
                str(a.get("label") or "") for a in current_artifacts if isinstance(a, dict)
            }
            merged = list(current_artifacts)
            added = False
            for item in new_artifacts:
                lbl = str(item.get("label") or "")
                if lbl and lbl not in existing_labels:
                    merged.append(item)
                    existing_labels.add(lbl)
                    added = True
            if added:
                self._conn.execute(
                    "UPDATE tasks SET artifacts = ? WHERE id = ? AND user_id = ?",
                    (json.dumps(merged), job_id, user_id),
                )
                self._conn.commit()
            updated = self._conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                (job_id, user_id),
            ).fetchone()
            return self._row_to_task(updated) if updated else None
