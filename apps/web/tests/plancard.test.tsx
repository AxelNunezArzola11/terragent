import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { PlanCard } from "../src/components/PlanCard";
import type { PlanCardData } from "../src/api/types";

const SAMPLE_PLAN: PlanCardData = {
  plan_id: "plan-abc123",
  conversation_id: "conv-1",
  user_id: "demo-user",
  region_label: "Oaxaca, Mexico",
  bbox: { west: -98.55, south: 15.66, east: -93.87, north: 18.67 },
  time_start: "2024-08-01T00:00:00Z",
  time_end: "2024-08-31T23:59:59Z",
  collections: [
    {
      concept_id: "C2565807736-LPCLOUD",
      short_name: "MCD19A3CMG",
      title: "MODIS/Terra+Aqua VI MAIAC Daily",
      summary: "Daily 0.05 deg VI",
      spatial_resolution: "0.05 deg",
      temporal_resolution: "Daily",
      formats: ["HDF"],
      source: "mcp",
    },
  ],
  selected_collection_id: "C2565807736-LPCLOUD",
  granule_counts: { "C2565807736-LPCLOUD": 31 },
  confidence: "exact",
  coverage: {},
  resolution: { spatial: "0.05 deg", temporal: "Daily" },
  estimates: { files: 20, estimated_mb: 620, estimated_wall_min: 5, estimated_cost_usd: 0 },
  method: "earthaccess authenticated download + local xarray processing",
  limitations: ["Earthdata Login required before download."],
  execution_path: "earthaccess_local",
  output_formats: ["netcdf", "json"],
  confirmed: false,
};

describe("PlanCard", () => {
  it("renders verified granule evidence and requires explicit confirmation click", () => {
    const onConfirm = vi.fn();
    render(<PlanCard plan={SAMPLE_PLAN} onConfirm={onConfirm} />);

    expect(screen.getByText(/Oaxaca, Mexico/i)).toBeInTheDocument();
    expect(screen.getByText("MCD19A3CMG")).toBeInTheDocument();
    expect(screen.getByText("31")).toBeInTheDocument();
    expect(screen.getByText(/earthaccess authenticated download/i)).toBeInTheDocument();
    expect(onConfirm).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /Confirm & Run/i }));
    expect(onConfirm).toHaveBeenCalledWith("plan-abc123");
  });

  it("displays prominent budget-exceeded warning before confirmation alongside adapter and dataset metadata", () => {
    const overBudgetPlan: PlanCardData = {
      ...SAMPLE_PLAN,
      estimates: { files: 10, estimated_mb: 145.0, estimated_wall_min: 5, estimated_cost_usd: 0 },
      coverage: {
        max_download_mb: 100.0,
        exceeds_download_budget: true,
        adapter_supported: true,
        candidate_assessments: [
          {
            concept_id: "C2565807736-LPCLOUD",
            short_name: "MCD19A3CMG",
            granule_count: 31,
            estimated_mb: 145.0,
            within_budget: false,
            scientifically_suitable: true,
            adapter_supported: true,
            selected: true,
          },
        ],
      },
      limitations: [
        "Budget warning: estimated download size (145.0 MB) exceeds limit (100.0 MB).",
      ],
    };

    render(<PlanCard plan={overBudgetPlan} onConfirm={vi.fn()} />);

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/145\.0 MB/i);
    expect(alert).toHaveTextContent(/100\.0 MB/i);
    expect(screen.getByText("Unconfirmed Plan")).toBeInTheDocument();
    expect(screen.getByText("Selected")).toBeInTheDocument();
    expect(screen.getByText(/MCD19A3CMG \(C2565807736-LPCLOUD\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Supported local NDVI\/EVI processing adapter/i)).toBeInTheDocument();
    expect(screen.getByText(/~145\.0 MB \/ 100\.0 MB limit/i)).toBeInTheDocument();
  });

  it("shows within-budget status and no budget-exceeded alert when under limit", () => {
    const withinBudgetPlan: PlanCardData = {
      ...SAMPLE_PLAN,
      estimates: { files: 6, estimated_mb: 42.0, estimated_wall_min: 5, estimated_cost_usd: 0 },
      coverage: {
        max_download_mb: 100.0,
        exceeds_download_budget: false,
        adapter_supported: false,
      },
    };

    render(<PlanCard plan={withinBudgetPlan} onConfirm={vi.fn()} />);

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText(/~42\.0 MB \/ 100\.0 MB limit \(within budget\)/i)).toBeInTheDocument();
    expect(screen.getByText(/no dedicated local processing adapter/i)).toBeInTheDocument();
  });

  it("displays planned batch count, per-batch budget, aggregate workload, and alternatives for multi-year plans", () => {
    const fiveYearPlan: PlanCardData = {
      ...SAMPLE_PLAN,
      time_start: "2020-01-01T00:00:00Z",
      time_end: "2024-12-31T23:59:59Z",
      estimates: { files: 60, estimated_mb: 1500.0, estimated_wall_min: 60, estimated_cost_usd: 0 },
      coverage: {
        adapter_supported: true,
        workload_plan: {
          strategy: "quarterly",
          strategy_reason: "Partitioned 1827-day monthly workload into 20 quarterly batches.",
          collection_id: "C2565807736-LPCLOUD",
          temporal_cadence: "monthly",
          total_days: 1827,
          total_granules: 60,
          total_estimated_download_mb: 1500.0,
          total_estimated_storage_mb: 750.0,
          total_estimated_wall_min: 60.0,
          max_batch_download_mb: 100.0,
          max_total_download_mb: 1000.0,
          max_batches: 60,
          max_concurrent_batches: 1,
          max_aggregate_storage_mb: 1024.0,
          max_batch_files: 20,
          batch_count: 20,
          max_single_batch_mb: 75.0,
          exceeds_batch_budget: false,
          exceeds_total_budget: true,
          exceeds_batch_count: false,
          exceeds_storage_budget: false,
          executable: false,
          requires_incremental_execution: true,
          blocking_reasons: [
            "Total estimated workload (1500.0 MB) exceeds the configured aggregate cap (1000.0 MB).",
          ],
          alternatives: ["Shorten the temporal window (for example, 1-month or 1-year slices)."],
          batches: [],
        },
      },
    };

    render(<PlanCard plan={fiveYearPlan} onConfirm={vi.fn()} />);

    expect(screen.getByText(/20 batch\(es\) \(quarterly, max 60, sequential\)/i)).toBeInTheDocument();
    expect(screen.getByText(/~75\.0 MB max \/ 100\.0 MB limit/i)).toBeInTheDocument();
    expect(screen.getByText(/~1500\.0 MB \/ 1000\.0 MB limit \(exceeds budget\)/i)).toBeInTheDocument();
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/1500\.0 MB/i);
    expect(alert).toHaveTextContent(/Shorten the temporal window/i);
  });
});
