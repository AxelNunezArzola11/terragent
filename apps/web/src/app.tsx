import React, { useCallback, useEffect, useState } from "react";
import {
  AuthError,
  getAuthConfig,
  getSession,
  listJobs,
  loginOwner,
  logoutSession,
} from "./api/client";
import type { JobStatus } from "./api/types";
import { ChatRoute } from "./routes/chat";
import { SchedulesRoute } from "./routes/schedules";
import { SettingsRoute } from "./routes/settings";
import { TasksRoute } from "./routes/tasks";

type Tab = "chat" | "tasks" | "schedules" | "settings";
type AuthStatus = "checking" | "authenticated" | "unauthenticated";
const ACTIVE_STATES = new Set(["queued", "running", "validating", "uploading"]);

export function App() {
  const [tab, setTab] = useState<Tab>("chat");
  const [authStatus, setAuthStatus] = useState<AuthStatus>("checking");
  const [userId, setUserId] = useState<string | null>(null);
  const [authConfigured, setAuthConfigured] = useState<boolean>(true);
  const [authError, setAuthError] = useState<string | null>(null);
  const [passwordInput, setPasswordInput] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);
  const [jobs, setJobs] = useState<JobStatus[]>([]);

  const handleUnauthorized = useCallback(() => {
    setJobs([]);
    setUserId(null);
    setAuthStatus("unauthenticated");
    setAuthError("Session expired or invalid. Please sign in.");
  }, []);

  const refreshJobs = useCallback(async () => {
    if (authStatus !== "authenticated") return;
    try {
      const items = await listJobs();
      setJobs(items);
    } catch (err) {
      if (err instanceof AuthError) {
        handleUnauthorized();
      }
    }
  }, [authStatus, handleUnauthorized]);

  useEffect(() => {
    let active = true;
    async function initSession() {
      try {
        const sess = await getSession();
        if (!active) return;
        if (sess.authenticated && sess.user_id) {
          setUserId(sess.user_id);
          setAuthStatus("authenticated");
          return;
        }
      } catch {
        // Fall through to unauthenticated login card
      }
      if (!active) return;
      setUserId(null);
      setAuthStatus("unauthenticated");
      try {
        const cfg = await getAuthConfig();
        if (active) setAuthConfigured(cfg.owner_auth_configured);
      } catch {
        // Preserve default if auth config lookup failed transiently
      }
    }
    void initSession();
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (authStatus === "authenticated") {
      void refreshJobs();
    }
  }, [authStatus, refreshJobs]);

  const hasActiveJob = authStatus === "authenticated" && jobs.some((j) => ACTIVE_STATES.has(j.state));

  useEffect(() => {
    if (!hasActiveJob) return;
    const timer = window.setInterval(() => {
      void refreshJobs();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [hasActiveJob, refreshJobs]);

  async function handleLogin(e: React.FormEvent) {
    e.preventDefault();
    if (!passwordInput || loginBusy) return;
    setLoginBusy(true);
    setAuthError(null);
    try {
      const res = await loginOwner(passwordInput);
      setPasswordInput("");
      if (res.authenticated && res.user_id) {
        setUserId(res.user_id);
        setAuthStatus("authenticated");
      } else {
        setAuthError("Authentication did not return an active owner session.");
      }
    } catch (err) {
      setPasswordInput("");
      setAuthError(err instanceof Error ? err.message : "Sign-in failed");
    } finally {
      setLoginBusy(false);
    }
  }

  async function handleLogout() {
    await logoutSession();
    setJobs([]);
    setUserId(null);
    setAuthError(null);
    setTab("chat");
    setAuthStatus("unauthenticated");
  }

  function handleJobStarted(jobId: string) {
    if (!userId) return;
    setJobs((prev) => {
      if (prev.some((j) => j.job_id === jobId)) return prev;
      return [
        {
          job_id: jobId,
          user_id: userId,
          state: "queued",
          execution_path: "earthaccess_local",
          stage: "accepted",
          progress_pct: 5,
          message: "Queued",
          result_urls: [],
          artifacts: [],
        },
        ...prev,
      ];
    });
  }

  return (
    <div className="app-shell">
      <header className="top-nav">
        <div>
          <h1 style={{ margin: 0, fontSize: "1.15rem", display: "inline" }}>TerraAgent</h1>{" "}
          <span style={{ color: "var(--muted)", fontSize: "0.85rem" }}>
            NASA Earthdata Conversational Agent
          </span>
        </div>
        {authStatus === "authenticated" && userId && (
          <nav className="nav-tabs" aria-label="Primary">
            {(["chat", "tasks", "schedules", "settings"] as Tab[]).map((t) => (
              <button
                key={t}
                type="button"
                className={tab === t ? "primary" : ""}
                aria-current={tab === t ? "page" : undefined}
                onClick={() => setTab(t)}
              >
                {t.charAt(0).toUpperCase() + t.slice(1)}
              </button>
            ))}
            <span className="badge" aria-label="Authenticated owner">
              {userId}
            </span>
            <button type="button" onClick={handleLogout}>
              Sign Out
            </button>
          </nav>
        )}
      </header>

      <main>
        {authStatus === "checking" && (
          <div className="card" role="status" aria-live="polite">
            Verifying session...
          </div>
        )}

        {authStatus === "unauthenticated" && (
          <section className="card" aria-label="Owner Sign-In" style={{ maxWidth: "460px" }}>
            <h2 style={{ marginTop: 0 }}>Owner Sign-In</h2>
            <p style={{ color: "var(--muted)", fontSize: "0.9rem" }}>
              Sign in with the configured owner passphrase to access NASA Earthdata plans,
              scientific runs, and private Tigris downloads.
            </p>
            {!authConfigured && (
              <div role="alert" className="card" style={{ borderColor: "var(--danger)" }}>
                Owner authentication is not configured on this server. Set{" "}
                <code>TERRAAGENT_OWNER_PASSWORD_HASH</code> before signing in.
              </div>
            )}
            {authError && (
              <div role="alert" className="card" style={{ borderColor: "var(--danger)" }}>
                {authError}
              </div>
            )}
            <form onSubmit={handleLogin} style={{ display: "grid", gap: "0.75rem" }}>
              <label>
                Owner Passphrase
                <input
                  type="password"
                  autoComplete="current-password"
                  value={passwordInput}
                  onChange={(e) => setPasswordInput(e.target.value)}
                  disabled={!authConfigured || loginBusy}
                  required
                  style={{ width: "100%", marginTop: "0.25rem" }}
                />
              </label>
              <div>
                <button
                  type="submit"
                  className="primary"
                  disabled={!authConfigured || loginBusy || !passwordInput}
                >
                  {loginBusy ? "Signing In..." : "Sign In"}
                </button>
              </div>
            </form>
          </section>
        )}

        {authStatus === "authenticated" && (
          <>
            {tab === "chat" && (
              <ChatRoute
                jobs={jobs}
                onJobStarted={handleJobStarted}
                onRefreshJobs={refreshJobs}
                onUnauthorized={handleUnauthorized}
              />
            )}
            {tab === "tasks" && (
              <TasksRoute
                jobs={jobs}
                onRefreshJobs={refreshJobs}
                onUnauthorized={handleUnauthorized}
              />
            )}
            {tab === "schedules" && <SchedulesRoute onUnauthorized={handleUnauthorized} />}
            {tab === "settings" && <SettingsRoute onUnauthorized={handleUnauthorized} />}
          </>
        )}
      </main>
    </div>
  );
}

export default App;
