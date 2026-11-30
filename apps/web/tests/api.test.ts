import { describe, expect, it, vi, afterEach } from "vitest";
import {
  ApiError,
  AuthError,
  confirmAction,
  proposePlan,
  sendChat,
} from "../src/api/client";

describe("API client", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("uses credentials: include, omits X-User-Id, and sends X-Idempotency-Key on confirmAction", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ plan_id: "plan-1", region_label: "Oaxaca" }),
      })
      .mockResolvedValueOnce({
        ok: true,
        status: 200,
        json: async () => ({ job_id: "job-1", state: "queued", deduped: false }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const plan = await proposePlan({ place_name: "Oaxaca, Mexico", month: "2024-08" });
    expect(plan.plan_id).toBe("plan-1");
    expect(fetchMock.mock.calls[0][1].credentials).toBe("include");
    expect(fetchMock.mock.calls[0][1].headers["X-User-Id"]).toBeUndefined();

    const conf = await confirmAction("plan-1");
    expect(conf.job_id).toBe("job-1");
    const confirmCall = fetchMock.mock.calls[1];
    expect(confirmCall[0]).toBe("/api/confirm");
    expect(confirmCall[1].credentials).toBe("include");
    expect(confirmCall[1].headers["X-User-Id"]).toBeUndefined();
    expect(confirmCall[1].headers["X-Idempotency-Key"]).toBeTruthy();
  });

  it("preserves FastAPI 422 budget details on confirmAction", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce({
        ok: false,
        status: 422,
        text: async () =>
          JSON.stringify({
            detail:
              "Budget limit exceeded: Estimated download size (145.0 MB) exceeds limit (100.0 MB)",
          }),
      }),
    );

    await expect(confirmAction("plan-over-budget")).rejects.toMatchObject({
      name: "ApiError",
      status: 422,
      message: expect.stringContaining("145.0 MB"),
    });
  });

  it("formats Pydantic 422 validation arrays and handles 400/409/429 cleanly", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 422,
        text: async () =>
          JSON.stringify({
            detail: [{ loc: ["body", "plan_id"], msg: "Field required" }],
          }),
      })
      .mockResolvedValueOnce({
        ok: false,
        status: 400,
        text: async () => JSON.stringify({ detail: "Invalid bounding box coordinates." }),
      })
      .mockResolvedValueOnce({
        ok: false,
        status: 409,
        text: async () => JSON.stringify({ detail: "Job is already queued for this plan." }),
      })
      .mockResolvedValueOnce({
        ok: false,
        status: 429,
        text: async () => JSON.stringify({ detail: "Too many requests; retry in 10 seconds." }),
      });
    vi.stubGlobal("fetch", fetchMock);

    await expect(confirmAction("")).rejects.toMatchObject({
      status: 422,
      message: expect.stringContaining("plan_id: Field required"),
    });
    await expect(proposePlan({ place_name: "Nowhere" })).rejects.toMatchObject({
      status: 400,
      message: expect.stringContaining("Invalid bounding box coordinates."),
    });
    await expect(confirmAction("plan-dup")).rejects.toMatchObject({
      status: 409,
      message: expect.stringContaining("Job is already queued for this plan."),
    });
    await expect(sendChat("hello", undefined)).rejects.toMatchObject({
      status: 429,
      message: expect.stringContaining("Too many requests; retry in 10 seconds."),
    });
  });

  it("throws AuthError with sanitized detail on 401/403 and redacts traces/secrets on 500", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 401,
        text: async () => JSON.stringify({ detail: "Session expired." }),
      })
      .mockResolvedValueOnce({
        ok: false,
        status: 403,
        text: async () => JSON.stringify({ detail: "Owner authentication required." }),
      })
      .mockResolvedValueOnce({
        ok: false,
        status: 500,
        text: async () =>
          JSON.stringify({
            detail:
              'Traceback (most recent call last):\n  File "/home/sprite/terraagent/app.py", line 42\ntoken=super-secret Cookie: sid=xyz Bearer secret123',
          }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const err401 = await sendChat("hi", undefined).catch((e: unknown) => e);
    expect(err401).toBeInstanceOf(AuthError);
    expect(err401).toBeInstanceOf(ApiError);
    expect((err401 as AuthError).message).toContain("Session expired.");

    const err403 = await sendChat("hi", undefined).catch((e: unknown) => e);
    expect(err403).toBeInstanceOf(AuthError);
    expect((err403 as AuthError).message).toContain("Owner authentication required.");

    const err500 = await sendChat("hi", undefined).catch((e: unknown) => e);
    expect(err500).toBeInstanceOf(ApiError);
    const msg500 = (err500 as ApiError).message;
    expect(msg500).toContain("500");
    expect(msg500).not.toContain("Traceback");
    expect(msg500).not.toContain("/home/sprite");
    expect(msg500).not.toContain("super-secret");
    expect(msg500).not.toContain("sid=xyz");
    expect(msg500).not.toContain("secret123");
  });
});
