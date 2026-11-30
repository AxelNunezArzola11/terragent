import React, { useId } from "react";
import type { StageEvent } from "../api/types";

const STAGE_LABELS: Array<{ key: string; label: string }> = [
  { key: "accepted", label: "1. Job Accepted" },
  { key: "granule_validation", label: "2. NASA Granule Validation" },
  { key: "nasa_download", label: "3. NASA Download" },
  { key: "scientific_processing", label: "4. Scientific Processing" },
  { key: "quality_validation", label: "5. Quality Validation" },
  { key: "artifact_upload", label: "6. Artifact Upload" },
  { key: "finalized", label: "7. Finalized" },
];

export function ProgressBar({
  pct,
  label,
  indeterminate = false,
  currentStage,
  stageEvents = [],
}: {
  pct: number;
  label: string;
  indeterminate?: boolean;
  currentStage?: string;
  stageEvents?: StageEvent[];
}) {
  const progressId = useId();
  const clamped = Math.max(0, Math.min(100, pct));
  const seenMap = new Map(stageEvents.map((ev) => [ev.stage, ev]));

  return (
    <div style={{ margin: "0.5rem 0" }}>
      <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.85rem", marginBottom: "0.25rem" }}>
        <label htmlFor={progressId}>{label}</label>
        <span>{indeterminate ? "In progress" : `${clamped}%`}</span>
      </div>
      {indeterminate ? (
        <progress id={progressId} max={100} />
      ) : (
        <progress id={progressId} value={clamped} max={100} />
      )}
      {stageEvents.length > 0 && (
        <ol
          aria-label="Execution Stages"
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "0.35rem 0.75rem",
            listStyle: "none",
            padding: 0,
            margin: "0.5rem 0 0",
            fontSize: "0.78rem",
          }}
        >
          {STAGE_LABELS.map((item) => {
            const reached = seenMap.get(item.key);
            const active = currentStage === item.key;
            return (
              <li
                key={item.key}
                style={{
                  color: reached ? (active ? "var(--accent)" : "var(--text)") : "var(--muted)",
                  fontWeight: active ? 600 : 400,
                }}
              >
                {reached ? "✓ " : "○ "}
                {item.label}
              </li>
            );
          })}
        </ol>
      )}
    </div>
  );
}
