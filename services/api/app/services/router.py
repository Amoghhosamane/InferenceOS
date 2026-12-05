import time
import uuid
from typing import AsyncGenerator, Dict, List, Optional, Any
from app.adapters.base import BaseProviderAdapter
from app.adapters.mock import MockAdapter
from app.adapters.groq import GroqAdapter
from app.adapters.gemini import GeminiAdapter
from app.adapters.openrouter import OpenRouterAdapter
from app.adapters.inception import InceptionAdapter
from app.adapters.vllm import VLLMAdapter
from app.schemas.chat import ChatMessage, StreamChunk, StreamDelta
from app.services.models_registry import VERIFIED_FREE_MODELS, is_model_free_eligible
from app.services.metrics import metrics_service
from app.services.redis_manager import redis_service
from app.services.security import sanitize_error_message
from app.config import settings

# Deterministic cold-start provider tie-breaker (lower is preferred for free-tier reliability/speed)
PROVIDER_PRIORITY: Dict[str, int] = {
    "groq": 1,
    "gemini": 2,
    "openrouter": 3,
    "inception": 4,
    "vllm": 5,
    "mock": 99,
}

INTENT_MODEL_PREFERENCES: Dict[str, List[str]] = {
    "fast": [
        "groq/llama-3.1-8b-instant",
        "groq/openai/gpt-oss-20b",
        "gemini/gemini-2.5-flash",
        "gemini/gemini-2.0-flash",
        "inception/mercury-voice",
        "openrouter/meta-llama/llama-3.1-8b-instruct:free",
    ],
    "coding": [
        "openrouter/qwen/qwen-2.5-coder-32b-instruct:free",
        "groq/qwen/qwen3.8-27b",
        "groq/openai/gpt-oss-120b",
        "gemini/gemini-2.5-flash",
        "inception/mercury-3",
    ],
    "long_context": [
        "gemini/gemini-2.5-flash",
        "gemini/gemini-2.0-flash",
        "inception/mercury-3",
        "groq/openai/gpt-oss-120b",
        "groq/llama-3.3-70b-versatile",
    ],
    "balanced": [
        "groq/openai/gpt-oss-20b",
        "gemini/gemini-2.5-flash",
        "groq/llama-3.3-70b-versatile",
        "openrouter/meta-llama/llama-3.3-70b-instruct:free",
        "inception/mercury-3",
    ],
}


class RouterService:
    def __init__(self):
        self.adapters: Dict[str, BaseProviderAdapter] = {
            "mock": MockAdapter(),
            "groq": GroqAdapter(),
            "gemini": GeminiAdapter(),
            "openrouter": OpenRouterAdapter(),
            "inception": InceptionAdapter(),
            "vllm": VLLMAdapter(),
        }

    def get_adapter_for_model(self, model_id: str) -> BaseProviderAdapter:
        if model_id.startswith("mock-") or model_id in ["mock-gpt-oss", "mock-fast-chat"]:
            return self.adapters["mock"]

        for prefix in ("groq/", "gemini/", "openrouter/", "inception/", "vllm/"):
            if model_id.startswith(prefix):
                return self.adapters[prefix[:-1]]

        meta = VERIFIED_FREE_MODELS.get(model_id)
        if meta and meta.provider in self.adapters:
            return self.adapters[meta.provider]

        return self.adapters["mock"]

    def _is_provider_healthy(self, provider: str) -> bool:
        adapter = self.adapters.get(provider)
        if not adapter:
            return False
        if provider == "mock":
            return settings.MOCK_MODE
        if not adapter.is_configured() and not settings.MOCK_MODE:
            return False
        return not metrics_service.is_circuit_open(provider)

    def find_free_fallback_model(self, failed_model_id: str) -> Optional[str]:
        """Select the healthiest, lowest-latency verified free model from an alternate provider."""
        failed_meta = VERIFIED_FREE_MODELS.get(failed_model_id)
        failed_provider = failed_meta.provider if failed_meta else ""

        ranked: List[tuple[float, int, str]] = []
        for cand_id, meta in VERIFIED_FREE_MODELS.items():
            if cand_id == failed_model_id or meta.provider == failed_provider:
                continue
            if not is_model_free_eligible(cand_id):
                continue

            if meta.provider == "mock":
                if settings.MOCK_MODE:
                    ranked.append((10000.0, PROVIDER_PRIORITY["mock"], cand_id))
                continue

            adapter = self.adapters.get(meta.provider)
            if not adapter:
                continue
            if not settings.MOCK_MODE and not adapter.is_configured():
                continue
            if metrics_service.is_circuit_open(meta.provider):
                continue

            observed_lat = metrics_service.get_provider_avg_latency(meta.provider)
            score_lat = observed_lat if observed_lat is not None else 500.0
            ranked.append((score_lat, PROVIDER_PRIORITY.get(meta.provider, 50), cand_id))

        if not ranked:
            return "mock-gpt-oss" if settings.MOCK_MODE else None

        ranked.sort(key=lambda item: (item[0], item[1]))
        return ranked[0][2]

    async def recommend_models(self, intent: str = "balanced") -> Dict[str, Any]:
        """Deterministic rule + telemetry heuristic model selector (no ML claims)."""
        normalized_intent = intent if intent in INTENT_MODEL_PREFERENCES else "balanced"
        preferred_order = INTENT_MODEL_PREFERENCES[normalized_intent]

        candidates: List[Dict[str, Any]] = []
        for rank_idx, m_id in enumerate(preferred_order):
            meta = VERIFIED_FREE_MODELS.get(m_id)
            if not meta:
                continue
            in_cooldown = await redis_service.is_provider_in_cooldown(meta.provider)
            circuit_open = metrics_service.is_circuit_open(meta.provider)
            adapter = self.adapters.get(meta.provider)
            configured = bool(adapter and adapter.is_configured())
            available = settings.MOCK_MODE or (configured and not in_cooldown and not circuit_open)
            avg_lat = metrics_service.get_provider_avg_latency(meta.provider)

            candidates.append({
                "model_id": m_id,
                "name": meta.name,
                "provider": meta.provider,
                "pricing_status": meta.pricing_status,
                "context_length": meta.context_length,
                "available": available,
                "circuit_state": "open" if circuit_open else "closed",
                "in_cooldown": in_cooldown,
                "observed_avg_latency_ms": round(avg_lat, 2) if avg_lat is not None else None,
                "rank_score": (
                    0 if available else 1,
                    avg_lat if avg_lat is not None else (200.0 + rank_idx * 50.0),
                    rank_idx,
                ),
                "reason": f"Matched '{normalized_intent}' heuristic rule (rank #{rank_idx + 1})"
                + (f", observed avg {round(avg_lat, 1)}ms" if avg_lat is not None else ", cold-start prior"),
            })

        # Append mock fallback option when in mock mode and no live keys configured
        if settings.MOCK_MODE:
            candidates.append({
                "model_id": "mock-fast-chat",
                "name": VERIFIED_FREE_MODELS["mock-fast-chat"].name,
                "provider": "mock",
                "pricing_status": "verified_free",
                "context_length": 4096,
                "available": True,
                "circuit_state": "closed",
                "in_cooldown": False,
                "observed_avg_latency_ms": metrics_service.get_provider_avg_latency("mock"),
                "rank_score": (0, 900.0, 99),
                "reason": "Deterministic mock mode active",
            })

        candidates.sort(key=lambda c: c["rank_score"])
        for c in candidates:
            c.pop("rank_score", None)

        return {
            "intent": normalized_intent,
            "strategy": "deterministic_heuristic_plus_latency",
            "recommended": candidates[0] if candidates else None,
            "candidates": candidates,
        }

    async def stream_completion(
        self,
        model_id: str,
        messages: List[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
        allow_fallback: bool = False,
        request_id: str = None,
    ) -> AsyncGenerator[StreamChunk, None]:
        req_id = request_id or str(uuid.uuid4())

        # 1. Strict Free Mode Safeguard
        if settings.FREE_MODE_ONLY and not is_model_free_eligible(model_id):
            yield StreamChunk(
                id=req_id,
                model=model_id,
                provider="router",
                delta=StreamDelta(),
                error=f"Model '{model_id}' is not in the verified free-tier allowlist. Request rejected to prevent billing.",
            )
            return

        adapter = self.get_adapter_for_model(model_id)
        active_model_id = model_id
        active_provider = adapter.provider_name
        start_time = time.perf_counter()
        first_token_time: Optional[float] = None
        has_error = False
        chunks_yielded = 0
        latest_usage: Optional[Dict[str, int]] = None

        async def _stream_fallback(reason: str) -> AsyncGenerator[StreamChunk, None]:
            nonlocal active_model_id, active_provider, first_token_time, has_error, latest_usage
            fallback_id = self.find_free_fallback_model(model_id)
            if not fallback_id or fallback_id == model_id:
                has_error = True
                yield StreamChunk(
                    id=req_id,
                    model=model_id,
                    provider=adapter.provider_name,
                    delta=StreamDelta(),
                    error=reason,
                )
                return

            metrics_service.record_fallback()
            fallback_adapter = self.get_adapter_for_model(fallback_id)
            active_model_id = fallback_id
            active_provider = fallback_adapter.provider_name
            has_error = False

            yield StreamChunk(
                id=req_id,
                model=fallback_id,
                provider=fallback_adapter.provider_name,
                delta=StreamDelta(
                    content=f"\n*[Notice: Fallback activated from {model_id} to verified free model {fallback_id}: {reason}]*\n\n"
                ),
                fallback_used=True,
                original_model=model_id,
            )

            async for f_chunk in fallback_adapter.stream_chat(
                model_id=fallback_id,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                request_id=req_id,
            ):
                if f_chunk.error:
                    f_chunk.error = sanitize_error_message(f_chunk.error)
                    has_error = True
                if f_chunk.time_to_first_token_ms and first_token_time is None:
                    first_token_time = f_chunk.time_to_first_token_ms
                if f_chunk.usage:
                    latest_usage = f_chunk.usage
                yield f_chunk

        try:
            # 2. Circuit breaker check for primary provider
            if metrics_service.is_circuit_open(adapter.provider_name):
                cb_msg = f"Provider '{adapter.provider_name}' circuit breaker is temporarily open after repeated upstream errors."
                if allow_fallback:
                    async for f_chunk in _stream_fallback(cb_msg):
                        yield f_chunk
                    return
                has_error = True
                yield StreamChunk(
                    id=req_id,
                    model=model_id,
                    provider=adapter.provider_name,
                    delta=StreamDelta(),
                    error=cb_msg,
                )
                return

            async for chunk in adapter.stream_chat(
                model_id=model_id,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                request_id=req_id,
            ):
                if chunk.error:
                    chunk.error = sanitize_error_message(chunk.error)
                    has_error = True
                    if allow_fallback and chunks_yielded == 0:
                        async for f_chunk in _stream_fallback(chunk.error):
                            yield f_chunk
                        return

                if chunk.time_to_first_token_ms and first_token_time is None:
                    first_token_time = chunk.time_to_first_token_ms
                if chunk.usage:
                    latest_usage = chunk.usage

                chunks_yielded += 1
                yield chunk

        except Exception as e:
            has_error = True
            yield StreamChunk(
                id=req_id,
                model=model_id,
                provider=adapter.provider_name,
                delta=StreamDelta(),
                error=sanitize_error_message(f"Internal gateway streaming error: {str(e)}"),
            )

        finally:
            total_duration_ms = (time.perf_counter() - start_time) * 1000
            metrics_service.record_request(
                provider=active_provider,
                latency_ms=total_duration_ms,
                ttft_ms=first_token_time,
                success=not has_error,
                model_id=active_model_id,
                usage=latest_usage,
            )


router_service = RouterService()
