import pytest
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.config import settings
from app.adapters.gemini import GeminiAdapter
from app.adapters.openrouter import OpenRouterAdapter
from app.schemas.chat import ChatMessage
from app.services.http_client import SharedHTTPClientManager
from app.services.metrics import MetricsService
from app.services.router import RouterService


@pytest.mark.asyncio
async def test_shared_http_client_pool_reuse_and_close():
    mgr = SharedHTTPClientManager()
    c1 = mgr.get_client(15.0)
    c2 = mgr.get_client(15.0)
    assert c1 is c2
    await mgr.close()
    c3 = mgr.get_client(15.0)
    assert c3 is not c1
    await mgr.close()


@pytest.mark.asyncio
async def test_gemini_adapter_missing_key():
    orig = settings.GEMINI_API_KEY
    settings.GEMINI_API_KEY = ""
    try:
        adapter = GeminiAdapter()
        chunks = [
            c
            async for c in adapter.stream_chat(
                model_id="gemini/gemini-2.5-flash",
                messages=[
                    ChatMessage(role="system", content="Be concise."),
                    ChatMessage(role="user", content="Hi"),
                ],
                request_id="gem-1",
            )
        ]
        assert len(chunks) == 1
        assert chunks[0].error is not None
        assert "Gemini API key" in chunks[0].error
    finally:
        settings.GEMINI_API_KEY = orig


@pytest.mark.asyncio
async def test_openrouter_rejects_non_free_model():
    orig_key = settings.OPENROUTER_API_KEY
    orig_free = settings.FREE_MODE_ONLY
    settings.OPENROUTER_API_KEY = "sk-or-v1-test-key"
    settings.FREE_MODE_ONLY = True
    try:
        adapter = OpenRouterAdapter()
        chunks = [
            c
            async for c in adapter.stream_chat(
                model_id="openrouter/openai/gpt-4o",
                messages=[ChatMessage(role="user", content="Hi")],
                request_id="or-1",
            )
        ]
        assert len(chunks) == 1
        assert chunks[0].error is not None
        assert ":free" in chunks[0].error
    finally:
        settings.OPENROUTER_API_KEY = orig_key
        settings.FREE_MODE_ONLY = orig_free


def test_metrics_circuit_breaker_and_model_breakdown():
    ms = MetricsService(max_samples=100)
    assert ms.is_circuit_open("groq") is False

    for _ in range(3):
        ms.record_request(
            provider="groq",
            latency_ms=120.0,
            ttft_ms=40.0,
            success=False,
            model_id="groq/openai/gpt-oss-20b",
        )
    assert ms.is_circuit_open("groq") is True

    # A successful probe resets the circuit breaker and aggregates tokens
    ms.record_request(
        provider="groq",
        latency_ms=80.0,
        ttft_ms=25.0,
        success=True,
        model_id="groq/openai/gpt-oss-20b",
        usage={"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
    )
    assert ms.is_circuit_open("groq") is False
    summary = ms.get_summary(active_mock_mode=True)
    assert summary["total_tokens"] == 30
    assert "groq/openai/gpt-oss-20b" in summary["model_breakdown"]
    assert summary["model_breakdown"]["groq/openai/gpt-oss-20b"]["requests"] == 4


def test_no_silent_mock_fallback_when_mock_mode_disabled():
    orig_mock = settings.MOCK_MODE
    orig_keys = (
        settings.GROQ_API_KEY,
        settings.GEMINI_API_KEY,
        settings.OPENROUTER_API_KEY,
        settings.INCEPTION_API_KEY,
        settings.VLLM_BASE_URL,
    )
    settings.MOCK_MODE = False
    settings.GROQ_API_KEY = ""
    settings.GEMINI_API_KEY = ""
    settings.OPENROUTER_API_KEY = ""
    settings.INCEPTION_API_KEY = ""
    settings.VLLM_BASE_URL = ""
    try:
        router = RouterService()
        assert router.find_free_fallback_model("groq/openai/gpt-oss-20b") is None
    finally:
        settings.MOCK_MODE = orig_mock
        (
            settings.GROQ_API_KEY,
            settings.GEMINI_API_KEY,
            settings.OPENROUTER_API_KEY,
            settings.INCEPTION_API_KEY,
            settings.VLLM_BASE_URL,
        ) = orig_keys


@pytest.mark.asyncio
async def test_routing_recommend_and_compare_and_message_persistence():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        rec = await ac.get("/api/v1/routing/recommend", params={"intent": "coding"})
        assert rec.status_code == 200
        rec_data = rec.json()
        assert rec_data["intent"] == "coding"
        assert rec_data["strategy"] == "deterministic_heuristic_plus_latency"
        assert len(rec_data["candidates"]) > 0

        # Compare mode SSE with two mock models
        cmp_res = await ac.post(
            "/api/v1/chat/compare",
            json={
                "models": ["mock-gpt-oss", "mock-fast-chat"],
                "messages": [{"role": "user", "content": "Compare test"}],
            },
        )
        assert cmp_res.status_code == 200
        assert "text/event-stream" in cmp_res.headers["content-type"]
        assert "mock-gpt-oss" in cmp_res.text
        assert "mock-fast-chat" in cmp_res.text

        # Message persistence round-trip
        conv_res = await ac.post(
            "/api/v1/conversations",
            json={"title": "Persist Check", "model": "mock-gpt-oss"},
        )
        assert conv_res.status_code == 200
        conv_id = conv_res.json()["id"]

        msg_res = await ac.post(
            f"/api/v1/conversations/{conv_id}/messages",
            json={
                "role": "user",
                "content": "Saved message",
                "model": "mock-gpt-oss",
                "provider": "mock",
                "latency_ms": 12.5,
            },
        )
        assert msg_res.status_code == 200

        detail = await ac.get(f"/api/v1/conversations/{conv_id}")
        assert detail.status_code == 200
        msgs = detail.json()["messages"]
        assert len(msgs) == 1
        assert msgs[0]["content"] == "Saved message"

        await ac.delete(f"/api/v1/conversations/{conv_id}")
