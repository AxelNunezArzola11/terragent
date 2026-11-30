"""Resource-aware incremental workload planner for bounded multi-batch NASA workflows."""

from __future__ import annotations

import calendar
import math
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from services.agent.schemas import BudgetConfig
from services.discovery.models import Collection, GranuleVerification


class BatchStrategy(str, Enum):
    SINGLE = "single"
    DAILY = "daily"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    ANNUAL = "annual"


class ExecutionBatchPlan(BaseModel):
    """Planned temporal execution slice bounded by per-batch resource limits."""

    batch_index: int
    batch_id: str
    time_start: str
    time_end: str
    estimated_granules: int
    estimated_download_mb: float | None = None
    estimated_storage_mb: float | None = None
    estimated_wall_min: float = 3.0
    granule_ids: list[str] = Field(default_factory=list)
    within_batch_budget: bool = True


class WorkloadPlan(BaseModel):
    """Complete resource-aware multi-batch plan produced prior to user confirmation."""

    strategy: BatchStrategy
    strategy_reason: str
    collection_id: str
    temporal_cadence: str
    total_days: int
    total_granules: int
    total_estimated_download_mb: float | None = None
    total_estimated_storage_mb: float | None = None
    total_estimated_wall_min: float = 3.0
    max_batch_download_mb: float = 100.0
    max_total_download_mb: float = 1000.0
    max_batches: int = 60
    max_concurrent_batches: int = 1
    max_aggregate_storage_mb: float = 1024.0
    max_batch_files: int = 20
    batch_count: int
    max_single_batch_mb: float | None = None
    exceeds_batch_budget: bool = False
    exceeds_total_budget: bool = False
    exceeds_batch_count: bool = False
    exceeds_storage_budget: bool = False
    executable: bool = True
    requires_incremental_execution: bool = False
    blocking_reasons: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    batches: list[ExecutionBatchPlan] = Field(default_factory=list)


def detect_temporal_cadence(col: Collection) -> str:
    """Classify collection temporal cadence from metadata without hardcoding single datasets."""
    res_text = (col.temporal_resolution or "").lower()
    meta_text = " ".join(
        filter(None, [col.short_name, col.title, col.summary, col.temporal_resolution])
    ).lower()

    if any(tok in res_text for tok in ("annual", "yearly", "1 year", "365 day")):
        return "annual"
    if any(tok in res_text for tok in ("monthly", "1 month", "30 day")) or any(
        tok in meta_text for tok in ("vnp13a3", "mod13a3", "myd13a3", "vip30")
    ):
        return "monthly"
    if any(tok in res_text for tok in ("16 day", "16-day", "biweekly")) or any(
        tok in meta_text for tok in ("vnp13a2", "mod13q1", "mod13a1", "myd13q1", "16-day", "16 day")
    ):
        return "16-day"
    if any(tok in res_text for tok in ("8 day", "8-day", "weekly")) or any(
        tok in meta_text for tok in ("mcd19", "mod09a1", "8-day", "8 day")
    ):
        return "8-day"
    if any(
        tok in res_text for tok in ("daily", "1 day", "hourly", "half-hourly", "30 min", "minute")
    ):
        return "daily"
    if "monthly" in meta_text:
        return "monthly"
    if "daily" in meta_text:
        return "daily"
    return "unknown"


def _estimate_total_volume(
    verification: GranuleVerification | None,
) -> tuple[int, float | None]:
    """Estimate full-period granule count and download MB from CMR verification."""
    if verification is None or verification.total_hits <= 0:
        return 0, 0.0 if verification is not None else None

    total_hits = int(verification.total_hits)
    sampled_sizes = [g.size_mb for g in verification.granules if g.size_mb is not None]
    if not verification.truncated:
        if verification.estimated_total_mb is not None:
            return total_hits, round(float(verification.estimated_total_mb), 2)
        if sampled_sizes:
            avg_mb = sum(sampled_sizes) / len(sampled_sizes)
            return total_hits, round(avg_mb * total_hits, 2)
        return total_hits, None

    if sampled_sizes:
        avg_mb = sum(sampled_sizes) / len(sampled_sizes)
        return total_hits, round(avg_mb * total_hits, 2)

    if verification.estimated_total_mb is not None:
        sampled_divisor = len(verification.granules) or min(total_hits, 20)
        if total_hits > sampled_divisor and sampled_divisor > 0:
            # Estimate conservatively if verification capped estimated_total_mb to sample window
            inferred_total = float(verification.estimated_total_mb)
            if total_hits > 100:
                inferred_total = (float(verification.estimated_total_mb) / 100.0) * total_hits
            return total_hits, round(inferred_total, 2)
        return total_hits, round(float(verification.estimated_total_mb), 2)

    return total_hits, None


def _month_end(dt: datetime) -> datetime:
    last_day = calendar.monthrange(dt.year, dt.month)[1]
    return dt.replace(day=last_day, hour=23, minute=59, second=59, microsecond=0)


def _generate_windows(
    start: datetime,
    end: datetime,
    strategy: BatchStrategy,
) -> list[tuple[datetime, datetime]]:
    """Split [start, end] cleanly into contiguous calendar windows without gaps or truncation."""
    s = start.astimezone(UTC) if start.tzinfo else start.replace(tzinfo=UTC)
    e = end.astimezone(UTC) if end.tzinfo else end.replace(tzinfo=UTC)
    if strategy == BatchStrategy.SINGLE or e <= s:
        return [(s, e)]

    windows: list[tuple[datetime, datetime]] = []
    cur = s
    while cur <= e:
        if strategy == BatchStrategy.DAILY:
            cand_end = cur.replace(hour=23, minute=59, second=59, microsecond=0)
        elif strategy == BatchStrategy.MONTHLY:
            cand_end = _month_end(cur)
        elif strategy == BatchStrategy.QUARTERLY:
            q_end_month = ((cur.month - 1) // 3 + 1) * 3
            cand_end = _month_end(cur.replace(month=q_end_month, day=1))
        else:  # ANNUAL
            cand_end = cur.replace(month=12, day=31, hour=23, minute=59, second=59, microsecond=0)

        win_end = min(cand_end, e)
        if win_end < cur:
            win_end = min(cur.replace(hour=23, minute=59, second=59, microsecond=0), e)
        windows.append((cur, win_end))
        if win_end >= e:
            break
        cur = (win_end + timedelta(seconds=1)).replace(microsecond=0)
    return windows


def _candidate_strategies_for_cadence(cadence: str) -> list[BatchStrategy]:
    """Return scientifically sensible partition strategies ordered coarsest-to-finest."""
    if cadence == "annual":
        return [BatchStrategy.ANNUAL]
    if cadence == "monthly":
        # Never divide monthly products into daily sub-batches without physical resolution
        return [BatchStrategy.ANNUAL, BatchStrategy.QUARTERLY, BatchStrategy.MONTHLY]
    if cadence in ("8-day", "16-day"):
        return [BatchStrategy.ANNUAL, BatchStrategy.QUARTERLY, BatchStrategy.MONTHLY]
    if cadence == "daily":
        return [BatchStrategy.QUARTERLY, BatchStrategy.MONTHLY, BatchStrategy.DAILY]
    return [BatchStrategy.ANNUAL, BatchStrategy.QUARTERLY, BatchStrategy.MONTHLY]


def _allocate_batches(
    *,
    windows: list[tuple[datetime, datetime]],
    total_granules: int,
    total_download_mb: float | None,
    verification: GranuleVerification | None,
    budget: BudgetConfig,
    supports_harmony: bool,
) -> list[ExecutionBatchPlan]:
    """Assign granule estimates, download MB, storage MB, and runtime to calendar windows."""
    n = len(windows)
    total_seconds = max(
        1.0, sum((w_end - w_start).total_seconds() + 1.0 for w_start, w_end in windows)
    )
    per_batch_limit = budget.effective_batch_download_mb

    # Map verified granules with timestamps into windows when complete (non-truncated)
    mapped_granules: list[list[Any]] = [[] for _ in range(n)]
    has_complete_granule_timestamps = (
        verification is not None
        and not verification.truncated
        and bool(verification.granules)
        and all(g.time_start is not None for g in verification.granules)
    )
    if has_complete_granule_timestamps and verification is not None:
        for g in verification.granules:
            g_ts = g.time_start
            if g_ts is None:
                continue
            if g_ts.tzinfo is None:
                g_ts = g_ts.replace(tzinfo=UTC)
            placed = False
            for i, (w_s, w_e) in enumerate(windows):
                if w_s <= g_ts <= w_e:
                    mapped_granules[i].append(g)
                    placed = True
                    break
            if not placed:
                mapped_granules[-1].append(g)

    avg_mb_per_granule = (
        (total_download_mb / total_granules)
        if total_download_mb is not None and total_granules > 0
        else None
    )

    # Distribute integer granule counts cleanly across windows by duration when truncated/synthetic
    est_counts: list[int] = []
    if has_complete_granule_timestamps:
        est_counts = [len(bucket) for bucket in mapped_granules]
    elif total_granules == 0:
        est_counts = [0] * n
    else:
        raw_shares = [
            total_granules * (((w_end - w_start).total_seconds() + 1.0) / total_seconds)
            for w_start, w_end in windows
        ]
        floors = [int(math.floor(x)) for x in raw_shares]
        remainder = total_granules - sum(floors)
        order = sorted(range(n), key=lambda i: raw_shares[i] - floors[i], reverse=True)
        for idx in order[: max(0, remainder)]:
            floors[idx] += 1
        est_counts = floors

    batches: list[ExecutionBatchPlan] = []
    for idx, (w_s, w_e) in enumerate(windows):
        g_count = est_counts[idx]
        if has_complete_granule_timestamps and mapped_granules[idx]:
            known_sizes = [g.size_mb for g in mapped_granules[idx] if g.size_mb is not None]
            if len(known_sizes) == len(mapped_granules[idx]):
                b_mb = round(sum(known_sizes), 2)
            elif avg_mb_per_granule is not None:
                b_mb = round(avg_mb_per_granule * g_count, 2)
            else:
                b_mb = None
            g_ids = [g.concept_id for g in mapped_granules[idx] if g.concept_id]
        else:
            if total_download_mb is not None and total_granules > 0:
                b_mb = round((total_download_mb * g_count) / total_granules, 2)
            elif total_download_mb is not None:
                b_mb = round(
                    total_download_mb * (((w_e - w_s).total_seconds() + 1.0) / total_seconds), 2
                )
            else:
                b_mb = None
            g_ids = []

        b_storage_mb = round(max(0.5, b_mb * 0.5), 2) if b_mb is not None else None
        base_wall = 2.0 if supports_harmony else 3.0
        b_wall = round(
            min(
                float(budget.max_batch_wall_min), max(1.0, base_wall + (0.15 * max(0, g_count - 1)))
            ),
            2,
        )
        within_dl = b_mb is None or b_mb <= per_batch_limit
        within_files = g_count <= budget.max_files_per_task
        batches.append(
            ExecutionBatchPlan(
                batch_index=idx,
                batch_id=f"batch-{idx + 1:03d}",
                time_start=w_s.isoformat(),
                time_end=w_e.isoformat(),
                estimated_granules=g_count,
                estimated_download_mb=b_mb,
                estimated_storage_mb=b_storage_mb,
                estimated_wall_min=b_wall,
                granule_ids=g_ids,
                within_batch_budget=within_dl and within_files,
            )
        )
    return batches


def build_workload_plan(
    *,
    collection: Collection,
    verification: GranuleVerification | None,
    time_start: datetime,
    time_end: datetime,
    budget: BudgetConfig,
    adapter_supported: bool,
    supports_harmony: bool,
) -> WorkloadPlan:
    """Divide a verified request into resource-bounded sequential batches and validate caps."""
    s = time_start.astimezone(UTC) if time_start.tzinfo else time_start.replace(tzinfo=UTC)
    e = time_end.astimezone(UTC) if time_end.tzinfo else time_end.replace(tzinfo=UTC)
    total_days = max(1, (e.date() - s.date()).days + 1)
    cadence = detect_temporal_cadence(collection)
    total_granules, total_mb = _estimate_total_volume(verification)
    per_batch_limit = budget.effective_batch_download_mb

    fits_single_budget = (
        (total_mb is None or total_mb <= per_batch_limit)
        and total_granules <= budget.max_files_per_task
        and (total_days <= 35 or total_granules <= 1)
    )

    chosen_strategy = BatchStrategy.SINGLE
    chosen_batches: list[ExecutionBatchPlan] = []
    strategy_reason = ""

    if fits_single_budget:
        windows = _generate_windows(s, e, BatchStrategy.SINGLE)
        chosen_batches = _allocate_batches(
            windows=windows,
            total_granules=total_granules,
            total_download_mb=total_mb,
            verification=verification,
            budget=budget,
            supports_harmony=supports_harmony,
        )
        strategy_reason = (
            f"Single bounded job fits within {per_batch_limit:.1f} MB and "
            f"{budget.max_files_per_task} files/batch limits."
        )
    else:
        candidates = _candidate_strategies_for_cadence(cadence)
        evaluated: list[tuple[BatchStrategy, list[ExecutionBatchPlan]]] = []
        for strat in candidates:
            windows = _generate_windows(s, e, strat)
            batches = _allocate_batches(
                windows=windows,
                total_granules=total_granules,
                total_download_mb=total_mb,
                verification=verification,
                budget=budget,
                supports_harmony=supports_harmony,
            )
            evaluated.append((strat, batches))
            if len(batches) <= budget.max_batches and all(b.within_batch_budget for b in batches):
                chosen_strategy = strat
                chosen_batches = batches
                strategy_reason = (
                    f"Partitioned {total_days}-day {cadence} workload into {len(batches)} "
                    f"{strat.value} batch(es) so every batch stays within "
                    f"{per_batch_limit:.1f} MB and {budget.max_files_per_task} file(s)."
                )
                break

        if not chosen_batches and evaluated:
            # Prefer a partition whose per-batch budget passes even if batch count exceeds limit,
            # otherwise pick the finest evaluated partition to minimize per-batch overshoot.
            per_batch_valid = [
                (strat, batches)
                for strat, batches in evaluated
                if all(b.within_batch_budget for b in batches)
            ]
            if per_batch_valid:
                chosen_strategy, chosen_batches = per_batch_valid[0]
            else:
                chosen_strategy, chosen_batches = evaluated[-1]
            strategy_reason = (
                f"Partitioned {total_days}-day {cadence} workload into {len(chosen_batches)} "
                f"{chosen_strategy.value} batch(es) matching dataset cadence; "
                "resource caps require narrower scope before execution."
            )

    batch_mbs = [
        b.estimated_download_mb for b in chosen_batches if b.estimated_download_mb is not None
    ]
    max_single_batch_mb = round(max(batch_mbs), 2) if batch_mbs else None
    total_storage_mb = (
        round(sum(b.estimated_storage_mb or 0.0 for b in chosen_batches), 2) if batch_mbs else None
    )
    total_wall_min = round(sum(b.estimated_wall_min for b in chosen_batches), 2)

    exceeds_batch_budget = any(not b.within_batch_budget for b in chosen_batches)
    exceeds_total_budget = total_mb is not None and total_mb > budget.max_total_download_mb
    exceeds_batch_count = len(chosen_batches) > budget.max_batches
    exceeds_storage_budget = (
        total_storage_mb is not None and total_storage_mb > budget.max_aggregate_storage_mb
    )

    blocking_reasons: list[str] = []
    if exceeds_batch_budget:
        max_files_in_batch = max((b.estimated_granules for b in chosen_batches), default=0)
        if max_single_batch_mb is not None and max_single_batch_mb > per_batch_limit:
            blocking_reasons.append(
                f"Per-batch download estimate ({max_single_batch_mb:.1f} MB) exceeds the "
                f"{per_batch_limit:.1f} MB per-batch limit under "
                f"{chosen_strategy.value} partitioning."
            )
        if max_files_in_batch > budget.max_files_per_task:
            blocking_reasons.append(
                f"Per-batch file count ({max_files_in_batch}) exceeds the "
                f"{budget.max_files_per_task} files/batch limit."
            )
    if exceeds_total_budget and total_mb is not None:
        blocking_reasons.append(
            f"Total estimated workload ({total_mb:.1f} MB) exceeds the configured "
            f"aggregate cap ({budget.max_total_download_mb:.1f} MB)."
        )
    if exceeds_batch_count:
        blocking_reasons.append(
            f"Planned batch count ({len(chosen_batches)}) exceeds maximum allowed "
            f"({budget.max_batches} batches)."
        )
    if exceeds_storage_budget and total_storage_mb is not None:
        blocking_reasons.append(
            f"Estimated aggregate output storage ({total_storage_mb:.1f} MB) exceeds "
            f"{budget.max_aggregate_storage_mb:.1f} MB."
        )

    alternatives: list[str] = []
    if blocking_reasons:
        alternatives.append("Narrow the geographic bounding box to your exact study watershed.")
        alternatives.append("Shorten the temporal window (for example, 1-month or 1-year slices).")
        alternatives.append("Select a coarser-resolution product or request fewer output formats.")
        if not adapter_supported:
            alternatives.append(
                f"Choose a dataset with a supported local adapter "
                f"({collection.concept_id} lacks one)."
            )

    executable = not bool(blocking_reasons)
    return WorkloadPlan(
        strategy=chosen_strategy,
        strategy_reason=strategy_reason,
        collection_id=collection.concept_id,
        temporal_cadence=cadence,
        total_days=total_days,
        total_granules=total_granules,
        total_estimated_download_mb=total_mb,
        total_estimated_storage_mb=total_storage_mb,
        total_estimated_wall_min=total_wall_min,
        max_batch_download_mb=per_batch_limit,
        max_total_download_mb=budget.max_total_download_mb,
        max_batches=budget.max_batches,
        max_concurrent_batches=budget.max_concurrent_batches,
        max_aggregate_storage_mb=budget.max_aggregate_storage_mb,
        max_batch_files=budget.max_files_per_task,
        batch_count=len(chosen_batches),
        max_single_batch_mb=max_single_batch_mb,
        exceeds_batch_budget=exceeds_batch_budget,
        exceeds_total_budget=exceeds_total_budget,
        exceeds_batch_count=exceeds_batch_count,
        exceeds_storage_budget=exceeds_storage_budget,
        executable=executable,
        requires_incremental_execution=len(chosen_batches) > 1,
        blocking_reasons=blocking_reasons,
        alternatives=alternatives,
        batches=chosen_batches,
    )
