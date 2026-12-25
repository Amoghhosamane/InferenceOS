"""Offline chaos tests for InferenceOS v0.1.0 (zero API keys, zero external network)."""
import ast
import json
import os
import sys
import tempfile
from pathlib import Path
import pytest
import yaml
from httpx import ASGITransport, AsyncClient

# Ensure repo root (bench, inferenceos_cli) is importable
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from bench.mock_cloud import MockCloudServer, MockCloudState
from inferenceos_cli.probe_engine import probe_endpoint, render_yaml_snippet
from app.main import app
from app.services.db import get_journal_mode, init_db, list_traces
from app.services.local_agent import VRAMLeaseManager, local_node_agent
from app.services.pure_router import evaluate_route
from app.services.quota_tracker import quota_tracker


def test_pure_router_has_zero_side_effect_imports():
    """Verify pure_router.py never imports FastAPI, SQLite, NVML, psutil, or HTTP clients."""
    src = (_REPO_ROOT / "services" / "api" / "app" / "services" / "pure_router.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden = {"fastapi", "sqlite3", "sqlalchemy", "pynvml", "psutil", "httpx", "requests", "aiohttp", "redis"}
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(forbidden), f"Forbidden imports in pure_router: {imported & forbidden}"


def test_vram_lease_prevents_concurrent_overallocation():
    mgr = VRAMLeaseManager()
    # 5000 MB free, each request needs 3200+512+384+512 = 4608 MB
    assert mgr.try_acquire("req-1", required_mb=4608.0, total_free_mb=5000.0) is True
    assert mgr.try_acquire("req-2", required_mb=4608.0, total_free_mb=5000.0) is False
    assert mgr.reserved_mb() == 4608.0
    mgr.release("req-1")
    assert mgr.try_acquire("req-2", required_mb=4608.0, total_free_mb=5000.0) is True
    mgr.release("req-2")


def test_pure_router_rejects_local_on_battery_and_low_vram_and_paid():
    policy = {
        "free_only": True,
        "require_ac_for_local": True,
        "prefer_local_when_available": True,
        "local": {
            "enabled": True,
            "name": "local-llama",
            "model": "local/llama",
            "weights_mb": 3200,
            "kv_cache_mb": 512,
            "runtime_mb": 384,
            "safety_mb": 512,
        },
        "backends": [
            {
                "id": "paid-model",
                "provider": "openai",
                "model": "gpt-4o",
                "free_tier": False,
                "pricing_status": "paid",
                "configured": True,
                "priority": 1,
            },
            {
                "id": "or-nonfree",
                "provider": "openrouter",
                "model": "anthropic/claude-3.5-sonnet",
                "free_tier": True,
                "pricing_status": "verified_free",
                "configured": True,
                "priority": 2,
            },
            {
                "id": "free-cloud",
                "provider": "groq",
                "model": "openai/gpt-oss-20b",
                "free_tier": True,
                "pricing_status": "verified_free",
                "configured": True,
                "priority": 10,
            },
        ],
    }

    # Case 1: On battery -> rejects local, blocks paid & non-:free OpenRouter, picks free-cloud
    d_batt = evaluate_route(
        {"requested_model": "auto"},
        {
            "gpu": {"vram_free_mb": 5800},
            "reserved_vram_mb": 0,
            "ac_power": False,
            "llama_server": {"healthy": True, "slots_free": 2, "slots_total": 2},
            "stale": False,
        },
        policy,
    )
    assert d_batt.selected_backend == "free-cloud"
    rej_codes = {r["backend"]: r["code"] for r in d_batt.rejections}
    assert rej_codes["local-llama"] == "on_battery"
    assert "free_only_blocked" in rej_codes["paid-model"]
    assert rej_codes["or-nonfree"] == "openrouter_non_free_model"

    # Case 2: Low VRAM -> rejects local
    d_vram = evaluate_route(
        {"requested_model": "auto"},
        {
            "gpu": {"vram_free_mb": 2000},
            "reserved_vram_mb": 0,
            "ac_power": True,
            "llama_server": {"healthy": True, "slots_free": 2, "slots_total": 2},
            "stale": False,
        },
        policy,
    )
    assert d_vram.selected_backend == "free-cloud"
    assert any(r["code"] == "insufficient_vram" for r in d_vram.rejections)


@pytest.mark.asyncio
async def test_sqlite_wal_mode_enabled():
    await init_db()
    mode = await get_journal_mode()
    assert mode == "wal"


@pytest.mark.asyncio
async def test_failover_chain_preserves_parallel_tool_calls_and_writes_trace():
    """429 (+ Retry-After) -> 503 -> healthy parallel tool-call backend."""
    s_429 = MockCloudState(mode="429")
    s_429.retry_after_s = 3
    s_503 = MockCloudState(mode="503")
    s_ok = MockCloudState(mode="parallel_tool")

    with MockCloudServer(s_429) as srv_429, MockCloudServer(s_503) as srv_503, MockCloudServer(s_ok) as srv_ok:
        cfg_data = {
            "version": "0.1.0",
            "policy": {"free_only": True, "require_ac_for_local": True, "prefer_local_when_available": True, "max_fallbacks": 3},
            "local": {
                "enabled": True,
                "name": "local-429",
                "base_url": srv_429.base_url,
                "model": "mock-local-7b",
                "weights_mb": 3000,
                "kv_cache_mb": 256,
                "runtime_mb": 256,
                "safety_mb": 256,
                "supports_tools": True,
                "supports_parallel_tools": True,
            },
            "backends": [
                {
                    "id": "cloud-503",
                    "provider": "groq",
                    "base_url": srv_503.base_url,
                    "model": "mock-cloud-503",
                    "free_tier": True,
                    "pricing_status": "verified_free",
                    "priority": 10,
                    "supports_tools": True,
                    "supports_parallel_tools": True,
                },
                {
                    "id": "cloud-ok",
                    "provider": "gemini",
                    "base_url": srv_ok.base_url,
                    "model": "mock-cloud-ok",
                    "free_tier": True,
                    "pricing_status": "verified_free",
                    "priority": 20,
                    "supports_tools": True,
                    "supports_parallel_tools": True,
                },
            ],
        }
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as tf:
            yaml.safe_dump(cfg_data, tf)
            cfg_path = tf.name

        orig_cfg = os.environ.get("CONFIG_PATH")
        os.environ["CONFIG_PATH"] = cfg_path
        # Force fresh healthy snapshot with enough VRAM
        local_node_agent._snapshot = {
            "updated_at": 9999999999.0,
            "gpu": {"available": True, "source": "mock", "vram_free_mb": 5800.0, "vram_total_mb": 6144.0},
            "ac_power": True,
            "llama_server": {"healthy": True, "slots_free": 2, "slots_total": 2, "models": ["mock-local-7b"]},
        }
        try:
            await init_db()
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                resp = await ac.post(
                    "/v1/chat/completions",
                    json={
                        "model": "auto",
                        "stream": False,
                        "parallel_tool_calls": True,
                        "tools": [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}}],
                        "messages": [{"role": "user", "content": "Weather and time in Tokyo"}],
                    },
                )
            assert resp.status_code == 200
            assert resp.headers.get("X-InferenceOS-Trace-Id")
            assert resp.headers.get("X-InferenceOS-Selected", "").startswith("cloud-ok:")
            assert resp.headers.get("X-InferenceOS-VRAM-Free-MB") == "5800"

            calls = resp.json()["choices"][0]["message"]["tool_calls"]
            assert len(calls) == 2
            assert {c["id"] for c in calls} == {"call_weather_1", "call_time_2"}
            assert {c["function"]["name"] for c in calls} == {"get_weather", "get_time"}
            for c in calls:
                parsed_args = json.loads(c["function"]["arguments"])
                assert parsed_args["city"] == "Tokyo"

            # Verify trace persisted in SQLite WAL
            traces = await list_traces(limit=10)
            matching = [t for t in traces if t["trace_id"] == resp.headers["X-InferenceOS-Trace-Id"]]
            assert len(matching) == 1
            assert matching[0]["selected_backend"] == "cloud-ok"
            assert matching[0]["fallback_count"] == 2
            codes = [r["code"] for r in matching[0]["rejections"]]
            assert "http_429" in codes and "http_503" in codes
            # Verify 429 Retry-After cooldown was recorded
            q_snap, _ = quota_tracker.snapshot_for_router([{"id": "local-429", "provider": "local"}])
            assert q_snap["local-429"]["in_cooldown"] is True
        finally:
            if orig_cfg is None:
                os.environ.pop("CONFIG_PATH", None)
            else:
                os.environ["CONFIG_PATH"] = orig_cfg
            Path(cfg_path).unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_mid_stream_disconnect_emits_explicit_error_no_fake_continuation():
    s_drop = MockCloudState(mode="drop_mid_stream", drop_after_tokens=2)
    s_backup = MockCloudState(mode="ok")

    with MockCloudServer(s_drop) as srv_drop, MockCloudServer(s_backup) as srv_backup:
        cfg_data = {
            "version": "0.1.0",
            "policy": {"free_only": True, "require_ac_for_local": True, "prefer_local_when_available": False, "max_fallbacks": 2},
            "local": {"enabled": False},
            "backends": [
                {
                    "id": "dropper",
                    "provider": "groq",
                    "base_url": srv_drop.base_url,
                    "model": "mock-drop",
                    "free_tier": True,
                    "pricing_status": "verified_free",
                    "priority": 1,
                },
                {
                    "id": "backup",
                    "provider": "gemini",
                    "base_url": srv_backup.base_url,
                    "model": "mock-backup",
                    "free_tier": True,
                    "pricing_status": "verified_free",
                    "priority": 2,
                },
            ],
        }
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as tf:
            yaml.safe_dump(cfg_data, tf)
            cfg_path = tf.name
        orig_cfg = os.environ.get("CONFIG_PATH")
        os.environ["CONFIG_PATH"] = cfg_path
        try:
            await init_db()
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                resp = await ac.post(
                    "/v1/chat/completions",
                    json={"model": "auto", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
                )
            assert resp.status_code == 200
            body = resp.text
            assert "tok1 " in body and "tok2 " in body
            assert "mid_stream_disconnect" in body
            assert "tok3 " not in body
            # Backup must NEVER have been called after tokens started streaming
            assert len(s_backup.requests) == 0
        finally:
            if orig_cfg is None:
                os.environ.pop("CONFIG_PATH", None)
            else:
                os.environ["CONFIG_PATH"] = orig_cfg
            Path(cfg_path).unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_probe_against_mock_server_offline_no_secret_leak():
    state = MockCloudState(mode="ok", send_rate_limit_headers=False)
    state.required_token = "SUPER_SECRET_TOKEN_XYZ_999"
    os.environ["TEST_MOCK_API_KEY"] = "SUPER_SECRET_TOKEN_XYZ_999"
    try:
        with MockCloudServer(state) as srv:
            res = await probe_endpoint(
                base_url=srv.base_url,
                api_key_env="TEST_MOCK_API_KEY",
                quick=False,
            )
        assert res["protocol"] == "llama.cpp"
        assert res["auth_ok"] is True
        assert res["capabilities"]["streaming"] is True
        assert res["capabilities"]["tool_calling"] is True
        assert res["capabilities"]["parallel_tool_calls"] is True
        assert res["agent_suitability"] == "FULL"
        assert res["rate_limits"]["limit_requests"] == "unknown"
        assert res["latency"]["cold_ttft_ms"] is not None
        assert res["latency"]["warm_ttft_ms"] is not None

        yaml_text = render_yaml_snippet(res)
        assert "TEST_MOCK_API_KEY" in yaml_text
        assert "SUPER_SECRET_TOKEN_XYZ_999" not in yaml_text
    finally:
        os.environ.pop("TEST_MOCK_API_KEY", None)
