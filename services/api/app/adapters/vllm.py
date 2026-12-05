from app.adapters.openai_compat import OpenAICompatibleAdapter
from app.config import settings


class VLLMAdapter(OpenAICompatibleAdapter):
    """Local OpenAI-compatible adapter for self-hosted vLLM/SGLang workers (Phase 2)."""

    provider_name: str = "vllm"
    missing_key_error: str = "vLLM worker base URL is not configured."
    include_usage_in_stream: bool = True

    @property
    def base_url(self) -> str:  # type: ignore[override]
        return f"{settings.VLLM_BASE_URL.rstrip('/')}/chat/completions"

    def is_configured(self) -> bool:
        return bool(settings.VLLM_BASE_URL.strip())

    def _get_api_key(self) -> str:
        return settings.VLLM_API_KEY

    def _connection_error_message(self, exc: Exception) -> str:
        return f"vLLM local worker connection failed: {str(exc)}. (Ensure local vLLM is running on {settings.VLLM_BASE_URL})"
