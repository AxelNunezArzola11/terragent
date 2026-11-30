import React from "react";
import type { CandidateAssessment, PlanCardData, WorkloadPlan } from "../api/types";

interface PlanCardProps {
  plan: PlanCardData;
  onConfirm: (planId: string) => void;
  busy?: boolean;
}

export function PlanCard({ plan, onConfirm, busy = false }: PlanCardProps) {
  const spatialRes = String(plan.resolution?.spatial ?? "See UMM metadata");
  const temporalRes = String(plan.resolution?.temporal ?? "See UMM metadata");
  const selectedCol =
    plan.collections.find((col) => col.concept_id === plan.selected_collection_id) ??
    plan.collections[0];
  const selectedGranules = selectedCol ? (plan.granule_counts[selectedCol.concept_id] ?? 0) : 0;

  const workloadPlan =
    plan.coverage?.workload_plan && typeof plan.coverage.workload_plan === "object"
      ? (plan.coverage.workload_plan as WorkloadPlan)
      : null;

  const maxBatchMb =
    workloadPlan?.max_batch_download_mb ??
    (typeof plan.coverage?.max_batch_download_mb === "number"
      ? plan.coverage.max_batch_download_mb
      : typeof plan.coverage?.max_download_mb === "number"
        ? plan.coverage.max_download_mb
        : 100.0);
  const maxTotalMb =
    workloadPlan?.max_total_download_mb ??
    (typeof plan.coverage?.max_total_download_mb === "number"
      ? plan.coverage.max_total_download_mb
      : 1000.0);
  const maxBatches =
    workloadPlan?.max_batches ??
    (typeof plan.coverage?.max_batches === "number" ? plan.coverage.max_batches : 60);

  const batchCount =
    workloadPlan?.batch_count ??
    (typeof plan.coverage?.batch_count === "number" ? plan.coverage.batch_count : 1);
  const batchStrategy =
    workloadPlan?.strategy ??
    (typeof plan.coverage?.batch_strategy === "string" ? plan.coverage.batch_strategy : "single");

  const maxFiles =
    typeof plan.coverage?.max_files_per_task === "number" ? plan.coverage.max_files_per_task : null;
  const estMb = workloadPlan?.total_estimated_download_mb ?? plan.estimates.estimated_mb;
  const maxSingleBatchMb =
    workloadPlan?.max_single_batch_mb ?? (batchCount === 1 ? estMb : null);

  const exceedsDownloadBudget =
    workloadPlan != null
      ? workloadPlan.exceeds_batch_budget || workloadPlan.exceeds_total_budget
      : typeof plan.coverage?.exceeds_download_budget === "boolean"
        ? plan.coverage.exceeds_download_budget
        : estMb != null && estMb > maxBatchMb;
  const exceedsFileBudget =
    typeof plan.coverage?.exceeds_file_budget === "boolean"
      ? plan.coverage.exceeds_file_budget
      : batchCount === 1 && maxFiles != null && plan.estimates.files > maxFiles;
  const isBlocked =
    exceedsDownloadBudget ||
    exceedsFileBudget ||
    (workloadPlan != null && !workloadPlan.executable);

  const blockingReasons = workloadPlan?.blocking_reasons ?? [];
  const alternatives = workloadPlan?.alternatives ?? [];

  const adapterSupported =
    typeof plan.coverage?.adapter_supported === "boolean" ? plan.coverage.adapter_supported : null;
  const candidateAssessments = Array.isArray(plan.coverage?.candidate_assessments)
    ? (plan.coverage.candidate_assessments as CandidateAssessment[])
    : [];
  const assessmentById = new Map(candidateAssessments.map((item) => [item.concept_id, item]));

  return (
    <section className="card" aria-label="Execution Plan Card">
      <header
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "0.5rem",
          flexWrap: "wrap",
        }}
      >
        <h2 style={{ margin: 0, fontSize: "1.15rem" }}>Execution Plan: {plan.region_label}</h2>
        <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
          <span className="badge">
            {plan.confirmed ? "Confirmed Job" : "Unconfirmed Plan"}
          </span>
          <span className="badge">{plan.execution_path}</span>
        </div>
      </header>

      <p style={{ color: "var(--muted)", marginTop: "0.35rem" }}>
        Window: {plan.time_start.slice(0, 10)} to {plan.time_end.slice(0, 10)} · Confidence:{" "}
        <strong>{plan.confidence}</strong>
      </p>

      {isBlocked && (
        <div
          role="alert"
          style={{
            border: "1px solid var(--warn)",
            background: "rgba(245, 158, 11, 0.12)",
            borderRadius: "6px",
            padding: "0.65rem 0.85rem",
            marginBottom: "0.75rem",
            fontSize: "0.88rem",
          }}
        >
          <strong>Download Budget Exceeded / Plan Blocked:</strong>{" "}
          {blockingReasons.length > 0 ? (
            <ul style={{ margin: "0.35rem 0 0", paddingLeft: "1.2rem" }}>
              {blockingReasons.map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          ) : estMb != null ? (
            `Estimated download (~${estMb.toFixed(1)} MB) exceeds the configured ${maxBatchMb.toFixed(1)} MB limit.`
          ) : (
            `Estimated file count (${plan.estimates.files}) exceeds the configured task limit.`
          )}
          {alternatives.length > 0 && (
            <div style={{ marginTop: "0.35rem", fontSize: "0.83rem" }}>
              Suggested alternatives: {alternatives.join(" ")}
            </div>
          )}
        </div>
      )}

      <div
        className="table-scroll"
        tabIndex={0}
        role="region"
        aria-label="Verified NASA collections table"
      >
        <table>
          <thead>
            <tr>
              <th scope="col">Collection</th>
              <th scope="col">Verified Granules</th>
              <th scope="col">Spatial / Temporal</th>
            </tr>
          </thead>
          <tbody>
            {plan.collections.map((col) => {
              const isSelected = col.concept_id === plan.selected_collection_id;
              const assessment = assessmentById.get(col.concept_id);
              return (
                <tr key={col.concept_id}>
                  <td>
                    <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
                      <strong>{col.short_name || col.concept_id}</strong>
                      {isSelected && <span className="badge">Selected</span>}
                    </div>
                    <div style={{ fontSize: "0.8rem", color: "var(--muted)" }}>
                      {col.concept_id}
                      {assessment?.estimated_mb != null
                        ? ` · ~${assessment.estimated_mb.toFixed(1)} MB (${
                            assessment.within_budget ? "within budget" : "over budget"
                          })`
                        : ""}
                    </div>
                  </td>
                  <td>{plan.granule_counts[col.concept_id] ?? 0}</td>
                  <td>
                    {col.spatial_resolution || spatialRes} / {col.temporal_resolution || temporalRes}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <dl style={{ display: "grid", gridTemplateColumns: "auto 1fr", gap: "0.35rem 1rem", marginTop: "0.75rem" }}>
        <dt>Selected Dataset</dt>
        <dd style={{ margin: 0 }}>
          {selectedCol
            ? `${selectedCol.short_name || selectedCol.concept_id} (${selectedCol.concept_id})`
            : plan.selected_collection_id}{" "}
          · {selectedGranules} verified granule(s)
        </dd>
        <dt>Processing Adapter</dt>
        <dd style={{ margin: 0 }}>
          {adapterSupported === true
            ? "Supported local NDVI/EVI processing adapter"
            : adapterSupported === false
              ? "CMR discovery only (no dedicated local processing adapter)"
              : "See collection capabilities"}
        </dd>
        <dt>Planned Batches</dt>
        <dd style={{ margin: 0 }}>
          {batchCount} batch(es) ({batchStrategy}, max {maxBatches}, sequential)
        </dd>
        <dt>Per-Batch Budget</dt>
        <dd style={{ margin: 0 }}>
          {maxSingleBatchMb != null
            ? `~${maxSingleBatchMb.toFixed(1)} MB max / ${maxBatchMb.toFixed(1)} MB limit`
            : `${maxBatchMb.toFixed(1)} MB limit per batch`}
        </dd>
        <dt>Total Workload</dt>
        <dd style={{ margin: 0 }}>
          {estMb != null
            ? `~${estMb.toFixed(1)} MB / ${
                batchCount > 1 ? maxTotalMb.toFixed(1) : maxBatchMb.toFixed(1)
              } MB limit (${isBlocked ? "exceeds budget" : "within budget"})`
            : `Not estimated · ${maxBatchMb.toFixed(1)} MB per-batch limit`}
        </dd>
        <dt>Method</dt>
        <dd style={{ margin: 0 }}>{plan.method}</dd>
        <dt>Estimates</dt>
        <dd style={{ margin: 0 }}>
          {plan.estimates.files} file(s)
          {estMb != null ? ` · ~${estMb.toFixed(1)} MB` : ""} · ~
          {plan.estimates.estimated_wall_min} min · ${plan.estimates.estimated_cost_usd.toFixed(2)}
        </dd>
      </dl>

      {plan.limitations.length > 0 && (
        <ul style={{ color: "var(--warn)", fontSize: "0.85rem", paddingLeft: "1.25rem" }}>
          {plan.limitations.map((lim, i) => (
            <li key={i}>{lim}</li>
          ))}
        </ul>
      )}

      <p style={{ fontSize: "0.84rem", color: "var(--muted)", marginTop: "0.75rem" }}>
        Approval initiates real NASA Earthdata data access, scientific processing, and private
        Tigris storage.
      </p>
      <div style={{ display: "flex", gap: "0.75rem", marginTop: "0.5rem" }}>
        <button
          type="button"
          className="primary"
          disabled={busy || plan.confirmed}
          onClick={() => onConfirm(plan.plan_id)}
        >
          {plan.confirmed ? `Confirmed (${plan.confirmed_job_id})` : "Confirm & Run"}
        </button>
      </div>
    </section>
  );
}
