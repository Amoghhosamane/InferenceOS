"""OpenAI-compatible /v1/chat/completions gateway with mutually exclusive timing traces and auth."""
import hmac
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

_API_ROOT = Path(__file__).resolve().parents[2]
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from core.explainer import explain_trace
from app.services.db import (
    compute_analytics_summary,
    get_trace,
    list_traces,
    record_trace,
)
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

_REASON_NORMALIZATION = {
    "insufficient_vram": "VRAM_LOW",
    "on_battery": "ON_BATTERY",
    "local_slots_busy": "SLOTS_BUSY",
    "local_unhealthy": "LOCAL_UNHEALTHY",
    "local_disabled": "LOCAL_DISABLED",
    "telemetry_stale": "TELEMETRY_STALE",
    "vram_lease_denied": "VRAM_LOW",
}


def _configured_gateway_key() -> str:
    return (os.getenv("INFERENCEOS_API_KEY") or os.getenv("GATEWAY_API_KEY") or "").strip()


def verify_diagnostic_auth(request: Request) -> None:
    """Enforce constant-time Bearer/x-api-key auth on diagnostic routes when INFERENCEOS_API_KEY is set."""
    required_key = _configured_gateway_key()
    if not required_key:
        return
    auth_hdr = request.headers.get("authorization", "")
    token = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else request.headers.get("x-api-key", "").strip()
    if not hmac.compare_digest(token, required_key):
        raise HTTPException(status_code=401, detail="Invalid or missing gateway API key.")


def _extract_local_skipped_reason(rejections: List[Dict[str, Any]], is_local_selected: bool) -> Optional[str]:
    if is_local_selected:
        return None
    for rej in rejections:
        if not isinstance(rej, dict):
            continue
        code = str(rej.get("code") or "").lower()
        backend = str(rej.get("backend") or "").lower()
        if backend.startswith("local") or code in _REASON_NORMALIZATION:
            return _REASON_NORMALIZATION.get(code, code.upper() or None)
    return None


def _parse_slots(snapshot: Dict[str, Any]) -> Tuple[Optional[int], Optional[int]]:
    llama = snapshot.get("llama_server") or {}
    total = llama.get("slots_total")
    free = llama.get("slots_free")
    if total is None:
        return None, None
    total_i = int(total)
    busy_i = max(0, total_i - int(free)) if free is not None else None
    return busy_i, total_i


def _parse_retry_after(header_val: Optional[str]) -> float:
    if not header_val:
        return 5.0
    try:
        return max(1.0, float(header_val.strip()))
    except ValueError:
        return 5.0


def _validate_tool_calls_in_message(tool_calls: Any) -> Tuple[bool, Optional[str]]:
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


def _build_policy_dict(cfg: InferenceOSConfig) -> Dict[str, Any]:
    backend_dicts: List[Dict[str, Any]] = []
    for b in cfg.backends:
        env_name = b.api_key_env
        configured = True if not env_name else bool(os.getenv(env_name, "").strip())
        backend_dicts.append({**b.model_dump(), "configured": configured})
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


@openai_v1_router.get("/telemetry/live", dependencies=[Depends(verify_diagnostic_auth)])
@openai_v1_router.get("/api/v1/telemetry/live", dependencies=[Depends(verify_diagnostic_auth)])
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


@openai_v1_router.get("/analytics/summary", dependencies=[Depends(verify_diagnostic_auth)])
@openai_v1_router.get("/api/v1/analytics/summary", dependencies=[Depends(verify_diagnostic_auth)])
async def get_analytics_summary(hours: int = Query(default=24, ge=1, le=720)):
    return await compute_analytics_summary(hours=hours)


@openai_v1_router.get("/v1/models")
async def openai_list_models():
    cfg = load_yaml_config()
    now = int(time.time())
    data = []
    if cfg.local.enabled:
        data.append({"id": cfg.local.model, "object": "model", "created": now, "owned_by": "local"})
    data.append({"id": "auto", "object": "model", "created": now, "owned_by": "inferenceos"})
    for b in cfg.backends:
        data.append({"id": f"{b.provider}/{b.model}" if b.provider else b.model, "object": "model", "created": now, "owned_by": b.provider})
    return {"object": "list", "data": data}


@openai_v1_router.get("/v1/traces", dependencies=[Depends(verify_diagnostic_auth)])
@openai_v1_router.get("/api/v1/traces", dependencies=[Depends(verify_diagnostic_auth)])
async def get_traces(limit: int = Query(default=50, ge=1, le=500)):
    rows = await list_traces(limit=limit)
    return {"traces": rows, "count": len(rows)}


@openai_v1_router.get("/v1/traces/{trace_id}/explain", dependencies=[Depends(verify_diagnostic_auth)])
@openai_v1_router.get("/api/v1/traces/{trace_id}/explain", dependencies=[Depends(verify_diagnostic_auth)])
async def explain_trace_endpoint(trace_id: str):
    row = await get_trace(trace_id)
    if not row:
        raise HTTPException(status_code=404, detail=f"Trace '{trace_id}' not found.")
    diagnosis = explain_trace(row)
    return {
        "trace_id": row["trace_id"],
        "selected_backend": row["selected_backend"],
        "fallback_backend": row.get("fallback_backend"),
        "model_name": row.get("model_name") or row["selected_model"],
        "request_status": row.get("request_status") or row["status"],
        "cache_status": row.get("cache_status") or "unknown",
        "prompt_tokens": row.get("prompt_tokens"),
        "completion_tokens": row.get("completion_tokens"),
        **diagnosis,
    }


@openai_v1_router.get("/api/v1/hardware", dependencies=[Depends(verify_diagnostic_auth)])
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
            "reason": sanitize_error_message(decision.reason),
            "rejections": decision.rejections,
        },
        "quotas": policy["quotas"],
    }


@openai_v1_router.post("/v1/chat/completions")
async def chat_completions(request: Request):
    """OpenAI-compatible ingress with mutually exclusive stage timings, honest failover, and SQLite WAL traces."""
    req_entry_perf = time.perf_counter()
    verify_diagnostic_auth(request)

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

    cfg = load_yaml_config()
    policy = _build_policy_dict(cfg)
    snapshot = local_node_agent.get_snapshot()
    slots_busy, slots_total = _parse_slots(snapshot)
    vram_required_mb = compute_required_vram_mb(cfg.local.model_dump())

    decision = evaluate_route(
        {
            "requested_model": requested_model,
            "has_tools": has_tools,
            "requires_parallel_tools": requires_parallel_tools,
            "stream": stream,
        },
        snapshot,
        policy,
    )
    route_end_perf = time.perf_counter()
    route_ms = round(max(0.0, (route_end_perf - req_entry_perf) * 1000.0), 2)

    vram_header = "" if decision.vram_free_mb is None else f"{decision.vram_free_mb:.0f}"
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
            model_name=requested_model,
            decision_reason=safe_reason,
            rejections=decision.rejections,
            request_status="blocked",
            local_skipped_reason=_extract_local_skipped_reason(decision.rejections, False),
            route_ms=route_ms,
            queue_wait_ms=0.0,
            prefill_ms=0.0,
            decode_ms=0.0,
            request_total_ms=route_ms,
            vram_free_mb=decision.vram_free_mb,
            vram_required_mb=vram_required_mb,
            ac_power=decision.ac_power,
            slots_busy=slots_busy,
            slots_total=slots_total,
            failover_attempts=0,
            fallback_count=0,
            status="error",
            error_code="no_eligible_backend",
        )
        return JSONResponse(
            status_code=503,
            headers=base_headers,
            content={
                "error": {
                    "message": safe_reason,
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
            route_ms=route_ms,
            route_end_perf=route_end_perf,
            vram_required_mb=vram_required_mb,
            slots_busy=slots_busy,
            slots_total=slots_total,
        )

    primary_cand = candidates[0]
    first_lease_key = f"{trace_id}:0"
    if primary_cand.get("is_local") and not await _try_acquire_local_lease(primary_cand, first_lease_key):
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
                model_name=requested_model,
                decision_reason="vram_lease_denied with no fallback available",
                rejections=rejections,
                request_status="error",
                local_skipped_reason="VRAM_LOW",
                route_ms=route_ms,
                queue_wait_ms=0.0,
                prefill_ms=0.0,
                decode_ms=0.0,
                request_total_ms=route_ms,
                vram_free_mb=decision.vram_free_mb,
                vram_required_mb=vram_required_mb,
                ac_power=decision.ac_power,
                slots_busy=slots_busy,
                slots_total=slots_total,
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
        final_backend = candidates[0]["id"]
        final_model = candidates[0]["model"]
        final_is_local = bool(candidates[0].get("is_local", False))
        fallback_backend: Optional[str] = None
        final_reason = base_headers["X-InferenceOS-Reason"]
        fallback_count = 0
        prompt_tokens: Optional[int] = None
        completion_tokens: Optional[int] = None
        dispatch_perf: Optional[float] = None
        first_token_perf: Optional[float] = None
        emitted_tokens = 0
        status = "ok"
        request_status = "success"
        error_code: Optional[str] = None
        last_err = ""
        first_token_seen = False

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
                            rejections.append({"backend": bid, "model": b_model, "code": "vram_lease_denied", "reason": "Concurrent request reserved remaining VRAM"})
                            fallback_count += 1
                            continue

                    payload = {**body, "model": b_model, "stream": True}
                    headers = _build_upstream_headers(cand)
                    quota_tracker.record_request_start(bid)
                    final_backend = bid
                    final_model = b_model
                    final_is_local = bool(cand.get("is_local", False))
                    if idx > 0:
                        fallback_count = idx
                        fallback_backend = bid
                        final_reason = sanitize_error_message(f"pre_first_token_failover:{last_err[:80]} -> {bid}")

                    dispatch_perf = time.perf_counter()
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
                                    request_status = "error"
                                    error_code = f"http_{resp.status_code}"
                                    yield _sse_error_event(raw_err or f"Upstream HTTP {resp.status_code}", error_code, trace_id)
                                    return

                                quota_tracker.record_outcome(bid, False)
                                rejections.append({"backend": bid, "model": b_model, "code": error_code, "reason": sanitize_error_message(raw_err[:200] or last_err)})
                                if idx < len(candidates) - 1:
                                    continue
                                status = "error"
                                request_status = "error"
                                yield _sse_error_event(f"All eligible backends failed ({last_err})", error_code or "all_failed", trace_id)
                                return

                            async for line in resp.aiter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                data_part = line[5:].strip()
                                if data_part == "[DONE]":
                                    yield b"data: [DONE]\n\n"
                                    tpot_est = None
                                    if first_token_perf is not None and emitted_tokens > 1:
                                        tpot_est = ((time.perf_counter() - first_token_perf) * 1000.0) / (emitted_tokens - 1)
                                    ttft_est = ((first_token_perf - req_entry_perf) * 1000.0) if first_token_perf is not None else None
                                    quota_tracker.record_outcome(bid, True, ttft_ms=ttft_est, tpot_ms=tpot_est)
                                    return
                                try:
                                    parsed = json.loads(data_part)
                                    usage = parsed.get("usage")
                                    if isinstance(usage, dict):
                                        if usage.get("prompt_tokens") is not None:
                                            prompt_tokens = int(usage["prompt_tokens"])
                                        if usage.get("completion_tokens") is not None:
                                            completion_tokens = int(usage["completion_tokens"])
                                    choices = parsed.get("choices") or []
                                    if choices:
                                        delta = choices[0].get("delta") or {}
                                        if delta.get("content") or delta.get("tool_calls"):
                                            if not first_token_seen:
                                                first_token_seen = True
                                                first_token_perf = time.perf_counter()
                                            emitted_tokens += 1
                                except json.JSONDecodeError:
                                    pass
                                yield f"data: {data_part}\n\n".encode("utf-8")

                            if first_token_seen:
                                status = "error"
                                request_status = "mid_stream_disconnect"
                                error_code = "mid_stream_disconnect"
                                quota_tracker.record_outcome(bid, False)
                                yield _sse_error_event(
                                    "Upstream stream ended unexpectedly after tokens started. Refusing mid-stream fallback.",
                                    "mid_stream_disconnect",
                                    trace_id,
                                    partial_tokens=emitted_tokens,
                                )
                            return

                    except (httpx.ConnectError, httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ReadError) as exc:
                        quota_tracker.record_outcome(bid, False)
                        if first_token_seen:
                            status = "error"
                            request_status = "mid_stream_disconnect"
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
                        request_status = "error"
                        yield _sse_error_event(f"All eligible backends failed ({last_err})", error_code, trace_id)
                        return
                    finally:
                        if acquired_here:
                            local_node_agent.leases.release(lease_key)
        finally:
            if preacquired_lease:
                local_node_agent.leases.release(preacquired_lease)
            end_perf = time.perf_counter()
            if dispatch_perf is not None:
                queue_wait_ms = round(max(0.0, (dispatch_perf - route_end_perf) * 1000.0), 2)
                if first_token_perf is not None:
                    prefill_ms = round(max(0.0, (first_token_perf - dispatch_perf) * 1000.0), 2)
                    decode_ms = round(max(0.0, (end_perf - first_token_perf) * 1000.0), 2) if emitted_tokens > 1 else 0.0
                    ttft_ms = round(max(0.0, (first_token_perf - req_entry_perf) * 1000.0), 2)
                else:
                    prefill_ms = round(max(0.0, (end_perf - dispatch_perf) * 1000.0), 2)
                    decode_ms = 0.0
                    ttft_ms = None
            else:
                queue_wait_ms = round(max(0.0, (end_perf - route_end_perf) * 1000.0), 2)
                prefill_ms = 0.0
                decode_ms = 0.0
                ttft_ms = None
            request_total_ms = round(route_ms + queue_wait_ms + prefill_ms + decode_ms, 2)
            tpot_ms = (decode_ms / (emitted_tokens - 1)) if (emitted_tokens > 1 and decode_ms > 0) else None

            await record_trace(
                trace_id=trace_id,
                requested_model=requested_model,
                selected_backend=final_backend,
                fallback_backend=fallback_backend,
                selected_model=final_model,
                model_name=final_model,
                decision_reason=sanitize_error_message(final_reason),
                rejections=rejections,
                request_status=request_status,
                local_skipped_reason=_extract_local_skipped_reason(rejections, final_is_local),
                cache_status="unknown",
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens if completion_tokens is not None else (emitted_tokens or None),
                route_ms=route_ms,
                queue_wait_ms=queue_wait_ms,
                prefill_ms=prefill_ms,
                decode_ms=decode_ms,
                request_total_ms=request_total_ms,
                ttft_ms=ttft_ms,
                tpot_ms=tpot_ms,
                vram_free_mb=decision.vram_free_mb,
                vram_required_mb=vram_required_mb,
                ac_power=decision.ac_power,
                slots_busy=slots_busy,
                slots_total=slots_total,
                failover_attempts=fallback_count,
                fallback_count=fallback_count,
                status=status,
                error_code=error_code,
            )

    # Use FastAPI StreamingResponse (not sse-starlette) to pass OpenAI SSE frames verbatim with no re-framing.
    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={**base_headers, "Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


async def _handle_non_streaming(
    trace_id: str,
    requested_model: str,
    body: Dict[str, Any],
    decision: Any,
    candidates: List[Dict[str, Any]],
    base_headers: Dict[str, str],
    try_acquire_local: Any,
    route_ms: float,
    route_end_perf: float,
    vram_required_mb: float,
    slots_busy: Optional[int],
    slots_total: Optional[int],
) -> JSONResponse:
    rejections = list(decision.rejections)
    fallback_count = 0
    fallback_backend: Optional[str] = None
    final_backend = candidates[0]["id"]
    final_model = candidates[0]["model"]
    final_is_local = bool(candidates[0].get("is_local", False))
    final_reason = base_headers["X-InferenceOS-Reason"]
    error_code: Optional[str] = None
    dispatch_perf = route_end_perf

    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0)) as client:
        for idx, cand in enumerate(candidates):
            bid = cand["id"]
            b_model = cand["model"]
            url = f"{str(cand['base_url']).rstrip('/')}/chat/completions"
            lease_key = f"{trace_id}:ns:{idx}"
            acquired = await try_acquire_local(cand, lease_key)
            if not acquired:
                rejections.append({"backend": bid, "model": b_model, "code": "vram_lease_denied", "reason": "Concurrent request reserved remaining VRAM"})
                fallback_count += 1
                continue

            payload = {**body, "model": b_model, "stream": False}
            headers = _build_upstream_headers(cand)
            quota_tracker.record_request_start(bid)
            final_backend = bid
            final_model = b_model
            final_is_local = bool(cand.get("is_local", False))
            if idx > 0:
                fallback_count = idx
                fallback_backend = bid
                final_reason = f"failover_to:{bid}"

            dispatch_perf = time.perf_counter()
            try:
                resp = await client.post(url, headers=headers, json=payload)
                quota_tracker.update_from_headers(bid, dict(resp.headers))
                if resp.status_code == 200:
                    data = resp.json()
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
                            end_perf = time.perf_counter()
                            q_ms = round(max(0.0, (dispatch_perf - route_end_perf) * 1000.0), 2)
                            p_ms = round(max(0.0, (end_perf - dispatch_perf) * 1000.0), 2)
                            tot_ms = round(route_ms + q_ms + p_ms, 2)
                            await record_trace(
                                trace_id=trace_id,
                                requested_model=requested_model,
                                selected_backend=bid,
                                fallback_backend=fallback_backend,
                                selected_model=b_model,
                                model_name=b_model,
                                decision_reason=sanitize_error_message(tc_err or "invalid tool call"),
                                rejections=rejections,
                                request_status="error",
                                local_skipped_reason=_extract_local_skipped_reason(rejections, final_is_local),
                                route_ms=route_ms,
                                queue_wait_ms=q_ms,
                                prefill_ms=p_ms,
                                decode_ms=0.0,
                                request_total_ms=tot_ms,
                                vram_free_mb=decision.vram_free_mb,
                                vram_required_mb=vram_required_mb,
                                ac_power=decision.ac_power,
                                slots_busy=slots_busy,
                                slots_total=slots_total,
                                failover_attempts=fallback_count,
                                fallback_count=fallback_count,
                                status="error",
                                error_code=error_code,
                            )
                            return JSONResponse(status_code=502, headers=base_headers, content={"error": {"message": tc_err, "code": error_code, "trace_id": trace_id}})

                    end_perf = time.perf_counter()
                    q_ms = round(max(0.0, (dispatch_perf - route_end_perf) * 1000.0), 2)
                    p_ms = round(max(0.0, (end_perf - dispatch_perf) * 1000.0), 2)
                    tot_ms = round(route_ms + q_ms + p_ms, 2)
                    usage = data.get("usage") or {}
                    quota_tracker.record_outcome(bid, True, ttft_ms=tot_ms)
                    await record_trace(
                        trace_id=trace_id,
                        requested_model=requested_model,
                        selected_backend=bid,
                        fallback_backend=fallback_backend,
                        selected_model=b_model,
                        model_name=b_model,
                        decision_reason=sanitize_error_message(final_reason),
                        rejections=rejections,
                        request_status="success",
                        local_skipped_reason=_extract_local_skipped_reason(rejections, final_is_local),
                        prompt_tokens=usage.get("prompt_tokens"),
                        completion_tokens=usage.get("completion_tokens"),
                        route_ms=route_ms,
                        queue_wait_ms=q_ms,
                        prefill_ms=p_ms,
                        decode_ms=0.0,
                        request_total_ms=tot_ms,
                        ttft_ms=tot_ms,
                        vram_free_mb=decision.vram_free_mb,
                        vram_required_mb=vram_required_mb,
                        ac_power=decision.ac_power,
                        slots_busy=slots_busy,
                        slots_total=slots_total,
                        failover_attempts=fallback_count,
                        fallback_count=fallback_count,
                        status="ok",
                    )
                    out_headers = {**base_headers, "X-InferenceOS-Selected": f"{bid}:{b_model}", "X-InferenceOS-Reason": sanitize_error_message(final_reason)[:240]}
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
                    end_perf = time.perf_counter()
                    q_ms = round(max(0.0, (dispatch_perf - route_end_perf) * 1000.0), 2)
                    p_ms = round(max(0.0, (end_perf - dispatch_perf) * 1000.0), 2)
                    tot_ms = round(route_ms + q_ms + p_ms, 2)
                    await record_trace(
                        trace_id=trace_id,
                        requested_model=requested_model,
                        selected_backend=bid,
                        fallback_backend=fallback_backend,
                        selected_model=b_model,
                        model_name=b_model,
                        decision_reason=sanitize_error_message(raw_err[:200]),
                        rejections=rejections,
                        request_status="error",
                        local_skipped_reason=_extract_local_skipped_reason(rejections, final_is_local),
                        route_ms=route_ms,
                        queue_wait_ms=q_ms,
                        prefill_ms=p_ms,
                        decode_ms=0.0,
                        request_total_ms=tot_ms,
                        vram_free_mb=decision.vram_free_mb,
                        vram_required_mb=vram_required_mb,
                        ac_power=decision.ac_power,
                        slots_busy=slots_busy,
                        slots_total=slots_total,
                        failover_attempts=fallback_count,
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

    end_perf = time.perf_counter()
    q_ms = round(max(0.0, (dispatch_perf - route_end_perf) * 1000.0), 2)
    p_ms = round(max(0.0, (end_perf - dispatch_perf) * 1000.0), 2)
    tot_ms = round(route_ms + q_ms + p_ms, 2)
    await record_trace(
        trace_id=trace_id,
        requested_model=requested_model,
        selected_backend=final_backend,
        fallback_backend=fallback_backend,
        selected_model=final_model,
        model_name=final_model,
        decision_reason="all eligible backends failed",
        rejections=rejections,
        request_status="error",
        local_skipped_reason=_extract_local_skipped_reason(rejections, final_is_local),
        route_ms=route_ms,
        queue_wait_ms=q_ms,
        prefill_ms=p_ms,
        decode_ms=0.0,
        request_total_ms=tot_ms,
        vram_free_mb=decision.vram_free_mb,
        vram_required_mb=vram_required_mb,
        ac_power=decision.ac_power,
        slots_busy=slots_busy,
        slots_total=slots_total,
        failover_attempts=fallback_count,
        fallback_count=fallback_count,
        status="error",
        error_code=error_code or "all_failed",
    )
    return JSONResponse(
        status_code=503,
        headers=base_headers,
        content={"error": {"message": "All eligible backends failed", "code": error_code or "all_failed", "trace_id": trace_id, "rejections": rejections}},
    )
