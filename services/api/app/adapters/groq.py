from app.adapters.openai_compat import OpenAICompatibleAdapter
from app.config import settings


class GroqAdapter(OpenAICompatibleAdapter):
    provider_name: str = "groq"
    base_url: str = "https://api.groq.com/openai/v1/chat/completions"
    missing_key_error: str = "Groq API key is not configured in backend environment."
    include_usage_in_stream: bool = True

    def is_configured(self) -> bool:
        return bool(settings.GROQ_API_KEY.strip())

    def _get_api_key(self) -> str:
        return settings.GROQ_API_KEY
