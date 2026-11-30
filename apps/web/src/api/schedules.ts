import { apiFetch, parseApiError } from "./client";
import type { ScheduleItem, ScheduleRun } from "./types";

export async function listSchedules(): Promise<{ schedules: ScheduleItem[]; runs: ScheduleRun[] }> {
  const resp = await apiFetch("/api/schedules");
  if (!resp.ok) {
    throw await parseApiError(resp, "Schedules fetch failed");
  }
  return resp.json();
}

export async function createSchedule(payload: {
  name: string;
  collection_id: string;
  region_label: string;
  bbox: number[];
  cadence: string;
  timezone: string;
  confirmed: boolean;
}): Promise<ScheduleItem> {
  const resp = await apiFetch("/api/schedules", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!resp.ok) {
    throw await parseApiError(resp, "Create schedule failed");
  }
  return resp.json();
}
