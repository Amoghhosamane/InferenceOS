from app.adapters.openai_compat import OpenAICompatibleAdapter
from app.config import settings


class InceptionAdapter(OpenAICompatibleAdapter):
    """Inception Labs Mercury API adapter.

    Mercury provides high-speed diffusion-based LLMs (dLLMs) accessed via OpenAI-compatible endpoints.
    Accounts receive promotional trial credits (typically 100M tokens on signup).
    Note: These are treated as temporary trial credits, not permanently free.
    """

    provider_name: str = "inception"
    base_url: str = "https://api.inceptionlabs.ai/v1/chat/completions"
    missing_key_error: str = "Inception Labs API key (INCEPTION_API_KEY) is not configured in backend environment."
    include_usage_in_stream: bool = False

    def is_configured(self) -> bool:
        return bool(settings.INCEPTION_API_KEY.strip())

    def _get_api_key(self) -> str:
        return settings.INCEPTION_API_KEY

    def _map_status_error(self, status_code: int, error_text: str) -> str:
        if status_code == 401:
            return "Inception Labs authentication failed (HTTP 401). Invalid or revoked INCEPTION_API_KEY."
        if status_code == 402:
            return "Inception Labs promotional trial credits exhausted (HTTP 402). Unintended paid usage blocked."
        if status_code == 429:
            return "Inception Labs rate limit reached (HTTP 429). Please wait before retrying."
        return f"Inception Labs API error ({status_code}): {error_text}"
