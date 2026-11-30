import React from "react";

export interface ChatTurn {
  id: string;
  role: "user" | "assistant";
  content: string;
  toolActivity?: string[];
}

export function ChatThread({ turns }: { turns: ChatTurn[] }) {
  return (
    <div aria-live="polite">
      {turns.map((t) => (
        <article key={t.id} className="card">
          <header style={{ display: "flex", justifyContent: "space-between", marginBottom: "0.4rem" }}>
            <strong>{t.role === "user" ? "You" : "TerraAgent"}</strong>
            {t.toolActivity && t.toolActivity.length > 0 && (
              <span style={{ color: "var(--muted)", fontSize: "0.8rem" }}>
                Tools: {t.toolActivity.join(" → ")}
              </span>
            )}
          </header>
          <div style={{ whiteSpace: "pre-wrap" }}>{t.content}</div>
        </article>
      ))}
    </div>
  );
}
