import asyncio
import hashlib
import json
import logging
import random
import socket
import time
from dataclasses import replace
from typing import Any, Callable, TypeVar

import httpx

from resumematch.core.config import Settings
from resumematch.services.llm.base import (
    AsyncSleep,
    LLMCallAttempt,
    LLMExhaustedError,
    LLMProvider,
    LLMProviderError,
    ManagedLLMResult,
    RawLLMResponse,
    StructuredLLMRequest,
    Validator,
)
from resumematch.services.llm.deepseek import OpenAICompatibleProvider
from resumematch.services.llm.cost_control import (
    BudgetExceeded, EncryptedLLMCache, PostgresLLMBudget, PostgresRequestAttemptClaims,
)
from resumematch.services.llm.circuit_breaker import (
    ProviderCircuitBreaker,
    get_shared_circuit_breaker,
)
from resumematch.services.llm.provider_gate import RedisProviderGate, ProviderLease


T = TypeVar("T")
logger = logging.getLogger(__name__)
_UNCERTAIN_ERRORS = {
    "LLM_REQUEST_TIMEOUT", "LLM_PROVIDER_LEASE_LOST", "LLM_TRANSPORT_OUTCOME_UNKNOWN",
}
_UNSET_CB = object()


class UnavailableProvider:
    def __init__(self, provider_name: str, model_name: str, code: str) -> None:
        self.provider_name = provider_name
        self.model_name = model_name
        self.code = code

    async def generate_structured(self, request: StructuredLLMRequest) -> RawLLMResponse:
        raise LLMProviderError(
            self.code, "The model provider is not configured", retryable=False
        )

    async def aclose(self) -> None:
        return None


class LLMManager:
    def __init__(
        self,
        settings: Settings,
        primary: LLMProvider,
        fallback: LLMProvider | None = None,
        *,
        sleep: AsyncSleep = asyncio.sleep,
        random_uniform=random.uniform,
        attempt_recorder: Callable[[StructuredLLMRequest, list[LLMCallAttempt]], None] | None = None,
        fallback_max_attempts: int | None = None,
        allow_repair: bool = True,
        budget: PostgresLLMBudget | None = None,
        response_cache: EncryptedLLMCache | None = None,
        provider_gate: RedisProviderGate | None = None,
        request_claims: PostgresRequestAttemptClaims | None = None,
        require_batch_budget: bool | None = None,
        circuit_breaker: ProviderCircuitBreaker | None | object = _UNSET_CB,
    ) -> None:
        self.settings = settings
        self.primary = primary
        self.fallback = fallback
        self.sleep = sleep
        self.random_uniform = random_uniform
        self.attempt_recorder = attempt_recorder
        if fallback_max_attempts is not None and fallback_max_attempts != 1:
            raise ValueError("The fallback provider permits only one attempt")
        self.fallback_max_attempts = (
            fallback_max_attempts
            if fallback_max_attempts is not None
            else settings.llm_fallback_max_attempts
        )
        self.allow_repair = allow_repair
        self.budget = budget
        self.response_cache = response_cache
        self.provider_gate = provider_gate
        self.request_claims = request_claims
        self.require_batch_budget = (
            settings.app_env != "test"
            if require_batch_budget is None
            else require_batch_budget
        )
        if circuit_breaker is _UNSET_CB:
            self.circuit_breaker: ProviderCircuitBreaker | None = (
                get_shared_circuit_breaker(
                    failure_threshold=settings.llm_circuit_breaker_threshold,
                    recovery_timeout_seconds=settings.llm_circuit_breaker_cooldown_seconds,
                )
                if settings.llm_circuit_breaker_enabled and fallback is not None
                else None
            )
        else:
            self.circuit_breaker = circuit_breaker  # type: ignore[assignment]

    def _persist_attempts(
        self, request: StructuredLLMRequest, attempts: list[LLMCallAttempt]
    ) -> None:
        if self.attempt_recorder is None:
            return
        try:
            self.attempt_recorder(request, list(attempts))
        except Exception:
            # Persistence is best effort and must never replace the provider outcome.
            return

    async def _physical_call(
        self, provider: LLMProvider, request: StructuredLLMRequest,
        *, attempt_no: int, is_fallback: bool = False,
        fallback_reason: str | None = None,
    ) -> RawLLMResponse:
        lease: ProviderLease | None = None
        reservation_id = None
        started: float | None = None
        try:
            configured = not isinstance(provider, UnavailableProvider)
            if configured and self.require_batch_budget and request.batch_job_id is None:
                raise BudgetExceeded(
                    "A persisted, budgeted batch is required before any Provider request"
                )
            if self.provider_gate is not None and configured:
                lease = await self.provider_gate.acquire(
                    provider.provider_name,
                    wait_timeout=self.settings.llm_operation_timeout_seconds,
                )
            if request.batch_job_id is not None and configured:
                if self.budget is None:
                    raise BudgetExceeded("Batch budget enforcement is unavailable")
                reservation_id = self.budget.reserve(
                    batch_id=request.batch_job_id, request_id=request.request_id,
                    provider=provider.provider_name, model=provider.model_name,
                    attempt_no=attempt_no, request=request,
                )
            elif request.batch_job_id is None and configured and self.request_claims is not None:
                self.request_claims.claim(
                    request.request_id, provider.provider_name, provider.model_name, attempt_no
                )
            if configured and self.attempt_recorder is not None:
                begin = getattr(self.attempt_recorder, "begin_attempt", None)
                if begin is not None:
                    try:
                        begin(
                            request,
                            provider=provider.provider_name,
                            model=provider.model_name,
                            attempt_no=attempt_no,
                            is_fallback=is_fallback,
                            fallback_reason=fallback_reason,
                        )
                    except Exception as exc:
                        raise LLMProviderError(
                            "LLM_CALL_AUDIT_UNAVAILABLE",
                            "The Provider attempt could not be durably recorded",
                            retryable=False,
                        ) from exc
            started = time.monotonic()
            logger.info(
                "LLM Provider request started provider=%s model=%s worker=%s attempt=%s lease_wait_ms=%s",
                provider.provider_name,
                provider.model_name,
                socket.gethostname(),
                attempt_no,
                lease.wait_ms if lease else None,
                extra={
                    "provider": provider.provider_name,
                    "model": provider.model_name,
                    "request_id": request.request_id,
                    "worker_id": socket.gethostname(),
                    "attempt_no": attempt_no,
                    "provider_lease_wait_ms": lease.wait_ms if lease else None,
                },
            )
            if lease is None:
                response = await provider.generate_structured(request)
            else:
                provider_task = asyncio.create_task(provider.generate_structured(request))
                lost_task = asyncio.create_task(lease.wait_lost())
                try:
                    done, _ = await asyncio.wait(
                        {provider_task, lost_task}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if provider_task not in done:
                        raise LLMProviderError(
                            "LLM_PROVIDER_LEASE_LOST",
                            "The shared Provider concurrency lease was lost",
                            retryable=False,
                        )
                    response = await provider_task
                except BaseException:
                    provider_task.cancel()
                    lost_task.cancel()
                    await asyncio.gather(provider_task, lost_task, return_exceptions=True)
                    raise
                finally:
                    if not lost_task.done():
                        lost_task.cancel()
                        await asyncio.gather(lost_task, return_exceptions=True)
            logger.info(
                "LLM Provider request completed provider=%s model=%s worker=%s attempt=%s status=%s elapsed_ms=%s",
                provider.provider_name,
                provider.model_name,
                socket.gethostname(),
                attempt_no,
                response.http_status,
                int((time.monotonic() - started) * 1000),
                extra={
                    "provider": provider.provider_name,
                    "model": provider.model_name,
                    "request_id": request.request_id,
                    "worker_id": socket.gethostname(),
                    "attempt_no": attempt_no,
                    "http_status": response.http_status,
                    "provider_elapsed_ms": int((time.monotonic() - started) * 1000),
                },
            )
        except asyncio.CancelledError:
            # The operation deadline can expire inside an HTTP attempt. Do not
            # settle its reservation or lose its audit trail on cancellation.
            if started is not None:
                self._persist_attempts(request, [LLMCallAttempt(
                    provider=provider.provider_name, model=provider.model_name,
                    attempt_no=attempt_no, is_fallback=is_fallback,
                    fallback_reason=fallback_reason, status="UNKNOWN",
                    error_code="LLM_REQUEST_CANCELLED", http_status=None,
                    latency_ms=int((time.monotonic() - started) * 1000),
                )])
            raise
        except LLMProviderError as exc:
            if started is not None:
                exc.latency_ms = int((time.monotonic() - started) * 1000)
            uncertain = exc.code in _UNCERTAIN_ERRORS
            logger.warning(
                "LLM Provider request failed provider=%s model=%s worker=%s attempt=%s error=%s status=%s elapsed_ms=%s",
                provider.provider_name,
                provider.model_name,
                socket.gethostname(),
                attempt_no,
                exc.code,
                exc.http_status,
                int((time.monotonic() - started) * 1000)
                if started is not None else None,
                extra={
                    "provider": provider.provider_name,
                    "model": provider.model_name,
                    "request_id": request.request_id,
                    "worker_id": socket.gethostname(),
                    "attempt_no": attempt_no,
                    "error_code": exc.code,
                    "http_status": exc.http_status,
                    "provider_elapsed_ms": int((time.monotonic() - started) * 1000)
                    if started is not None else None,
                },
            )
            if reservation_id is not None:
                try:
                    if uncertain:
                        self.budget.mark_unknown(reservation_id)
                        amount, currency = None, None
                    elif started is None:
                        # Audit setup failed before the provider was called.
                        amount, currency = self.budget.settle(reservation_id, 0, 0)
                    else:
                        amount, currency = self.budget.settle(reservation_id, None, None)
                except Exception:
                    # Keep the reservation held if settlement storage is unavailable;
                    # never replace the original Provider failure.
                    pass
                else:
                    if amount is not None:
                        exc.cost_amount = float(amount)  # type: ignore[attr-defined]
                        exc.cost_currency = currency  # type: ignore[attr-defined]
            if uncertain:
                # Record before draining the permit. The outer deadline may
                # cancel the drain before the retry loop sees this exception.
                self._persist_attempts(request, [LLMCallAttempt(
                    provider=provider.provider_name, model=provider.model_name,
                    attempt_no=attempt_no, is_fallback=is_fallback,
                    fallback_reason=fallback_reason, status="UNKNOWN",
                    error_code=exc.code, http_status=exc.http_status,
                    latency_ms=int((time.monotonic() - started) * 1000)
                    if started is not None else None,
                )])
                if lease is not None and self.settings.llm_provider_timeout_drain_seconds:
                    await asyncio.sleep(self.settings.llm_provider_timeout_drain_seconds)
            raise
        else:
            if reservation_id is not None:
                try:
                    amount, currency = self.budget.settle(
                        reservation_id, response.prompt_tokens, response.completion_tokens
                    )
                except Exception:
                    # A successful model response remains usable; its conservative
                    # reservation stays held for later reconciliation.
                    pass
                else:
                    response = replace(
                        response, cost_amount=float(amount), cost_currency=currency
                    )
            return response
        finally:
            if lease is not None:
                try:
                    await lease.release()
                except Exception as exc:
                    # Redis lease expiry is the fallback; preserve the model outcome.
                    logger.warning(
                        "LLM Provider lease release failed; lease will expire",
                        extra={
                            "provider": provider.provider_name,
                            "request_id": request.request_id,
                            "worker_id": socket.gethostname(),
                            "error_type": type(exc).__name__,
                        },
                    )

    async def _call_with_retry(
        self,
        provider: LLMProvider,
        request: StructuredLLMRequest,
        *,
        is_fallback: bool,
        fallback_reason: str | None,
        max_attempts: int,
        attempts: list[LLMCallAttempt],
    ) -> tuple[RawLLMResponse | None, LLMProviderError | None]:
        for attempt_no in range(1, max_attempts + 1):
            try:
                response = await self._physical_call(
                    provider,
                    request,
                    attempt_no=len(attempts) + 1,
                    is_fallback=is_fallback,
                    fallback_reason=fallback_reason,
                )
            except LLMProviderError as exc:
                retry_delay: float | None = None
                uncertain = exc.code in _UNCERTAIN_ERRORS
                if not uncertain and exc.retryable and attempt_no < max_attempts:
                    retry_delay = exc.retry_after_seconds
                    if retry_delay is None:
                        cap = min(
                            self.settings.llm_retry_max_seconds,
                            self.settings.llm_retry_initial_seconds * 2 ** (attempt_no - 1),
                        )
                        retry_delay = self.random_uniform(0, cap)
                attempts.append(LLMCallAttempt(
                    provider=provider.provider_name,
                    model=provider.model_name,
                    attempt_no=len(attempts) + 1,
                    is_fallback=is_fallback,
                    status="UNKNOWN" if uncertain else "FAILED",
                    http_status=exc.http_status,
                    error_code=exc.code,
                    latency_ms=exc.latency_ms,
                    retry_delay_ms=int(retry_delay * 1000) if retry_delay is not None else None,
                    fallback_reason=fallback_reason,
                    cost_amount=getattr(exc, "cost_amount", None),
                    cost_currency=getattr(exc, "cost_currency", None),
                ))
                if not uncertain and self.circuit_breaker is not None and not is_fallback:
                    self.circuit_breaker.record_failure(provider.provider_name, exc.code)
                if uncertain:
                    raise LLMExhaustedError(
                        "LLM_REQUEST_OUTCOME_UNKNOWN",
                        "The Provider outcome is unknown; automatic resend is blocked",
                        attempts,
                    ) from exc
                # Persist before backoff, which may itself exhaust the deadline.
                self._persist_attempts(request, [attempts[-1]])
                if exc.code in {
                    "BUDGET_EXCEEDED", "LLM_DUPLICATE_REQUEST_BLOCKED",
                    "LLM_CALL_AUDIT_UNAVAILABLE",
                }:
                    raise LLMExhaustedError(exc.code, exc.safe_message, attempts) from exc
                if retry_delay is None:
                    return None, exc
                await self.sleep(retry_delay)
            else:
                if self.circuit_breaker is not None and not is_fallback:
                    self.circuit_breaker.record_success(provider.provider_name)
                return response, None
        raise AssertionError("The bounded retry loop must return")

    @staticmethod
    def _repair_request(
        request: StructuredLLMRequest,
        raw: str,
        error_code: str,
        validation_issues: list[dict[str, Any]] | None = None,
    ) -> StructuredLLMRequest:
        payload: dict[str, Any] = {
            "original_output": raw,
            "validation_error": error_code,
            **({"validation_issues": validation_issues} if validation_issues else {}),
            "json_schema": request.json_schema,
        }
        return replace(
            request,
            request_id=f"{request.request_id}:repair",
            system_prompt=(
                "Repair the supplied model output into one JSON object matching the schema. "
                "Use validation_issues locations to fix invalid fields or remove claims whose "
                "evidence quote is not verbatim in the cited block. "
                "Preserve only information already present in original_output. Never invent, infer, "
                "or add resume facts or evidence. Return JSON only."
            ),
            user_prompt=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        )

    async def generate_validated(
        self,
        request: StructuredLLMRequest,
        validator: Validator[T],
        *,
        allow_repair: bool | None = None,
    ) -> ManagedLLMResult[T]:
        if allow_repair is None:
            allow_repair = self.allow_repair
        request_chars = len(request.system_prompt) + len(request.user_prompt)
        if request_chars > self.settings.llm_max_input_chars:
            raise LLMExhaustedError(
                "LLM_INPUT_TOO_LARGE",
                "The prepared model input exceeds the configured character limit",
                [],
            )
        cache_material = [
            request.purpose, request.prompt_version, request.schema_version,
            request.source_sha256 or "", json.dumps(request.json_schema, sort_keys=True),
            request.system_prompt, request.user_prompt,
            self.primary.provider_name, self.primary.model_name,
            self.fallback.provider_name if self.fallback else "",
            self.fallback.model_name if self.fallback else "",
        ]
        cache_key = hashlib.sha256(json.dumps(
            cache_material, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")).hexdigest()
        if self.response_cache is not None:
            try:
                cached = self.response_cache.get(cache_key)
            except Exception:
                cached = None
            if cached is not None:
                payload, provider_name, model_name = cached
                cached_response = RawLLMResponse(
                    json.dumps(payload, ensure_ascii=False), provider_name, model_name, 200, 0
                )
                try:
                    cached_value = validator(cached_response)
                except ValueError:
                    pass
                else:
                    return ManagedLLMResult(cached_value, cached_response, [], cache_hit=True)
        if not self.settings.llm_requests_enabled:
            raise LLMExhaustedError("LLM_PAUSED", "New model requests are paused", [])
        if (self.settings.app_env != "test"
                and not callable(getattr(self.attempt_recorder, "persist_response", None))):
            raise LLMExhaustedError(
                "LLM_RESPONSE_DIAGNOSTICS_UNAVAILABLE",
                "Encrypted Provider response diagnostics are unavailable",
                [],
            )
        attempts: list[LLMCallAttempt] = []
        last_code = "LLM_UNAVAILABLE"
        repair_used = False
        try:
            async with asyncio.timeout(self.settings.llm_operation_timeout_seconds):
                for provider, is_fallback in ((self.primary, False), (self.fallback, True)):
                    if provider is None:
                        continue
                    if (
                        not is_fallback
                        and self.fallback is not None
                        and self.circuit_breaker is not None
                        and not self.circuit_breaker.allow_request(provider.provider_name)
                    ):
                        last_code = "LLM_CIRCUIT_OPEN"
                        continue
                    fallback_reason = last_code if is_fallback else None
                    limit = self.fallback_max_attempts if is_fallback else self.settings.llm_max_attempts
                    provider_start = len(attempts)
                    current = request
                    while len(attempts) - provider_start < limit:
                        response, error = await self._call_with_retry(
                            provider, current, is_fallback=is_fallback,
                            fallback_reason=fallback_reason, attempts=attempts,
                            max_attempts=1 if current is not request else limit,
                        )
                        if error is not None:
                            last_code = error.code
                            break
                        assert response is not None
                        attempt = LLMCallAttempt(
                            provider=provider.provider_name, model=provider.model_name,
                            attempt_no=len(attempts) + 1, is_fallback=is_fallback,
                            status="SUCCEEDED", http_status=response.http_status,
                            error_code=None, latency_ms=response.latency_ms,
                            fallback_reason=fallback_reason,
                            prompt_tokens=response.prompt_tokens,
                            completion_tokens=response.completion_tokens,
                            cost_amount=response.cost_amount, cost_currency=response.cost_currency,
                        )
                        # The original and the repair have different request IDs.
                        # Use the same ID for begin, encrypted capture and validation.
                        persist = getattr(self.attempt_recorder, "persist_response", None)
                        if callable(persist):
                            try:
                                persist(current, response, attempt_no=attempt.attempt_no,
                                        is_fallback=is_fallback)
                            except Exception as exc:
                                attempt = replace(attempt, status="UNKNOWN",
                                                  error_code="LLM_RESPONSE_PERSISTENCE_FAILED")
                                attempts.append(attempt)
                                self._persist_attempts(current, [attempt])
                                raise LLMExhaustedError(
                                    "LLM_RESPONSE_PERSISTENCE_FAILED",
                                    "Provider response could not be stored for secure diagnostics",
                                    attempts,
                                ) from exc
                        try:
                            value = validator(response)
                        except ValueError as exc:
                            last_code = getattr(
                                exc, "code",
                                "LLM_REPAIR_INVALID" if current is not request else "LLM_OUTPUT_INVALID",
                            )
                            attempt = replace(
                                attempt, error_code=last_code, pydantic_valid=False,
                                validation_issues=getattr(exc, "validation_issues", None),
                            )
                            attempts.append(attempt)
                            self._persist_attempts(current, [attempt])
                            if (repair_used or not allow_repair or response.finish_reason == "length"
                                    or len(attempts) - provider_start >= limit):
                                break
                            issues = getattr(exc, "validation_issues", None)
                            repair = self._repair_request(request, response.content, last_code, issues)
                            if (len(repair.system_prompt) + len(repair.user_prompt)
                                    > self.settings.llm_max_input_chars):
                                break
                            repair_used = True
                            current = repair
                            continue
                        attempt = replace(attempt, pydantic_valid=True)
                        attempts.append(attempt)
                        self._persist_attempts(current, [attempt])
                        self._cache_success(cache_key, value, response)
                        return ManagedLLMResult(
                            value, response, attempts, repaired=current is not request,
                        )
        except TimeoutError as exc:
            raise LLMExhaustedError(
                "LLM_OPERATION_TIMEOUT",
                "The complete model operation exceeded its time limit",
                attempts,
            ) from exc
        raise LLMExhaustedError(
            last_code,
            "All configured model providers failed or returned invalid output",
            attempts,
        )

    async def aclose(self) -> None:
        await self.primary.aclose()
        if self.fallback is not None:
            await self.fallback.aclose()
        if self.provider_gate is not None:
            await self.provider_gate.aclose()

    def _cache_success(self, key: str, value: T, response: RawLLMResponse) -> None:
        if self.response_cache is None or not hasattr(value, "model_dump"):
            return
        try:
            self.response_cache.put(key, value.model_dump(mode="json"), response)  # type: ignore[attr-defined]
        except Exception:
            return


def create_llm_manager(
    settings: Settings,
    *,
    organization_id=None,
    primary_transport: httpx.AsyncBaseTransport | None = None,
    fallback_transport: httpx.AsyncBaseTransport | None = None,
    fallback_max_attempts: int | None = None,
    allow_repair: bool = True,
    input_token_upper_bound: Callable[[str, str, dict[str, Any]], int] | None = None,
) -> LLMManager:
    if input_token_upper_bound is None:
        from resumematch.services.llm import qwen_budget
        from resumematch.services.llm.deepseek_tokenizer import get_deepseek_tokenizer

        def provider_bound(provider: str, model: str, payload: dict[str, Any]) -> int:
            if provider == "deepseek":
                return get_deepseek_tokenizer(settings.deepseek_tokenizer_path).upper_bound(
                    provider, model, payload
                )
            return qwen_budget.input_ceiling(settings, provider, model, payload)

        input_token_upper_bound = provider_bound
    if settings.deepseek_api_key is None:
        primary: LLMProvider = UnavailableProvider(
            "deepseek", settings.deepseek_model, "LLM_PRIMARY_NOT_CONFIGURED"
        )
    else:
        primary = OpenAICompatibleProvider(
            provider_name="deepseek",
            model_name=settings.deepseek_model,
            api_key=settings.deepseek_api_key.get_secret_value(),
            base_url=settings.deepseek_base_url,
            connect_timeout_seconds=settings.llm_connect_timeout_seconds,
            read_timeout_seconds=settings.llm_read_timeout_seconds,
            total_timeout_seconds=settings.llm_total_timeout_seconds,
            transport=primary_transport,
        )
    fallback: LLMProvider | None = None
    if settings.llm_fallback_enabled:
        assert settings.llm_fallback_api_key is not None
        assert settings.llm_fallback_base_url is not None
        assert settings.llm_fallback_model is not None
        fallback = OpenAICompatibleProvider(
            provider_name=settings.llm_fallback_provider,
            model_name=settings.llm_fallback_model,
            api_key=settings.llm_fallback_api_key.get_secret_value(),
            base_url=settings.llm_fallback_base_url,
            connect_timeout_seconds=settings.llm_connect_timeout_seconds,
            read_timeout_seconds=settings.llm_read_timeout_seconds,
            total_timeout_seconds=settings.llm_total_timeout_seconds,
            transport=fallback_transport,
        )
    return LLMManager(
        settings,
        primary,
        fallback,
        fallback_max_attempts=(
            fallback_max_attempts
            if fallback_max_attempts is not None else settings.llm_fallback_max_attempts
        ),
        allow_repair=allow_repair,
        budget=PostgresLLMBudget(input_token_upper_bound=input_token_upper_bound),
        response_cache=EncryptedLLMCache(organization_id, settings) if organization_id else None,
        provider_gate=(
            RedisProviderGate(
                settings.redis_url,
                settings.llm_provider_max_concurrency,
                settings.llm_provider_requests_per_minute,
                lease_seconds=settings.llm_provider_lease_seconds,
            ) if settings.llm_provider_gate_enabled else None
        ),
        request_claims=(
            PostgresRequestAttemptClaims() if settings.llm_request_claims_enabled else None
        ),
        require_batch_budget=True,
    )
