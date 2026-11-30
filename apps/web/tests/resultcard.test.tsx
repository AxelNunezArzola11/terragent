import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ResultCard } from "../src/components/ResultCard";
import type { JobStatus } from "../src/api/types";

const JOB_WITH_CSVS: JobStatus = {
  job_id: "job-3c324ec475e6",
  user_id: "owner",
  plan_id: "plan-cf978f48932b",
  state: "succeeded",
  execution_path: "earthaccess_local",
  stage: "finalized",
  progress_pct: 100,
  message: "Scientific workflow completed, validated, and stored securely.",
  validation_status: "passed",
  result_urls: [],
  artifacts: [
    {
      label: "netcdf",
      filename: "vegetation_ndvi_job-3c324ec475e6.nc",
      bytes: 23180,
      sha256: "78d13753736f64c3",
      verified: true,
    },
    {
      label: "geotiff",
      filename: "vegetation_ndvi_job-3c324ec475e6.tif",
      bytes: 12078,
      sha256: "902f72b12f574caa",
      verified: true,
    },
    {
      label: "summary_csv",
      filename: "vegetation_ndvi_job-3c324ec475e6_summary.csv",
      bytes: 1120,
      sha256: "aaaa111122223333",
      verified: true,
    },
    {
      label: "pixels_csv",
      filename: "vegetation_ndvi_job-3c324ec475e6_pixels.csv",
      bytes: 58400,
      sha256: "bbbb444455556666",
      verified: true,
    },
  ],
};

describe("ResultCard CSV exports", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("displays NDVI Statistics (CSV) and NDVI Pixel Data (CSV) alongside NetCDF and GeoTIFF and triggers authenticated downloads", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce({
      ok: true,
      status: 200,
      json: async () => ({
        job_id: "job-3c324ec475e6",
        label: "summary_csv",
        download_url: "https://example.invalid/signed",
        expires_in_s: 300,
      }),
    });
    vi.stubGlobal("fetch", fetchMock);
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);

    render(<ResultCard job={JOB_WITH_CSVS} />);

    expect(screen.getByText("NDVI Statistics (CSV)")).toBeInTheDocument();
    expect(screen.getByText("NDVI Pixel Data (CSV)")).toBeInTheDocument();
    expect(screen.getByText("NetCDF")).toBeInTheDocument();
    expect(screen.getByText("GeoTIFF")).toBeInTheDocument();
    expect(screen.getByText(/1\.1 KB/i)).toBeInTheDocument();
    expect(screen.getByText(/57\.0 KB/i)).toBeInTheDocument();
    expect(screen.queryByText(/https:\/\/example\.invalid/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Download NDVI Statistics \(CSV\)/i }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/jobs/job-3c324ec475e6/artifacts/summary_csv/download",
        expect.objectContaining({ credentials: "include" }),
      );
      expect(openSpy).toHaveBeenCalledWith(
        "https://example.invalid/signed",
        "_blank",
        "noopener,noreferrer",
      );
    });
  });

  it("surfaces a readable error if a CSV artifact download fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce({
        ok: false,
        status: 404,
        text: async () => JSON.stringify({ detail: "Artifact 'pixels_csv' not found" }),
      }),
    );

    render(<ResultCard job={JOB_WITH_CSVS} />);
    fireEvent.click(screen.getByRole("button", { name: /Download NDVI Pixel Data \(CSV\)/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/Artifact 'pixels_csv' not found/i);
    });
  });
});
