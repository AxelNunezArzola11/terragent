import type {
  ArtifactDownloadResponse,
  AuthConfig,
  ChatResponse,
  JobStatus,
  PlanCardData,
  PlanRequest,
  SessionInfo,
} from "./types";

export class ApiError extends Error {
  status: number;
  detail?: string;

  constructor(message: string, status: number, detail?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

export class AuthError extends ApiError {
  constructor(message: string, status: number, detail?: string) {
    super(message, status, detail);
    this.name = "AuthError";
  }
}

const TRACEBACK_RE =
  /Traceback\s*\(most recent call last\):|^\s*File\s+"[^"]+",\s+line\s+\d+|\n\s+at\s+\S+\s+\([^)]+:\d+:\d+\)/im;
const SENSITIVE_KV_RE =
  /\b(?:api[_-]?key|token|secret|password|passphrase|session_id|credential|earthdata_token|aws_secret_access_key|cookie|set-cookie|authorization)\b\s*[:=]\s*[^\s,;]+/gi;
const AUTH_SCHEME_RE = /\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/-]+=*/gi;
const DSN_RE = /\b(?:sqlite|postgres|postgresql|mysql|redis|s3):\/\/[^\s,;]+/gi;
const UNIX_PATH_RE = /(?:\/(?:home|app|usr|var|etc|tmp|opt|srv|root|private)(?:\/[^\s,;:"')]+)+)/g;
const WIN_PATH_RE = /[A-Za-z]:\\(?:[^\s,;:"')]+\\)+[^\s,;:"')]*/g;
const ENV_FILE_RE = /\.[\w.-]*env\b/gi;

export function sanitizeErrorDetail(raw: unknown): string {
  if (typeof raw !== "string") return "";
  const trimmed = raw.trim();
  if (!trimmed) return "";
  if (/^<!doctype\s+html|^<html\b/i.test(trimmed)) return "";
  if (TRACEBACK_RE.test(trimmed)) return "";

  let cleaned = trimmed
    .replace(DSN_RE, "[internal-store]")
    .replace(AUTH_SCHEME_RE, "[redacted-auth]")
    .replace(SENSITIVE_KV_RE, "[redacted]")
    .replace(UNIX_PATH_RE, "[internal-path]")
    .replace(WIN_PATH_RE, "[internal-path]")
    .replace(ENV_FILE_RE, "[env-config]")
    .replace(/\s+/g, " ")
    .trim();

  if (cleaned.length > 280) {
    cleaned = `${cleaned.slice(0, 277).trimEnd()}...`;
  }
  return cleaned;
}

function formatStructuredDetail(payload: unknown): string {
  if (!payload || typeof payload !== "object") return "";
  const record = payload as Record<string, unknown>;
  const detail = record.detail;
  if (typeof detail === "string") {
    return sanitizeErrorDetail(detail);
  }
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (typeof item === "string") return sanitizeErrorDetail(item);
        if (item && typeof item === "object") {
          const entry = item as Record<string, unknown>;
          const msg = sanitizeErrorDetail(entry.msg);
          const loc = Array.isArray(entry.loc)
            ? entry.loc
                .filter((seg) => seg !== "body" && (typeof seg === "string" || typeof seg === "number"))
                .join(".")
            : "";
          if (loc && msg) return `${loc}: ${msg}`;
          return msg;
        }
        return "";
      })
      .filter(Boolean);
    return sanitizeErrorDetail(parts.join("; "));
  }
  if (typeof record.message === "string") {
    return sanitizeErrorDetail(record.message);
  }
  if (typeof record.error === "string") {
    return sanitizeErrorDetail(record.error);
  }
  return "";
}

async function readSanitizedErrorDetail(resp: Response): Promise<string> {
  try {
    if (typeof resp.text === "function") {
      const text = await resp.text();
      if (!text || !text.trim()) return "";
      try {
        const parsed: unknown = JSON.parse(text);
        const structured = formatStructuredDetail(parsed);
        if (structured) return structured;
        if (parsed && typeof parsed === "object") return "";
      } catch {
        // non-JSON body: fall through to plain text sanitization
      }
      return sanitizeErrorDetail(text);
    }
    if (typeof resp.json === "function") {
      const parsed: unknown = await resp.json();
      return formatStructuredDetail(parsed);
    }
  } catch {
    // ignore malformed error payloads
  }
  return "";
}

function statusGuidance(status: number): string {
  switch (status) {
    case 400:
      return "Invalid request parameters.";
    case 401:
      return "Please sign in to continue.";
    case 403:
      return "Owner authentication is required.";
    case 409:
      return "Request conflicts with the current plan or job state.";
    case 422:
      return "Request could not be validated against plan or budget constraints.";
    case 429:
      return "Rate limit reached. Please wait a moment and retry.";
    default:
      if (status >= 500) {
        return "Unexpected server error. Please try again shortly.";
      }
      return "";
  }
}

export async function parseApiError(
  resp: Response,
  fallbackPrefix: string,
): Promise<ApiError> {
  const detail = await readSanitizedErrorDetail(resp);
  const messageBody = detail || statusGuidance(resp.status);
  const message = messageBody
    ? `${fallbackPrefix} (${resp.status}): ${messageBody}`
    : `${fallbackPrefix} (${resp.status})`;
  if (resp.status === 401 || resp.status === 403) {
    return new AuthError(message, resp.status, detail || undefined);
  }
  return new ApiError(message, resp.status, detail || undefined);
}

export async function apiFetch(input: string, init: RequestInit = {}): Promise<Response> {
  const resp = await fetch(input, {
    ...init,
    credentials: "include",
  });
  if (resp.status === 401 || resp.status === 403) {
    throw await parseApiError(
      resp,
      resp.status === 401 ? "Authentication required" : "Access denied",
    );
  }
  return resp;
}

export async function getAuthConfig(): Promise<AuthConfig> {
  const resp = await fetch("/api/auth/config", { credentials: "include" });
  if (!resp.ok) {
    throw await parseApiError(resp, "Auth config check failed");
  }
  return resp.json();
}

export async function getSession(): Promise<SessionInfo> {
  const resp = await apiFetch("/api/auth/session");
  if (!resp.ok) {
    throw await parseApiError(resp, "Session check failed");
  }
  return resp.json();
}

export async function loginOwner(password: string): Promise<SessionInfo> {
  const resp = await fetch("/api/auth/login", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
  });
  if (resp.status === 401) {
    const err = await parseApiError(resp, "Sign-in failed");
    throw new AuthError(err.detail || "Invalid owner passphrase.", 401, err.detail);
  }
  if (!resp.ok) {
    throw await parseApiError(resp, "Sign-in failed");
  }
  return resp.json();
}

export async function logoutSession(): Promise<SessionInfo> {
  const resp = await fetch("/api/auth/logout", {
    method: "POST",
    credentials: "include",
  });
  if (!resp.ok) {
    return { authenticated: false };
  }
  return resp.json();
}

export async function sendChat(
  message: string,
  conversationId: string | undefined,
): Promise<ChatResponse> {
  const resp = await apiFetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, conversation_id: conversationId }),
  });
  if (!resp.ok) {
    throw await parseApiError(resp, "Chat failed");
  }
  return resp.json();
}

export async function proposePlan(req: PlanRequest): Promise<PlanCardData> {
  const resp = await apiFetch("/api/plan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
  if (!resp.ok) {
    throw await parseApiError(resp, "Plan proposal failed");
  }
  return resp.json();
}

export async function confirmAction(
  planId: string,
): Promise<{ job_id: string; state: string; deduped: boolean }> {
  const resp = await apiFetch("/api/confirm", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Idempotency-Key": crypto.randomUUID(),
    },
    body: JSON.stringify({ plan_id: planId }),
  });
  if (!resp.ok) {
    throw await parseApiError(resp, "Confirm refused");
  }
  return resp.json();
}

export async function getStatus(jobId: string): Promise<JobStatus> {
  const resp = await apiFetch(`/api/jobs/${encodeURIComponent(jobId)}`);
  if (!resp.ok) {
    throw await parseApiError(resp, "Status lookup failed");
  }
  return resp.json();
}

export async function listJobs(): Promise<JobStatus[]> {
  const resp = await apiFetch("/api/jobs");
  if (!resp.ok) {
    throw await parseApiError(resp, "Job list failed");
  }
  return resp.json();
}

export async function cancelJob(jobId: string): Promise<{ status: string }> {
  const resp = await apiFetch(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: "POST",
  });
  if (!resp.ok) {
    throw await parseApiError(resp, "Cancel failed");
  }
  return resp.json();
}

export async function retryJob(
  jobId: string,
): Promise<{ job_id: string; state: string; message: string }> {
  const resp = await apiFetch(`/api/jobs/${encodeURIComponent(jobId)}/retry`, {
    method: "POST",
  });
  if (!resp.ok) {
    throw await parseApiError(resp, "Retry failed");
  }
  return resp.json();
}

export async function getArtifactDownload(
  jobId: string,
  label: string,
): Promise<ArtifactDownloadResponse> {
  const resp = await apiFetch(
    `/api/jobs/${encodeURIComponent(jobId)}/artifacts/${encodeURIComponent(label)}/download`,
  );
  if (!resp.ok) {
    throw await parseApiError(resp, "Artifact download failed");
  }
  return resp.json();
}

export async function listOutputs(): Promise<Array<Record<string, unknown>>> {
  const resp = await apiFetch("/api/outputs");
  if (!resp.ok) {
    throw await parseApiError(resp, "Outputs fetch failed");
  }
  return resp.json();
}
