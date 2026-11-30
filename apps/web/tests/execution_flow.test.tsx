import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, expect, it, vi, afterEach } from "vitest";

vi.mock("maplibre-gl", () => ({
  default: {
    Map: class {
      remove() {}
    },
  },
}));

import App from "../src/app";

const MOCK_PLAN = {
  plan_id: "plan-oaxaca-p4",
  conversation_id: "conv-p4",
  user_id: "owner-axel",
  region_label: "Central Valleys, Oaxaca, Mexico",
  bbox: { west: -96.95, south: 16.85, east: -96.55, north: 17.2 },
  time_start: "2024-08-01T00:00:00Z",
  time_end: "2024-08-31T23:59:59Z",
  collections: [
    {
      concept_id: "C2631828309-LPCLOUD",
      short_name: "VNP13A3",
      title: "VIIRS Monthly NDVI 1km",
      summary: "Monthly VI",
      spatial_resolution: "1 km",
      temporal_resolution: "Monthly",
      formats: ["HDF5"],
      source: "cmr_rest",
    },
  ],
  selected_collection_id: "C2631828309-LPCLOUD",
  granule_counts: { "C2631828309-LPCLOUD": 1 },
  confidence: "exact",
  coverage: { adapter_supported: true },
  resolution: { spatial: "1 km", temporal: "Monthly" },
  estimates: { files: 1, estimated_mb: 10.01, estimated_wall_min: 1, estimated_cost_usd: 0 },
  method: "earthaccess download + local scientific processing",
  limitations: ["Earthdata Login required before downloading granules."],
  execution_path: "earthaccess_local",
  output_formats: ["geotiff", "netcdf", "json"],
  confirmed: false,
};

describe("Phase 4 authenticated conversational execution UI", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("gates protected UI on owner session, runs conversational workflow, downloads artifact, and signs out", async () => {
    let authenticated = false;
    let jobsCallIdx = 0;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const headers = (init?.headers ?? {}) as Record<string, string>;
      expect(init?.credentials).toBe("include");
      expect(headers["X-User-Id"]).toBeUndefined();

      if (url === "/api/auth/session") {
        if (!authenticated) {
          return { ok: false, status: 401, json: async () => ({ detail: "Not authenticated" }) } as Response;
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({ authenticated: true, user_id: "owner-axel", expires_at: 9999999999 }),
        } as Response;
      }

      if (url === "/api/auth/config") {
        return {
          ok: true,
          status: 200,
          json: async () => ({ owner_auth_configured: true, auth_mode: "owner_cookie_hmac" }),
        } as Response;
      }

      if (url === "/api/auth/login") {
        authenticated = true;
        return {
          ok: true,
          status: 200,
          json: async () => ({ authenticated: true, user_id: "owner-axel", expires_at: 9999999999 }),
        } as Response;
      }

      if (url === "/api/auth/logout") {
        authenticated = false;
        return { ok: true, status: 200, json: async () => ({ authenticated: false }) } as Response;
      }

      if (url === "/api/jobs") {
        expect(authenticated).toBe(true);
        jobsCallIdx += 1;
        if (jobsCallIdx === 1) {
          return {
            ok: true,
            status: 200,
            json: async () => [
              {
                job_id: "job-prev-fail",
                user_id: "owner-axel",
                state: "failed",
                execution_path: "earthaccess_local",
                stage: "nasa_download",
                stage_events: [
                  { stage: "accepted", state: "queued", message: "Queued", at: "2026-11-28T00:00:00Z" },
                ],
                progress_pct: 35,
                message: "Upstream timeout during download",
                result_urls: [],
                artifacts: [],
                errors: [
                  {
                    code: "download_failed",
                    message: "Transient timeout on EDL host",
                    recoverable: true,
                  },
                ],
              },
            ],
          } as Response;
        }
        return {
          ok: true,
          status: 200,
          json: async () => [
            {
              job_id: "job-live-p4",
              user_id: "owner-axel",
              plan_id: "plan-oaxaca-p4",
              state: "succeeded",
              execution_path: "earthaccess_local",
              stage: "finalized",
              stage_events: [
                { stage: "accepted", state: "queued", message: "Queued", at: "2026-11-28T01:00:00Z" },
                { stage: "scientific_processing", state: "running", message: "Processing", at: "2026-11-28T01:00:02Z" },
                { stage: "finalized", state: "succeeded", message: "Done", at: "2026-11-28T01:00:05Z" },
              ],
              progress_pct: 100,
              message: "Scientific workflow completed",
              result_urls: [],
              validation_status: "passed",
              scientific_summary: {
                collection_id: "C2631828309-LPCLOUD",
                granule_ids: ["G3237562296-LPCLOUD"],
                temporal_coverage: "2024-08",
                crs: "EPSG:4326",
                spatial_resolution: "1 km",
                variable: "NDVI",
                mean: 0.72998,
                min: 0.3835,
                max: 0.901,
                valid_pixel_count: 371,
                qa_retained_pct: 26.5,
              },
              artifacts: [
                {
                  label: "geotiff",
                  filename: "ndvi.tif",
                  bytes: 12078,
                  sha256: "902f72b12f574caa",
                },
              ],
              updated_at: "2026-11-28T01:00:05Z",
            },
          ],
        } as Response;
      }

      if (url === "/api/chat") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            conversation_id: "conv-p4",
            reply: "Found VNP13A3 for Central Valleys, Oaxaca.",
            slots: {},
            missing_slots: [],
            candidates: MOCK_PLAN.collections,
            plan_card: MOCK_PLAN,
            tool_activity: ["agent.propose_plan"],
          }),
        } as Response;
      }

      if (url === "/api/confirm") {
        expect(headers["X-Idempotency-Key"]).toBeTruthy();
        return {
          ok: true,
          status: 200,
          json: async () => ({
            job_id: "job-live-p4",
            plan_id: "plan-oaxaca-p4",
            state: "queued",
            execution_path: "earthaccess_local",
            deduped: false,
          }),
        } as Response;
      }

      if (url === "/api/jobs/job-prev-fail/retry") {
        return {
          ok: true,
          status: 200,
          json: async () => ({ job_id: "job-prev-fail", state: "queued", message: "Re-queued" }),
        } as Response;
      }

      if (url === "/api/jobs/job-live-p4/artifacts/geotiff/download") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            job_id: "job-live-p4",
            label: "geotiff",
            filename: "ndvi.tif",
            download_url: "https://fly.storage.tigris.dev/presigned-stub",
            expires_in_s: 300,
          }),
        } as Response;
      }

      throw new Error(`Unexpected fetch ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    render(<App />);

    // Protected routes must NOT render before login; Owner Sign-In appears first
    await screen.findByRole("heading", { name: /Owner Sign-In/i });
    expect(screen.queryByLabelText(/Ask TerraAgent/i)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Owner Passphrase/i), {
      target: { value: "Valid-Owner-Passphrase!" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Sign In$/i }));

    // Persisted failure recovered on authenticated mount & retry works
    await screen.findByText(/Transient timeout on EDL host/i);
    fireEvent.click(screen.getByRole("button", { name: /Retry Job/i }));

    // Submit conversational prompt -> plan displayed
    const promptInput = screen.getByLabelText(/Ask TerraAgent/i);
    fireEvent.change(promptInput, {
      target: { value: "Analyze vegetation in Oaxaca for August 2024" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Ask$/i }));

    await screen.findByText(/Execution Plan: Central Valleys, Oaxaca, Mexico/i);
    fireEvent.click(screen.getByRole("button", { name: /Confirm & Run/i }));

    await screen.findByText(/Completed & Scientifically Validated/i);
    expect(screen.getByText(/mean 0.72998/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Download GEOTIFF \(ndvi\.tif\)/i }));
    await waitFor(() =>
      expect(openSpy).toHaveBeenCalledWith(
        "https://fly.storage.tigris.dev/presigned-stub",
        "_blank",
        "noopener,noreferrer",
      ),
    );

    // Sign Out invalidates UI state and returns to Owner Sign-In
    fireEvent.click(screen.getByRole("button", { name: /Sign Out/i }));
    await screen.findByRole("heading", { name: /Owner Sign-In/i });
  });

  it("clears protected UI when a protected endpoint returns 401", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/auth/session") {
        return {
          ok: true,
          status: 200,
          json: async () => ({ authenticated: true, user_id: "owner-axel", expires_at: 9999999999 }),
        } as Response;
      }
      if (url === "/api/jobs") {
        return { ok: false, status: 401, json: async () => ({ detail: "Expired" }) } as Response;
      }
      throw new Error(`Unexpected fetch ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<App />);
    await screen.findByText(/Session expired or invalid/i);
    expect(screen.queryByLabelText(/Ask TerraAgent/i)).not.toBeInTheDocument();
  });
});
