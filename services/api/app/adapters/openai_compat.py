import json
import time
from typing import AsyncGenerator, Dict, List, Optional
import httpx
from app.adapters.base import BaseProviderAdapter
from app.config import settings
from app.schemas.chat import ChatMessage, StreamChunk, StreamDelta
from app.services.http_client import http_client_manager


class OpenAICompatibleAdapter(BaseProviderAdapter):
    """Shared streaming SSE adapter for OpenAI-compatible chat completion APIs."""

    provider_name: str = ""
    base_url: str = ""
    missing_key_error: str = "API key is not configured in backend environment."
    include_usage_in_stream: bool = True

    def _get_api_key(self) -> str:
        return ""

    def _build_headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        api_key = self._get_api_key().strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    def _strip_model_prefix(self, model_id: str) -> str:
        return model_id.split("/", 1)[-1] if "/" in model_id else model_id

    def _validate_model(self, model_id: str, actual_model: str) -> Optional[str]:
        return None

    def _map_status_error(self, status_code: int, error_text: str) -> str:
        if status_code == 401:
            return f"{self.provider_name.capitalize()} authentication failed (HTTP 401)."
        if status_code == 402:
            return f"{self.provider_name.capitalize()} credits exhausted (HTTP 402). Paid usage blocked."
        if status_code == 429:
            return f"{self.provider_name.capitalize()} rate limit exceeded (HTTP 429). Please wait before retrying."
        return f"{self.provider_name.capitalize()} API error (status {status_code}): {error_text}"

    def _connection_error_message(self, exc: Exception) -> str:
        return f"{self.provider_name.capitalize()} network or adapter exception: {str(exc)}"

    async def stream_chat(
        self,
        model_id: str,
        messages: List[ChatMessage],
        temperature: float = 0.7,
        max_tokens: int = 1024,
        request_id: str = "",
    ) -> AsyncGenerator[StreamChunk, None]:
        if not self.is_configured():
            yield StreamChunk(
                id=request_id,
                model=model_id,
                provider=self.provider_name,
                delta=StreamDelta(),
                error=self.missing_key_error,
            )
            return

        actual_model = self._strip_model_prefix(model_id)
        validation_err = self._validate_model(model_id, actual_model)
        if validation_err:
            yield StreamChunk(
                id=request_id,
                model=model_id,
                provider=self.provider_name,
                delta=StreamDelta(),
                error=validation_err,
            )
            return

        headers = self._build_headers()
        payload: Dict[str, object] = {
            "model": actual_model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if self.include_usage_in_stream:
            payload["stream_options"] = {"include_usage": True}

        start_time = time.perf_counter()
        first_token = True
        client = http_client_manager.get_client(settings.DEFAULT_TIMEOUT_SECONDS)

        try:
            async with client.stream("POST", self.base_url, headers=headers, json=payload) as response:
                if response.status_code != 200:
                    error_body = await response.aread()
                    err_text = error_body.decode("utf-8", "ignore")
                    yield StreamChunk(
                        id=request_id,
                        model=model_id,
                        provider=self.provider_name,
                        delta=StreamDelta(),
                        error=self._map_status_error(response.status_code, err_text),
                    )
                    return

                async for line in response.aiter_lines():
                    if not line or not line.startswith("data: "):
                        continue
                    data_str = line[6:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        data = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    choices = data.get("choices", [])
                    usage = data.get("usage")
                    if not choices:
                        if usage:
                            yield StreamChunk(
                                id=request_id,
                                model=model_id,
                                provider=self.provider_name,
                                delta=StreamDelta(),
                                usage=usage,
                            )
                        continue

                    delta_content = choices[0].get("delta", {}).get("content", "") or ""
                    finish_reason = choices[0].get("finish_reason")

                    ttft = None
                    if first_token and delta_content:
                        ttft = (time.perf_counter() - start_time) * 1000
                        first_token = False

                    yield StreamChunk(
                        id=request_id,
                        model=model_id,
                        provider=self.provider_name,
                        delta=StreamDelta(content=delta_content, finish_reason=finish_reason),
                        time_to_first_token_ms=ttft,
                        usage=usage,
                    )

        except httpx.TimeoutException:
            yield StreamChunk(
                id=request_id,
                model=model_id,
                provider=self.provider_name,
                delta=StreamDelta(),
                error=f"{self.provider_name.capitalize()} request timed out.",
            )
        except Exception as e:
            yield StreamChunk(
                id=request_id,
                model=model_id,
                provider=self.provider_name,
                delta=StreamDelta(),
                error=self._connection_error_message(e),
            )
