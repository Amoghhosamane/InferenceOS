import os
from pathlib import Path
from typing import Dict, List, Optional
import yaml
from pydantic import BaseModel, Field
from app.config import settings


class LocalNodeConfig(BaseModel):
    enabled: bool = True
    name: str = "local-llama"
    base_url: str = "http://127.0.0.1:9931/v1"
    model: str = "local/llama"
    api_key_env: Optional[str] = None
    weights_mb: float = 3200.0
    kv_cache_mb: float = 512.0
    runtime_mb: float = 384.0
    safety_mb: float = 512.0
    require_ac_power: bool = True
    sample_interval_ms: int = 2000
    stale_after_ms: int = 10000
    supports_tools: bool = True
    supports_parallel_tools: bool = False


class CloudBackendConfig(BaseModel):
    id: str
    provider: str  # groq | gemini | openrouter | openai_compat | vllm
    base_url: str = ""
    api_key_env: Optional[str] = None
    model: str
    free_tier: bool = True
    pricing_status: str = "verified_free"  # verified_free | promotional_trial | paid | unknown
    priority: int = 10
    rpm_limit: Optional[int] = None
    tpm_limit: Optional[int] = None
    supports_tools: bool = True
    supports_parallel_tools: bool = True


class RoutingPolicyConfig(BaseModel):
    free_only: bool = True
    require_ac_for_local: bool = True
    prefer_local_when_available: bool = True
    max_fallbacks: int = 3
    allow_mid_stream_fallback: bool = False  # Hard safety invariant: always False


class InferenceOSConfig(BaseModel):
    version: str = "0.1.0"
    host: str = "127.0.0.1"
    port: int = 8787
    database_url: str = "sqlite+aiosqlite:///./inferenceos.db"
    policy: RoutingPolicyConfig = Field(default_factory=RoutingPolicyConfig)
    local: LocalNodeConfig = Field(default_factory=LocalNodeConfig)
    backends: List[CloudBackendConfig] = Field(default_factory=list)


def default_backends() -> List[CloudBackendConfig]:
    return [
        CloudBackendConfig(
            id="groq-gpt-oss-20b",
            provider="groq",
            base_url="https://api.groq.com/openai/v1",
            api_key_env="GROQ_API_KEY",
            model="openai/gpt-oss-20b",
            free_tier=True,
            pricing_status="verified_free",
            priority=10,
            rpm_limit=30,
        ),
        CloudBackendConfig(
            id="gemini-2.5-flash",
            provider="gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            api_key_env="GEMINI_API_KEY",
            model="gemini-2.5-flash",
            free_tier=True,
            pricing_status="verified_free",
            priority=20,
            rpm_limit=15,
        ),
        CloudBackendConfig(
            id="openrouter-llama-free",
            provider="openrouter",
            base_url="https://openrouter.ai/api/v1",
            api_key_env="OPENROUTER_API_KEY",
            model="meta-llama/llama-3.3-70b-instruct:free",
            free_tier=True,
            pricing_status="verified_free",
            priority=30,
            rpm_limit=20,
        ),
    ]


def load_yaml_config(path: Optional[str] = None) -> InferenceOSConfig:
    """Load inferenceos.yaml if present; otherwise build defaults from Settings."""
    candidate = Path(path or os.getenv("CONFIG_PATH") or settings.CONFIG_PATH)
    if candidate.is_file():
        with candidate.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        if not isinstance(raw, dict):
            raw = {}
        # Never permit mid-stream fallback override
        pol = raw.setdefault("policy", {})
        if isinstance(pol, dict):
            pol["allow_mid_stream_fallback"] = False
        cfg = InferenceOSConfig.model_validate(raw)
        if not cfg.backends:
            cfg.backends = default_backends()
        return cfg

    return InferenceOSConfig(
        host=settings.GATEWAY_HOST,
        port=settings.GATEWAY_PORT,
        database_url=settings.DATABASE_URL,
        policy=RoutingPolicyConfig(
            free_only=settings.FREE_MODE_ONLY,
            require_ac_for_local=settings.REQUIRE_AC_FOR_LOCAL,
        ),
        local=LocalNodeConfig(
            enabled=settings.LOCAL_LLAMA_ENABLED,
            base_url=settings.LOCAL_LLAMA_BASE_URL,
            model=settings.LOCAL_LLAMA_MODEL,
            weights_mb=settings.LOCAL_LLAMA_WEIGHTS_MB,
            kv_cache_mb=settings.LOCAL_LLAMA_KV_CACHE_MB,
            runtime_mb=settings.LOCAL_LLAMA_RUNTIME_MB,
            safety_mb=settings.LOCAL_LLAMA_SAFETY_MB,
            require_ac_power=settings.REQUIRE_AC_FOR_LOCAL,
            sample_interval_ms=settings.SAMPLE_INTERVAL_MS,
            stale_after_ms=settings.STALE_AFTER_MS,
        ),
        backends=default_backends(),
    )


def get_backend_env_status(cfg: InferenceOSConfig) -> Dict[str, bool]:
    """Check presence of env vars referenced by backends without exposing values."""
    status: Dict[str, bool] = {}
    for backend in cfg.backends:
        if backend.api_key_env:
            status[backend.api_key_env] = bool(os.getenv(backend.api_key_env, "").strip())
    return status
