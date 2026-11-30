import React, { useState } from "react";
import { AuthError, apiFetch } from "../api/client";

export function SettingsRoute({ onUnauthorized }: { onUnauthorized?: () => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [status, setStatus] = useState<string | null>(null);

  async function enroll(e: React.FormEvent) {
    e.preventDefault();
    try {
      const resp = await apiFetch("/api/settings/edl", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      setPassword("");
      setStatus(
        resp.ok ? `Enrolled EDL identity for ${username}` : `Enrollment failed (${resp.status})`,
      );
    } catch (err) {
      setPassword("");
      if (err instanceof AuthError) {
        onUnauthorized?.();
        return;
      }
      setStatus(err instanceof Error ? err.message : "Enrollment failed");
    }
  }

  async function revoke() {
    try {
      const resp = await apiFetch("/api/settings/edl", { method: "DELETE" });
      setStatus(resp.ok ? "EDL credentials revoked" : "Revocation failed");
    } catch (err) {
      if (err instanceof AuthError) {
        onUnauthorized?.();
        return;
      }
      setStatus(err instanceof Error ? err.message : "Revocation failed");
    }
  }

  return (
    <section className="card">
      <h2>Earthdata Login (Per-User Enrollment)</h2>
      <p style={{ color: "var(--muted)" }}>
        Credentials are encrypted per user in the Sprite state store (§3.3) and never stored in logs or prompts.
      </p>
      <form onSubmit={enroll} style={{ display: "grid", gap: "0.75rem", maxWidth: "420px" }}>
        <label>
          Earthdata Username
          <input
            type="text"
            autoComplete="username"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
            style={{ width: "100%", marginTop: "0.25rem" }}
          />
        </label>
        <label>
          Earthdata Password
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            style={{ width: "100%", marginTop: "0.25rem" }}
          />
        </label>
        <div style={{ display: "flex", gap: "0.5rem" }}>
          <button type="submit" className="primary">
            Enroll EDL
          </button>
          <button type="button" onClick={revoke}>
            Revoke
          </button>
        </div>
      </form>
      {status && <p style={{ marginTop: "0.75rem" }}>{status}</p>}
    </section>
  );
}
