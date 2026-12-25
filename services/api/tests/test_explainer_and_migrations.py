"""Tests for Performance Autopilot explainer, idempotent SQLite migrations, hardening, and CLI explain."""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
import pytest
from httpx import ASGITransport, AsyncClient
from typer.testing import CliRunner

_REPO_ROOT = Path(__file__).resolve().parents[3]
_API_ROOT = _REPO_ROOT / "services" / "api"
for p in (str(_REPO_ROOT), str(_API_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from core.explainer import explain_trace
from inferenceos_cli.cli import app as cli_app
from app.main import app
from app.services.db import init_db, migrate_traces_schema_sync, record_trace, resolve_db_path
from app.services.security import redact_log_text


def test_explainer_mutually_exclusive_stages_and_separate_ttft():
    exp = explain_trace({
        "selected_backend": "cloud/groq",
        "fallback_backend": "cloud/groq",
        "model_name": "openai/gpt-oss-20b",
        "request_status": "success",
        "local_skipped_reason": "VRAM_LOW",
        "vram_free_mb": 1820,
        "vram_required_mb": 3400,
        "failover_attempts": 1,
        "route_ms": 3,
        "queue_wait_ms": 12,
        "prefill_ms": 625,
        "decode_ms": 810,
        "request_total_ms": 1450,
        "ttft_ms": 640,
    })
    s = exp["stages_ms"]
    assert s["route_ms"] + s["queue_wait_ms"] + s["prefill_ms"] + s["decode_ms"] == s["request_total_ms"]
    assert s["request_total_ms"] == 1450.0
    assert exp["cumulative_metrics"]["ttft_ms"] == 640.0
    causes = {b["cause"]: b["confidence"] for b in exp["bottlenecks"]}
    assert causes["Local inference skipped due to insufficient free VRAM"] == "high"
    assert causes["Pre-token failover added retry overhead before streaming began"] == "high"


def test_explainer_slot_battery_cold_prefill_healthy_and_corrupt():
    # Slot saturation (high)
    slot_exp = explain_trace({
        "selected_backend": "local/llama-server",
        "route_ms": 2,
        "queue_wait_ms": 4100,
        "prefill_ms": 500,
        "decode_ms": 300,
        "request_total_ms": 4902,
        "slots_busy": 4,
        "slots_total": 4,
    })
    assert any(b["confidence"] == "high" and "Slot saturation" in b["cause"] for b in slot_exp["bottlenecks"])

    # Battery guard (high)
    batt_exp = explain_trace({
        "selected_backend": "cloud/gemini",
        "on_battery": True,
        "local_skipped_reason": "ON_BATTERY",
        "route_ms": 2,
        "queue_wait_ms": 0,
        "prefill_ms": 300,
        "decode_ms": 400,
        "request_total_ms": 702,
    })
    assert any(b["confidence"] == "high" and "battery" in b["cause"].lower() for b in batt_exp["bottlenecks"])

    # Possible cold prefill (medium — cautious wording)
    cold_exp = explain_trace({
        "selected_backend": "local/llama-server",
        "cache_status": "miss",
        "route_ms": 2,
        "queue_wait_ms": 0,
        "prefill_ms": 3200,
        "decode_ms": 500,
        "request_total_ms": 3702,
    })
    assert any(
        b["confidence"] == "medium" and "Possible cold prefill" in b["cause"]
        for b in cold_exp["bottlenecks"]
    )

    # Healthy fast path
    ok_exp = explain_trace({
        "selected_backend": "local/llama-server",
        "route_ms": 2,
        "queue_wait_ms": 0,
        "prefill_ms": 80,
        "decode_ms": 120,
        "request_total_ms": 202,
        "ttft_ms": 82,
    })
    assert ok_exp["bottlenecks"] == []

    # Corrupted / incomplete trace resilience
    for bad in ({}, None, {"ttft_ms": "not-a-number"}):
        res = explain_trace(bad)  # type: ignore[arg-type]
        assert res["bottlenecks"][0]["confidence"] == "low"
        assert "incomplete_trace_data" in res["bottlenecks"][0]["evidence"]


def test_idempotent_legacy_sqlite_migration():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        db_path = tf.name
    try:
        conn = sqlite3.connect(db_path)
        conn.execute(
            """CREATE TABLE traces (
                trace_id TEXT PRIMARY KEY,
                created_at REAL NOT NULL,
                requested_model TEXT NOT NULL,
                selected_backend TEXT NOT NULL,
                selected_model TEXT NOT NULL,
                decision_reason TEXT NOT NULL DEFAULT '',
                rejections_json TEXT NOT NULL DEFAULT '[]',
                vram_free_mb REAL,
                ac_power INTEGER,
                ttft_ms REAL,
                tpot_ms REAL,
                fallback_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'ok',
                error_code TEXT
            )"""
        )
        conn.execute(
            "INSERT INTO traces VALUES ('legacy-1', 100.0, 'auto', 'local-llama', 'local/llama', 'ok', '[]', 4000, 1, 250, 20, 0, 'ok', NULL)"
        )
        conn.commit()
        conn.close()

        added_first = migrate_traces_schema_sync(db_path)
        assert "route_ms" in added_first
        assert "local_skipped_reason" in added_first
        # Second run must be a strict no-op (idempotent)
        added_second = migrate_traces_schema_sync(db_path)
        assert added_second == []
    finally:
        for suffix in ("", "-wal", "-shm"):
            Path(db_path + suffix).unlink(missing_ok=True)


def test_secret_redaction_and_diagnostic_auth_guard():
    leaked = 'Authorization: Bearer my_secret_token_12345 {"messages": [{"role": "user", "content": "secret"}]} gsk_12345678901234567890123456789012'
    cleaned = redact_log_text(leaked)
    assert "my_secret_token_12345" not in cleaned
    assert "gsk_" not in cleaned
    assert "secret" not in cleaned or "[REDACTED" in cleaned


@pytest.mark.asyncio
async def test_diagnostic_endpoints_auth_and_explain_api():
    import uuid
    from sqlalchemy import delete
    from app.services.db import AsyncSessionLocal, TraceModel

    await init_db()
    tid = f"exp-api-{uuid.uuid4().hex[:8]}"
    await record_trace(
        trace_id=tid,
        requested_model="auto",
        selected_backend="cloud/groq",
        selected_model="openai/gpt-oss-20b",
        decision_reason="vram low",
        local_skipped_reason="VRAM_LOW",
        vram_free_mb=1500,
        vram_required_mb=3400,
        route_ms=3.0,
        queue_wait_ms=10.0,
        prefill_ms=500.0,
        decode_ms=400.0,
        request_total_ms=913.0,
        ttft_ms=513.0,
        prompt_tokens=100,
        completion_tokens=40,
        status="ok",
    )

    os.environ["INFERENCEOS_API_KEY"] = "test-admin-secret"
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            # Unauthorized rejected fail-closed
            for path in ("/api/v1/traces", f"/api/v1/traces/{tid}/explain", "/telemetry/live", "/analytics/summary"):
                unauth = await ac.get(path)
                assert unauth.status_code == 401

            # Authorized succeeds
            auth_hdr = {"Authorization": "Bearer test-admin-secret"}
            exp_resp = await ac.get(f"/api/v1/traces/{tid}/explain", headers=auth_hdr)
            assert exp_resp.status_code == 200
            data = exp_resp.json()
            assert data["stages_ms"]["request_total_ms"] == 913.0
            assert data["cumulative_metrics"]["ttft_ms"] == 513.0
            assert any(b["confidence"] == "high" for b in data["bottlenecks"])
    finally:
        os.environ.pop("INFERENCEOS_API_KEY", None)
        async with AsyncSessionLocal() as session:
            await session.execute(delete(TraceModel).where(TraceModel.trace_id == tid))
            await session.commit()


def test_resolve_db_path_and_cli_explain_offline():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        custom_db = tf.name
    try:
        os.environ["INFERENCEOS_DB_PATH"] = custom_db
        assert resolve_db_path() == custom_db

        conn = sqlite3.connect(custom_db)
        conn.execute(
            """CREATE TABLE traces (
                trace_id TEXT PRIMARY KEY,
                created_at REAL NOT NULL,
                requested_model TEXT NOT NULL,
                selected_backend TEXT NOT NULL,
                selected_model TEXT NOT NULL,
                decision_reason TEXT NOT NULL DEFAULT '',
                rejections_json TEXT NOT NULL DEFAULT '[]',
                vram_free_mb REAL,
                ac_power INTEGER,
                ttft_ms REAL,
                tpot_ms REAL,
                fallback_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'ok',
                error_code TEXT
            )"""
        )
        conn.execute(
            "INSERT INTO traces VALUES ('cli-trace-99', 9999999.0, 'auto', 'local-llama', 'local/llama', 'ok', '[]', 5000, 1, 200, 15, 0, 'ok', NULL)"
        )
        conn.commit()
        conn.close()

        runner = CliRunner()
        res = runner.invoke(cli_app, ["explain", "--gateway", "http://127.0.0.1:1"])
        assert res.exit_code == 0, res.output
        assert "cli-trace-99" in res.output
        assert "Cumulative TTFT" in res.output
        assert "Stages" in res.output
    finally:
        os.environ.pop("INFERENCEOS_DB_PATH", None)
        for suffix in ("", "-wal", "-shm"):
            Path(custom_db + suffix).unlink(missing_ok=True)
