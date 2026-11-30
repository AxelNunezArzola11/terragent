"""Typed MVP tool router and domain-independent conversational slot-filling orchestrator."""

from __future__ import annotations

import asyncio
import calendar
import json
import math
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from services.agent.context import StateStore
from services.agent.planner import WorkloadPlan, build_workload_plan
from services.agent.schemas import (
    BudgetConfig,
    ChatResponse,
    ExecutionPath,
    JobState,
    PlanCard,
    PlanEstimates,
    PlanRequest,
)
from services.data.harmony_client import HarmonyCapabilities, HarmonyClient
from services.discovery.mcp_client import (
    CMRRestFallbackClient,
    NASAEarthdataMCPClient,
)
from services.discovery.models import (
    BBox,
    Collection,
    ErrorAudience,
    ErrorNature,
    ErrorRetryability,
    GranuleVerification,
    TerraAgentError,
)
from services.geo.normalize import (
    InvalidTimeSpec,
    TimeSpec,
    normalize_timerange,
    resolve_place_with_ambiguity,
)
from services.processing.scientific_runner import (
    get_verified_runtime_adapter,
    verified_runtime_adapter_ids,
)


class BudgetLimitExceeded(TerraAgentError):
    """Raised when a requested or confirmed job exceeds configured OB-11 resource caps."""

    def __init__(self, reason: str) -> None:
        super().__init__(
            f"Budget limit exceeded: {reason}",
            code="budget_limit_exceeded",
            nature=ErrorNature.TERMINAL,
            retryability=ErrorRetryability.NON_RETRYABLE,
            audience=ErrorAudience.USER_ACTIONABLE,
            details={"reason": reason},
        )


class ConcurrencyLimitExceeded(TerraAgentError):
    """Raised when active concurrent tasks reach max_concurrent_tasks."""

    def __init__(self, active: int, limit: int) -> None:
        super().__init__(
            f"Concurrent task limit reached ({active}/{limit} active). "
            "Wait for an active task to finish or cancel one first.",
            code="concurrency_limit_exceeded",
            nature=ErrorNature.TRANSIENT,
            retryability=ErrorRetryability.RETRYABLE,
            audience=ErrorAudience.USER_ACTIONABLE,
            details={"active": active, "limit": limit},
        )


_VEGETATION_INTENT_TOKENS = (
    "ndvi",
    "evi",
    "vegetation",
    "greenness",
    "crop",
    "forest",
    "lai",
    "fpar",
    "phenology",
    "biomass",
    "plant",
)
_VEGETATION_MATCH_TOKENS = (
    "ndvi",
    "evi",
    "vegetation index",
    "vegetation indices",
    "vegetation",
    "vnp13",
    "mod13",
    "myd13",
    "mcd19",
    "vip30",
    "vip15",
    "vip01",
    "vi_qa",
    "greenness",
    "leaf area",
    "lai",
    "fpar",
    "phenology",
    "landsat",
    "harmonized landsat",
    "hls",
    "surface reflectance",
)
_NON_VEGETATION_TOKENS = (
    "precipitation",
    "rainfall",
    "imerg",
    "sea surface",
    "ocean color",
    "bathymetry",
    "sea ice",
    "snow cover",
    "ozone",
    "aerosol",
    "digital elevation",
    "topography",
    "srtm",
    "nighttime lights",
    "gravity",
    "magnetic",
)
_INTENT_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "earth",
    "observation",
    "satellite",
    "nasa",
    "data",
    "analysis",
    "analyze",
    "study",
    "region",
}


def _evaluate_candidate_suitability(
    col: Collection,
    scientific_intent: str,
    adapter_collections: set[str],
) -> tuple[bool, bool, bool, str]:
    """Assess scientific suitability, required variable fit, and runtime adapter support.

    Returns ``(scientifically_suitable, has_required_variables, adapter_supported, reason)``.
    """
    adapter_supported = col.concept_id in adapter_collections
    text = " ".join(filter(None, [col.concept_id, col.short_name, col.title, col.summary])).lower()
    intent = scientific_intent.lower().strip()
    is_veg_intent = any(tok in intent for tok in _VEGETATION_INTENT_TOKENS)

    if is_veg_intent:
        has_vi_terms = any(
            tok in text
            for tok in (
                "ndvi",
                "evi",
                "vegetation index",
                "vegetation indices",
                "vnp13",
                "mod13",
                "myd13",
                "vip30",
                "vip15",
                "vip01",
                "vi_qa",
            )
        )
        has_veg_or_reflectance = has_vi_terms or any(
            tok in text for tok in _VEGETATION_MATCH_TOKENS
        )
        has_off_domain = any(tok in text for tok in _NON_VEGETATION_TOKENS)
        has_required_vars = adapter_supported or has_vi_terms
        if adapter_supported or (has_veg_or_reflectance and not has_off_domain):
            reason = (
                "Matches vegetation/NDVI analysis with verified NDVI/EVI product metadata."
                if has_required_vars
                else "Matches optical/vegetation domain (reflectance/vegetation metadata)."
            )
            return True, has_required_vars, adapter_supported, reason
        return (
            False,
            False,
            adapter_supported,
            "Collection metadata does not match vegetation/NDVI variables.",
        )

    if intent and intent != "satellite earth observation":
        intent_tokens = [
            tok for tok in re.findall(r"[a-z0-9]{3,}", intent) if tok not in _INTENT_STOPWORDS
        ]
        if intent_tokens:
            matched = any(tok in text for tok in intent_tokens)
            if adapter_supported or matched:
                return (
                    True,
                    adapter_supported or matched,
                    adapter_supported,
                    "Matches requested scientific intent.",
                )
            return (
                False,
                False,
                adapter_supported,
                "Collection metadata does not match requested scientific intent.",
            )

    return (
        True,
        adapter_supported,
        adapter_supported,
        "General Earth observation candidate.",
    )


def _assess_and_rank_candidates(
    candidates: list[Collection],
    verifications: dict[str, GranuleVerification],
    granule_counts: dict[str, int],
    scientific_intent: str,
    budget: BudgetConfig,
    adapter_collections: set[str],
    time_start: datetime,
    time_end: datetime,
    requested_collection_id: str | None = None,
) -> tuple[Collection, list[dict[str, Any]]]:
    """Rank candidates by hits, suitability, workload executability, adapter support, and size."""
    scored: list[tuple[tuple[Any, ...], Collection, dict[str, Any]]] = []
    for idx, col in enumerate(candidates):
        ver = verifications.get(col.concept_id)
        hits = int(granule_counts.get(col.concept_id, 0))
        suitable, has_required_vars, adapter_supported, suitability_reason = (
            _evaluate_candidate_suitability(col, scientific_intent, adapter_collections)
        )
        wp = build_workload_plan(
            collection=col,
            verification=ver,
            time_start=time_start,
            time_end=time_end,
            budget=budget,
            adapter_supported=adapter_supported,
            supports_harmony=False,
        )
        est_mb = wp.total_estimated_download_mb
        within_budget = wp.executable
        single_batch_within = wp.batch_count == 1 and wp.executable
        concrete_within_budget = est_mb is not None and within_budget
        has_resolution_meta = bool(col.spatial_resolution or col.temporal_resolution)
        is_requested = bool(requested_collection_id and col.concept_id == requested_collection_id)
        est_mb_sort = float(est_mb) if est_mb is not None else 0.0

        sort_key = (
            is_requested and hits > 0,
            hits > 0,
            suitable,
            within_budget,
            single_batch_within,
            concrete_within_budget,
            has_required_vars,
            adapter_supported,
            has_resolution_meta,
            -est_mb_sort,
            -idx,
        )
        assessment = {
            "concept_id": col.concept_id,
            "short_name": col.short_name or col.title or col.concept_id,
            "granule_count": hits,
            "estimated_mb": round(float(est_mb), 2) if est_mb is not None else None,
            "within_budget": within_budget,
            "batch_count": wp.batch_count,
            "batch_strategy": wp.strategy.value,
            "scientifically_suitable": suitable,
            "has_required_variables": has_required_vars,
            "adapter_supported": adapter_supported,
            "spatial_resolution": col.spatial_resolution,
            "temporal_resolution": col.temporal_resolution,
            "reason": suitability_reason,
            "selected": False,
        }
        scored.append((sort_key, col, assessment))

    scored.sort(key=lambda item: item[0], reverse=True)
    selected = scored[0][1]
    assessments: list[dict[str, Any]] = []
    for _, col, assessment in scored:
        assessment["selected"] = col.concept_id == selected.concept_id
        assessments.append(assessment)
    return selected, assessments


class AgentToolset:
    """Typed tool layer implementing the §3.6 MVP tool subset and OB-11 enforcement."""

    def __init__(
        self,
        store: StateStore,
        mcp_client: NASAEarthdataMCPClient | None = None,
        cmr_client: CMRRestFallbackClient | None = None,
        harmony_client: HarmonyClient | None = None,
        budget: BudgetConfig | None = None,
        runs_root: str | Path = "runs",
    ) -> None:
        self.store = store
        self.mcp = mcp_client or NASAEarthdataMCPClient()
        self.cmr = cmr_client or CMRRestFallbackClient()
        self.harmony = harmony_client or HarmonyClient()
        self.budget = budget or BudgetConfig.from_env()
        self.runs_root = Path(runs_root)

    @staticmethod
    def _merge_unique_collections(
        primary: list[Collection], extra: list[Collection]
    ) -> list[Collection]:
        merged: list[Collection] = []
        seen: set[str] = set()
        for col in [*primary, *extra]:
            if col.concept_id and col.concept_id not in seen:
                seen.add(col.concept_id)
                merged.append(col)
        return merged

    async def _discover_verified_adapter_candidates(
        self,
        *,
        keyword: str,
        bbox: BBox | None,
        start: datetime | None,
        end: datetime | None,
    ) -> list[Collection]:
        """Query CMR read-only for verified runtime-adapter collections on vegetation queries."""
        if bbox is None or not any(tok in keyword.lower() for tok in _VEGETATION_INTENT_TOKENS):
            return []
        try:
            return await self.cmr.search_collections_by_ids(
                sorted(verified_runtime_adapter_ids()),
                bbox=bbox,
                start=start,
                end=end,
            )
        except Exception:
            return []

    async def discover_collections(
        self,
        keyword: str,
        bbox: BBox | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 10,
    ) -> tuple[list[Collection], str]:
        """Discover NASA collections dynamically via MCP, falling back transparently to CMR REST."""
        verified_cols = await self._discover_verified_adapter_candidates(
            keyword=keyword, bbox=bbox, start=start, end=end
        )
        try:
            cols = await self.mcp.list_collections(keyword=keyword, limit=limit)
            if cols:
                return self._merge_unique_collections(cols, verified_cols), "mcp"
        except Exception:
            pass
        cols = await self.cmr.search_collections(
            keyword=keyword, bbox=bbox, start=start, end=end, limit=limit
        )
        return self._merge_unique_collections(cols, verified_cols), "cmr_rest"

    async def verify_granules(
        self,
        collection_concept_id: str,
        bbox: BBox | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        page_size: int = 20,
    ) -> GranuleVerification:
        """Verify actual granule availability and exact CMR-Hits count."""
        return await self.cmr.verify_granules(
            collection_concept_id=collection_concept_id,
            bbox=bbox,
            start=start,
            end=end,
            page_size=page_size,
        )

    async def propose_plan(self, user_id: str, req: PlanRequest) -> PlanCard:
        """Discover, verify granules, inspect Harmony, and persist an unconfirmed PlanCard."""
        conv_id = req.conversation_id or f"conv-{uuid.uuid4().hex[:10]}"

        # 1. Resolve geography
        bbox = req.bbox
        if bbox is not None:
            region_label = (
                req.place_name.strip()
                if req.place_name and req.place_name.strip()
                else "Custom BBox"
            )
        elif req.place_name:
            res = resolve_place_with_ambiguity(req.place_name)
            if res.ambiguous or not res.selected:
                raise ValueError(res.message)
            b = res.selected.bbox
            bbox = BBox(west=b[0], south=b[1], east=b[2], north=b[3])
            region_label = (
                f"{res.selected.name}, {res.selected.admin1}, {res.selected.country}"
                if res.selected.admin1
                else f"{res.selected.name}, {res.selected.country}"
            )
        else:
            raise ValueError("Missing region: provide place_name, bbox, or geojson.")

        # 2. Normalize and validate temporal range (configurable max_analysis_years)
        tr = normalize_timerange(
            TimeSpec(start=req.start_date, end=req.end_date, month=req.month),
            tz=req.timezone,
            max_years=self.budget.max_analysis_years,
        )

        # 3. Discover collections dynamically
        keyword = req.scientific_intent.strip() or "satellite earth observation"
        candidates, discovery_source = await self.discover_collections(
            keyword=keyword,
            bbox=bbox,
            start=tr.start,
            end=tr.end,
            limit=5,
        )
        if req.collection_id and all(c.concept_id != req.collection_id for c in candidates):
            candidates.insert(
                0,
                Collection(
                    concept_id=req.collection_id,
                    title=req.collection_id,
                    source=discovery_source,
                ),
            )
        if not candidates:
            raise ValueError(
                f"No NASA Earthdata collections found matching '{keyword}' for {region_label}."
            )

        # Enrich verified-adapter collections with spatial/temporal defaults if CMR omitted them
        for col in candidates:
            adapter_meta = get_verified_runtime_adapter(col.concept_id)
            if adapter_meta:
                if not col.spatial_resolution:
                    col.spatial_resolution = adapter_meta.get("spatial_resolution")
                if not col.temporal_resolution:
                    col.temporal_resolution = adapter_meta.get("temporal_resolution")
                if not col.version_id:
                    col.version_id = str(adapter_meta.get("version") or "")

        # 4. Verify real granule availability for discovered candidates
        evaluated_candidates = candidates[:7]
        verifications: dict[str, GranuleVerification] = {}
        granule_counts: dict[str, int] = {}
        for col in evaluated_candidates:
            ver = await self.verify_granules(
                col.concept_id, bbox=bbox, start=tr.start, end=tr.end, page_size=20
            )
            verifications[col.concept_id] = ver
            granule_counts[col.concept_id] = ver.total_hits

        # Pick best candidate that actually has granules > 0
        with_hits = [c for c in evaluated_candidates if granule_counts.get(c.concept_id, 0) > 0]
        # If MCP returned un-scoped datasets with 0 granules, refine via spatial+temporal CMR REST
        if not with_hits and discovery_source == "mcp" and not req.collection_id:
            try:
                cmr_cols = await self.cmr.search_collections(
                    keyword=keyword,
                    bbox=bbox,
                    start=tr.start,
                    end=tr.end,
                    limit=5,
                )
                if not cmr_cols:
                    cmr_cols = await self.cmr.search_collections(
                        keyword="",
                        bbox=bbox,
                        start=tr.start,
                        end=tr.end,
                        limit=5,
                    )
                verified_cmr = await self._discover_verified_adapter_candidates(
                    keyword=keyword, bbox=bbox, start=tr.start, end=tr.end
                )
                cmr_cols = self._merge_unique_collections(cmr_cols, verified_cmr)
                if cmr_cols:
                    for col in cmr_cols[:7]:
                        adapter_meta = get_verified_runtime_adapter(col.concept_id)
                        if adapter_meta:
                            col.spatial_resolution = col.spatial_resolution or adapter_meta.get(
                                "spatial_resolution"
                            )
                            col.temporal_resolution = col.temporal_resolution or adapter_meta.get(
                                "temporal_resolution"
                            )
                        ver = await self.verify_granules(
                            col.concept_id, bbox=bbox, start=tr.start, end=tr.end, page_size=20
                        )
                        verifications[col.concept_id] = ver
                        granule_counts[col.concept_id] = ver.total_hits
                    cmr_hits = [c for c in cmr_cols[:7] if granule_counts.get(c.concept_id, 0) > 0]
                    if cmr_hits:
                        candidates = cmr_cols
                        evaluated_candidates = cmr_cols[:7]
                        discovery_source = "cmr_rest"
                        with_hits = cmr_hits
            except Exception:
                pass

        adapter_collections = verified_runtime_adapter_ids()
        selected, candidate_assessments = _assess_and_rank_candidates(
            candidates=evaluated_candidates,
            verifications=verifications,
            granule_counts=granule_counts,
            scientific_intent=keyword,
            budget=self.budget,
            adapter_collections=adapter_collections,
            time_start=tr.start,
            time_end=tr.end,
            requested_collection_id=req.collection_id,
        )
        col_by_id = {c.concept_id: c for c in evaluated_candidates}
        ranked_collections = [
            col_by_id[a["concept_id"]]
            for a in candidate_assessments
            if a["concept_id"] in col_by_id
        ]
        selected_ver = verifications.get(selected.concept_id)
        selected_assessment = next(
            (a for a in candidate_assessments if a["selected"]),
            {
                "scientifically_suitable": True,
                "adapter_supported": selected.concept_id in adapter_collections,
                "within_budget": True,
                "reason": "",
            },
        )

        # 5. Check Harmony capabilities, workload batching, and adapter support
        caps: HarmonyCapabilities = await self.harmony.check_capabilities(selected.concept_id)
        supports_harmony = caps.supports_subsetting
        exec_path = (
            ExecutionPath.HARMONY_SERVER if supports_harmony else ExecutionPath.EARTHACCESS_LOCAL
        )
        fmt_label = ", ".join(caps.output_formats) or "GeoTIFF/NetCDF"
        method = (
            f"NASA Harmony server-side subsetting ({fmt_label})"
            if supports_harmony
            else "earthaccess download + local scientific processing (Harmony unsupported)"
        )
        selected_adapter_meta = get_verified_runtime_adapter(selected.concept_id)
        adapter_supported = selected_adapter_meta is not None
        selected_granule_ids = (
            [g.concept_id for g in selected_ver.granules if g.concept_id] if selected_ver else []
        )
        actual_granule_coverage: dict[str, str] | None = None
        if selected_ver and selected_ver.granules:
            starts = [g.time_start for g in selected_ver.granules if g.time_start is not None]
            ends = [g.time_end for g in selected_ver.granules if g.time_end is not None]
            if starts and ends:
                actual_granule_coverage = {
                    "start": min(starts).isoformat(),
                    "end": max(ends).isoformat(),
                }

        workload: WorkloadPlan = build_workload_plan(
            collection=selected,
            verification=selected_ver,
            time_start=tr.start,
            time_end=tr.end,
            budget=self.budget,
            adapter_supported=adapter_supported,
            supports_harmony=supports_harmony,
        )
        est_files = (
            workload.total_granules
            if workload.batch_count > 1
            else (min(selected_ver.total_hits, 20) if selected_ver else 0)
        )
        est_mb = workload.total_estimated_download_mb
        exceeds_download_budget = workload.exceeds_batch_budget or workload.exceeds_total_budget
        exceeds_file_budget = (
            workload.batch_count == 1 and est_files > self.budget.max_files_per_task
        ) or any(b.estimated_granules > self.budget.max_files_per_task for b in workload.batches)

        limitations: list[str] = [
            "Discovery verified against NASA CMR; "
            "Earthdata Login is required before downloading granules.",
        ]
        if workload.requires_incremental_execution:
            limitations.append(
                f"Incremental execution plan: {workload.strategy_reason} "
                f"Batches execute sequentially (concurrency={self.budget.max_concurrent_batches}, "
                f"per-batch limit={self.budget.effective_batch_download_mb:.1f} MB, "
                f"total limit={self.budget.max_total_download_mb:.1f} MB)."
            )
        if workload.blocking_reasons:
            limitations.extend(f"Budget warning: {reason}" for reason in workload.blocking_reasons)

        over_budget_alternatives = [
            a
            for a in candidate_assessments
            if not a["selected"]
            and a["granule_count"] > 0
            and a["scientifically_suitable"]
            and not a["within_budget"]
            and a["estimated_mb"] is not None
        ]
        if workload.executable and over_budget_alternatives:
            alt_desc = ", ".join(
                f"{a['short_name']} ({a['estimated_mb']:.1f} MB)"
                for a in over_budget_alternatives[:2]
            )
            limitations.append(
                f"Budget trade-off: selected {selected.short_name or selected.concept_id} to stay "
                f"within configured execution limits; scientifically suitable "
                f"alternative(s) exceeding limits were deprioritized: {alt_desc}."
            )

        if not selected_assessment.get("scientifically_suitable", True):
            limitations.append(
                f"Suitability warning: {selected.short_name or selected.concept_id} may not match "
                "all requested scientific variables for this query."
            )
        if not supports_harmony:
            limitations.append(
                f"Collection {selected.concept_id} does not support Harmony subsetting; "
                "local processing path selected."
            )
        if not adapter_supported:
            limitations.append(
                f"Processing notice: collection {selected.concept_id} is discovered in CMR "
                "but does not yet have a dedicated scientific adapter in this runtime."
            )
        elif selected_adapter_meta and selected_adapter_meta.get("temporal_composite_note"):
            limitations.append(str(selected_adapter_meta["temporal_composite_note"]))
        if selected_ver and selected_ver.truncated:
            limitations.extend(selected_ver.notes)
        if not with_hits:
            limitations.append("WARNING: 0 granules matched the exact extent/time window.")

        plan_id = f"plan-{uuid.uuid4().hex[:12]}"
        card = PlanCard(
            plan_id=plan_id,
            conversation_id=conv_id,
            user_id=user_id,
            region_label=region_label,
            bbox=bbox,
            time_start=tr.start.isoformat(),
            time_end=tr.end.isoformat(),
            collections=ranked_collections[:5],
            selected_collection_id=selected.concept_id,
            granule_counts=granule_counts,
            granule_verifications=verifications,
            confidence=selected_ver.confidence if selected_ver else "unverified",
            coverage={
                "bbox": bbox.model_dump(),
                "crs": "EPSG:4326",
                "time_start": tr.start.isoformat(),
                "time_end": tr.end.isoformat(),
                "discovery_source": discovery_source,
                "adapter_supported": adapter_supported,
                "adapter_id": selected_adapter_meta["adapter_id"]
                if selected_adapter_meta
                else None,
                "adapter_loader": selected_adapter_meta["loader"]
                if selected_adapter_meta
                else None,
                "selected_granule_ids": selected_granule_ids,
                "actual_granule_temporal_coverage": actual_granule_coverage,
                "scientifically_suitable": bool(
                    selected_assessment.get("scientifically_suitable", True)
                ),
                "max_download_mb": self.budget.effective_batch_download_mb,
                "max_batch_download_mb": self.budget.effective_batch_download_mb,
                "max_total_download_mb": self.budget.max_total_download_mb,
                "max_batches": self.budget.max_batches,
                "max_concurrent_batches": self.budget.max_concurrent_batches,
                "max_files_per_task": self.budget.max_files_per_task,
                "batch_count": workload.batch_count,
                "batch_strategy": workload.strategy.value,
                "exceeds_download_budget": exceeds_download_budget,
                "exceeds_total_budget": workload.exceeds_total_budget,
                "exceeds_file_budget": exceeds_file_budget,
                "executable": workload.executable,
                "workload_plan": workload.model_dump(mode="json"),
                "candidate_assessments": candidate_assessments,
            },
            resolution={
                "spatial": selected.spatial_resolution or "See collection UMM metadata",
                "temporal": selected.temporal_resolution or "See collection UMM metadata",
                "harmony_capabilities": caps.model_dump(),
            },
            estimates=PlanEstimates(
                files=est_files,
                estimated_mb=est_mb,
                estimated_wall_min=workload.total_estimated_wall_min,
                estimated_cost_usd=0.0,
            ),
            method=method,
            limitations=limitations,
            execution_path=exec_path,
            output_formats=req.output_formats,
        )
        self.store.save_plan(plan_id, user_id, conv_id, card.model_dump(mode="json"))
        self.store.record_audit(
            user_id,
            "plan_proposed",
            {"plan_id": plan_id, "collection_id": selected.concept_id, "hits": granule_counts},
        )
        return card

    def _validate_numeric_budget(self, plan: dict[str, Any]) -> None:
        """Enforce single-batch OB-11 caps or multi-batch aggregate and per-batch bounds."""
        coverage = plan.get("coverage") or {}
        workload = coverage.get("workload_plan") if isinstance(coverage, dict) else None
        per_batch_limit = self.budget.effective_batch_download_mb

        if isinstance(workload, dict) and int(workload.get("batch_count") or 0) > 1:
            batches = workload.get("batches") or []
            batch_count = int(workload.get("batch_count") or len(batches))
            if batch_count > self.budget.max_batches:
                raise BudgetLimitExceeded(
                    f"Planned batch count ({batch_count}) exceeds limit ({self.budget.max_batches})"
                )
            for b in batches:
                b_files = int(b.get("estimated_granules") or 0)
                b_mb = b.get("estimated_download_mb")
                b_wall = float(b.get("estimated_wall_min") or 0.0)
                b_id = b.get("batch_id") or "batch"
                if b_files > self.budget.max_files_per_task:
                    raise BudgetLimitExceeded(
                        f"Batch {b_id} file count ({b_files}) exceeds limit "
                        f"({self.budget.max_files_per_task})"
                    )
                if b_mb is not None and float(b_mb) > per_batch_limit:
                    raise BudgetLimitExceeded(
                        f"Batch {b_id} download size ({float(b_mb):.1f} MB) exceeds per-batch "
                        f"limit ({per_batch_limit:.1f} MB)"
                    )
                if b_wall > float(self.budget.max_batch_wall_min):
                    raise BudgetLimitExceeded(
                        f"Batch {b_id} runtime ({b_wall:.1f} min) exceeds per-batch wall limit "
                        f"({self.budget.max_batch_wall_min} min)"
                    )
            total_mb = workload.get("total_estimated_download_mb")
            if total_mb is not None and float(total_mb) > self.budget.max_total_download_mb:
                raise BudgetLimitExceeded(
                    f"Total estimated download size ({float(total_mb):.1f} MB) exceeds aggregate "
                    f"limit ({self.budget.max_total_download_mb:.1f} MB)"
                )
            total_storage = workload.get("total_estimated_storage_mb")
            if (
                total_storage is not None
                and float(total_storage) > self.budget.max_aggregate_storage_mb
            ):
                raise BudgetLimitExceeded(
                    f"Total estimated storage ({float(total_storage):.1f} MB) exceeds aggregate "
                    f"storage limit ({self.budget.max_aggregate_storage_mb:.1f} MB)"
                )
            return

        estimates = plan.get("estimates") or {}
        files = int(estimates.get("files") or 0)
        est_mb = estimates.get("estimated_mb")
        est_wall = float(estimates.get("estimated_wall_min") or 0.0)

        if files > self.budget.max_files_per_task:
            raise BudgetLimitExceeded(
                f"Estimated file count ({files}) exceeds limit ({self.budget.max_files_per_task})"
            )
        if est_mb is not None and float(est_mb) > per_batch_limit:
            raise BudgetLimitExceeded(
                f"Estimated download size ({float(est_mb):.1f} MB) exceeds limit "
                f"({per_batch_limit:.1f} MB)"
            )
        if est_wall > float(self.budget.wall_min):
            raise BudgetLimitExceeded(
                f"Estimated runtime ({est_wall:.1f} min) exceeds wall limit "
                f"({self.budget.wall_min} min)"
            )

    def enforce_plan_budget(self, user_id: str, plan: dict[str, Any]) -> None:
        """Enforce OB-11 caps (files, download MB, wall time, concurrency) in the backend."""
        active = self.store.count_active_tasks()
        if active >= self.budget.max_concurrent_tasks:
            raise ConcurrencyLimitExceeded(active, self.budget.max_concurrent_tasks)
        self._validate_numeric_budget(plan)

    def submit_confirmed_job(
        self,
        user_id: str,
        plan_id: str,
        idempotency_key: str,
    ) -> tuple[dict[str, Any], bool]:
        """Create/return a job ONLY after plan confirmation and atomic OB-11 budget checks."""
        plan = self.store.get_plan(user_id, plan_id)
        if not plan:
            raise KeyError(plan_id)

        # Check numeric plan budgets before entering the atomic confirm/concurrency lock
        self._validate_numeric_budget(plan)

        task, deduped, blocked_active = self.store.confirm_and_create_task_atomic(
            user_id=user_id,
            plan_id=plan_id,
            definition=plan,
            idempotency_key=idempotency_key,
            max_concurrent_tasks=self.budget.max_concurrent_tasks,
        )
        if blocked_active is not None:
            raise ConcurrencyLimitExceeded(blocked_active, self.budget.max_concurrent_tasks)
        if not deduped:
            self.store.record_audit(
                user_id, "job_confirmed", {"plan_id": plan_id, "job_id": task["job_id"]}
            )
        return task, deduped

    def cleanup_job_temp_files(self, user_id: str, job_id: str) -> int:
        """Remove temporary scratch files for a canceled or failed job."""
        tmp_dir = (self.runs_root / user_id / job_id / "tmp").resolve()
        base = self.runs_root.resolve()
        if base not in tmp_dir.parents or not tmp_dir.exists():
            return 0
        removed = sum(1 for p in tmp_dir.rglob("*") if p.is_file())
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return removed

    async def run_with_timeout(
        self,
        user_id: str,
        job_id: str,
        coro: Any,
        *,
        timeout_s: float | None = None,
    ) -> Any:
        """Enforce max execution duration and clean up scratch files on timeout or failure."""
        limit = timeout_s if timeout_s is not None else float(self.budget.wall_min * 60)
        try:
            return await asyncio.wait_for(coro, timeout=limit)
        except TimeoutError as exc:
            self.cleanup_job_temp_files(user_id, job_id)
            self.store.update_task(
                user_id,
                job_id,
                state=JobState.FAILED,
                message=f"Execution timed out after {limit:.1f}s budget limit.",
                errors=[
                    {
                        "code": "wall_time_exceeded",
                        "message": f"Task exceeded {limit:.1f}s timeout",
                        "recoverable": True,
                    }
                ],
            )
            raise BudgetLimitExceeded(f"Execution exceeded {limit:.1f}s wall timeout") from exc
        except Exception as exc:
            self.cleanup_job_temp_files(user_id, job_id)
            self.store.update_task(
                user_id,
                job_id,
                state=JobState.FAILED,
                message=f"Execution failed: {exc}",
                errors=[{"code": "execution_failed", "message": str(exc), "recoverable": True}],
            )
            raise

    def check_job_status(self, user_id: str, job_id: str) -> dict[str, Any] | None:
        return self.store.get_task(user_id, job_id)

    def cancel_job(self, user_id: str, job_id: str) -> dict[str, Any] | None:
        removed = self.cleanup_job_temp_files(user_id, job_id)
        msg = "Canceled by user request; partial artifacts preserved if present."
        if removed:
            msg = f"{msg} Cleaned {removed} temporary file(s)."
        return self.store.update_task(
            user_id,
            job_id,
            state=JobState.CANCELED,
            message=msg,
        )

    def list_outputs(self, user_id: str) -> list[dict[str, Any]]:
        return self.store.list_manifests(user_id)


_MONTH_MAP = {
    "january": "01",
    "jan": "01",
    "february": "02",
    "feb": "02",
    "march": "03",
    "mar": "03",
    "april": "04",
    "apr": "04",
    "may": "05",
    "june": "06",
    "jun": "06",
    "july": "07",
    "jul": "07",
    "august": "08",
    "aug": "08",
    "september": "09",
    "sep": "09",
    "sept": "09",
    "october": "10",
    "oct": "10",
    "november": "11",
    "nov": "11",
    "december": "12",
    "dec": "12",
}

_NUM_TOKEN = r"[-+]?(?:\d+(?:\.\d+)?|\.\d+|nan|inf|infinity)"
_BBOX_LABEL_PATTERNS = {
    "west": (
        rf"(?:west|min_?lon|lon_?min|min_?x|(?<![A-Za-z])w(?=\s*[:=]))\s*[:=\s]\s*({_NUM_TOKEN})°?"
    ),
    "south": (
        rf"(?:south|min_?lat|lat_?min|min_?y|(?<![A-Za-z])s(?=\s*[:=]))\s*[:=\s]\s*({_NUM_TOKEN})°?"
    ),
    "east": (
        rf"(?:east|max_?lon|lon_?max|max_?x|(?<![A-Za-z])e(?=\s*[:=]))\s*[:=\s]\s*({_NUM_TOKEN})°?"
    ),
    "north": (
        rf"(?:north|max_?lat|lat_?max|max_?y|(?<![A-Za-z])n(?=\s*[:=]))\s*[:=\s]\s*({_NUM_TOKEN})°?"
    ),
}
_NON_PLACE_WORDS = {
    "i",
    "we",
    "you",
    "it",
    "they",
    "this",
    "that",
    "use",
    "find",
    "search",
    "analyze",
    "analyse",
    "show",
    "get",
    "what",
    "which",
    "can",
    "could",
    "would",
    "please",
    "download",
    "compare",
    "discover",
    "prepare",
    "satellite",
    "observations",
    "earthdata",
    "nasa",
    "collections",
    "data",
    "ndvi",
    "evi",
    "smap",
    "modis",
    "viirs",
    "lst",
    "wgs84",
    "epsg",
    "bounding",
    "bbox",
    "coordinates",
    "hello",
    "hi",
}


def _validate_bbox_values(
    west: Any, south: Any, east: Any, north: Any
) -> tuple[dict[str, float] | None, str | None]:
    """Validate 4 candidate coordinates against finite WGS84 BBox constraints."""
    try:
        vals = [float(west), float(south), float(east), float(north)]
    except (TypeError, ValueError):
        return None, "Bounding box coordinates must be numeric."
    if not all(math.isfinite(v) for v in vals):
        return None, "Bounding box coordinates must be finite numbers."
    try:
        bbox = BBox(west=vals[0], south=vals[1], east=vals[2], north=vals[3])
    except ValidationError as exc:
        first_err = exc.errors()[0].get("msg", str(exc)) if exc.errors() else str(exc)
        return None, first_err
    return {"west": bbox.west, "south": bbox.south, "east": bbox.east, "north": bbox.north}, None


def _bbox_from_mapping(obj: dict[str, Any]) -> tuple[dict[str, float] | None, str | None]:
    """Extract & validate bounding box from a JSON dict."""
    norm = {str(k).strip().lower(): v for k, v in obj.items()}
    if "bbox" in norm:
        inner = norm["bbox"]
        if isinstance(inner, list) and len(inner) == 4:
            return _validate_bbox_values(inner[0], inner[1], inner[2], inner[3])
        if isinstance(inner, dict):
            return _bbox_from_mapping(inner)

    w_key = next(
        (k for k in ("west", "min_lon", "lon_min", "minlon", "minx", "w") if k in norm),
        None,
    )
    s_key = next(
        (k for k in ("south", "min_lat", "lat_min", "minlat", "miny", "s") if k in norm),
        None,
    )
    e_key = next(
        (k for k in ("east", "max_lon", "lon_max", "maxlon", "maxx", "e") if k in norm),
        None,
    )
    n_key = next(
        (k for k in ("north", "max_lat", "lat_max", "maxlat", "maxy", "n") if k in norm),
        None,
    )
    if w_key and s_key and e_key and n_key:
        return _validate_bbox_values(norm[w_key], norm[s_key], norm[e_key], norm[n_key])
    return None, None


def _extract_bbox_from_text(text: str) -> tuple[dict[str, float] | None, str | None]:
    """Extract and validate a WGS84 bbox from JSON blocks, labeled prose, or 4-number lists."""
    # 1. Try JSON objects / 4-element arrays anywhere in the message
    decoder = json.JSONDecoder()
    idx = 0
    while idx < len(text):
        ch = text[idx]
        if ch in "{[":
            try:
                parsed, end_idx = decoder.raw_decode(text, idx)
                if isinstance(parsed, dict):
                    bbox_dict, err = _bbox_from_mapping(parsed)
                    if bbox_dict is not None or err is not None:
                        return bbox_dict, err
                elif isinstance(parsed, list) and len(parsed) == 4:
                    bbox_dict, err = _validate_bbox_values(*parsed)
                    if bbox_dict is not None or err is not None:
                        return bbox_dict, err
                idx = end_idx
                continue
            except (ValueError, TypeError):
                pass
        idx += 1

    # 2. Try explicit labeled coordinates (any order): west/south/east/north, min_lon/...
    found: dict[str, str] = {}
    for axis, pattern in _BBOX_LABEL_PATTERNS.items():
        m = re.search(rf"\b{pattern}", text, flags=re.IGNORECASE)
        if m:
            found[axis] = m.group(1)
    if len(found) == 4:
        return _validate_bbox_values(found["west"], found["south"], found["east"], found["north"])
    if found and len(found) >= 2 and re.search(r"\b(?:bounding\s*box|bbox|bounds)\b", text, re.I):
        return None, "Incomplete bounding box: specify all four values (west, south, east, north)."

    # 3. Try bbox keyword followed by tuple/array or 4 comma-separated numbers
    m_seq = re.search(
        rf"\b(?:bounding\s*box|bbox|bounds|extent)\b[^0-9\-+\[\(]{{0,25}}"
        rf"[\[\(]?\s*({_NUM_TOKEN})\s*,\s*({_NUM_TOKEN})\s*,\s*({_NUM_TOKEN})\s*,\s*({_NUM_TOKEN})\s*[\]\)]?",
        text,
        flags=re.IGNORECASE,
    )
    if m_seq:
        return _validate_bbox_values(m_seq.group(1), m_seq.group(2), m_seq.group(3), m_seq.group(4))

    return None, None


def _extract_crs_from_text(text: str) -> str | None:
    """Detect explicit coordinate reference system identifiers (normalizing WGS84 -> EPSG:4326)."""
    if re.search(r"\b(?:WGS[\s\-]?84|EPSG[:\s]?4326)\b", text, flags=re.IGNORECASE):
        return "EPSG:4326"
    m = re.search(r"\bEPSG[:\s](\d{4,6})\b", text, flags=re.IGNORECASE)
    if m:
        return f"EPSG:{m.group(1)}"
    return None


def _extract_temporal_from_text(text: str) -> dict[str, str]:
    """Extract ISO date ranges, month/year ranges, ISO months, or month names + years."""
    m_range = re.search(
        r"\b(20\d{2}|19\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b"
        r"\s*(?:to|through|until|and|-|–)\s*"
        r"\b(20\d{2}|19\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b",
        text,
        flags=re.IGNORECASE,
    )
    if m_range:
        start_s = f"{m_range.group(1)}-{m_range.group(2)}-{m_range.group(3)}"
        end_s = f"{m_range.group(4)}-{m_range.group(5)}-{m_range.group(6)}"
        return {"start_date": start_s, "end_date": end_s}

    month_names_re = "|".join(_MONTH_MAP.keys())
    m_month_range = re.search(
        rf"\b({month_names_re})\s+(20\d{{2}}|19\d{{2}})\s*(?:to|through|until|and|-|–)\s*"
        rf"({month_names_re})\s+(20\d{{2}}|19\d{{2}})\b",
        text,
        flags=re.IGNORECASE,
    )
    if m_month_range:
        m1 = _MONTH_MAP[m_month_range.group(1).lower()]
        y1 = int(m_month_range.group(2))
        m2 = _MONTH_MAP[m_month_range.group(3).lower()]
        y2 = int(m_month_range.group(4))
        last_day = calendar.monthrange(y2, int(m2))[1]
        return {
            "start_date": f"{y1}-{m1}-01",
            "end_date": f"{y2}-{m2}-{last_day:02d}",
        }

    m_year_range = re.search(
        r"\b(?:from|between)\s+(20\d{2}|19\d{2})\s*(?:to|through|until|and|-|–)\s*(20\d{2}|19\d{2})\b",
        text,
        flags=re.IGNORECASE,
    )
    if m_year_range:
        y1, y2 = m_year_range.group(1), m_year_range.group(2)
        return {"start_date": f"{y1}-01-01", "end_date": f"{y2}-12-31"}

    m_iso = re.search(r"\b(20\d{2}|19\d{2})-(0[1-9]|1[0-2])(?!-\d{2})\b", text)
    if m_iso:
        y_str, m_str = m_iso.group(1), m_iso.group(2)
        last_day = calendar.monthrange(int(y_str), int(m_str))[1]
        return {
            "month": f"{y_str}-{m_str}",
            "start_date": f"{y_str}-{m_str}-01",
            "end_date": f"{y_str}-{m_str}-{last_day:02d}",
        }

    for name, m_str in _MONTH_MAP.items():
        m_word = re.search(rf"\b{name}\s+(20\d{{2}}|19\d{{2}})\b", text, flags=re.IGNORECASE)
        if m_word:
            y_str = m_word.group(1)
            last_day = calendar.monthrange(int(y_str), int(m_str))[1]
            return {
                "month": f"{y_str}-{m_str}",
                "start_date": f"{y_str}-{m_str}-01",
                "end_date": f"{y_str}-{m_str}-{last_day:02d}",
            }
    return {}


def _clean_place_candidate(raw: str) -> str | None:
    """Normalize a candidate geographic phrase and filter out non-geographic clauses."""
    candidate = re.split(
        r"\b(?:during|in\s+(?:19|20)\d{2}|from\s+(?:19|20)\d{2}|between\s+(?:19|20)\d{2}"
        r"|for\s+(?:january|february|march|april|may|june|july|august|september|october|november|december"
        r"|\d{4}-\d{2}|satellite|vegetation|ndvi|soil|temperature))\b",
        raw,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    candidate = re.sub(
        r"^\s*(?:actually,?\s+|instead,?\s+|please\s+(?:use|analyze)\s+|the\s+|"
        r"(?:region|area|location)\s*(?:is|[:=])\s*)",
        "",
        candidate,
        flags=re.IGNORECASE,
    )
    candidate = re.sub(r"\b(?:instead|please)\b\.?$", "", candidate, flags=re.IGNORECASE)
    candidate = re.sub(r"\s+", " ", candidate).strip(" ,.;:()")
    if not candidate or len(candidate) < 2:
        return None
    words = [w.strip(".,").lower() for w in candidate.split()]
    if words[0] in _NON_PLACE_WORDS or words[0] in _MONTH_MAP:
        return None
    if re.search(r"\b(?:19|20)\d{2}\b", candidate):
        return None
    if not any(w[0].isalpha() and w[0].isupper() for w in candidate.replace(",", " ").split() if w):
        return None
    return candidate


def _extract_place_name_from_text(text: str) -> str | None:
    """Extract a human-readable geographic label without letting coordinates leak in."""
    cleaned = re.sub(r"\{[^{}]*\}", " ", text)
    cleaned = re.sub(r"\[[^\[\]]*\]", " ", cleaned)
    cleaned = re.sub(
        r"(?:use\s+)?(?:the\s+following\s+)?(?:bounding\s*box|bbox|bounds|extent)\b[^.;\n]*",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\b(?:WGS[\s\-]?84|EPSG[:\s]?\d{4,6})\b", " ", cleaned, flags=re.IGNORECASE)

    # 1. Explicit prepositions & region labels (handles "Central Valleys of Oaxaca, Mexico")
    tok = r"[A-ZÁÉÍÓÚÑ][A-Za-záéíóúñÁÉÍÓÚÑ\-]*"
    conn = r"(?:of|de|del|la|las|los|y)"
    phrase = rf"{tok}(?:\s+(?:{tok}|{conn})){{0,6}}(?:,\s*{tok}(?:\s+{tok}){{0,3}})?"
    for m_prep in re.finditer(
        rf"\b(?i:for|over|in|near|across|around|region\s*(?:is|[:=])?|area\s*(?:is|[:=])?|"
        rf"location\s*(?:is|[:=])?|change\s+(?:the\s+)?(?:region|area|location)\s+to|"
        rf"switch\s+to|analyze|study)\s+(?:(?i:the)\s+)?({phrase})",
        cleaned,
    ):
        cand = _clean_place_candidate(m_prep.group(1))
        if cand:
            return cand

    # 2. Standalone leading geographic sentence/clause (e.g. "Central Valleys of Oaxaca, Mexico")
    for part in re.split(r"(?<!\d)\.(?!\d)|;|\n", cleaned):
        cand = _clean_place_candidate(part)
        if cand:
            return cand
    return None


def extract_slots_from_message(message: str, existing_slots: dict[str, Any]) -> dict[str, Any]:
    """Extract region, bounding box, CRS, temporal window, and intent from natural language."""
    slots = dict(existing_slots)
    slots.pop("bbox_error", None)
    text = message.strip()

    # Temporal extraction
    temp_info = _extract_temporal_from_text(text)
    if temp_info:
        if "month" not in temp_info:
            slots.pop("month", None)
        slots.update(temp_info)

    # CRS & Bounding box extraction
    crs = _extract_crs_from_text(text)
    new_bbox, bbox_err = _extract_bbox_from_text(text)
    if bbox_err:
        slots["bbox_error"] = bbox_err
    elif new_bbox is not None:
        slots["bbox"] = new_bbox
        slots["crs"] = crs or slots.get("crs") or "EPSG:4326"
    elif crs:
        slots["crs"] = crs

    # Place extraction and region-correction semantics
    new_place = _extract_place_name_from_text(text)
    if new_place:
        if new_bbox is None and bbox_err is None:
            prev_place = str(existing_slots.get("place_name") or "").strip().lower()
            if prev_place and prev_place != new_place.lower():
                slots.pop("bbox", None)
            elif not prev_place and existing_slots.get("bbox"):
                slots.pop("bbox", None)
        slots["place_name"] = new_place

    # Intent keywords (domain-independent routing without hardcoding specific missions)
    lower = text.lower()
    if "ndvi" in lower or "vegetation" in lower or "evi" in lower:
        slots["scientific_intent"] = "vegetation index NDVI MODIS"
    elif "soil moisture" in lower or "smap" in lower:
        slots["scientific_intent"] = "SMAP soil moisture"
    elif "temperature" in lower or "lst" in lower:
        slots["scientific_intent"] = "land surface temperature"
    elif "precipitation" in lower or "rainfall" in lower or "gpm" in lower:
        slots["scientific_intent"] = "precipitation GPM IMERG"
    elif "snow" in lower or "ice" in lower:
        slots["scientific_intent"] = "snow cover MODIS"
    elif "aerosol" in lower or "air quality" in lower:
        slots["scientific_intent"] = "aerosol atmospheric MODIS"
    elif (
        "satellite" in lower
        or "observations" in lower
        or "collections" in lower
        or "analyze" in lower
    ):
        slots.setdefault("scientific_intent", "satellite earth observation")

    return slots


async def run_chat_turn(
    toolset: AgentToolset,
    user_id: str,
    conversation_id: str,
    message: str,
    timezone: str = "UTC",
) -> ChatResponse:
    """Process one turn with persistent slots, ambiguity asking, and PlanCard generation."""
    existing = toolset.store.get_conversation_slots(user_id, conversation_id)
    slots = extract_slots_from_message(message, existing)
    bbox_error = slots.pop("bbox_error", None)
    toolset.store.upsert_conversation_slots(user_id, conversation_id, slots)

    if bbox_error:
        return ChatResponse(
            conversation_id=conversation_id,
            reply=(
                f"{bbox_error} Please supply valid WGS84 bounds "
                "(west < east within [-180, 180], south < north within [-90, 90])."
            ),
            slots=slots,
            missing_slots=["bbox"],
            tool_activity=["slot_extraction"],
        )

    missing: list[str] = []
    if not slots.get("bbox") and not slots.get("place_name"):
        missing.append("region")
    if not slots.get("month") and not (slots.get("start_date") and slots.get("end_date")):
        missing.append("time_range")

    if missing:
        prompts = {
            "region": "which geographic region, place name, or bounding box",
            "time_range": "which date range or month/year",
        }
        ask_text = " and ".join(prompts[m] for m in missing)
        return ChatResponse(
            conversation_id=conversation_id,
            reply=f"To discover verified NASA Earthdata observations, please clarify {ask_text}.",
            slots=slots,
            missing_slots=missing,
            tool_activity=["slot_extraction"],
        )

    # Check ambiguity only when no explicit bounding box was supplied
    if slots.get("place_name") and not slots.get("bbox"):
        res = resolve_place_with_ambiguity(slots["place_name"])
        if res.ambiguous:
            return ChatResponse(
                conversation_id=conversation_id,
                reply=res.message,
                slots=slots,
                missing_slots=["region_disambiguation"],
                tool_activity=["geo.resolve_place_with_ambiguity"],
            )
        if not res.selected:
            return ChatResponse(
                conversation_id=conversation_id,
                reply=res.message,
                slots=slots,
                missing_slots=["region"],
                tool_activity=["geo.resolve_place_with_ambiguity"],
            )

    bbox_obj = BBox.model_validate(slots["bbox"]) if slots.get("bbox") else None
    req = PlanRequest(
        conversation_id=conversation_id,
        place_name=slots.get("place_name"),
        bbox=bbox_obj,
        month=slots.get("month"),
        start_date=slots.get("start_date"),
        end_date=slots.get("end_date"),
        timezone=timezone,
        scientific_intent=slots.get("scientific_intent", "satellite observation"),
    )
    try:
        plan_card = await toolset.propose_plan(user_id, req)
    except InvalidTimeSpec as exc:
        return ChatResponse(
            conversation_id=conversation_id,
            reply=exc.message,
            slots=slots,
            missing_slots=["time_range"],
            tool_activity=["geo.validate_temporal_span"],
        )
    summary_lines = [
        f"Discovered {len(plan_card.collections)} candidate NASA collections "
        f"for {plan_card.region_label} "
        f"({plan_card.time_start[:10]} to {plan_card.time_end[:10]}):"
    ]
    for col in plan_card.collections:
        hits = plan_card.granule_counts.get(col.concept_id, 0)
        summary_lines.append(
            f"- **{col.short_name or col.concept_id}** (`{col.concept_id}`): {col.title} "
            f"— verified granules (CMR-Hits): {hits}; spatial: {col.spatial_resolution or 'N/A'}; "
            f"temporal: {col.temporal_resolution or 'N/A'}."
        )
    summary_lines.append(
        f"\nProposed execution path: **{plan_card.execution_path.value}** ({plan_card.method}). "
        "Review the Plan Card and click **Confirm & Run** to authorize execution."
    )

    return ChatResponse(
        conversation_id=conversation_id,
        reply="\n".join(summary_lines),
        slots=slots,
        missing_slots=[],
        candidates=plan_card.collections,
        plan_card=plan_card,
        tool_activity=[
            "geo.resolve_place",
            "discovery.discover_collections",
            "discovery.verify_granules",
            "harmony.check_capabilities",
            "agent.propose_plan",
        ],
    )
