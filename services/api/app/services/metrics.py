import time
from collections import deque
from typing import Dict, Any, Deque, Optional
import numpy as np


class MetricsService:
    """Bounded in-memory telemetry, token accounting, and per-provider circuit breaker."""

    CIRCUIT_FAILURE_THRESHOLD = 3
    CIRCUIT_COOLDOWN_SECONDS = 30.0

    def __init__(self, max_samples: int = 2000):
        self._max_samples = max_samples
        self._latencies: Deque[float] = deque(maxlen=max_samples)
        self._ttfts: Deque[float] = deque(maxlen=max_samples)
        self._total_requests: int = 0
        self._successful_requests: int = 0
        self._failed_requests: int = 0
        self._total_tokens: int = 0
        self._fallbacks_triggered: int = 0
        self._provider_stats: Dict[str, Dict[str, Any]] = {
            p: self._new_provider_bucket()
            for p in ("mock", "groq", "gemini", "openrouter", "inception", "vllm")
        }
        self._model_stats: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _new_provider_bucket() -> Dict[str, Any]:
        return {
            "requests": 0,
            "errors": 0,
            "total_time": 0.0,
            "tokens": 0,
            "consecutive_errors": 0,
            "circuit_open_until": 0.0,
        }

    def _new_model_bucket(self) -> Dict[str, Any]:
        return {
            "provider": "",
            "requests": 0,
            "errors": 0,
            "total_time": 0.0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "latencies": deque(maxlen=min(500, self._max_samples)),
            "ttfts": deque(maxlen=min(500, self._max_samples)),
        }

    def is_circuit_open(self, provider: str) -> bool:
        bucket = self._provider_stats.get(provider)
        if not bucket:
            return False
        return time.time() < bucket.get("circuit_open_until", 0.0)

    def get_provider_avg_latency(self, provider: str) -> Optional[float]:
        bucket = self._provider_stats.get(provider)
        if not bucket or bucket["requests"] == 0:
            return None
        return bucket["total_time"] / bucket["requests"]

    def record_fallback(self) -> None:
        self._fallbacks_triggered += 1

    def record_request(
        self,
        provider: str,
        latency_ms: float,
        ttft_ms: float | None = None,
        success: bool = True,
        model_id: str | None = None,
        usage: Dict[str, int] | None = None,
    ) -> None:
        self._total_requests += 1
        if success:
            self._successful_requests += 1
        else:
            self._failed_requests += 1

        self._latencies.append(latency_ms)
        if ttft_ms is not None:
            self._ttfts.append(ttft_ms)

        if provider not in self._provider_stats:
            self._provider_stats[provider] = self._new_provider_bucket()

        p_stat = self._provider_stats[provider]
        p_stat["requests"] += 1
        p_stat["total_time"] += latency_ms
        if success:
            p_stat["consecutive_errors"] = 0
            p_stat["circuit_open_until"] = 0.0
        else:
            p_stat["errors"] += 1
            p_stat["consecutive_errors"] += 1
            if (
                provider != "mock"
                and p_stat["consecutive_errors"] >= self.CIRCUIT_FAILURE_THRESHOLD
            ):
                p_stat["circuit_open_until"] = time.time() + self.CIRCUIT_COOLDOWN_SECONDS

        prompt_tok = int((usage or {}).get("prompt_tokens") or 0)
        comp_tok = int((usage or {}).get("completion_tokens") or 0)
        total_tok = int((usage or {}).get("total_tokens") or (prompt_tok + comp_tok))
        self._total_tokens += total_tok
        p_stat["tokens"] += total_tok

        if model_id:
            if model_id not in self._model_stats:
                self._model_stats[model_id] = self._new_model_bucket()
            m_stat = self._model_stats[model_id]
            m_stat["provider"] = provider
            m_stat["requests"] += 1
            if not success:
                m_stat["errors"] += 1
            m_stat["total_time"] += latency_ms
            m_stat["prompt_tokens"] += prompt_tok
            m_stat["completion_tokens"] += comp_tok
            m_stat["total_tokens"] += total_tok
            m_stat["latencies"].append(latency_ms)
            if ttft_ms is not None:
                m_stat["ttfts"].append(ttft_ms)

    def get_summary(self, active_mock_mode: bool) -> Dict[str, Any]:
        p50_lat = float(np.percentile(self._latencies, 50)) if self._latencies else 0.0
        p95_lat = float(np.percentile(self._latencies, 95)) if self._latencies else 0.0
        p50_ttft = float(np.percentile(self._ttfts, 50)) if self._ttfts else 0.0

        now = time.time()
        provider_summary: Dict[str, Dict[str, Any]] = {}
        circuit_breakers: Dict[str, str] = {}
        for p, data in self._provider_stats.items():
            reqs = data["requests"]
            avg_lat = (data["total_time"] / reqs) if reqs > 0 else 0.0
            is_open = now < data.get("circuit_open_until", 0.0)
            circuit_breakers[p] = "open" if is_open else "closed"
            provider_summary[p] = {
                "requests": reqs,
                "errors": data["errors"],
                "avg_latency_ms": round(avg_lat, 2),
                "tokens": data["tokens"],
                "circuit_state": circuit_breakers[p],
            }

        model_summary: Dict[str, Dict[str, Any]] = {}
        for m_id, m in self._model_stats.items():
            reqs = m["requests"]
            lats = list(m["latencies"])
            ttfts = list(m["ttfts"])
            model_summary[m_id] = {
                "provider": m["provider"],
                "requests": reqs,
                "errors": m["errors"],
                "avg_latency_ms": round((m["total_time"] / reqs) if reqs > 0 else 0.0, 2),
                "p50_latency_ms": round(float(np.percentile(lats, 50)) if lats else 0.0, 2),
                "p95_latency_ms": round(float(np.percentile(lats, 95)) if lats else 0.0, 2),
                "p50_ttft_ms": round(float(np.percentile(ttfts, 50)) if ttfts else 0.0, 2),
                "prompt_tokens": m["prompt_tokens"],
                "completion_tokens": m["completion_tokens"],
                "total_tokens": m["total_tokens"],
            }

        return {
            "total_requests": self._total_requests,
            "successful_requests": self._successful_requests,
            "failed_requests": self._failed_requests,
            "p50_latency_ms": round(p50_lat, 2),
            "p95_latency_ms": round(p95_lat, 2),
            "p50_ttft_ms": round(p50_ttft, 2),
            "provider_breakdown": provider_summary,
            "model_breakdown": model_summary,
            "total_tokens": self._total_tokens,
            "fallbacks_triggered": self._fallbacks_triggered,
            "circuit_breakers": circuit_breakers,
            "active_mock_mode": active_mock_mode,
            "sample_size": len(self._latencies),
            "timeframe": "session",
        }


metrics_service = MetricsService()
