from typing import Optional
import httpx

class SharedHTTPClientManager:
    """Manages a persistent pooled AsyncClient across provider adapters.

    Reusing TCP/TLS connections eliminates per-request DNS/TLS handshakes,
    reducing time-to-first-token (TTFT) and improving concurrency.
    """

    def __init__(self) -> None:
        self._client: Optional[httpx.AsyncClient] = None

    def get_client(self, timeout_seconds: float = 30.0) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            limits = httpx.Limits(
                max_connections=100,
                max_keepalive_connections=30,
                keepalive_expiry=30.0,
            )
            timeout = httpx.Timeout(timeout_seconds, connect=10.0)
            self._client = httpx.AsyncClient(
                limits=limits,
                timeout=timeout,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None


http_client_manager = SharedHTTPClientManager()
