"""Deterministic offline mock HTTP server for InferenceOS v0.1.0 chaos testing.

Simulates both llama-server (/health, /slots, /v1/models) and OpenAI-compatible
/v1/chat/completions with controllable 429+Retry-After, 503, mid-stream drops,
sequential tool calls, parallel tool calls, and optional rate-limit headers.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional


class MockCloudState:
    def __init__(self, mode: str = "ok", drop_after_tokens: int = 2, send_rate_limit_headers: bool = False):
        self.mode = mode  # ok | 429 | 503 | drop_mid_stream | seq_tool | parallel_tool
        self.drop_after_tokens = drop_after_tokens
        self.send_rate_limit_headers = send_rate_limit_headers
        self.retry_after_s = 2
        self.slots_free = 2
        self.slots_total = 2
        self.requests: List[Dict[str, Any]] = []
        self.required_token: Optional[str] = None
        self.models: List[str] = ["mock-local-7b", "mock-cloud-free"]


def _make_handler(state: MockCloudState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return  # silence test logs

        def _check_auth(self) -> bool:
            if not state.required_token:
                return True
            auth = self.headers.get("Authorization", "")
            if auth != f"Bearer {state.required_token}":
                body = json.dumps({"error": {"message": "unauthorized"}}).encode("utf-8")
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return False
            return True

        def _send_json(self, code: int, payload: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            if state.send_rate_limit_headers:
                self.send_header("x-ratelimit-limit-requests", "30")
                self.send_header("x-ratelimit-remaining-requests", "29")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(200, {"status": "ok"})
                return
            if self.path == "/slots":
                slots = []
                for idx in range(state.slots_total):
                    slots.append({"id": idx, "is_processing": idx >= state.slots_free})
                self._send_json(200, slots)
                return
            if self.path.startswith("/v1/models"):
                if not self._check_auth():
                    return
                data = [{"id": m, "object": "model", "owned_by": "mock"} for m in state.models]
                self._send_json(200, {"object": "list", "data": data})
                return
            self._send_json(404, {"error": {"message": "not found"}})

        def do_POST(self) -> None:
            if not self.path.startswith("/v1/chat/completions"):
                self._send_json(404, {"error": {"message": "not found"}})
                return
            if not self._check_auth():
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                body = {}
            state.requests.append(body)

            model = str(body.get("model", state.models[0]))
            stream = bool(body.get("stream", False))
            has_tools = bool(body.get("tools"))
            wants_parallel = bool(body.get("parallel_tool_calls", False))

            if state.mode == "429":
                self._send_json(
                    429,
                    {"error": {"message": "rate limit exceeded"}},
                    extra_headers={"Retry-After": str(state.retry_after_s)},
                )
                return
            if state.mode == "503":
                self._send_json(503, {"error": {"message": "upstream overloaded"}})
                return

            now_ts = int(time.time())
            # Parallel or sequential tool call response when requested
            if (state.mode == "parallel_tool" or (has_tools and wants_parallel)) and not stream:
                tool_calls = [
                    {
                        "id": "call_weather_1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": json.dumps({"city": "Tokyo"})},
                    },
                    {
                        "id": "call_time_2",
                        "type": "function",
                        "function": {"name": "get_time", "arguments": json.dumps({"city": "Tokyo"})},
                    },
                ]
                self._send_json(
                    200,
                    {
                        "id": "chatcmpl-mock-par",
                        "object": "chat.completion",
                        "created": now_ts,
                        "model": model,
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": None, "tool_calls": tool_calls},
                                "finish_reason": "tool_calls",
                            }
                        ],
                    },
                )
                return

            if (state.mode == "seq_tool" or has_tools) and not stream:
                tool_calls = [
                    {
                        "id": "call_weather_1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": json.dumps({"city": "Tokyo"})},
                    }
                ]
                self._send_json(
                    200,
                    {
                        "id": "chatcmpl-mock-seq",
                        "object": "chat.completion",
                        "created": now_ts,
                        "model": model,
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": None, "tool_calls": tool_calls},
                                "finish_reason": "tool_calls",
                            }
                        ],
                    },
                )
                return

            if not stream:
                self._send_json(
                    200,
                    {
                        "id": "chatcmpl-mock",
                        "object": "chat.completion",
                        "created": now_ts,
                        "model": model,
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": "ok from mock"},
                                "finish_reason": "stop",
                            }
                        ],
                    },
                )
                return

            # SSE streaming mode
            tokens = ["tok1 ", "tok2 ", "tok3 ", "tok4 "]
            if state.mode == "drop_mid_stream":
                tokens = tokens[: max(1, state.drop_after_tokens)]

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            if state.send_rate_limit_headers:
                self.send_header("x-ratelimit-limit-requests", "30")
                self.send_header("x-ratelimit-remaining-requests", "29")
            self.end_headers()

            try:
                if state.mode == "parallel_tool" or (has_tools and wants_parallel):
                    # Emit OpenAI-SDK-strict incremental parallel tool_calls with index, id, name, args
                    tc_chunks = [
                        {
                            "id": "chatcmpl-tc-0",
                            "object": "chat.completion.chunk",
                            "created": now_ts,
                            "model": model,
                            "choices": [{
                                "index": 0,
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {"index": 0, "id": "call_weather_1", "type": "function", "function": {"name": "get_weather", "arguments": '{"city":'}},
                                    ],
                                },
                                "finish_reason": None,
                            }],
                        },
                        {
                            "id": "chatcmpl-tc-1",
                            "object": "chat.completion.chunk",
                            "created": now_ts,
                            "model": model,
                            "choices": [{
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {"index": 0, "function": {"arguments": ' "Tokyo"}'}},
                                        {"index": 1, "id": "call_time_2", "type": "function", "function": {"name": "get_time", "arguments": '{"city": "Tokyo"}'}},
                                    ],
                                },
                                "finish_reason": None,
                            }],
                        },
                        {
                            "id": "chatcmpl-tc-2",
                            "object": "chat.completion.chunk",
                            "created": now_ts,
                            "model": model,
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                        },
                    ]
                    for chunk in tc_chunks:
                        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        time.sleep(0.01)
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    return

                for idx, tok in enumerate(tokens):
                    chunk = {
                        "id": f"chatcmpl-{idx}",
                        "object": "chat.completion.chunk",
                        "created": now_ts,
                        "model": model,
                        "choices": [{"index": 0, "delta": {"content": tok}, "finish_reason": None}],
                    }
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    time.sleep(0.01)
                if state.mode == "drop_mid_stream":
                    # Abrupt close without [DONE]
                    return
                final_chunk = {
                    "id": "chatcmpl-final",
                    "object": "chat.completion.chunk",
                    "created": now_ts,
                    "model": model,
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                }
                self.wfile.write(f"data: {json.dumps(final_chunk)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except BrokenPipeError:
                return

    return Handler


class MockCloudServer:
    """Context manager running an isolated local HTTP chaos server on an ephemeral port."""

    def __init__(self, state: Optional[MockCloudState] = None):
        self.state = state or MockCloudState()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> "MockCloudServer":
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Run local InferenceOS mock chaos server")
    parser.add_argument("--port", type=int, default=9931)
    parser.add_argument("--mode", default="ok", choices=["ok", "429", "503", "drop_mid_stream", "seq_tool", "parallel_tool"])
    args = parser.parse_args()
    st = MockCloudState(mode=args.mode)
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), _make_handler(st))
    print(f"Mock server ({args.mode}) listening at http://127.0.0.1:{args.port}/v1")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.server_close()
