"""Asynchronous background job executor connecting /api/confirm to the verified runner."""

from __future__ import annotations

import asyncio
import inspect
import shutil
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from services.agent.context import StateStore
from services.agent.schemas import BBox, JobState
from services.agent.tools import AgentToolset
from services.discovery.models import Granule
from services.processing.scientific_runner import (
    consolidate_batch_scientific_outputs,
    run_bounded_scientific_workflow,
    verified_runtime_adapter_ids,
)
from services.storage.abstract import AbstractStore

_STAGE_PROGRESS = {
    "accepted": 5,
    "granule_validation": 15,
    "nasa_download": 35,
    "scientific_processing": 60,
    "quality_validation": 80,
    "artifact_upload": 92,
    "finalized": 100,
}


class JobExecutor:
    """Schedules confirmed scientific plans asynchronously without duplicate execution."""

    def __init__(
        self,
        *,
        store: StateStore,
        toolset: AgentToolset,
        object_store: AbstractStore,
        workflow_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.store = store
        self.toolset = toolset
        self.object_store = object_store
        self.workflow_fn = workflow_fn
        self._active_jobs: set[str] = set()
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._supported_collections = verified_runtime_adapter_ids()

    @staticmethod
    def _extract_bbox(plan: dict[str, Any]) -> BBox:
        raw = plan.get("bbox") or {}
        if isinstance(raw, BBox):
            return raw
        return BBox(
            west=float(raw["west"]),
            south=float(raw["south"]),
            east=float(raw["east"]),
            north=float(raw["north"]),
        )

    @staticmethod
    def _extract_granule(plan: dict[str, Any]) -> Granule | None:
        cid = str(plan.get("selected_collection_id") or "")
        verifications = plan.get("granule_verifications") or {}
        ver = verifications.get(cid)
        if not isinstance(ver, dict):
            return None
        granules = ver.get("granules") or []
        if not granules:
            return None
        first = granules[0]
        if isinstance(first, Granule):
            return first if first.data_urls else None
        if isinstance(first, dict) and first.get("data_urls"):
            return Granule.model_validate(first)
        return None

    def can_dispatch(self, plan: dict[str, Any]) -> bool:
        """Return True if a workflow callable is injected or the plan carries verified data URLs."""
        if self.workflow_fn is not None:
            return True
        return self._extract_granule(plan) is not None

    def enqueue(self, user_id: str, job_id: str, plan: dict[str, Any]) -> bool:
        """Queue asynchronous execution for a confirmed job if eligible and not already running."""
        task = self.store.get_task(user_id, job_id)
        if not task:
            return False
        if task["state"] in (
            JobState.RUNNING.value,
            JobState.VALIDATING.value,
            JobState.UPLOADING.value,
            JobState.SUCCEEDED.value,
            JobState.CANCELED.value,
        ):
            return False
        if job_id in self._active_jobs:
            return False
        if not self.can_dispatch(plan):
            return False

        self._active_jobs.add(job_id)
        queued_mono = time.perf_counter()
        bg = asyncio.create_task(self._execute_guarded(user_id, job_id, plan, queued_mono))
        self._tasks[job_id] = bg

        def _cleanup(_t: asyncio.Task[Any]) -> None:
            self._active_jobs.discard(job_id)
            self._tasks.pop(job_id, None)

        bg.add_done_callback(_cleanup)
        return True

    async def drain(self, timeout_s: float = 30.0) -> None:
        """Wait for any currently queued background tasks (primarily for deterministic tests)."""
        pending = list(self._tasks.values())
        if pending:
            await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout_s)

    async def _execute_guarded(
        self,
        user_id: str,
        job_id: str,
        plan: dict[str, Any],
        queued_mono: float,
    ) -> None:
        started_at = datetime.now(UTC).isoformat()
        queue_delay_s = round(max(0.0, time.perf_counter() - queued_mono), 4)
        collection_id = str(plan.get("selected_collection_id") or "")

        current = self.store.get_task(user_id, job_id)
        if not current or current["state"] == JobState.CANCELED.value:
            return

        self.store.append_task_stage(
            user_id,
            job_id,
            stage="granule_validation",
            state=JobState.RUNNING,
            message="Starting scientific execution workflow",
            progress_pct=_STAGE_PROGRESS["granule_validation"],
            started_at=started_at,
        )

        # Refuse unadapted collections clearly rather than inventing data
        if self.workflow_fn is None and collection_id not in self._supported_collections:
            err_msg = (
                f"Collection '{collection_id}' was discovered in NASA CMR, "
                "but does not yet have a validated scientific processing adapter."
            )
            self.store.append_task_stage(
                user_id,
                job_id,
                stage="granule_validation",
                state=JobState.FAILED,
                message=err_msg,
                validation_status="unverified",
                completed_at=datetime.now(UTC).isoformat(),
                errors=[
                    {
                        "code": "unsupported_processing_adapter",
                        "message": err_msg,
                        "recoverable": False,
                    }
                ],
            )
            self.store.record_metric(
                task_id=job_id,
                user_id=user_id,
                status="failed",
                collection_id=collection_id,
                started_at=started_at,
                finished_at=datetime.now(UTC).isoformat(),
                queue_delay_s=queue_delay_s,
                error_category="unsupported_processing_adapter",
                storage_backend=self.object_store.backend_name,
                scientific_validation_status="unverified",
            )
            return

        granule = self._extract_granule(plan)
        if granule is None:
            granule = Granule(
                concept_id=f"G-{job_id}",
                collection_concept_id=collection_id or "UNKNOWN",
                title="Confirmed plan execution",
            )
        bbox = self._extract_bbox(plan)
        time_start = str(plan.get("time_start") or "")
        temporal_coverage = time_start[:7] if len(time_start) >= 7 else "custom"
        formats = list(plan.get("output_formats") or ["geotiff", "netcdf", "json", "geojson"])
        work_dir = Path(self.toolset.runs_root) / user_id / job_id

        def on_stage(stage: str, state_str: str, msg: str) -> None:
            latest = self.store.get_task(user_id, job_id)
            if latest and latest["state"] == JobState.CANCELED.value:
                return
            mapped_state = JobState(state_str)
            # Finalization happens explicitly after all outputs/metadata are persisted below
            if stage == "finalized" and mapped_state == JobState.SUCCEEDED:
                return
            self.store.append_task_stage(
                user_id,
                job_id,
                stage=stage,
                state=mapped_state,
                message=msg,
                progress_pct=_STAGE_PROGRESS.get(stage, latest["progress_pct"] if latest else 50),
            )

        runner_fn = self.workflow_fn or run_bounded_scientific_workflow
        coverage = plan.get("coverage") or {}
        workload = coverage.get("workload_plan") if isinstance(coverage, dict) else None
        if isinstance(workload, dict) and int(workload.get("batch_count") or 0) > 1:
            await self._execute_multi_batch(
                user_id=user_id,
                job_id=job_id,
                plan=plan,
                workload=workload,
                collection_id=collection_id,
                bbox=bbox,
                formats=formats,
                work_dir=work_dir,
                runner_fn=runner_fn,
                queue_delay_s=queue_delay_s,
                default_granule=granule,
            )
            return

        try:
            coro = asyncio.to_thread(
                runner_fn,
                store=self.store,
                object_store=self.object_store,
                user_id=user_id,
                job_id=job_id,
                collection_id=collection_id,
                granule=granule,
                bbox=bbox,
                work_dir=work_dir,
                temporal_coverage=temporal_coverage,
                start_type="warm",
                output_formats=formats,
                progress_callback=on_stage,
                queue_delay_s=queue_delay_s,
            )
            result = await self.toolset.run_with_timeout(user_id, job_id, coro)
        except Exception as exc:
            latest = self.store.get_task(user_id, job_id)
            if latest and latest["state"] != JobState.CANCELED.value:
                self.store.update_task(
                    user_id,
                    job_id,
                    state=JobState.FAILED,
                    validation_status="failed",
                    completed_at=datetime.now(UTC).isoformat(),
                    message=f"Scientific workflow failed: {exc}",
                )
            return

        latest = self.store.get_task(user_id, job_id)
        if latest and latest["state"] == JobState.CANCELED.value:
            return

        uploaded: dict[str, dict[str, Any]] = result.get("uploaded") or {}
        artifacts = [
            {
                "label": str(item.get("label") or label),
                "filename": str(item.get("filename") or f"{label}.dat"),
                "rel_path": str(item.get("rel_path") or f"out/{label}"),
                "bytes": int(item.get("bytes") or 0),
                "sha256": str(item.get("sha256") or ""),
                "verified": bool(item.get("verified", True)),
            }
            for label, item in uploaded.items()
        ]
        manifest_meta = uploaded.get("manifest") or {}
        report_meta = uploaded.get("report") or {}
        prov_meta = uploaded.get("provenance") or {}
        validation = result.get("validation") or {}
        val_status = "passed" if validation.get("all_passed") else "failed"

        self.store.update_task(
            user_id,
            job_id,
            manifest_path=str(manifest_meta.get("rel_path") or ""),
            report_path=str(report_meta.get("rel_path") or ""),
            provenance_path=str(prov_meta.get("rel_path") or ""),
        )
        self.store.append_task_stage(
            user_id,
            job_id,
            stage="finalized",
            state=JobState.SUCCEEDED if val_status == "passed" else JobState.FAILED,
            message=(
                "Scientific workflow completed, validated, and stored securely."
                if val_status == "passed"
                else "Scientific validation failed; artifacts withheld."
            ),
            progress_pct=100 if val_status == "passed" else 95,
            artifacts=artifacts if val_status == "passed" else [],
            scientific_summary=result.get("summary"),
            validation_status=val_status,
            completed_at=datetime.now(UTC).isoformat(),
        )

    @staticmethod
    def _runner_accepts_rel_prefix(runner_fn: Callable[..., dict[str, Any]]) -> bool:
        try:
            sig = inspect.signature(runner_fn)
        except (TypeError, ValueError):
            return False
        if "rel_prefix" in sig.parameters:
            return True
        return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())

    def _is_batch_verified_persisted(
        self, user_id: str, job_id: str, batch_row: dict[str, Any]
    ) -> bool:
        if batch_row.get("state") != JobState.SUCCEEDED.value:
            return False
        artifacts = batch_row.get("artifacts") or []
        if not artifacts:
            return False
        for art in artifacts:
            rel_path = str(art.get("rel_path") or "")
            sha = str(art.get("sha256") or "")
            if not rel_path or not self.object_store.exists(user_id, job_id, rel_path):
                return False
            if sha and not self.object_store.verify_checksum(user_id, job_id, rel_path, sha):
                return False
        return True

    @staticmethod
    def _select_batch_granule(
        plan: dict[str, Any],
        collection_id: str,
        batch_row: dict[str, Any],
        fallback: Granule,
    ) -> Granule:
        verifications = plan.get("granule_verifications") or {}
        ver = verifications.get(collection_id) or {}
        granules = ver.get("granules") or []
        wanted_ids = set(batch_row.get("granule_ids") or [])
        if wanted_ids:
            for item in granules:
                gid = item.concept_id if isinstance(item, Granule) else item.get("concept_id")
                if gid in wanted_ids:
                    return item if isinstance(item, Granule) else Granule.model_validate(item)
        batch_id = batch_row["batch_id"]
        if fallback.data_urls:
            return fallback
        return Granule(
            concept_id=f"{fallback.concept_id}-{batch_id}",
            collection_concept_id=collection_id or fallback.collection_concept_id,
            title=f"{fallback.title} ({batch_id})",
        )

    async def _execute_multi_batch(
        self,
        *,
        user_id: str,
        job_id: str,
        plan: dict[str, Any],
        workload: dict[str, Any],
        collection_id: str,
        bbox: BBox,
        formats: list[str],
        work_dir: Path,
        runner_fn: Callable[..., dict[str, Any]],
        queue_delay_s: float,
        default_granule: Granule,
    ) -> None:
        """Execute sequential bounded batches with checkpoint resume and final consolidation."""
        batches_spec = workload.get("batches") or []
        persisted = self.store.init_job_batches(
            user_id=user_id,
            job_id=job_id,
            collection_id=collection_id,
            batches=batches_spec,
        )
        total = len(persisted)
        max_retries = max(0, int(self.toolset.budget.max_retries_per_batch))
        batch_timeout_s = float(self.toolset.budget.max_batch_wall_min * 60)
        accepts_rel_prefix = self._runner_accepts_rel_prefix(runner_fn)

        completed_records: list[dict[str, Any]] = []
        for idx, batch_row in enumerate(persisted):
            latest = self.store.get_task(user_id, job_id)
            if not latest or latest["state"] == JobState.CANCELED.value:
                return

            b_id = batch_row["batch_id"]
            if self._is_batch_verified_persisted(user_id, job_id, batch_row):
                completed_records.append(batch_row)
                self.store.append_task_stage(
                    user_id,
                    job_id,
                    stage="scientific_processing",
                    state=JobState.RUNNING,
                    message=f"Resuming: verified {b_id} ({idx + 1}/{total}) already persisted",
                    progress_pct=min(85, 15 + int(70 * len(completed_records) / max(1, total))),
                )
                continue

            batch_work_dir = work_dir / b_id
            batch_granule = self._select_batch_granule(
                plan, collection_id, batch_row, default_granule
            )
            batch_window_label = f"{batch_row['time_start'][:10]}_to_{batch_row['time_end'][:10]}"
            attempts = int(batch_row.get("attempts") or 0)
            batch_result: dict[str, Any] | None = None
            last_err: Exception | None = None

            for attempt_num in range(max_retries + 1):
                attempts += 1
                self.store.update_job_batch(
                    user_id,
                    job_id,
                    idx,
                    state=JobState.RUNNING,
                    attempts=attempts,
                    started_at=datetime.now(UTC).isoformat(),
                    error_message="",
                )
                self.store.append_task_stage(
                    user_id,
                    job_id,
                    stage="scientific_processing",
                    state=JobState.RUNNING,
                    message=f"Processing {b_id} ({idx + 1}/{total}, attempt {attempt_num + 1})",
                    progress_pct=min(85, 15 + int(70 * idx / max(1, total))),
                )

                kwargs: dict[str, Any] = {
                    "store": self.store,
                    "object_store": self.object_store,
                    "user_id": user_id,
                    "job_id": job_id,
                    "collection_id": collection_id,
                    "granule": batch_granule,
                    "bbox": bbox,
                    "work_dir": batch_work_dir,
                    "temporal_coverage": batch_window_label,
                    "start_type": "warm",
                    "output_formats": formats,
                    "queue_delay_s": queue_delay_s,
                }
                if accepts_rel_prefix:
                    kwargs["rel_prefix"] = f"batches/{b_id}"

                try:
                    coro = asyncio.to_thread(runner_fn, **kwargs)
                    candidate_res = await asyncio.wait_for(coro, timeout=batch_timeout_s)
                    validation = candidate_res.get("validation") or {}
                    if not validation.get("all_passed"):
                        raise RuntimeError(f"Batch {b_id} failed scientific validation")
                    batch_result = candidate_res
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    self.store.update_job_batch(
                        user_id,
                        job_id,
                        idx,
                        state=JobState.FAILED,
                        error_message=str(exc),
                    )
                finally:
                    shutil.rmtree(batch_work_dir / "tmp", ignore_errors=True)

            if batch_result is None:
                err_txt = str(last_err) if last_err else f"Batch {b_id} failed"
                self.store.append_task_stage(
                    user_id,
                    job_id,
                    stage="scientific_processing",
                    state=JobState.FAILED,
                    message=(
                        f"Batch {b_id} ({idx + 1}/{total}) failed after {attempts} attempt(s): "
                        f"{err_txt}. Completed batches remain saved for resume."
                    ),
                    validation_status="failed",
                    completed_at=datetime.now(UTC).isoformat(),
                    errors=[
                        {
                            "code": "batch_execution_failed",
                            "batch_id": b_id,
                            "message": err_txt,
                            "recoverable": True,
                        }
                    ],
                )
                return

            uploaded: dict[str, dict[str, Any]] = batch_result.get("uploaded") or {}
            b_artifacts = [
                {
                    "label": str(item.get("label") or label),
                    "filename": str(item.get("filename") or f"{label}.dat"),
                    "rel_path": str(item.get("rel_path") or f"batches/{b_id}/{label}"),
                    "bytes": int(item.get("bytes") or 0),
                    "sha256": str(item.get("sha256") or ""),
                    "verified": bool(item.get("verified", True)),
                }
                for label, item in uploaded.items()
            ]
            checksum_map = {
                a["label"]: a["sha256"] for a in b_artifacts if a["label"] and a["sha256"]
            }
            updated_batch = self.store.update_job_batch(
                user_id,
                job_id,
                idx,
                state=JobState.SUCCEEDED,
                downloaded_bytes=int(batch_result.get("downloaded_bytes") or 0),
                output_bytes=int(batch_result.get("output_bytes") or 0),
                artifacts=b_artifacts,
                scientific_summary=batch_result.get("summary"),
                checksum_map=checksum_map,
                completed_at=datetime.now(UTC).isoformat(),
            )
            completed_records.append(updated_batch or batch_row)

        if len(completed_records) != total:
            return

        self.store.append_task_stage(
            user_id,
            job_id,
            stage="quality_validation",
            state=JobState.VALIDATING,
            message=f"Consolidating {total} validated batches with valid-pixel weighting",
            progress_pct=90,
        )
        try:
            cons = await asyncio.to_thread(
                consolidate_batch_scientific_outputs,
                store=self.store,
                object_store=self.object_store,
                user_id=user_id,
                job_id=job_id,
                collection_id=collection_id,
                bbox=bbox,
                time_start=str(plan.get("time_start") or ""),
                time_end=str(plan.get("time_end") or ""),
                batch_records=completed_records,
                work_dir=work_dir,
            )
        except Exception as exc:
            self.store.append_task_stage(
                user_id,
                job_id,
                stage="quality_validation",
                state=JobState.FAILED,
                message=f"Batch consolidation failed: {exc}",
                validation_status="failed",
                completed_at=datetime.now(UTC).isoformat(),
                errors=[
                    {
                        "code": "batch_consolidation_failed",
                        "message": str(exc),
                        "recoverable": True,
                    }
                ],
            )
            return

        cons_uploaded: dict[str, dict[str, Any]] = cons.get("uploaded") or {}
        artifacts = [
            {
                "label": str(item.get("label") or label),
                "filename": str(item.get("filename") or f"{label}.json"),
                "rel_path": str(item.get("rel_path") or f"out/{label}"),
                "bytes": int(item.get("bytes") or 0),
                "sha256": str(item.get("sha256") or ""),
                "verified": bool(item.get("verified", True)),
            }
            for label, item in cons_uploaded.items()
        ]
        manifest_meta = cons_uploaded.get("manifest") or {}
        report_meta = cons_uploaded.get("report") or {}
        prov_meta = cons_uploaded.get("provenance") or {}
        val_passed = bool((cons.get("validation") or {}).get("all_passed"))
        self.store.update_task(
            user_id,
            job_id,
            manifest_path=str(manifest_meta.get("rel_path") or ""),
            report_path=str(report_meta.get("rel_path") or ""),
            provenance_path=str(prov_meta.get("rel_path") or ""),
        )
        self.store.append_task_stage(
            user_id,
            job_id,
            stage="finalized",
            state=JobState.SUCCEEDED if val_passed else JobState.FAILED,
            message=(
                f"Consolidated {total} validated batch(es) and stored final artifacts securely."
                if val_passed
                else "Consolidated validation found zero valid pixels; artifacts withheld."
            ),
            progress_pct=100 if val_passed else 95,
            artifacts=artifacts if val_passed else [],
            scientific_summary=cons.get("summary"),
            validation_status="passed" if val_passed else "failed",
            completed_at=datetime.now(UTC).isoformat(),
        )
