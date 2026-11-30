import React, { useState } from "react";
import { AuthError, getArtifactDownload } from "../api/client";
import type { JobStatus } from "../api/types";
import { ProgressBar } from "./ProgressBar";

const ACTIVE_STATES = new Set(["queued", "running", "validating", "uploading"]);

const ARTIFACT_DISPLAY_META: Record<string, { title: string; format: string }> = {
  summary_csv: { title: "NDVI Statistics (CSV)", format: "CSV" },
  pixels_csv: { title: "NDVI Pixel Data (CSV)", format: "CSV" },
  csv: { title: "NDVI Statistics (CSV)", format: "CSV" },
  netcdf: { title: "NetCDF", format: "NetCDF" },
  geotiff: { title: "GeoTIFF", format: "GeoTIFF" },
  json: { title: "NDVI Summary (JSON)", format: "JSON" },
  manifest: { title: "Manifest", format: "JSON" },
  provenance: { title: "Provenance", format: "JSON" },
  report: { title: "Scientific Report", format: "JSON" },
  consolidated_summary: { title: "Consolidated Summary", format: "JSON" },
};

function formatArtifactBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function ResultCard({
  job,
  onCancel,
  onRetry,
  onUnauthorized,
}: {
  job: JobStatus;
  onCancel?: (jobId: string) => void;
  onRetry?: (jobId: string) => void;
  onUnauthorized?: () => void;
}) {
  const [downloading, setDownloading] = useState<string | null>(null);
  const [downloadErr, setDownloadErr] = useState<string | null>(null);

  const active = ACTIVE_STATES.has(job.state);
  const succeededAndValidated =
    job.state === "succeeded" && (job.validation_status ?? "unverified") !== "failed";
  const artifacts = job.artifacts ?? [];
  const errors = job.errors ?? [];
  const primaryErr = errors[errors.length - 1];
  const retryable = Boolean(primaryErr?.recoverable ?? true);
  const summary = job.scientific_summary;

  async function handleDownload(label: string) {
    setDownloadErr(null);
    setDownloading(label);
    try {
      const resp = await getArtifactDownload(job.job_id, label);
      window.open(resp.download_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      if (err instanceof AuthError) {
        onUnauthorized?.();
        return;
      }
      setDownloadErr(err instanceof Error ? err.message : "Failed to authorize download");
    } finally {
      setDownloading(null);
    }
  }

  return (
    <article className="card" aria-label={`Job ${job.job_id}`}>
      <header style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
        <div>
          <h3 style={{ margin: 0, fontSize: "1rem" }}>Job {job.job_id}</h3>
          {job.updated_at && (
            <div style={{ fontSize: "0.78rem", color: "var(--muted)" }}>
              Last update: {job.updated_at.slice(0, 19).replace("T", " ")} UTC
            </div>
          )}
        </div>
        <span className="badge">{job.state}</span>
      </header>

      <ProgressBar
        pct={job.progress_pct}
        label={job.message || job.execution_path}
        indeterminate={active && job.progress_pct === 0}
        currentStage={job.stage}
        stageEvents={job.stage_events}
      />

      {job.batch_summary && job.batch_summary.total_batches > 1 && (
        <div style={{ fontSize: "0.82rem", color: "var(--muted)", marginTop: "0.35rem" }}>
          Incremental batches ({job.batch_summary.strategy}):{" "}
          <strong>
            {job.batch_summary.completed_batches} / {job.batch_summary.total_batches}
          </strong>{" "}
          completed
          {job.batch_summary.failed_batches > 0
            ? ` · ${job.batch_summary.failed_batches} failed`
            : ""}
        </div>
      )}

      {succeededAndValidated && (
        <div
          role="status"
          aria-live="polite"
          style={{
            marginTop: "0.5rem",
            padding: "0.6rem",
            borderRadius: "6px",
            border: "1px solid var(--ok)",
          }}
        >
          <strong>Completed &amp; Scientifically Validated</strong>
          {summary && (
            <dl
              style={{
                display: "grid",
                gridTemplateColumns: "auto 1fr",
                gap: "0.25rem 1rem",
                margin: "0.45rem 0 0",
                fontSize: "0.85rem",
              }}
            >
              {summary.collection_id && (
                <>
                  <dt>Collection</dt>
                  <dd style={{ margin: 0 }}>{summary.collection_id}</dd>
                </>
              )}
              {summary.granule_ids && summary.granule_ids.length > 0 && (
                <>
                  <dt>Granules</dt>
                  <dd style={{ margin: 0 }}>{summary.granule_ids.join(", ")}</dd>
                </>
              )}
              {summary.temporal_coverage && (
                <>
                  <dt>Temporal Window</dt>
                  <dd style={{ margin: 0 }}>{summary.temporal_coverage}</dd>
                </>
              )}
              {summary.crs && (
                <>
                  <dt>CRS &amp; Resolution</dt>
                  <dd style={{ margin: 0 }}>
                    {summary.crs} · {summary.spatial_resolution ?? "Native"}
                  </dd>
                </>
              )}
              {summary.mean != null && (
                <>
                  <dt>{summary.variable ?? "Index"} Stats</dt>
                  <dd style={{ margin: 0 }}>
                    mean {summary.mean} · min {summary.min ?? "—"} · max {summary.max ?? "—"} · valid{" "}
                    {summary.valid_pixel_count ?? "—"} pixels ({summary.qa_retained_pct ?? "—"}% QA)
                  </dd>
                </>
              )}
              <dt>Validation</dt>
              <dd style={{ margin: 0 }}>{job.validation_status ?? "passed"}</dd>
            </dl>
          )}
        </div>
      )}

      {job.state === "failed" && (
        <div
          role="alert"
          style={{
            marginTop: "0.5rem",
            padding: "0.6rem",
            borderRadius: "6px",
            border: "1px solid var(--danger)",
          }}
        >
          <strong>Execution Failed</strong>
          {primaryErr?.code && (
            <span className="badge" style={{ marginLeft: "0.5rem" }}>
              {primaryErr.code}
            </span>
          )}
          <p style={{ margin: "0.35rem 0 0", fontSize: "0.88rem" }}>
            {primaryErr?.message || job.message || "Task did not complete."}
          </p>
          {artifacts.length > 0 && (
            <p style={{ margin: "0.25rem 0 0", fontSize: "0.82rem", color: "var(--muted)" }}>
              {artifacts.length} partial artifact(s) preserved.
            </p>
          )}
        </div>
      )}

      {artifacts.length > 0 && (
        <div style={{ marginTop: "0.75rem" }}>
          <h4 style={{ margin: "0 0 0.4rem", fontSize: "0.9rem" }}>
            {succeededAndValidated ? "Validated Artifacts" : "Partial Artifacts (Unvalidated)"}
          </h4>
          <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: "0.4rem" }}>
            {artifacts.map((art) => {
              const meta = ARTIFACT_DISPLAY_META[art.label] ?? {
                title: art.label.toUpperCase(),
                format: art.filename.split(".").pop()?.toUpperCase() || "FILE",
              };
              return (
                <li
                  key={art.label}
                  style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}
                >
                  <span style={{ fontSize: "0.85rem" }}>
                    <strong>{meta.title}</strong> · {meta.format} · {art.filename} (
                    {formatArtifactBytes(art.bytes)} · sha256{" "}
                    <code>{art.sha256.slice(0, 12)}</code>)
                  </span>
                  <button
                    type="button"
                    disabled={downloading === art.label}
                    onClick={() => handleDownload(art.label)}
                  >
                    {downloading === art.label
                      ? `Authorizing ${meta.title}...`
                      : `Download ${meta.title} (${art.filename})`}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {artifacts.length === 0 && job.result_urls.length > 0 && (
        <ul>
          {job.result_urls.map((url) => (
            <li key={url}>
              <a href={url} target="_blank" rel="noreferrer">
                {url}
              </a>
            </li>
          ))}
        </ul>
      )}

      {downloadErr && (
        <div role="alert" style={{ color: "var(--danger)", fontSize: "0.85rem", marginTop: "0.4rem" }}>
          {downloadErr}
        </div>
      )}

      <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.75rem" }}>
        {active && onCancel && (
          <button type="button" onClick={() => onCancel(job.job_id)}>
            Cancel Job
          </button>
        )}
        {job.state === "failed" && retryable && onRetry && (
          <button type="button" className="primary" onClick={() => onRetry(job.job_id)}>
            Retry Job
          </button>
        )}
      </div>
    </article>
  );
}
