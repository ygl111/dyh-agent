import asyncio
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx

from resumematch.services.llm.base import LLMProviderError, RawLLMResponse, StructuredLLMRequest


class OpenAICompatibleProvider:
    """One physical async HTTP attempt; retries are owned only by LLMManager."""

    def __init__(
        self,
        *,
        provider_name: str,
        model_name: str,
        api_key: str,
        base_url: str,
        connect_timeout_seconds: float,
        read_timeout_seconds: float,
        total_timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.model_name = model_name
        self.total_timeout_seconds = total_timeout_seconds
        self.client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            timeout=httpx.Timeout(
                connect=connect_timeout_seconds,
                read=read_timeout_seconds,
                write=connect_timeout_seconds,
                pool=connect_timeout_seconds,
            ),
            transport=transport,
        )

    async def generate_structured(self, request: StructuredLLMRequest) -> RawLLMResponse:
        payload = request.provider_payload(self.model_name)
        started = time.monotonic()
        try:
            async with asyncio.timeout(self.total_timeout_seconds):
                response = await self.client.post("/chat/completions", json=payload)
        except (TimeoutError, httpx.TimeoutException) as exc:
            # HTTPX phase timeouts are RequestError subclasses. A read/write
            # timeout in particular may occur after the provider accepted work.
            raise LLMProviderError(
                "LLM_REQUEST_TIMEOUT", "The model request timed out; provider outcome is unknown",
                retryable=False,
            ) from exc
        except (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError,
                httpx.DecodingError) as exc:
            # Failure to read the response does not establish that the server
            # never received the POST. Preserve the reservation for review.
            raise LLMProviderError(
                "LLM_TRANSPORT_OUTCOME_UNKNOWN",
                "The model connection failed with an uncertain request outcome",
                retryable=False,
            ) from exc
        except httpx.RequestError as exc:
            raise LLMProviderError(
                "LLM_NETWORK_ERROR", "The model provider is temporarily unreachable", retryable=True
            ) from exc

        if response.status_code in {408, 429, 500, 502, 503, 504}:
            if response.status_code == 408:
                raise LLMProviderError(
                    "LLM_REQUEST_TIMEOUT",
                    "The Provider reported a request timeout; billing outcome is unknown",
                    retryable=False,
                    http_status=response.status_code,
                )
            retry_after = response.headers.get("Retry-After")
            retry_after_seconds: float | None = None
            if retry_after:
                try:
                    retry_after_seconds = max(0.0, float(retry_after))
                except ValueError:
                    try:
                        retry_at = parsedate_to_datetime(retry_after)
                        if retry_at.tzinfo is None:
                            retry_at = retry_at.replace(tzinfo=UTC)
                        retry_after_seconds = max(
                            0.0, (retry_at - datetime.now(UTC)).total_seconds()
                        )
                    except (TypeError, ValueError, OverflowError):
                        retry_after_seconds = None
            raise LLMProviderError(
                "LLM_RATE_LIMITED" if response.status_code == 429 else "LLM_PROVIDER_ERROR",
                "The model provider is temporarily unavailable",
                retryable=True,
                http_status=response.status_code,
                retry_after_seconds=retry_after_seconds,
            )
        if response.status_code in {401, 403}:
            raise LLMProviderError(
                "LLM_AUTH_ERROR", "The model provider rejected its credentials",
                retryable=False, http_status=response.status_code,
            )
        if response.status_code >= 400:
            raise LLMProviderError(
                "LLM_BAD_REQUEST", "The model provider rejected the request",
                retryable=False, http_status=response.status_code,
            )
        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
            if not isinstance(usage, dict):
                usage = {}
            prompt_tokens = usage.get("prompt_tokens")
            completion_tokens = usage.get("completion_tokens")
            finish_reason = data["choices"][0].get("finish_reason")
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMProviderError(
                "LLM_RESPONSE_SHAPE", "The model provider returned an unexpected response",
                retryable=False, http_status=response.status_code,
            ) from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMProviderError(
                "LLM_EMPTY_RESPONSE", "The model provider returned no structured content",
                retryable=False, http_status=response.status_code,
            )
        return RawLLMResponse(
            content=content,
            provider=self.provider_name,
            model=self.model_name,
            http_status=response.status_code,
            latency_ms=int((time.monotonic() - started) * 1000),
            prompt_tokens=(prompt_tokens if type(prompt_tokens) is int and prompt_tokens > 0 else None),
            completion_tokens=(completion_tokens if type(completion_tokens) is int and completion_tokens >= 0 else None),
            finish_reason=finish_reason if isinstance(finish_reason, str) else None,
        )

    async def aclose(self) -> None:
        await self.client.aclose()


DeepSeekProvider = OpenAICompatibleProvider
