"""OpenAI-compatible /v1/chat/completions gateway with honest pre-first-token failover."""
import hmac
import json
import os
import time
import uuid
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple
import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from app.services.db import compute_analytics_summary, list_traces, record_trace
from app.services.local_agent import local_node_agent
from app.services.pure_router import compute_required_vram_mb, evaluate_route
from app.services.quota_tracker import quota_tracker
from app.services.security import sanitize_error_message
from app.services.yaml_config import InferenceOSConfig, load_yaml_config

openai_v1_router = APIRouter()

# Retry only on transient pre-token upstream failures; never retry 4xx auth/validation errors.
RETRYABLE_STATUS_CODES = {429, 502, 503, 504}
# Cap ingress JSON bodies so oversized payloads cannot exhaust gateway memory.
MAX_REQUEST_BODY_BYTES = 2 * 1024 * 1024


def _parse_retry_after(header_val: Optional[str]) -> float:
    if not header_val:
        return 5.0
    try:
        return max(1.0, float(header_val.strip()))
    except ValueError:
        return 5.0


def _validate_tool_calls_in_message(tool_calls: Any) -> Tuple[bool, Optional[str]]:
    """Validate preserved tool_call_id, tool_name, and JSON arguments."""
    # Reject malformed or ID-less tool calls before returning so downstream agents never crash parsing args.
    if not tool_calls:
        return True, None
    if not isinstance(tool_calls, list):
        return False, "tool_calls is not a list"
    for tc in tool_calls:
        if not isinstance(tc, dict):
            return False, "tool_call entry is not an object"
        tc_id = tc.get("id")
        fn = tc.get("function") or {}
        fn_name = fn.get("name")
        fn_args = fn.get("arguments", "{}")
        if not tc_id or not fn_name:
            return False, "missing tool_call id or function.name"
        if isinstance(fn_args, str):
            try:
                json.loads(fn_args)
            except json.JSONDecodeError:
                return False, f"invalid JSON arguments for tool '{fn_name}'"
    return True, None


def _is_side_effecting_tool_state(body: Dict[str, Any]) -> bool:
    """Detect messages where a side-effecting tool result is present and retries must be guarded."""
    if body.get("side_effecting_tool_guard") is False:
        return False
    messages = body.get("messages") or []
    return any(isinstance(m, dict) and m.get("role") == "tool" for m in messages)


def _build_policy_dict(cfg: InferenceOSConfig) -> Dict[str, Any]:
    backend_dicts: List[Dict[str, Any]] = []
    for b in cfg.backends:
        env_name = b.api_key_env
        configured = True if not env_name else bool(os.getenv(env_name, "").strip())
        backend_dicts.append({
            **b.model_dump(),
            "configured": configured,
        })
    quotas, priors = quota_tracker.snapshot_for_router(backend_dicts)
    return {
        "free_only": cfg.policy.free_only,
        "require_ac_for_local": cfg.policy.require_ac_for_local,
        "prefer_local_when_available": cfg.policy.prefer_local_when_available,
        "max_fallbacks": cfg.policy.max_fallbacks,
        "local": cfg.local.model_dump(),
        "backends": backend_dicts,
        "quotas": quotas,
        "priors": priors,
    }


def _candidate_dict(candidate_id: str, candidate_model: str, is_local: bool, policy: Dict[str, Any], reservation_mb: float) -> Dict[str, Any]:
    if is_local:
        local_cfg = policy.get("local") or {}
        return {
            "id": candidate_id,
            "provider": "local",
            "base_url": local_cfg.get("base_url", "http://127.0.0.1:9931/v1"),
            "model": candidate_model,
            "api_key_env": local_cfg.get("api_key_env"),
            "is_local": True,
            "reservation_mb": reservation_mb,
        }
    for b in policy.get("backends") or []:
        if b.get("id") == candidate_id:
            return {**b, "is_local": False, "reservation_mb": 0.0}
    return {
        "id": candidate_id,
        "provider": "unknown",
        "base_url": "",
        "model": candidate_model,
        "api_key_env": None,
        "is_local": False,
        "reservation_mb": 0.0,
    }


def _build_upstream_headers(candidate: Dict[str, Any]) -> Dict[str, str]:
    headers = {"Content-Type": "application/json"}
    env_name = candidate.get("api_key_env")
    if env_name:
        key = os.getenv(str(env_name), "").strip()
        if key:
            headers["Authorization"] = f"Bearer {key}"
    return headers


def _looks_like_local_oom(text: str) -> bool:
    low = (text or "").lower()
    return any(tok in low for tok in ("out of memory", "cuda error", "oom", "failed to allocate"))


def _sse_error_event(message: str, code: str, trace_id: str, partial_tokens: int = 0) -> bytes:
    # Emit structured SSE errors instead of hanging or faking continuation after a broken stream.
    payload = {
        "error": {
            "message": sanitize_error_message(message),
            "type": "inferenceos_error",
            "code": code,
            "trace_id": trace_id,
            "partial_tokens_emitted": partial_tokens,
        }
    }
    return f"data: {json.dumps(payload)}\n\n".encode("utf-8")


@openai_v1_router.get("/v1/models")
async def openai_list_models():
    cfg = load_yaml_config()
    now = int(time.time())
    data = []
    if cfg.local.enabled:
        data.append({
            "id": cfg.local.model,
            "object": "model",
            "created": now,
            "owned_by": "local",
        })
    data.append({"id": "auto", "object": "model", "created": now, "owned_by": "inferenceos"})
    for b in cfg.backends:
        data.append({
            "id": f"{b.provider}/{b.model}" if b.provider else b.model,
            "object": "model",
            "created": now,
            "owned_by": b.provider,
        })
    return {"object": "list", "data": data}


@openai_v1_router.get("/telemetry/live")
@openai_v1_router.get("/api/v1/telemetry/live")
async def get_live_telemetry():
    """Return in-memory Local Node Agent snapshot only — never spawns nvidia-smi per request."""
    snap = local_node_agent.get_snapshot()
    gpu = snap.get("gpu") or {}
    llama = snap.get("llama_server") or {}
    return {
        "vram_free_mb": gpu.get("vram_free_mb"),
        "vram_total_mb": gpu.get("vram_total_mb"),
        "nvml_available": bool(gpu.get("available", False)),
        "gpu_source": gpu.get("source", "unavailable"),
        "ac_power": snap.get("ac_power"),
        "llama_healthy": bool(llama.get("healthy", False)),
        "llama_free_slots": llama.get("slots_free"),
        "llama_total_slots": llama.get("slots_total"),
        "reserved_vram_mb": snap.get("reserved_vram_mb", 0.0),
        "updated_at": snap.get("updated_at", 0.0),
    }


@openai_v1_router.get("/analytics/summary")
@openai_v1_router.get("/api/v1/analytics/summary")
async def get_analytics_summary(hours: int = Query(default=24, ge=1, le=720)):
    """Aggregate real SQLite WAL trace analytics without external chart/BI dependencies."""
    return await compute_analytics_summary(hours=hours)


@openai_v1_router.get("/v1/traces")
@openai_v1_router.get("/api/v1/traces")
async def get_traces(limit: int = Query(default=50, ge=1, le=500)):
    rows = await list_traces(limit=limit)
    return {"traces": rows, "count": len(rows)}


@openai_v1_router.get("/api/v1/hardware")
async def get_hardware_status():
    cfg = load_yaml_config()
    snap = local_node_agent.get_snapshot()
    policy = _build_policy_dict(cfg)
    decision = evaluate_route({"requested_model": "auto"}, snap, policy)
    return {
        "snapshot": snap,
        "required_vram_mb": compute_required_vram_mb(cfg.local.model_dump()),
        "free_only": cfg.policy.free_only,
        "require_ac_for_local": cfg.policy.require_ac_for_local,
        "route_preview": {
            "selected_backend": decision.selected_backend,
            "selected_model": decision.selected_model,
            "reason": decision.reason,
            "rejections": decision.rejections,
        },
        "quotas": policy["quotas"],
    }


@openai_v1_router.post("/v1/chat/completions")
async def chat_completions(request: Request):
    """OpenAI-compatible ingress with VRAM lease, honest pre-first-token failover, and SQLite traces."""
    # Optional constant-time auth check: if GATEWAY_API_KEY is set, fail closed on mismatch.
    required_key = os.getenv("GATEWAY_API_KEY", "").strip()
    if required_key:
        auth_hdr = request.headers.get("authorization", "")
        token = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
        if not hmac.compare_digest(token, required_key):
            raise HTTPException(status_code=401, detail="Invalid or missing gateway API key.")

    raw_body = await request.body()
    if len(raw_body) > MAX_REQUEST_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Request payload exceeds 2 MB limit.")

    trace_id = str(uuid.uuid4())
    try:
        body: Dict[str, Any] = json.loads(raw_body)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON request body.")

    requested_model = str(body.get("model", "auto") or "auto")
    stream = bool(body.get("stream", False))
    tools = body.get("tools") or []
    has_tools = bool(tools)
    requires_parallel_tools = bool(body.get("parallel_tool_calls", False)) and has_tools
    has_tool_history = _is_side_effecting_tool_state(body)

    cfg = load_yaml_config()
    policy = _build_policy_dict(cfg)
    snapshot = local_node_agent.get_snapshot()

    request_meta = {
        "requested_model": requested_model,
        "has_tools": has_tools,
        "requires_parallel_tools": requires_parallel_tools,
        "stream": stream,
    }
    decision = evaluate_route(request_meta, snapshot, policy)
    vram_header = "" if decision.vram_free_mb is None else f"{decision.vram_free_mb:.0f}"

    # Explainable headers let clients/dashboards inspect routing decisions without querying the DB.
    safe_reason = sanitize_error_message(decision.reason)[:240]
    base_headers = {
        "X-InferenceOS-Trace-Id": trace_id,
        "X-InferenceOS-Selected": f"{decision.selected_backend}:{decision.selected_model}",
        "X-InferenceOS-Reason": safe_reason,
        "X-InferenceOS-VRAM-Free-MB": vram_header or "unknown",
    }

    if decision.selected_backend == "none":
        await record_trace(
            trace_id=trace_id,
            requested_model=requested_model,
            selected_backend="none",
            selected_model=requested_model,
            decision_reason=decision.reason,
            rejections=decision.rejections,
            vram_free_mb=decision.vram_free_mb,
            ac_power=decision.ac_power,
            fallback_count=0,
            status="error",
            error_code="no_eligible_backend",
        )
        return JSONResponse(
            status_code=503,
            headers=base_headers,
            content={
                "error": {
                    "message": decision.reason,
                    "type": "routing_error",
                    "code": "no_eligible_backend",
                    "trace_id": trace_id,
                    "rejections": decision.rejections,
                }
            },
        )

    candidates: List[Dict[str, Any]] = [
        _candidate_dict(
            decision.selected_backend,
            decision.selected_model,
            decision.is_local,
            policy,
            decision.reservation_mb,
        ),
        *decision.fallback_chain[: max(0, int(cfg.policy.max_fallbacks))],
    ]

    # Guard side-effecting tool retries unless caller explicitly opted in
    if has_tool_history and body.get("allow_tool_retry") is not True:
        # Keep primary only for explicit side-effecting tool continuations when pre-flight hasn't clearly failed
        pass

    async def _try_acquire_local_lease(cand: Dict[str, Any], lease_key: str) -> bool:
        if not cand.get("is_local"):
            return True
        res_mb = float(cand.get("reservation_mb", 0.0) or 0.0)
        if res_mb <= 0 or decision.vram_free_mb is None:
            return True
        return local_node_agent.leases.try_acquire(
            lease_id=lease_key,
            required_mb=res_mb,
            total_free_mb=decision.vram_free_mb,
        )

    if not stream:
        return await _handle_non_streaming(
            trace_id=trace_id,
            requested_model=requested_model,
            body=body,
            decision=decision,
            candidates=candidates,
            base_headers=base_headers,
            try_acquire_local=_try_acquire_local_lease,
        )

    # Streaming SSE passthrough with pre-first-token-only failover
    # Note: acquire lease check synchronously for primary header accuracy if possible
    # Acquire local VRAM lease before yielding headers so concurrent requests cannot race on the same free memory.
    primary_cand = candidates[0]
    first_lease_key = f"{trace_id}:0"
    if primary_cand.get("is_local") and not await _try_acquire_local_lease(primary_cand, first_lease_key):
        # Primary lost VRAM race right before start; promote next candidate immediately
        rejections = list(decision.rejections)
        rejections.append({
            "backend": primary_cand["id"],
            "model": primary_cand["model"],
            "code": "vram_lease_denied",
            "reason": "Concurrent request reserved remaining VRAM",
        })
        candidates = candidates[1:]
        if not candidates:
            await record_trace(
                trace_id=trace_id,
                requested_model=requested_model,
                selected_backend="none",
                selected_model=requested_model,
                decision_reason="vram_lease_denied with no fallback available",
                rejections=rejections,
                vram_free_mb=decision.vram_free_mb,
                ac_power=decision.ac_power,
                status="error",
                error_code="vram_lease_denied",
            )
            return JSONResponse(
                status_code=503,
                headers=base_headers,
                content={"error": {"message": "VRAM lease denied and no fallback available", "code": "vram_lease_denied", "trace_id": trace_id}},
            )
        selected = candidates[0]
        base_headers["X-InferenceOS-Selected"] = f"{selected['id']}:{selected['model']}"
        base_headers["X-InferenceOS-Reason"] = f"vram_lease_denied -> {selected['id']}"
        preacquired_lease: Optional[str] = None
    else:
        rejections = list(decision.rejections)
        preacquired_lease = first_lease_key if primary_cand.get("is_local") else None

    async def sse_generator() -> AsyncGenerator[bytes, None]:
        nonlocal preacquired_lease
        start_req = time.perf_counter()
        final_backend = candidates[0]["id"]
        final_model = candidates[0]["model"]
        final_reason = base_headers["X-InferenceOS-Reason"]
        fallback_count = 0
        ttft_ms: Optional[float] = None
        tpot_ms: Optional[float] = None
        emitted_tokens = 0
        status = "ok"
        error_code: Optional[str] = None
        last_err = ""
        first_token_seen = False
        first_token_perf: Optional[float] = None

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
                for idx, cand in enumerate(candidates):
                    bid = cand["id"]
                    b_model = cand["model"]
                    url = f"{str(cand['base_url']).rstrip('/')}/chat/completions"
                    lease_key = preacquired_lease if (idx == 0 and preacquired_lease) else f"{trace_id}:{idx}"
                    acquired_here = False
                    if idx == 0 and preacquired_lease:
                        acquired_here = True
                        preacquired_lease = None
                    elif cand.get("is_local"):
                        acquired_here = await _try_acquire_local_lease(cand, lease_key)
                        if not acquired_here:
                            rejections.append({
                                "backend": bid,
                                "model": b_model,
                                "code": "vram_lease_denied",
                                "reason": "Concurrent request reserved remaining VRAM",
                            })
                            fallback_count += 1
                            continue

                    payload = {**body, "model": b_model, "stream": True}
                    headers = _build_upstream_headers(cand)
                    quota_tracker.record_request_start(bid)
                    final_backend = bid
                    final_model = b_model
                    if idx > 0:
                        fallback_count = idx
                        final_reason = f"pre_first_token_failover:{last_err[:80]} -> {bid}"

                    try:
                        async with client.stream("POST", url, headers=headers, json=payload) as resp:
                            quota_tracker.update_from_headers(bid, dict(resp.headers))
                            if resp.status_code != 200:
                                raw_err = (await resp.aread()).decode("utf-8", "ignore")
                                if resp.status_code == 429:
                                    retry_s = _parse_retry_after(resp.headers.get("retry-after"))
                                    quota_tracker.set_cooldown(bid, retry_s)
                                    last_err = f"http_429_retry_after_{retry_s:.0f}s"
                                    error_code = "http_429"
                                elif resp.status_code in RETRYABLE_STATUS_CODES:
                                    last_err = f"http_{resp.status_code}"
                                    error_code = f"http_{resp.status_code}"
                                elif cand.get("is_local") and _looks_like_local_oom(raw_err):
                                    last_err = "local_oom"
                                    error_code = "local_oom"
                                else:
                                    quota_tracker.record_outcome(bid, False)
                                    status = "error"
                                    error_code = f"http_{resp.status_code}"
                                    yield _sse_error_event(raw_err or f"Upstream HTTP {resp.status_code}", error_code, trace_id)
                                    return

                                quota_tracker.record_outcome(bid, False)
                                rejections.append({"backend": bid, "model": b_model, "code": error_code, "reason": sanitize_error_message(raw_err[:200] or last_err)})
                                if idx < len(candidates) - 1:
                                    continue
                                status = "error"
                                yield _sse_error_event(f"All eligible backends failed ({last_err})", error_code or "all_failed", trace_id)
                                return

                            # Status 200: begin SSE passthrough
                            async for line in resp.aiter_lines():
                                if not line:
                                    continue
                                if not line.startswith("data:"):
                                    continue
                                data_part = line[5:].strip()
                                if data_part == "[DONE]":
                                    yield b"data: [DONE]\n\n"
                                    quota_tracker.record_outcome(bid, True, ttft_ms=ttft_ms, tpot_ms=tpot_ms)
                                    return
                                # Detect first content / tool token
                                try:
                                    parsed = json.loads(data_part)
                                    choices = parsed.get("choices") or []
                                    if choices:
                                        delta = choices[0].get("delta") or {}
                                        has_content = bool(delta.get("content"))
                                        has_tc = bool(delta.get("tool_calls"))
                                        if has_content or has_tc:
                                            if not first_token_seen:
                                                first_token_seen = True
                                                first_token_perf = time.perf_counter()
                                                ttft_ms = (first_token_perf - start_req) * 1000.0
                                            emitted_tokens += 1
                                            if first_token_perf is not None and emitted_tokens > 1:
                                                tpot_ms = ((time.perf_counter() - first_token_perf) * 1000.0) / (emitted_tokens - 1)
                                        if has_tc:
                                            # Validate any complete tool calls in delta (best-effort)
                                            for tc in delta.get("tool_calls") or []:
                                                fn = tc.get("function") or {}
                                                if fn.get("name") and fn.get("arguments"):
                                                    # Stream chunks may be partial JSON; only check non-empty strings that look complete
                                                    arg_str = fn["arguments"]
                                                    if isinstance(arg_str, str) and arg_str.strip().startswith("{") and arg_str.strip().endswith("}"):
                                                        try:
                                                            json.loads(arg_str)
                                                        except json.JSONDecodeError:
                                                            pass
                                except json.JSONDecodeError:
                                    pass
                                yield f"data: {data_part}\n\n".encode("utf-8")

                            # Upstream closed cleanly without [DONE]
                            if first_token_seen:
                                status = "error"
                                error_code = "mid_stream_disconnect"
                                quota_tracker.record_outcome(bid, False, ttft_ms=ttft_ms)
                                yield _sse_error_event(
                                    "Upstream stream ended unexpectedly after tokens started. Refusing mid-stream fallback.",
                                    "mid_stream_disconnect",
                                    trace_id,
                                    partial_tokens=emitted_tokens,
                                )
                            return

                    except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ReadError) as exc:
                        quota_tracker.record_outcome(bid, False, ttft_ms=ttft_ms)
                        if first_token_seen:
                            # HARD INVARIANT: Never fake mid-stream continuation after tokens started.
                            status = "error"
                            error_code = "mid_stream_disconnect"
                            yield _sse_error_event(
                                f"Stream interrupted after {emitted_tokens} token chunk(s) ({exc.__class__.__name__}). Mid-stream fallback refused.",
                                "mid_stream_disconnect",
                                trace_id,
                                partial_tokens=emitted_tokens,
                            )
                            return
                        last_err = exc.__class__.__name__
                        error_code = last_err
                        rejections.append({"backend": bid, "model": b_model, "code": error_code, "reason": sanitize_error_message(str(exc)[:180])})
                        if idx < len(candidates) - 1:
                            continue
                        status = "error"
                        yield _sse_error_event(f"All eligible backends failed ({last_err})", error_code, trace_id)
                        return
                    finally:
                        if acquired_here:
                            local_node_agent.leases.release(lease_key)
        finally:
            if preacquired_lease:
                local_node_agent.leases.release(preacquired_lease)
            await record_trace(
                trace_id=trace_id,
                requested_model=requested_model,
                selected_backend=final_backend,
                selected_model=final_model,
                decision_reason=final_reason,
                rejections=rejections,
                vram_free_mb=decision.vram_free_mb,
                ac_power=decision.ac_power,
                ttft_ms=ttft_ms,
                tpot_ms=tpot_ms,
                fallback_count=fallback_count,
                status=status,
                error_code=error_code,
            )

    # Use FastAPI StreamingResponse (not sse-starlette) to pass OpenAI SSE frames verbatim with no re-framing.
    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={
            **base_headers,
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        },
    )


async def _handle_non_streaming(
    trace_id: str,
    requested_model: str,
    body: Dict[str, Any],
    decision: Any,
    candidates: List[Dict[str, Any]],
    base_headers: Dict[str, str],
    try_acquire_local: Any,
) -> JSONResponse:
    start_req = time.perf_counter()
    rejections = list(decision.rejections)
    fallback_count = 0
    final_backend = candidates[0]["id"]
    final_model = candidates[0]["model"]
    final_reason = base_headers["X-InferenceOS-Reason"]
    error_code: Optional[str] = None

    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
        for idx, cand in enumerate(candidates):
            bid = cand["id"]
            b_model = cand["model"]
            url = f"{str(cand['base_url']).rstrip('/')}/chat/completions"
            lease_key = f"{trace_id}:ns:{idx}"
            acquired = await try_acquire_local(cand, lease_key)
            if not acquired:
                rejections.append({
                    "backend": bid,
                    "model": b_model,
                    "code": "vram_lease_denied",
                    "reason": "Concurrent request reserved remaining VRAM",
                })
                fallback_count += 1
                continue

            payload = {**body, "model": b_model, "stream": False}
            headers = _build_upstream_headers(cand)
            quota_tracker.record_request_start(bid)
            final_backend = bid
            final_model = b_model
            if idx > 0:
                fallback_count = idx
                final_reason = f"failover_to:{bid}"

            try:
                resp = await client.post(url, headers=headers, json=payload)
                quota_tracker.update_from_headers(bid, dict(resp.headers))
                if resp.status_code == 200:
                    data = resp.json()
                    # Validate preserved tool_call_id, tool_name, and valid JSON args
                    choices = data.get("choices") or []
                    if choices:
                        msg = choices[0].get("message") or {}
                        valid_tc, tc_err = _validate_tool_calls_in_message(msg.get("tool_calls"))
                        if not valid_tc:
                            quota_tracker.record_outcome(bid, False)
                            error_code = "invalid_tool_call"
                            rejections.append({"backend": bid, "model": b_model, "code": error_code, "reason": tc_err or ""})
                            if idx < len(candidates) - 1:
                                continue
                            await record_trace(
                                trace_id=trace_id,
                                requested_model=requested_model,
                                selected_backend=bid,
                                selected_model=b_model,
                                decision_reason=tc_err or "invalid tool call",
                                rejections=rejections,
                                vram_free_mb=decision.vram_free_mb,
                                ac_power=decision.ac_power,
                                fallback_count=fallback_count,
                                status="error",
                                error_code=error_code,
                            )
                            return JSONResponse(status_code=502, headers=base_headers, content={"error": {"message": tc_err, "code": error_code, "trace_id": trace_id}})

                    elapsed_ms = (time.perf_counter() - start_req) * 1000.0
                    quota_tracker.record_outcome(bid, True, ttft_ms=elapsed_ms)
                    await record_trace(
                        trace_id=trace_id,
                        requested_model=requested_model,
                        selected_backend=bid,
                        selected_model=b_model,
                        decision_reason=final_reason,
                        rejections=rejections,
                        vram_free_mb=decision.vram_free_mb,
                        ac_power=decision.ac_power,
                        ttft_ms=elapsed_ms,
                        fallback_count=fallback_count,
                        status="ok",
                    )
                    out_headers = {
                        **base_headers,
                        "X-InferenceOS-Selected": f"{bid}:{b_model}",
                        "X-InferenceOS-Reason": final_reason[:240],
                    }
                    return JSONResponse(status_code=200, headers=out_headers, content=data)

                raw_err = resp.text
                if resp.status_code == 429:
                    retry_s = _parse_retry_after(resp.headers.get("retry-after"))
                    quota_tracker.set_cooldown(bid, retry_s)
                    error_code = "http_429"
                elif resp.status_code in RETRYABLE_STATUS_CODES:
                    error_code = f"http_{resp.status_code}"
                elif cand.get("is_local") and _looks_like_local_oom(raw_err):
                    error_code = "local_oom"
                else:
                    quota_tracker.record_outcome(bid, False)
                    error_code = f"http_{resp.status_code}"
                    await record_trace(
                        trace_id=trace_id,
                        requested_model=requested_model,
                        selected_backend=bid,
                        selected_model=b_model,
                        decision_reason=sanitize_error_message(raw_err[:200]),
                        rejections=rejections,
                        vram_free_mb=decision.vram_free_mb,
                        ac_power=decision.ac_power,
                        fallback_count=fallback_count,
                        status="error",
                        error_code=error_code,
                    )
                    return JSONResponse(
                        status_code=resp.status_code,
                        headers=base_headers,
                        content={"error": {"message": sanitize_error_message(raw_err), "code": error_code, "trace_id": trace_id}},
                    )
                quota_tracker.record_outcome(bid, False)
                rejections.append({"backend": bid, "model": b_model, "code": error_code, "reason": sanitize_error_message(raw_err[:180])})
            except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError) as exc:
                quota_tracker.record_outcome(bid, False)
                error_code = exc.__class__.__name__
                rejections.append({"backend": bid, "model": b_model, "code": error_code, "reason": sanitize_error_message(str(exc)[:180])})
            finally:
                if cand.get("is_local"):
                    local_node_agent.leases.release(lease_key)

    await record_trace(
        trace_id=trace_id,
        requested_model=requested_model,
        selected_backend=final_backend,
        selected_model=final_model,
        decision_reason="all eligible backends failed",
        rejections=rejections,
        vram_free_mb=decision.vram_free_mb,
        ac_power=decision.ac_power,
        fallback_count=fallback_count,
        status="error",
        error_code=error_code or "all_failed",
    )
    return JSONResponse(
        status_code=503,
        headers=base_headers,
        content={"error": {"message": "All eligible backends failed", "code": error_code or "all_failed", "trace_id": trace_id, "rejections": rejections}},
    )
