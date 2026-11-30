import React from "react";
import type { ScheduleRun } from "../api/types";

export function HistoryView({ runs }: { runs: ScheduleRun[] }) {
  if (runs.length === 0) {
    return <p style={{ color: "var(--muted)" }}>No schedule executions recorded yet.</p>;
  }
  return (
    <div
      className="table-scroll"
      tabIndex={0}
      role="region"
      aria-label="Schedule execution history table"
    >
      <table>
        <thead>
          <tr>
            <th>Run ID</th>
            <th>Schedule</th>
            <th>State</th>
            <th>Notice</th>
            <th>Timestamp</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.run_id}>
              <td>{r.run_id}</td>
              <td>{r.schedule_id}</td>
              <td>
                <span className="badge">{r.state}</span>
              </td>
              <td>{r.history?.notice ?? "—"}</td>
              <td>{r.created_at}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
