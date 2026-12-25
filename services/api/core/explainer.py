"""Pure-Python, evidence-based deterministic trace explainer (sub-1ms, zero LLM calls).

Strictly separates observed facts from likely causes with calibrated confidence levels
(high | medium | low) and mutually exclusive stage timings that sum to request_total_ms.
"""
from typing import Any, Dict, List, Optional


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        return None if num != num else num  # reject NaN
    except (TypeError, ValueError):
        return None


def _to_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return None


def _to_bool(val: Any) -> Optional[bool]:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(int(val))
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("1", "true", "yes"):
            return True
        if low in ("0", "false", "no"):
            return False
    return None


def _round_ms(val: Optional[float]) -> Optional[float]:
    if val is None:
        return None
    return round(max(0.0, val), 1)


def _incomplete_diagnosis(reason: str = "incomplete_trace_data") -> Dict[str, Any]:
    return {
        "summary": "Partial diagnosis: trace record was missing required timing or routing metadata.",
        "observed_facts": [],
        "stages_ms": {
            "route_ms": 0.0,
            "queue_wait_ms": 0.0,
            "prefill_ms": 0.0,
            "decode_ms": 0.0,
            "request_total_ms": 0.0,
        },
        "cumulative_metrics": {
            "ttft_ms": None,
        },
        "bottlenecks": [
            {
                "cause": "Trace record is incomplete or malformed",
                "confidence": "low",
                "evidence": [reason],
                "recommendation": "Ensure the gateway writes complete stage timings on the current schema version.",
            }
        ],
    }


def _normalize_stages(trace: Dict[str, Any]) -> tuple[Dict[str, float], Optional[float], bool]:
    """Compute mutually exclusive stage timings summing cleanly to request_total_ms.

    Cumulative ttft_ms is kept separate and NEVER summed into stage totals.
    """
    route_raw = _to_float(trace.get("route_ms"))
    queue_raw = _to_float(trace.get("queue_wait_ms"))
    prefill_raw = _to_float(trace.get("prefill_ms"))
    decode_raw = _to_float(trace.get("decode_ms"))
    total_raw = _to_float(trace.get("request_total_ms"))
    ttft_raw = _to_float(trace.get("ttft_ms"))

    has_any_stage = any(v is not None for v in (route_raw, queue_raw, prefill_raw, decode_raw))

    route_ms = max(0.0, route_raw or 0.0)
    queue_ms = max(0.0, queue_raw or 0.0)
    prefill_ms = max(0.0, prefill_raw or 0.0)
    decode_ms = max(0.0, decode_raw or 0.0)

    if not has_any_stage and ttft_raw is not None:
        # Legacy trace row: derive prefill_ms from cumulative TTFT without double-counting.
        prefill_ms = max(0.0, ttft_raw)
        if total_raw is not None and total_raw > prefill_ms:
            decode_ms = max(0.0, total_raw - prefill_ms)

    stage_sum = round(route_ms + queue_ms + prefill_ms + decode_ms, 1)
    if total_raw is not None and total_raw > 0:
        # Preserve exact additive invariant: route + queue + prefill + decode == request_total_ms
        rounded_route = round(route_ms, 1)
        rounded_queue = round(queue_ms, 1)
        rounded_prefill = round(prefill_ms, 1)
        rounded_decode = round(decode_ms, 1)
        request_total_ms = round(rounded_route + rounded_queue + rounded_prefill + rounded_decode, 1)
        if request_total_ms == 0.0 and total_raw > 0:
            rounded_prefill = round(total_raw, 1)
            request_total_ms = rounded_prefill
    else:
        rounded_route = round(route_ms, 1)
        rounded_queue = round(queue_ms, 1)
        rounded_prefill = round(prefill_ms, 1)
        rounded_decode = round(decode_ms, 1)
        request_total_ms = stage_sum

    ttft_ms = _round_ms(ttft_raw)
    if ttft_ms is None and has_any_stage and (rounded_route + rounded_queue + rounded_prefill) > 0:
        ttft_ms = round(rounded_route + rounded_queue + rounded_prefill, 1)

    is_incomplete = not has_any_stage and total_raw is None and ttft_raw is None
    stages = {
        "route_ms": rounded_route,
        "queue_wait_ms": rounded_queue,
        "prefill_ms": rounded_prefill,
        "decode_ms": rounded_decode,
        "request_total_ms": request_total_ms,
    }
    return stages, ttft_ms, is_incomplete


def explain_trace(trace: Dict[str, Any]) -> Dict[str, Any]:
    """Produce a deterministic, evidence-based diagnosis for a single SQLite trace dict.

    Never raises on None/missing/malformed legacy rows; always returns a valid dict.
    """
    try:
        if not isinstance(trace, dict) or not trace:
            return _incomplete_diagnosis()

        stages, ttft_ms, timing_incomplete = _normalize_stages(trace)

        selected_backend = str(trace.get("selected_backend") or "").strip() or None
        fallback_backend = str(trace.get("fallback_backend") or "").strip() or None
        model_name = str(trace.get("model_name") or trace.get("selected_model") or "").strip() or None
        request_status = str(trace.get("request_status") or trace.get("status") or "").strip().lower() or None
        local_skipped_reason = str(trace.get("local_skipped_reason") or "").strip().upper() or None
        cache_status = str(trace.get("cache_status") or "unknown").strip().lower()

        vram_free_mb = _to_float(trace.get("vram_free_mb"))
        vram_required_mb = _to_float(trace.get("vram_required_mb"))
        on_battery = _to_bool(trace.get("on_battery"))
        if on_battery is None and trace.get("ac_power") is not None:
            ac_val = _to_bool(trace.get("ac_power"))
            if ac_val is not None:
                on_battery = not ac_val

        slots_busy = _to_int(trace.get("slots_busy"))
        slots_total = _to_int(trace.get("slots_total"))
        failover_attempts = _to_int(trace.get("failover_attempts"))
        if failover_attempts is None:
            failover_attempts = _to_int(trace.get("fallback_count")) or 0
        affinity_hit = _to_bool(trace.get("affinity_hit"))

        # Check for severely incomplete legacy trace row
        if timing_incomplete and not selected_backend:
            return _incomplete_diagnosis()

        observed_facts: List[str] = []
        if selected_backend:
            observed_facts.append(f"selected_backend={selected_backend}")
        if fallback_backend:
            observed_facts.append(f"fallback_backend={fallback_backend}")
        if model_name:
            observed_facts.append(f"model_name={model_name}")
        if request_status:
            observed_facts.append(f"request_status={request_status}")
        if local_skipped_reason:
            observed_facts.append(f"local_skipped_reason={local_skipped_reason}")
        if cache_status and cache_status != "unknown":
            observed_facts.append(f"cache_status={cache_status}")
        if ttft_ms is not None:
            observed_facts.append(f"ttft_ms={ttft_ms:g}")
        if vram_free_mb is not None:
            observed_facts.append(f"vram_free_mb={vram_free_mb:g}")
        if vram_required_mb is not None:
            observed_facts.append(f"vram_required_mb={vram_required_mb:g}")

        bottlenecks: List[Dict[str, Any]] = []

        # Rule 1: Slot Saturation (high)
        if (
            stages["queue_wait_ms"] >= 1000.0
            and slots_total is not None
            and slots_total > 0
            and slots_busy is not None
            and slots_busy >= slots_total
        ):
            bottlenecks.append({
                "cause": f"Slot saturation waited {stages['queue_wait_ms'] / 1000.0:.1f}s for an open local slot",
                "confidence": "high",
                "evidence": [
                    f"queue_wait_ms={stages['queue_wait_ms']:g}",
                    f"slots_busy={slots_busy}",
                    f"slots_total={slots_total}",
                ],
                "recommendation": "Increase llama-server --parallel or enable cloud spillover on slot saturation.",
            })

        # Rule 2: VRAM Guard Spillover (high) — requires explicit guard reason OR free < required evidence
        vram_short = (
            vram_free_mb is not None
            and vram_required_mb is not None
            and vram_free_mb < vram_required_mb
        )
        if local_skipped_reason == "VRAM_LOW" or vram_short:
            ev: List[str] = []
            if vram_free_mb is not None:
                ev.append(f"vram_free_mb={vram_free_mb:g}")
            if vram_required_mb is not None:
                ev.append(f"vram_required_mb={vram_required_mb:g}")
            if local_skipped_reason == "VRAM_LOW":
                ev.append("local_skipped_reason=VRAM_LOW")
            bottlenecks.append({
                "cause": "Local inference skipped due to insufficient free VRAM",
                "confidence": "high",
                "evidence": ev or ["local_skipped_reason=VRAM_LOW"],
                "recommendation": "Free GPU memory or select a smaller local quantization to keep requests local.",
            })

        # Rule 3: Battery Power Guard (high)
        if on_battery is True and local_skipped_reason == "ON_BATTERY":
            bottlenecks.append({
                "cause": "Local GPU inference paused by battery power guard",
                "confidence": "high",
                "evidence": ["on_battery=true", "local_skipped_reason=ON_BATTERY"],
                "recommendation": "Connect AC power or set require_ac_for_local: false to allow battery GPU inference.",
            })

        # Rule 4: Pre-Token Failover Overhead (high)
        if failover_attempts > 0:
            ev_fo = [f"failover_attempts={failover_attempts}"]
            if fallback_backend:
                ev_fo.append(f"fallback_backend={fallback_backend}")
            bottlenecks.append({
                "cause": "Pre-token failover added retry overhead before streaming began",
                "confidence": "high",
                "evidence": ev_fo,
                "recommendation": "Inspect upstream 429/503 cooldowns or reorder fallback priority to a healthier backend.",
            })

        # Rule 5: Possible Cold Prefill (medium) — cautious wording, never assert backend switch
        if (cache_status == "miss" or affinity_hit is False) and stages["prefill_ms"] >= 2000.0:
            ev_pf = [f"prefill_ms={stages['prefill_ms']:g}"]
            if cache_status == "miss":
                ev_pf.append("cache_status=miss")
            if affinity_hit is False:
                ev_pf.append("affinity_hit=false")
            bottlenecks.append({
                "cause": "Possible cold prefill or upstream queue delay",
                "confidence": "medium",
                "evidence": ev_pf,
                "recommendation": "Keep active agent sessions pinned to a warm backend to reduce repeated prompt prefill.",
            })

        # Rule 6: Elevated First-Token Latency (low) — only when no stronger signal fired
        has_strong_signal = any(b["confidence"] in ("high", "medium") for b in bottlenecks)
        if not has_strong_signal and ttft_ms is not None and ttft_ms >= 2500.0:
            bottlenecks.append({
                "cause": "Elevated first-token latency with no hardware or failover signal captured",
                "confidence": "low",
                "evidence": [f"ttft_ms={ttft_ms:g}"],
                "recommendation": "Compare p50/p95 TTFT across backends or probe the selected endpoint with inferenceos probe.",
            })

        # Compose concise factual summary (Rule 7 = healthy fast path when bottlenecks is empty)
        if timing_incomplete:
            summary = "Partial diagnosis: routing metadata present, but stage timings were not recorded."
            if not bottlenecks:
                bottlenecks.append({
                    "cause": "Timing breakdown unavailable for this trace",
                    "confidence": "low",
                    "evidence": ["incomplete_trace_data"],
                    "recommendation": "Upgrade older traces by sending requests through the current gateway.",
                })
        elif not bottlenecks:
            backend_label = selected_backend or "configured backend"
            summary = (
                f"Healthy fast path via {backend_label} "
                f"({stages['request_total_ms']:g}ms total; no hardware, slot, or failover bottlenecks detected)."
            )
        elif local_skipped_reason and selected_backend and not selected_backend.lower().startswith("local"):
            summary = f"Request completed via cloud fallback ({selected_backend}) after local guard check ({local_skipped_reason})."
        elif failover_attempts > 0:
            summary = f"Request completed after {failover_attempts} pre-token failover attempt(s)."
        else:
            summary = f"Request completed with {len(bottlenecks)} evidence-based latency finding(s)."

        return {
            "summary": summary,
            "observed_facts": observed_facts,
            "stages_ms": stages,
            "cumulative_metrics": {
                "ttft_ms": ttft_ms,
            },
            "bottlenecks": bottlenecks,
        }
    except Exception:
        return _incomplete_diagnosis()
