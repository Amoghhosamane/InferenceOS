"""Rolling quota tracking, Retry-After cooldowns, and TTFT/error priors."""
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Optional


class QuotaTracker:
    def __init__(self, window_seconds: float = 60.0):
        self._lock = threading.Lock()
        self._window_s = window_seconds
        self._requests: Dict[str, Deque[float]] = {}
        self._cooldowns: Dict[str, float] = {}
        self._limits: Dict[str, Dict[str, Any]] = {}
        self._priors: Dict[str, Dict[str, Any]] = {}

    def _prune_reqs(self, key: str, now: float) -> Deque[float]:
        dq = self._requests.setdefault(key, deque())
        cutoff = now - self._window_s
        while dq and dq[0] < cutoff:
            dq.popleft()
        return dq

    def record_request_start(self, backend_id: str) -> None:
        now = time.time()
        with self._lock:
            dq = self._prune_reqs(backend_id, now)
            dq.append(now)

    def set_cooldown(self, backend_id: str, retry_after_s: float) -> None:
        duration = max(1.0, min(float(retry_after_s), 3600.0))
        with self._lock:
            self._cooldowns[backend_id] = time.time() + duration

    def update_from_headers(self, backend_id: str, headers: Dict[str, str]) -> None:
        lower = {k.lower(): v for k, v in headers.items()}
        info: Dict[str, Any] = {}
        for h_key, field in (
            ("x-ratelimit-limit-requests", "limit_requests"),
            ("x-ratelimit-remaining-requests", "remaining_requests"),
            ("x-ratelimit-limit-tokens", "limit_tokens"),
            ("x-ratelimit-remaining-tokens", "remaining_tokens"),
            ("x-ratelimit-reset-requests", "reset_requests"),
        ):
            if h_key in lower:
                info[field] = lower[h_key]
        with self._lock:
            if info:
                self._limits[backend_id] = {**self._limits.get(backend_id, {}), **info, "updated_at": time.time()}
            else:
                self._limits.setdefault(backend_id, {"limit_requests": "unknown", "remaining_requests": "unknown"})

    def record_outcome(
        self,
        backend_id: str,
        success: bool,
        ttft_ms: Optional[float] = None,
        tpot_ms: Optional[float] = None,
    ) -> None:
        with self._lock:
            stat = self._priors.setdefault(
                backend_id,
                {"requests": 0, "errors": 0, "ttfts": deque(maxlen=100), "tpots": deque(maxlen=100)},
            )
            stat["requests"] += 1
            if not success:
                stat["errors"] += 1
            if ttft_ms is not None:
                stat["ttfts"].append(float(ttft_ms))
            if tpot_ms is not None:
                stat["tpots"].append(float(tpot_ms))

    def snapshot_for_router(self, backends: list[Dict[str, Any]]) -> tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        now = time.time()
        quotas: Dict[str, Dict[str, Any]] = {}
        priors: Dict[str, Dict[str, Any]] = {}
        with self._lock:
            for b in backends:
                bid = str(b.get("id") or b.get("provider") or "")
                dq = self._prune_reqs(bid, now)
                rpm_limit = b.get("rpm_limit")
                cooldown_until = self._cooldowns.get(bid, 0.0)
                in_cooldown = cooldown_until > now
                exhausted = False
                reason = ""
                if rpm_limit is not None and len(dq) >= int(rpm_limit):
                    exhausted = True
                    reason = f"rpm_limit_reached ({len(dq)}/{rpm_limit})"
                hdrs = self._limits.get(bid, {})
                rem_req = hdrs.get("remaining_requests")
                if rem_req is not None and str(rem_req).isdigit() and int(rem_req) <= 0:
                    exhausted = True
                    reason = "upstream_remaining_requests_0"
                quotas[bid] = {
                    "in_cooldown": in_cooldown,
                    "cooldown_remaining_s": round(max(0.0, cooldown_until - now), 1) if in_cooldown else 0.0,
                    "exhausted": exhausted,
                    "reason": reason,
                    "window_requests": len(dq),
                    "rpm_limit": rpm_limit,
                    "headers": hdrs or {"limit_requests": "unknown", "remaining_requests": "unknown"},
                }
            for bid, stat in self._priors.items():
                reqs = stat["requests"]
                ttfts = list(stat["ttfts"])
                tpots = list(stat["tpots"])
                priors[bid] = {
                    "requests": reqs,
                    "error_rate": (stat["errors"] / reqs) if reqs > 0 else 0.0,
                    "avg_ttft_ms": (sum(ttfts) / len(ttfts)) if ttfts else None,
                    "avg_tpot_ms": (sum(tpots) / len(tpots)) if tpots else None,
                }
        return quotas, priors


quota_tracker = QuotaTracker()
