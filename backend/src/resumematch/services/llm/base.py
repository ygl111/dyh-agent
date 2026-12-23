from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Generic, Protocol, TypeVar

from resumematch.services.llm.qwen_budget import MODEL as QWEN_MODEL


T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class StructuredLLMRequest:
    system_prompt: str
    user_prompt: str
    json_schema: dict[str, Any]
    request_id: str
    purpose: str = "structured_generation"
    schema_version: str = "unknown"
    prompt_version: str = "unknown"
    max_output_tokens: int = 2048
    source_sha256: str | None = None
    batch_job_id: str | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.max_output_tokens <= 8192:
            raise ValueError("max_output_tokens must be between 1 and 8192")

    def provider_payload(self, model_name: str) -> dict[str, Any]:
        """Return the exact OpenAI-compatible JSON body used by the Provider."""
        return {
            "model": model_name,
            **({"enable_thinking": False} if model_name == QWEN_MODEL else {}),
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": self.user_prompt},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
            "max_tokens": self.max_output_tokens,
            "stream": False,
        }


@dataclass(frozen=True, slots=True)
class RawLLMResponse:
    content: str
    provider: str
    model: str
    http_status: int
    latency_ms: int
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    finish_reason: str | None = None
    cost_amount: float | None = None
    cost_currency: str | None = None


@dataclass(frozen=True, slots=True)
class LLMCallAttempt:
    provider: str
    model: str
    attempt_no: int
    is_fallback: bool
    status: str
    http_status: int | None
    error_code: str | None
    latency_ms: int | None
    retry_delay_ms: int | None = None
    fallback_reason: str | None = None
    pydantic_valid: bool | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_amount: float | None = None
    cost_currency: str | None = None
    validation_issues: list[dict[str, Any]] | None = None


@dataclass(frozen=True, slots=True)
class ManagedLLMResult(Generic[T]):
    value: T
    response: RawLLMResponse
    attempts: list[LLMCallAttempt] = field(default_factory=list)
    repaired: bool = False
    cache_hit: bool = False


class LLMProvider(Protocol):
    provider_name: str
    model_name: str

    async def generate_structured(self, request: StructuredLLMRequest) -> RawLLMResponse: ...

    async def aclose(self) -> None: ...


class LLMProviderError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool,
        http_status: int | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.latency_ms: int | None = None
        self.safe_message = message
        self.retryable = retryable
        self.http_status = http_status
        self.retry_after_seconds = retry_after_seconds


class LLMExhaustedError(LLMProviderError):
    def __init__(self, code: str, message: str, attempts: list[LLMCallAttempt]) -> None:
        super().__init__(code, message, retryable=False)
        self.attempts = attempts


Validator = Callable[[RawLLMResponse], T]
AsyncSleep = Callable[[float], Awaitable[None]]
