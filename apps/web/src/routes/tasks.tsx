import React, { useState } from "react";
import { AuthError, cancelJob, retryJob } from "../api/client";
import type { JobStatus } from "../api/types";
import { ResultCard } from "../components/ResultCard";

export function TasksRoute({
  jobs,
  onRefreshJobs,
  onUnauthorized,
}: {
  jobs: JobStatus[];
  onRefreshJobs: () => Promise<void>;
  onUnauthorized: () => void;
}) {
  const [error, setError] = useState<string | null>(null);

  async function handleCancel(jobId: string) {
    setError(null);
    try {
      await cancelJob(jobId);
      await onRefreshJobs();
    } catch (err) {
      if (err instanceof AuthError) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : "Action failed");
    }
  }

  async function handleRetry(jobId: string) {
    setError(null);
    try {
      await retryJob(jobId);
      await onRefreshJobs();
    } catch (err) {
      if (err instanceof AuthError) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : "Action failed");
    }
  }

  return (
    <section>
      <h2>Tasks &amp; Outputs</h2>
      {error && (
        <div role="alert" className="card" style={{ borderColor: "var(--danger)" }}>
          {error}
        </div>
      )}
      {jobs.length === 0 ? (
        <p className="card" style={{ color: "var(--muted)" }}>
          No confirmed jobs yet. Propose and confirm a plan from Chat first.
        </p>
      ) : (
        jobs.map((job) => (
          <ResultCard
            key={job.job_id}
            job={job}
            onCancel={handleCancel}
            onRetry={handleRetry}
            onUnauthorized={onUnauthorized}
          />
        ))
      )}
    </section>
  );
}
