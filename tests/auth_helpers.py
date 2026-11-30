"""Test helper for minting signed HttpOnly session cookies against an app instance."""

from __future__ import annotations

from fastapi import FastAPI

from services.agent.app import SESSION_COOKIE_NAME, sign_session_token


def session_cookie_header(app: FastAPI, user_id: str, *, ttl_s: int = 600) -> dict[str, str]:
    """Return a Cookie header carrying a valid signed session token for user_id."""
    token = sign_session_token(user_id, app.state.session_secret, ttl_s=ttl_s)
    return {"Cookie": f"{SESSION_COOKIE_NAME}={token}"}
