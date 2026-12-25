"""Real-client OpenAI Python SDK verification against InferenceOS /v1 + bench/mock_cloud.py."""
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
import pytest
import uvicorn
import yaml
from openai import OpenAI

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from bench.mock_cloud import MockCloudServer, MockCloudState
from app.main import app


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_openai_sdk_streaming_and_parallel_tool_calls():
    """Verify real openai.OpenAI SDK parses SSE content, tool_calls[].index, finish_reason, and [DONE]."""
    mock_state = MockCloudState(mode="ok")
    with MockCloudServer(mock_state) as mock_srv:
        cfg_data = {
            "version": "0.1.0",
            "policy": {"free_only": True, "prefer_local_when_available": False, "max_fallbacks": 1},
            "local": {"enabled": False},
            "backends": [
                {
                    "id": "mock-sdk-backend",
                    "provider": "groq",
                    "base_url": mock_srv.base_url,
                    "model": "mock-cloud-free",
                    "free_tier": True,
                    "pricing_status": "verified_free",
                    "priority": 1,
                    "supports_tools": True,
                    "supports_parallel_tools": True,
                }
            ],
        }
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as tf:
            yaml.safe_dump(cfg_data, tf)
            cfg_path = tf.name

        port = _free_port()
        orig_cfg = os.environ.get("CONFIG_PATH")
        os.environ["CONFIG_PATH"] = cfg_path

        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()

        deadline = time.time() + 5.0
        while not server.started and time.time() < deadline:
            time.sleep(0.05)

        try:
            client = OpenAI(base_url=f"http://127.0.0.1:{port}/v1", api_key="local-test")

            # 1. Streaming chat completion via official OpenAI SDK
            stream = client.chat.completions.create(
                model="auto",
                messages=[{"role": "user", "content": "stream test"}],
                stream=True,
            )
            pieces = []
            finish_reason = None
            for chunk in stream:
                choice = chunk.choices[0]
                if choice.delta.content:
                    pieces.append(choice.delta.content)
                if choice.finish_reason:
                    finish_reason = choice.finish_reason
            assert "".join(pieces) == "tok1 tok2 tok3 tok4 "
            assert finish_reason == "stop"

            # 2. Streaming parallel tool calls (verifies delta.tool_calls[].index reconstruction)
            tc_stream = client.chat.completions.create(
                model="auto",
                messages=[{"role": "user", "content": "weather and time"}],
                tools=[
                    {"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}},
                    {"type": "function", "function": {"name": "get_time", "parameters": {"type": "object"}}},
                ],
                parallel_tool_calls=True,
                stream=True,
            )
            accum: dict[int, dict[str, str]] = {}
            tc_finish = None
            for chunk in tc_stream:
                choice = chunk.choices[0]
                if choice.finish_reason:
                    tc_finish = choice.finish_reason
                for tc in choice.delta.tool_calls or []:
                    slot = accum.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                    if tc.id:
                        slot["id"] += tc.id
                    if tc.function and tc.function.name:
                        slot["name"] += tc.function.name
                    if tc.function and tc.function.arguments:
                        slot["arguments"] += tc.function.arguments

            assert tc_finish == "tool_calls"
            assert set(accum.keys()) == {0, 1}
            assert accum[0]["id"] == "call_weather_1"
            assert accum[0]["name"] == "get_weather"
            assert json.loads(accum[0]["arguments"]) == {"city": "Tokyo"}
            assert accum[1]["id"] == "call_time_2"
            assert accum[1]["name"] == "get_time"
            assert json.loads(accum[1]["arguments"]) == {"city": "Tokyo"}
        finally:
            server.should_exit = True
            thread.join(timeout=3.0)
            if orig_cfg is None:
                os.environ.pop("CONFIG_PATH", None)
            else:
                os.environ["CONFIG_PATH"] = orig_cfg
            Path(cfg_path).unlink(missing_ok=True)
