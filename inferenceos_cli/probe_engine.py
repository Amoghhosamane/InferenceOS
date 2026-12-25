"""Reusable endpoint probe engine for InferenceOS CLI (`inferenceos probe`)."""
import json
import os
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse
import httpx
import yaml

PROBE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get current weather for a city.",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_time",
            "description": "Get current local time for a city.",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
        },
    },
]


def _extract_rate_limits(headers: httpx.Headers) -> Dict[str, str]:
    """Extract rate-limit headers honestly; missing headers are ALWAYS 'unknown'."""
    # Never assume missing rate-limit headers mean unlimited quota — report 'unknown' honestly.
    mapping = {
        "limit_requests": "x-ratelimit-limit-requests",
        "remaining_requests": "x-ratelimit-remaining-requests",
        "limit_tokens": "x-ratelimit-limit-tokens",
        "remaining_tokens": "x-ratelimit-remaining-tokens",
        "reset_requests": "x-ratelimit-reset-requests",
    }
    out: Dict[str, str] = {}
    for field, h_name in mapping.items():
        val = headers.get(h_name)
        out[field] = val.strip() if val and val.strip() else "unknown"
    return out


def _root_url(base_url: str) -> str:
    clean = base_url.rstrip("/")
    return clean[:-3] if clean.endswith("/v1") else clean


def _validate_tool_call_list(calls: List[Dict[str, Any]]) -> Tuple[bool, str]:
    if not calls:
        return False, "no tool calls returned"
    seen_ids = set()
    for tc in calls:
        tc_id = str(tc.get("id") or "").strip()
        fn = tc.get("function") or {}
        name = str(fn.get("name") or "").strip()
        raw_args = fn.get("arguments", "")
        if not tc_id:
            return False, "missing tool_call_id"
        if not name:
            return False, "missing tool_name"
        if tc_id in seen_ids:
            return False, f"duplicate tool_call_id: {tc_id}"
        seen_ids.add(tc_id)
        try:
            parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            if not isinstance(parsed, dict):
                return False, f"tool '{name}' arguments did not parse to JSON object"
        except Exception:
            return False, f"tool '{name}' arguments are invalid JSON"
    return True, "ok"


async def _run_stream_pass(
    client: httpx.AsyncClient,
    url: str,
    headers: Dict[str, str],
    model: str,
    max_tokens: int = 32,
) -> Dict[str, Any]:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with the single word ok."}],
        "temperature": 0,
        "max_tokens": max_tokens,
        "stream": True,
    }
    t0 = time.perf_counter()
    first_t: Optional[float] = None
    chunks = 0
    saw_content = False
    rate_limits: Dict[str, str] = {}
    try:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            rate_limits = _extract_rate_limits(resp.headers)
            if resp.status_code != 200:
                body = (await resp.aread()).decode("utf-8", "ignore")
                return {
                    "ok": False,
                    "error": f"HTTP {resp.status_code}: {body[:140]}",
                    "ttft_ms": None,
                    "tpot_ms": None,
                    "rate_limits": rate_limits,
                }
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                part = line[5:].strip()
                if part == "[DONE]":
                    break
                try:
                    data = json.loads(part)
                except json.JSONDecodeError:
                    continue
                choices = data.get("choices") or []
                if choices:
                    content = (choices[0].get("delta") or {}).get("content")
                    if content:
                        now = time.perf_counter()
                        if first_t is None:
                            first_t = now
                        saw_content = True
                        chunks += 1
        end_t = time.perf_counter()
        ttft_ms = round((first_t - t0) * 1000.0, 1) if first_t is not None else None
        tpot_ms = (
            round(((end_t - first_t) * 1000.0) / (chunks - 1), 1)
            if (first_t is not None and chunks > 1)
            else None
        )
        return {
            "ok": saw_content,
            "error": None if saw_content else "no streamed content chunks",
            "ttft_ms": ttft_ms,
            "tpot_ms": tpot_ms,
            "chunks": chunks,
            "rate_limits": rate_limits,
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
            "ttft_ms": None,
            "tpot_ms": None,
            "rate_limits": rate_limits,
        }


async def _run_tool_test(
    client: httpx.AsyncClient,
    url: str,
    headers: Dict[str, str],
    model: str,
    parallel: bool,
) -> Dict[str, Any]:
    prompt = (
        "Call get_weather for Tokyo and get_time for Tokyo in parallel."
        if parallel
        else "Call get_weather for Tokyo."
    )
    payload: Dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "tools": PROBE_TOOLS,
        "tool_choice": "auto",
        "temperature": 0,
        "max_tokens": 32,
        "stream": False,
    }
    if parallel:
        payload["parallel_tool_calls"] = True

    try:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code != 200:
            return {"ok": False, "detail": f"HTTP {resp.status_code}", "count": 0}
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            return {"ok": False, "detail": "missing choices", "count": 0}
        msg = choices[0].get("message") or {}
        calls = msg.get("tool_calls") or []
        valid, reason = _validate_tool_call_list(calls)
        if not valid:
            return {"ok": False, "detail": reason, "count": len(calls)}
        if parallel and len(calls) < 2:
            return {"ok": False, "detail": f"expected >=2 parallel tool calls, got {len(calls)}", "count": len(calls)}
        return {"ok": True, "detail": f"{len(calls)} valid call(s)", "count": len(calls)}
    except Exception as exc:
        return {"ok": False, "detail": str(exc), "count": 0}


async def probe_endpoint(
    base_url: str,
    api_key_env: Optional[str] = None,
    model: Optional[str] = None,
    quick: bool = False,
    timeout_s: float = 15.0,
) -> Dict[str, Any]:
    """Probe an OpenAI-compatible or local llama-server endpoint honestly."""
    # Reject non-HTTP(S) schemes (e.g. file://) and malformed URLs before issuing any request.
    parsed_input = urlparse(base_url.strip())
    if parsed_input.scheme not in ("http", "https") or not parsed_input.netloc:
        raise ValueError(f"Invalid probe URL '{base_url}': only http:// and https:// URLs are allowed.")
    clean_base = base_url.strip().rstrip("/")
    if not clean_base.endswith("/v1") and "/v1/" not in clean_base:
        api_base = f"{clean_base}/v1"
    else:
        api_base = clean_base
    root = _root_url(api_base)

    headers: Dict[str, str] = {"Content-Type": "application/json"}
    if api_key_env:
        secret = os.getenv(api_key_env, "").strip()
        if secret:
            headers["Authorization"] = f"Bearer {secret}"

    protocol = "openai_compatible"
    auth_ok = True
    models_found: List[str] = []
    errors: List[str] = []

    async with httpx.AsyncClient(timeout=timeout_s) as client:
        # 1. Protocol detection (llama-server exposes /health + /slots)
        try:
            h_resp = await client.get(f"{root}/health")
            s_resp = await client.get(f"{root}/slots")
            if h_resp.status_code == 200 and s_resp.status_code == 200:
                protocol = "llama.cpp"
        except Exception:
            pass

        # 2. Auth + /v1/models
        try:
            m_resp = await client.get(f"{api_base}/models", headers=headers)
            if m_resp.status_code in (401, 403):
                auth_ok = False
                errors.append(f"auth failed (HTTP {m_resp.status_code})")
            elif m_resp.status_code == 200:
                payload = m_resp.json()
                for item in (payload.get("data") or []):
                    if isinstance(item, dict) and item.get("id"):
                        models_found.append(str(item["id"]))
            else:
                errors.append(f"/v1/models returned HTTP {m_resp.status_code}")
        except Exception as exc:
            errors.append(f"/v1/models error: {exc}")

        selected_model = model or (models_found[0] if models_found else "default")
        chat_url = f"{api_base}/chat/completions"

        # 3. Streaming + TTFT/TPOT (cold vs warm when not --quick)
        # In --quick mode, use tiny max_tokens=8 and skip tool calls to spare tight daily free-tier quotas.
        cold_stream = await _run_stream_pass(
            client, chat_url, headers, selected_model, max_tokens=8 if quick else 32
        )
        warm_stream = None
        if not quick and cold_stream["ok"]:
            warm_stream = await _run_stream_pass(client, chat_url, headers, selected_model, max_tokens=32)

        streaming_ok = bool(cold_stream["ok"] or (warm_stream and warm_stream["ok"]))
        rate_limits = (warm_stream or cold_stream).get("rate_limits") or {
            "limit_requests": "unknown",
            "remaining_requests": "unknown",
            "limit_tokens": "unknown",
            "remaining_tokens": "unknown",
            "reset_requests": "unknown",
        }

        # Probe sequential and parallel tool calls separately because many local models pass one and fail the other.
        if quick:
            seq_tools = {"ok": False, "detail": "skipped (--quick)", "count": 0}
            par_tools = {"ok": False, "detail": "skipped (--quick)", "count": 0}
        else:
            seq_tools = await _run_tool_test(client, chat_url, headers, selected_model, parallel=False)
            par_tools = await _run_tool_test(client, chat_url, headers, selected_model, parallel=True)

    # Honest suitability classification
    if quick:
        suitability = "CHAT_ONLY (quick)" if streaming_ok else "UNREACHABLE"
    elif streaming_ok and seq_tools["ok"] and par_tools["ok"]:
        suitability = "FULL"
    elif streaming_ok and seq_tools["ok"]:
        suitability = "PARTIAL"
    else:
        suitability = "CHAT_ONLY"

    return {
        "base_url": api_base,
        "protocol": protocol,
        "auth_ok": auth_ok,
        "api_key_env": api_key_env,  # Name ONLY, never raw value
        "models": models_found,
        "probed_model": selected_model,
        "capabilities": {
            "streaming": streaming_ok,
            "tool_calling": bool(seq_tools["ok"]),
            "parallel_tool_calls": bool(par_tools["ok"]),
        },
        "tool_details": {
            "sequential": seq_tools,
            "parallel": par_tools,
        },
        "latency": {
            "cold_ttft_ms": cold_stream.get("ttft_ms"),
            "cold_tpot_ms": cold_stream.get("tpot_ms"),
            "warm_ttft_ms": warm_stream.get("ttft_ms") if warm_stream else None,
            "warm_tpot_ms": warm_stream.get("tpot_ms") if warm_stream else None,
            "mode": "single_pass_quick" if quick else "cold_and_warm",
        },
        "rate_limits": rate_limits,
        "agent_suitability": suitability,
        "errors": errors + ([cold_stream["error"]] if cold_stream.get("error") else []),
    }


def render_yaml_snippet(result: Dict[str, Any]) -> str:
    """Render clean YAML config snippet referencing api_key_env ONLY (never raw keys)."""
    # Serialize only the env var name (never secret values) so generated YAML is safe to commit.
    parsed = urlparse(result["base_url"])
    host_slug = (parsed.hostname or "endpoint").replace(".", "-")
    is_local = result.get("protocol") == "llama.cpp" or parsed.hostname in ("127.0.0.1", "localhost")
    caps = result.get("capabilities") or {}
    if is_local:
        data: Dict[str, Any] = {
            "local": {
                "enabled": True,
                "name": f"local-{host_slug}",
                "base_url": result["base_url"],
                "model": result["probed_model"],
                "api_key_env": result.get("api_key_env"),
                "supports_tools": bool(caps.get("tool_calling", False)),
                "supports_parallel_tools": bool(caps.get("parallel_tool_calls", False)),
            }
        }
    else:
        data = {
            "backends": [
                {
                    "id": f"probed-{host_slug}",
                    "provider": "openai_compat",
                    "base_url": result["base_url"],
                    "api_key_env": result.get("api_key_env"),
                    "model": result["probed_model"],
                    "free_tier": False,
                    "pricing_status": "unknown",
                    "priority": 40,
                    "supports_tools": bool(caps.get("tool_calling", False)),
                    "supports_parallel_tools": bool(caps.get("parallel_tool_calls", False)),
                }
            ]
        }
    return yaml.safe_dump(data, sort_keys=False)
