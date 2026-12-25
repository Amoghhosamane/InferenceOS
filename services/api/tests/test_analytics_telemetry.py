"""Unit tests for /telemetry/live and /analytics/summary endpoints."""
import time
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from app.main import app
from app.services.db import AsyncSessionLocal, TraceModel, init_db, record_trace


@pytest.mark.asyncio
async def test_telemetry_live_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/telemetry/live")
    assert resp.status_code == 200
    data = resp.json()
    for key in (
        "vram_free_mb",
        "vram_total_mb",
        "nvml_available",
        "ac_power",
        "llama_healthy",
        "llama_free_slots",
        "llama_total_slots",
        "reserved_vram_mb",
        "updated_at",
    ):
        assert key in data


@pytest.mark.asyncio
async def test_analytics_summary_empty_and_populated():
    await init_db()
    # Clean traces for deterministic assertion
    async with AsyncSessionLocal() as session:
        await session.execute(delete(TraceModel))
        await session.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        empty_resp = await ac.get("/analytics/summary?hours=24")
        assert empty_resp.status_code == 200
        empty = empty_resp.json()
        assert empty["total_requests"] == 0
        assert empty["local_pct"] == 0.0
        assert empty["failover_survival_pct"] == 0.0
        assert empty["guard_rejections"] == {}
        assert empty["backend_latency"] == []
        assert empty["error_breakdown"] == []

        now = time.time()
        await record_trace(
            trace_id="t-local-1",
            requested_model="auto",
            selected_backend="local-llama",
            selected_model="local/llama",
            decision_reason="local healthy",
            rejections=[],
            vram_free_mb=5000.0,
            ac_power=True,
            ttft_ms=120.0,
            tpot_ms=25.0,
            fallback_count=0,
            status="ok",
            created_at=now,
        )
        await record_trace(
            trace_id="t-cloud-failover-ok",
            requested_model="auto",
            selected_backend="groq",
            selected_model="openai/gpt-oss-20b",
            decision_reason="spilled to cloud",
            rejections=[{"backend": "local-llama", "model": "local/llama", "code": "insufficient_vram", "reason": "low"}],
            vram_free_mb=1200.0,
            ac_power=True,
            ttft_ms=300.0,
            tpot_ms=10.0,
            fallback_count=1,
            status="ok",
            created_at=now,
        )
        await record_trace(
            trace_id="t-cloud-failover-err",
            requested_model="auto",
            selected_backend="groq",
            selected_model="openai/gpt-oss-20b",
            decision_reason="429 cooldown",
            rejections=[{"backend": "local-llama", "model": "local/llama", "code": "on_battery", "reason": "battery"}],
            vram_free_mb=5200.0,
            ac_power=False,
            ttft_ms=None,
            tpot_ms=None,
            fallback_count=1,
            status="error",
            error_code="http_429",
            created_at=now,
        )

        pop_resp = await ac.get("/analytics/summary?hours=24")
        assert pop_resp.status_code == 200
        pop = pop_resp.json()
        assert pop["total_requests"] == 3
        assert pop["local_requests"] == 1
        assert pop["cloud_requests"] == 2
        assert pop["local_pct"] == 33.3
        assert pop["failover_attempts"] == 2
        assert pop["failover_survived"] == 1
        assert pop["failover_survival_pct"] == 50.0
        assert pop["total_errors"] == 1
        assert pop["guard_rejections"]["INSUFFICIENT_VRAM"] == 1
        assert pop["guard_rejections"]["ON_BATTERY"] == 1
        assert len(pop["backend_latency"]) == 2
        assert pop["error_breakdown"] == [{"selected_backend": "groq", "error_code": "http_429", "count": 1}]
