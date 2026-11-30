"""Step 3 API, plan-and-confirm gate, provider abstraction, and state persistence tests."""

from __future__ import annotations

import uuid
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from services.agent.app import create_app
from services.agent.context import StateStore
from services.agent.router import (
    OllamaCloudConnectorProvider,
    OpenRouterConnectorProvider,
    ProviderError,
    ProviderRouter,
)
from services.agent.schemas import BudgetConfig
from services.discovery.models import Collection, GranuleVerification
from tests.auth_helpers import session_cookie_header


def test_sqlite_wal_context_and_edl_lifecycle_persists_across_restart(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    store1 = StateStore(db_path=db, kek="test-kek-32-bytes-minimum-secret")
    store1.upsert_conversation_slots(
        "alice", "conv-1", {"place_name": "Oaxaca", "month": "2024-08"}
    )
    store1.enroll_edl_credentials("alice", "alice_edl", "s3cr3t-pass")
    store1.close()

    # Reopen from disk
    store2 = StateStore(db_path=db, kek="test-kek-32-bytes-minimum-secret")
    slots = store2.get_conversation_slots("alice", "conv-1")
    assert slots == {"place_name": "Oaxaca", "month": "2024-08"}
    assert store2.get_conversation_slots("bob", "conv-1") == {}
    creds = store2.get_edl_credentials("alice")
    assert creds == ("alice_edl", "s3cr3t-pass")
    assert store2.get_edl_credentials("bob") is None
    assert store2.revoke_edl_credentials("alice") is True
    assert store2.get_edl_credentials("alice") is None
    store2.close()


@pytest.mark.asyncio
async def test_provider_router_explicit_fallback_and_auth_header_omission() -> None:
    seen_headers: list[dict[str, str]] = []
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        seen_paths.append(request.url.path)
        if request.url.path.endswith("/v1/models"):
            return httpx.Response(200, json={"data": [{"id": "openai/gpt-4o-mini"}]})
        if request.url.path.endswith("/api/tags"):
            return httpx.Response(200, json={"models": [{"name": "gpt-oss:120b"}]})
        if "/openrouter/" in request.url.path:
            return httpx.Response(503, text="openrouter temporary error")
        return httpx.Response(
            200,
            json={
                "model": "gpt-oss:120b",
                "choices": [{"message": {"content": "OK"}}],
                "usage": {"total_tokens": 12},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        or_prov = OpenRouterConnectorProvider("conn-or", http_client=http)
        ol_prov = OllamaCloudConnectorProvider("conn-ol", http_client=http)
        assert await or_prov.list_models() == ["openai/gpt-4o-mini"]
        assert await ol_prov.list_models() == ["gpt-oss:120b"]

        router = ProviderRouter(
            providers={
                "openrouter": or_prov,
                "ollama_cloud": ol_prov,
            },
            order=("openrouter", "ollama_cloud"),
        )
        res = await router.complete([{"role": "user", "content": "Say OK"}])
        assert res.provider == "ollama_cloud"
        assert res.model == "gpt-oss:120b"
        assert res.fallback_used is True
        assert "openrouter" in (res.fallback_reason or "")
        assert any(p.endswith("/openrouter/conn-or/v1/chat/completions") for p in seen_paths)
        # Gateway authenticates via Sprite identity; Authorization header must NOT be sent
        for hdrs in seen_headers:
            assert "authorization" not in {k.lower() for k in hdrs}


@pytest.mark.asyncio
async def test_provider_router_enforces_tool_guard_caps() -> None:
    router = ProviderRouter(providers={}, budget=BudgetConfig(max_iterations=2, max_tool_calls=3))
    router.check_tool_budget(iterations=1, calls=2)
    with pytest.raises(ProviderError) as exc_info:
        router.check_tool_budget(iterations=2, calls=1)
    assert exc_info.value.code == "tool_guard_exceeded"


def test_api_plan_confirm_gate_and_refuse_unconfirmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(
        db_path=tmp_path / "api.db",
        storage_root=tmp_path / "runs",
        hmac_key="hmac-secret-key",
        trigger_secret="trigger-secret",
    )

    async def fake_discover(*args, **kwargs):
        return (
            [
                Collection(
                    concept_id="C2565807736-LPCLOUD",
                    short_name="MCD19A3CMG",
                    title="MODIS MAIAC VI Daily",
                    spatial_resolution="0.05 deg",
                    temporal_resolution="Daily",
                )
            ],
            "mcp",
        )

    async def fake_verify(collection_concept_id: str, **kwargs):
        return GranuleVerification(
            collection_concept_id=collection_concept_id,
            verified_count=5,
            total_hits=5,
            estimated_total_mb=45.0,
        )

    async def fake_caps(collection_id: str):
        from services.data.harmony_client import HarmonyCapabilities

        return HarmonyCapabilities(collection_id=collection_id)

    monkeypatch.setattr(app.state.toolset, "discover_collections", fake_discover)
    monkeypatch.setattr(app.state.toolset, "verify_granules", fake_verify)
    monkeypatch.setattr(app.state.toolset.harmony, "check_capabilities", fake_caps)

    client = TestClient(app)

    # Unauthenticated request rejected with 401
    r_unauth = client.post("/api/confirm", json={"plan_id": "plan-123"})
    assert r_unauth.status_code == 401

    headers = session_cookie_header(app, "researcher-1")
    r_chat = client.post(
        "/api/chat",
        headers=headers,
        json={
            "message": (
                "Find available satellite observations for Oaxaca, Mexico, during August 2024."
            )
        },
    )
    assert r_chat.status_code == 200
    body = r_chat.json()
    assert body["plan_card"] is not None
    plan_id = body["plan_card"]["plan_id"]
    assert body["plan_card"]["granule_counts"]["C2565807736-LPCLOUD"] == 5

    # Unknown plan refused with 404
    assert (
        client.post("/api/confirm", headers=headers, json={"plan_id": "plan-missing"}).status_code
        == 404
    )

    # Confirm plan with idempotency key
    idem = str(uuid.uuid4())
    r_conf1 = client.post(
        "/api/confirm",
        headers={**headers, "X-Idempotency-Key": idem},
        json={"plan_id": plan_id},
    )
    assert r_conf1.status_code == 200
    job_id = r_conf1.json()["job_id"]

    # Replayed idempotent confirm returns same job_id without duplicating work
    r_conf2 = client.post(
        "/api/confirm",
        headers={**headers, "X-Idempotency-Key": idem},
        json={"plan_id": plan_id},
    )
    assert r_conf2.status_code == 200
    assert r_conf2.json()["job_id"] == job_id
    assert r_conf2.json()["deduped"] is True

    # Non-idempotent second confirm blocked with 409
    r_conf3 = client.post("/api/confirm", headers=headers, json={"plan_id": plan_id})
    assert r_conf3.status_code == 409

    # Cross-user isolation: another user cannot view or cancel researcher-1's job
    assert (
        client.get(
            f"/api/jobs/{job_id}", headers=session_cookie_header(app, "attacker")
        ).status_code
        == 404
    )
    assert client.post(f"/api/jobs/{job_id}/cancel", headers=headers).json()["status"] == "canceled"


def test_providers_status_and_static_ui_mount(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    (dist_dir / "assets").mkdir(parents=True)
    (dist_dir / "index.html").write_text("<html><title>TerraAgent</title></html>", encoding="utf-8")

    app = create_app(
        db_path=tmp_path / "ui.db",
        storage_root=tmp_path / "runs",
        web_dist_dir=dist_dir,
    )
    client = TestClient(app)
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert "TerraAgent" in r_index.text

    r_prov = client.get("/api/providers/status")
    assert r_prov.status_code == 200
    data = r_prov.json()
    assert "openrouter" in data["providers"]
    assert "ollama_cloud" in data["providers"]
