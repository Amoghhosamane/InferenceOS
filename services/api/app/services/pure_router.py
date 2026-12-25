"""Pure, side-effect-free routing decision engine for InferenceOS v0.1.0.

Hard boundary rule: NEVER import FastAPI, SQLite, NVML, psutil, or HTTP clients here.
"""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class RejectionRecord:
    backend: str
    model: str
    code: str
    reason: str

    def to_dict(self) -> Dict[str, str]:
        return {
            "backend": self.backend,
            "model": self.model,
            "code": self.code,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class RouteDecision:
    selected_backend: str
    selected_model: str
    reason: str
    rejections: List[Dict[str, str]] = field(default_factory=list)
    fallback_chain: List[Dict[str, Any]] = field(default_factory=list)
    vram_free_mb: Optional[float] = None
    ac_power: Optional[bool] = None
    required_vram_mb: float = 0.0
    reservation_mb: float = 0.0
    is_local: bool = False


def compute_required_vram_mb(local_cfg: Dict[str, Any]) -> float:
    # Sum weights + KV cache + runtime + safety margin so concurrent spikes do not trigger silent OOMs.
    weights = float(local_cfg.get("weights_mb", 0.0) or 0.0)
    kv_cache = float(local_cfg.get("kv_cache_mb", 0.0) or 0.0)
    runtime = float(local_cfg.get("runtime_mb", 0.0) or 0.0)
    safety = float(local_cfg.get("safety_mb", 0.0) or 0.0)
    return weights + kv_cache + runtime + safety


def _is_free_eligible(backend: Dict[str, Any], free_only: bool) -> Tuple[bool, str]:
    if not free_only:
        return True, ""
    pricing_status = str(backend.get("pricing_status", "unknown")).lower()
    free_tier = bool(backend.get("free_tier", False))
    provider = str(backend.get("provider", "")).lower()
    model = str(backend.get("model", ""))

    # OpenRouter mixes paid and free models on one host, so require explicit :free suffix when free_only is on.
    if provider == "openrouter":
        if not (model.endswith(":free") or model == "openrouter/free"):
            return False, "openrouter_non_free_model"

    if pricing_status in ("paid", "unknown") or not free_tier:
        return False, f"free_only_blocked:{pricing_status}"

    if pricing_status not in ("verified_free", "promotional_trial"):
        return False, f"free_only_blocked:{pricing_status}"

    return True, ""


def _score_cloud_candidate(
    backend: Dict[str, Any],
    priors: Dict[str, Dict[str, Any]],
) -> Tuple[int, float, float, int]:
    """Lower tuple wins: (cooldown_flag, error_rate, ttft_prior, priority)."""
    bid = str(backend.get("id") or backend.get("provider") or "")
    stat = priors.get(bid) or priors.get(str(backend.get("provider", ""))) or {}
    error_rate = float(stat.get("error_rate", 0.0) or 0.0)
    avg_ttft = stat.get("avg_ttft_ms")
    ttft_val = float(avg_ttft) if avg_ttft is not None else 400.0
    priority = int(backend.get("priority", 50) or 50)
    return (0, error_rate, ttft_val, priority)


def _check_local_candidate(
    request_meta: Dict[str, Any],
    hardware_snapshot: Dict[str, Any],
    policy: Dict[str, Any],
) -> Tuple[bool, Optional[RejectionRecord], float]:
    local_cfg = policy.get("local") or {}
    local_model = str(local_cfg.get("model", "local/llama"))
    local_name = str(local_cfg.get("name", "local-llama"))
    required_mb = compute_required_vram_mb(local_cfg)

    if not local_cfg.get("enabled", True):
        return False, RejectionRecord(local_name, local_model, "local_disabled", "Local node disabled in policy"), required_mb

    if hardware_snapshot.get("stale", False):
        return False, RejectionRecord(local_name, local_model, "telemetry_stale", "Local node telemetry snapshot is stale"), required_mb

    llama = hardware_snapshot.get("llama_server") or {}
    if not llama.get("healthy", False):
        detail = str(llama.get("error") or "llama-server /health not ready")
        return False, RejectionRecord(local_name, local_model, "local_unhealthy", detail), required_mb

    # Check free slots explicitly: free VRAM alone cannot detect an already-busy llama-server slot.
    slots_free = llama.get("slots_free")
    slots_total = llama.get("slots_total")
    if slots_free is not None and int(slots_free) <= 0:
        return (
            False,
            RejectionRecord(
                local_name,
                local_model,
                "local_slots_busy",
                f"All local slots busy ({slots_total or '?'} total, 0 free)",
            ),
            required_mb,
        )

    # Pause local GPU inference on battery to prevent rapid drain and thermal throttling on laptops.
    require_ac = bool(policy.get("require_ac_for_local", local_cfg.get("require_ac_power", True)))
    ac_power = hardware_snapshot.get("ac_power")
    if require_ac and ac_power is False:
        return (
            False,
            RejectionRecord(local_name, local_model, "on_battery", "AC power required for local GPU inference"),
            required_mb,
        )

    # Tool-calling capability guard
    wants_parallel = bool(request_meta.get("requires_parallel_tools", False))
    wants_tools = bool(request_meta.get("has_tools", False))
    if wants_parallel and not local_cfg.get("supports_parallel_tools", False):
        return (
            False,
            RejectionRecord(local_name, local_model, "no_parallel_tools", "Local backend does not support parallel tool calls"),
            required_mb,
        )
    if wants_tools and not local_cfg.get("supports_tools", True):
        return (
            False,
            RejectionRecord(local_name, local_model, "no_tool_support", "Local backend does not support tool calls"),
            required_mb,
        )

    # Subtract active in-flight leases from free VRAM so parallel requests cannot double-book the GPU.
    gpu = hardware_snapshot.get("gpu") or {}
    vram_free_raw = gpu.get("vram_free_mb")
    reserved_mb = float(hardware_snapshot.get("reserved_vram_mb", 0.0) or 0.0)

    if vram_free_raw is not None:
        vram_free_mb = float(vram_free_raw)
        available_mb = max(0.0, vram_free_mb - reserved_mb)
        if required_mb > available_mb:
            return (
                False,
                RejectionRecord(
                    local_name,
                    local_model,
                    "insufficient_vram",
                    (
                        f"Need {required_mb:.0f}MB "
                        f"(weights+kv+runtime+safety) but only {available_mb:.0f}MB available "
                        f"(free={vram_free_mb:.0f}MB, reserved={reserved_mb:.0f}MB)"
                    ),
                ),
                required_mb,
            )
    else:
        # CPU-only or missing NVML: allow only if policy explicitly allows CPU fallback
        if not local_cfg.get("allow_without_gpu_telemetry", False):
            return (
                False,
                RejectionRecord(
                    local_name,
                    local_model,
                    "gpu_telemetry_unavailable",
                    "GPU VRAM telemetry unavailable and allow_without_gpu_telemetry is false",
                ),
                required_mb,
            )

    return True, None, required_mb


def evaluate_route(
    request_meta: Dict[str, Any],
    hardware_snapshot: Dict[str, Any],
    policy: Dict[str, Any],
) -> RouteDecision:
    """Evaluate the optimal eligible backend deterministically with zero side effects.

    Parameters
    ----------
    request_meta: dict
        Keys: requested_model, has_tools, requires_parallel_tools, stream,
              exclude_backends (optional list[str])
    hardware_snapshot: dict
        Keys: gpu {vram_free_mb, vram_total_mb, temperature_c, utilization_pct},
              ac_power (bool | None), reserved_vram_mb (float),
              llama_server {healthy, slots_total, slots_free, models, error},
              stale (bool)
    policy: dict
        Keys: free_only (bool), require_ac_for_local (bool),
              prefer_local_when_available (bool), local (dict),
              backends (list[dict]), quotas (dict[str, dict]), priors (dict[str, dict])
    """
    requested_model = str(request_meta.get("requested_model", "auto") or "auto")
    exclude_set = set(request_meta.get("exclude_backends") or [])
    free_only = bool(policy.get("free_only", True))
    prefer_local = bool(policy.get("prefer_local_when_available", True))
    wants_tools = bool(request_meta.get("has_tools", False))
    wants_parallel = bool(request_meta.get("requires_parallel_tools", False))

    gpu = hardware_snapshot.get("gpu") or {}
    vram_free_mb = float(gpu["vram_free_mb"]) if gpu.get("vram_free_mb") is not None else None
    ac_power = hardware_snapshot.get("ac_power")

    quotas = policy.get("quotas") or {}
    priors = policy.get("priors") or {}
    local_cfg = policy.get("local") or {}
    local_name = str(local_cfg.get("name", "local-llama"))
    local_model = str(local_cfg.get("model", "local/llama"))

    rejections: List[Dict[str, str]] = []
    eligible_chain: List[Dict[str, Any]] = []
    required_vram_mb = compute_required_vram_mb(local_cfg)

    # Check if caller explicitly requested local or auto
    explicit_local = requested_model in (local_model, local_name, "local") or requested_model.startswith("local/")
    allow_local = (requested_model == "auto" and prefer_local) or explicit_local

    local_candidate: Optional[Dict[str, Any]] = None
    if local_name not in exclude_set and (allow_local or requested_model == "auto"):
        ok, rej, required_vram_mb = _check_local_candidate(request_meta, hardware_snapshot, policy)
        if ok:
            local_candidate = {
                "id": local_name,
                "provider": "local",
                "base_url": local_cfg.get("base_url", "http://127.0.0.1:9931/v1"),
                "model": requested_model if explicit_local and requested_model != "local" else local_model,
                "api_key_env": local_cfg.get("api_key_env"),
                "is_local": True,
                "reservation_mb": required_vram_mb if vram_free_mb is not None else 0.0,
                "reason": (
                    f"local healthy, VRAM fits ({required_vram_mb:.0f}MB <= "
                    f"{(vram_free_mb or 0.0) - float(hardware_snapshot.get('reserved_vram_mb', 0.0) or 0.0):.0f}MB avail)"
                    if vram_free_mb is not None
                    else "local healthy (CPU/telemetry-optional mode)"
                ),
            }
        elif rej is not None:
            rejections.append(rej.to_dict())

    # Evaluate configured cloud/optional backends
    cloud_candidates: List[Tuple[Tuple[int, float, float, int], Dict[str, Any]]] = []
    for backend in policy.get("backends") or []:
        bid = str(backend.get("id") or backend.get("provider") or "unknown")
        b_model = str(backend.get("model", ""))
        b_provider = str(backend.get("provider", ""))

        if bid in exclude_set:
            rejections.append(RejectionRecord(bid, b_model, "excluded", "Already attempted or excluded").to_dict())
            continue

        # Explicit model filter (when not "auto")
        if requested_model != "auto" and not explicit_local:
            full_id = f"{b_provider}/{b_model}" if b_provider and not b_model.startswith(f"{b_provider}/") else b_model
            if requested_model not in (bid, b_model, full_id):
                continue

        # Free-only billing guard
        free_ok, free_code = _is_free_eligible(backend, free_only)
        if not free_ok:
            rejections.append(RejectionRecord(bid, b_model, free_code, f"Blocked by free_only policy ({free_code})").to_dict())
            continue

        # Key/configuration guard
        if backend.get("configured", True) is False:
            rejections.append(RejectionRecord(bid, b_model, "missing_credentials", f"Env var {backend.get('api_key_env') or 'key'} not set").to_dict())
            continue

        # Rolling quota & cooldown guard
        q = quotas.get(bid) or quotas.get(b_provider) or {}
        if q.get("in_cooldown", False):
            rejections.append(RejectionRecord(bid, b_model, "rate_limit_cooldown", f"Provider cooling down ({q.get('cooldown_remaining_s', 0)}s left)").to_dict())
            continue
        if q.get("exhausted", False):
            rejections.append(RejectionRecord(bid, b_model, "quota_exhausted", str(q.get("reason") or "Rolling quota cap reached")).to_dict())
            continue

        # Capability guards
        if wants_parallel and not backend.get("supports_parallel_tools", False):
            rejections.append(RejectionRecord(bid, b_model, "no_parallel_tools", "Backend does not support parallel tool calls").to_dict())
            continue
        if wants_tools and not backend.get("supports_tools", True):
            rejections.append(RejectionRecord(bid, b_model, "no_tool_support", "Backend does not support tool calls").to_dict())
            continue

        entry = {
            "id": bid,
            "provider": b_provider,
            "base_url": backend.get("base_url", ""),
            "model": b_model,
            "api_key_env": backend.get("api_key_env"),
            "is_local": False,
            "reservation_mb": 0.0,
            "reason": f"eligible cloud ({b_provider}, free_only={'on' if free_only else 'off'})",
        }
        cloud_candidates.append((_score_cloud_candidate(backend, priors), entry))

    cloud_candidates.sort(key=lambda pair: pair[0])
    ordered_cloud = [c for _, c in cloud_candidates]

    if local_candidate and (prefer_local or explicit_local):
        eligible_chain.append(local_candidate)
        eligible_chain.extend(ordered_cloud)
    else:
        eligible_chain.extend(ordered_cloud)
        if local_candidate:
            eligible_chain.append(local_candidate)

    if not eligible_chain:
        return RouteDecision(
            selected_backend="none",
            selected_model=requested_model,
            reason="no eligible backend matched hardware, quota, capability, and free_only constraints",
            rejections=rejections,
            fallback_chain=[],
            vram_free_mb=vram_free_mb,
            ac_power=ac_power,
            required_vram_mb=required_vram_mb,
            reservation_mb=0.0,
            is_local=False,
        )

    winner = eligible_chain[0]
    fallbacks = eligible_chain[1:]
    reason = str(winner.get("reason", "selected"))
    if rejections and not winner.get("is_local"):
        # Surface the primary reason we skipped local or higher-priority backends
        reason = f"{reason}; skipped={rejections[0]['backend']}:{rejections[0]['code']}"

    return RouteDecision(
        selected_backend=winner["id"],
        selected_model=winner["model"],
        reason=reason,
        rejections=rejections,
        fallback_chain=fallbacks,
        vram_free_mb=vram_free_mb,
        ac_power=ac_power,
        required_vram_mb=required_vram_mb,
        reservation_mb=float(winner.get("reservation_mb", 0.0) or 0.0),
        is_local=bool(winner.get("is_local", False)),
    )
