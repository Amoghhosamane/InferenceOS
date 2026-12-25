from pathlib import Path
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    PROJECT_NAME: str = "InferenceOS"
    API_V1_STR: str = "/api/v1"
    VERSION: str = "0.1.0"

    # Operational modes
    # MOCK_MODE enables zero-cost deterministic mock responses for offline dev/tests
    MOCK_MODE: bool = False
    FREE_MODE_ONLY: bool = True

    # Config YAML path (optional; defaults to ./inferenceos.yaml if present)
    CONFIG_PATH: str = "inferenceos.yaml"

    # Gateway bind settings (v0.1.0 local default port 8787)
    GATEWAY_HOST: str = "127.0.0.1"
    GATEWAY_PORT: int = 8787

    # Local llama.cpp (llama-server) endpoint
    LOCAL_LLAMA_BASE_URL: str = "http://127.0.0.1:9931/v1"
    LOCAL_LLAMA_MODEL: str = "local/llama"
    LOCAL_LLAMA_ENABLED: bool = True
    LOCAL_LLAMA_WEIGHTS_MB: float = 3200.0
    LOCAL_LLAMA_KV_CACHE_MB: float = 512.0
    LOCAL_LLAMA_RUNTIME_MB: float = 384.0
    LOCAL_LLAMA_SAFETY_MB: float = 512.0
    REQUIRE_AC_FOR_LOCAL: bool = True
    SAMPLE_INTERVAL_MS: int = 2000
    STALE_AFTER_MS: int = 10000

    # Provider Keys (kept strictly on server; optional)
    GROQ_API_KEY: str = ""
    GEMINI_API_KEY: str = ""
    OPENROUTER_API_KEY: str = ""
    INCEPTION_API_KEY: str = ""
    VLLM_BASE_URL: str = ""
    VLLM_API_KEY: str = ""

    # Database URL: SQLite WAL mode is the v0.1.0 default; PostgreSQL optional
    DATABASE_URL: str = "sqlite+aiosqlite:///./inferenceos.db"

    # Redis is strictly optional and disabled by default (empty REDIS_URL = in-memory limiter)
    REDIS_URL: str = ""
    ENABLE_REDIS_CACHE: bool = False
    ENABLE_DISTRIBUTED_RATE_LIMIT: bool = True
    REDIS_REQUIRED: bool = False

    # CORS & Frontend URLs
    FRONTEND_URL: str = "http://localhost:3000"
    CORS_ORIGINS: List[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:8787",
        "http://127.0.0.1:8787",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ]

    # Rate limits and timeouts
    DEFAULT_TIMEOUT_SECONDS: float = 30.0
    MAX_TOKENS_DEFAULT: int = 1024

    model_config = SettingsConfigDict(env_file=(str(_ROOT_ENV), ".env"), extra="ignore")


settings = Settings()
