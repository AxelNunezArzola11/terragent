import React, { useEffect, useState } from "react";
import { AuthError } from "../api/client";
import { listSchedules } from "../api/schedules";
import type { ScheduleItem, ScheduleRun } from "../api/types";
import { HistoryView } from "../components/HistoryView";

export function SchedulesRoute({ onUnauthorized }: { onUnauthorized?: () => void }) {
  const [schedules, setSchedules] = useState<ScheduleItem[]>([]);
  const [runs, setRuns] = useState<ScheduleRun[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void listSchedules()
      .then((res) => {
        setSchedules(res.schedules);
        setRuns(res.runs);
      })
      .catch((err) => {
        if (err instanceof AuthError) {
          onUnauthorized?.();
          return;
        }
        setError(err instanceof Error ? err.message : "Failed to load schedules");
      });
  }, [onUnauthorized]);

  return (
    <section>
      <h2>Schedules &amp; Run History</h2>
      {error && <p className="card">{error}</p>}
      <div className="card">
        <h3>Configured Schedules</h3>
        {schedules.length === 0 ? (
          <p style={{ color: "var(--muted)" }}>No active schedules configured.</p>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Collection</th>
                  <th>Cadence</th>
                  <th>Timezone</th>
                  <th>State</th>
                  <th>Next Run</th>
                </tr>
              </thead>
              <tbody>
                {schedules.map((s) => (
                  <tr key={s.id}>
                    <td>{s.definition.name}</td>
                    <td>{s.definition.collection_id}</td>
                    <td>{s.definition.cadence}</td>
                    <td>{s.tz}</td>
                    <td>
                      <span className="badge">{s.state}</span>
                    </td>
                    <td>{s.next_run_at ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <div className="card">
        <h3>Execution History</h3>
        <HistoryView runs={runs} />
      </div>
    </section>
  );
}
