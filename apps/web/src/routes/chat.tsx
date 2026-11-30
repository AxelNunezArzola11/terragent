import React, { useState } from "react";
import { AuthError, cancelJob, confirmAction, retryJob, sendChat } from "../api/client";
import type { JobStatus, PlanCardData } from "../api/types";
import { ChatThread, type ChatTurn } from "../components/ChatThread";
import { MapView } from "../components/MapView";
import { PlanCard } from "../components/PlanCard";
import { ResultCard } from "../components/ResultCard";

export function ChatRoute({
  jobs,
  onJobStarted,
  onRefreshJobs,
  onUnauthorized,
}: {
  jobs: JobStatus[];
  onJobStarted: (jobId: string) => void;
  onRefreshJobs: () => Promise<void>;
  onUnauthorized: () => void;
}) {
  const [conversationId, setConversationId] = useState<string | undefined>(undefined);
  const [input, setInput] = useState("");
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [plan, setPlan] = useState<PlanCardData | null>(null);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSend(e: React.FormEvent) {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || busy) return;
    setError(null);
    setBusy(true);
    setTurns((prev) => [
      ...prev,
      { id: `u-${Date.now()}`, role: "user", content: trimmed },
    ]);
    setInput("");
    try {
      const res = await sendChat(trimmed, conversationId);
      setConversationId(res.conversation_id);
      setTurns((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: "assistant",
          content: res.reply,
          toolActivity: res.tool_activity,
        },
      ]);
      if (res.plan_card) {
        setPlan(res.plan_card);
        setActiveJobId(res.plan_card.confirmed_job_id ?? null);
      }
    } catch (err) {
      if (err instanceof AuthError) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : "Request failed");
    } finally {
      setBusy(false);
    }
  }

  async function handleConfirm(planId: string) {
    setBusy(true);
    setError(null);
    try {
      const res = await confirmAction(planId);
      setPlan((prev) =>
        prev && prev.plan_id === planId
          ? { ...prev, confirmed: true, confirmed_job_id: res.job_id }
          : prev,
      );
      setActiveJobId(res.job_id);
      onJobStarted(res.job_id);
      await onRefreshJobs();
    } catch (err) {
      if (err instanceof AuthError) {
        onUnauthorized();
        return;
      }
      setError(err instanceof Error ? err.message : "Confirmation failed");
    } finally {
      setBusy(false);
    }
  }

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

  const displayedJob =
    (activeJobId ? jobs.find((j) => j.job_id === activeJobId) : undefined) ??
    (plan?.confirmed_job_id
      ? jobs.find((j) => j.job_id === plan.confirmed_job_id)
      : undefined) ??
    jobs[0];

  return (
    <div>
      <form onSubmit={handleSend} className="card" style={{ display: "flex", gap: "0.5rem" }}>
        <label htmlFor="chat-prompt" className="visually-hidden">
          Ask TerraAgent
        </label>
        <input
          id="chat-prompt"
          type="text"
          style={{ flex: 1 }}
          placeholder="e.g. Find available satellite observations for Oaxaca, Mexico, during August 2024"
          value={input}
          onChange={(e) => setInput(e.target.value)}
        />
        <button type="submit" className="primary" disabled={busy || !input.trim()}>
          {busy ? "Working..." : "Ask"}
        </button>
      </form>

      {error && (
        <div role="alert" className="card" style={{ borderColor: "var(--danger)" }}>
          {error}
        </div>
      )}

      {plan && (
        <>
          <MapView bbox={plan.bbox} label={plan.region_label} />
          <PlanCard plan={plan} onConfirm={handleConfirm} busy={busy} />
        </>
      )}

      {displayedJob && (
        <section aria-label="Execution Status">
          <h2 style={{ fontSize: "1.1rem", marginBottom: "0.5rem" }}>Execution Status</h2>
          <ResultCard
            job={displayedJob}
            onCancel={handleCancel}
            onRetry={handleRetry}
            onUnauthorized={onUnauthorized}
          />
        </section>
      )}

      <ChatThread turns={turns} />
    </div>
  );
}
