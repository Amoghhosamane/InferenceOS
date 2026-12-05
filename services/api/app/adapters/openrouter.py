from typing import Dict, Optional
from app.adapters.openai_compat import OpenAICompatibleAdapter
from app.config import settings


class OpenRouterAdapter(OpenAICompatibleAdapter):
    provider_name: str = "openrouter"
    base_url: str = "https://openrouter.ai/api/v1/chat/completions"
    missing_key_error: str = "OpenRouter API key is not configured in backend environment."
    include_usage_in_stream: bool = True

    def is_configured(self) -> bool:
        return bool(settings.OPENROUTER_API_KEY.strip())

    def _get_api_key(self) -> str:
        return settings.OPENROUTER_API_KEY

    def _build_headers(self) -> Dict[str, str]:
        headers = super()._build_headers()
        headers["HTTP-Referer"] = settings.FRONTEND_URL or "http://localhost:3000"
        headers["X-Title"] = "InferenceOS Gateway"
        return headers

    def _strip_model_prefix(self, model_id: str) -> str:
        return model_id.split("/", 1)[-1] if model_id.startswith("openrouter/") else model_id

    def _validate_model(self, model_id: str, actual_model: str) -> Optional[str]:
        if settings.FREE_MODE_ONLY and (":free" not in actual_model and actual_model != "openrouter/free"):
            return f"Model {actual_model} rejected: Free-mode-only enforcement requires explicit ':free' suffix."
        return None
