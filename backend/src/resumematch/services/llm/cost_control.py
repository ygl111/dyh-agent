"""Persistent cost reservations and encrypted, tenant-scoped successful-result cache."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from resumematch.core.config import Settings
from resumematch.core.security import DataProtector
from resumematch.db.session import SessionLocal
from resumematch.models import (
    BatchJob, LLMBudgetReservation, LLMRequestAttemptClaim, LLMResponseCache,
)
from resumematch.services.llm.base import LLMProviderError, RawLLMResponse, StructuredLLMRequest
from resumematch.services.llm import qwen_budget


class BudgetExceeded(LLMProviderError):
    def __init__(self, message: str = "The batch LLM budget or request cap is exhausted") -> None:
        super().__init__("BUDGET_EXCEEDED", message, retryable=False)


class DuplicateModelAttempt(LLMProviderError):
    def __init__(self) -> None:
        super().__init__(
            "LLM_DUPLICATE_REQUEST_BLOCKED",
            "This logical provider attempt was already claimed; automatic duplicate billing is blocked",
            retryable=False,
        )


def estimate_request_reservation(
    request: StructuredLLMRequest, input_rate: Decimal, output_rate: Decimal,
    *, input_tokens_upper_bound: int | None,
) -> Decimal:
    """Reserve against the complete-payload tokenizer estimate plus its margin.

    This is an application-side estimate, not a provider invoice guarantee.
    Byte length is deliberately not accepted as a production token estimate.
    The caller must provide a Provider/model-specific count that includes both
    messages and protocol framing, plus the configured safety margin. Without
    it, no paid request may start.
    """
    if input_tokens_upper_bound is None or input_tokens_upper_bound < 0:
        raise BudgetExceeded(
            "A verified Provider tokenizer upper bound is required before HTTP"
        )
    return (
        Decimal(input_tokens_upper_bound) * input_rate
        + Decimal(request.max_output_tokens) * output_rate
    ) / Decimal(1_000_000)


class PostgresRequestAttemptClaims:
    """Claim each physical attempt before HTTP so Celery redelivery cannot resend it."""

    def claim(self, request_id: str, provider: str, model: str, attempt_no: int) -> None:
        key = hashlib.sha256(
            f"{request_id}|{provider}|{attempt_no}".encode()
        ).hexdigest()
        with SessionLocal() as session:
            session.add(LLMRequestAttemptClaim(
                idempotency_key=key, request_id=request_id, provider=provider,
                model=model, attempt_no=attempt_no,
            ))
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise DuplicateModelAttempt() from exc


def build_batch_budget_config(settings: Settings) -> dict[str, Any]:
    if settings.llm_batch_max_http_requests is None:
        raise ValueError("LLM_BATCH_MAX_HTTP_REQUESTS is required before batch upload")
    providers: dict[str, Any] = {}
    required = [("deepseek", settings.deepseek_model, settings.deepseek_currency,
                 settings.deepseek_input_price_per_million,
                 settings.deepseek_output_price_per_million, settings.deepseek_batch_budget)]
    if settings.llm_fallback_enabled:
        required.append((settings.llm_fallback_provider, settings.llm_fallback_model or "",
                         settings.fallback_currency, settings.fallback_input_price_per_million,
                         settings.fallback_output_price_per_million, settings.fallback_batch_budget))
    for name, model, currency, input_rate, output_rate, cap in required:
        if not all((model, currency, input_rate is not None, output_rate is not None, cap is not None)):
            raise ValueError(f"Complete budget, currency and token prices are required for {name}")
        if input_rate <= 0 or output_rate <= 0 or cap <= 0:
            raise ValueError(f"Positive budget and token prices are required for {name}")
        if name in providers:
            raise ValueError("Primary and fallback must have distinct provider names")
        if name != "deepseek" and not qwen_budget.supported(settings):
            raise ValueError("Unsupported fallback endpoint, model or tariff")
        providers[name] = {
            "model": model,
            "currency": currency,
            "input_price_per_million": str(input_rate),
            "output_price_per_million": str(output_rate),
            "budget": str(cap),
            "reserved": "0",
            "spent": "0",
            "http_requests": 0,
        }
    return {"max_http_requests": settings.llm_batch_max_http_requests,
            "http_requests": 0, "providers": providers}


class PostgresLLMBudget:
    """Row-locked reservations make concurrent Worker budget checks atomic."""

    def __init__(
        self,
        input_token_upper_bound: Callable[[str, str, dict[str, Any]], int] | None = None,
    ) -> None:
        # The production counter dispatches by provider. No counter means no HTTP.
        self.input_token_upper_bound = input_token_upper_bound

    def reserve(
        self, *, batch_id: str, request_id: str, provider: str, model: str,
        attempt_no: int, request: StructuredLLMRequest,
    ) -> UUID:
        key = hashlib.sha256(
            f"{batch_id}|{request_id}|{provider}|{attempt_no}".encode()
        ).hexdigest()
        with SessionLocal() as session:
            batch = session.scalar(
                select(BatchJob).where(BatchJob.id == UUID(batch_id)).with_for_update()
            )
            if batch is None or not batch.llm_budget_config:
                raise BudgetExceeded("No approved LLM budget is configured for this batch")
            existing = session.scalar(
                select(LLMBudgetReservation).where(
                    LLMBudgetReservation.idempotency_key == key
                )
            )
            if existing is not None:
                raise DuplicateModelAttempt()
            config = dict(batch.llm_budget_config)
            if int(config.get("http_requests", 0)) >= int(config["max_http_requests"]):
                raise BudgetExceeded("The batch HTTP request cap is exhausted")
            provider_config = dict(config.get("providers", {}).get(provider) or {})
            if provider_config.get("model") != model:
                raise BudgetExceeded("The configured budget does not match the active provider model")
            input_rate = Decimal(provider_config["input_price_per_million"])
            output_rate = Decimal(provider_config["output_price_per_million"])
            if input_rate <= 0 or output_rate <= 0:
                raise BudgetExceeded("The batch has invalid Provider prices")
            if provider == "qwen" and not qwen_budget.valid_tariff(
                provider_config.get("currency"), input_rate, output_rate
            ):
                raise BudgetExceeded("The batch does not match the verified Qwen tariff")
            if provider_config.get("over_budget"):
                raise BudgetExceeded("A previous settlement exceeded its reservation")
            if self.input_token_upper_bound is None:
                raise BudgetExceeded(
                    "No verified tokenizer is configured for this Provider/model"
                )
            payload = request.provider_payload(model)
            try:
                input_tokens = self.input_token_upper_bound(provider, model, payload)
            except Exception as exc:
                raise BudgetExceeded(
                    "The configured tokenizer cannot safely count this Provider/model request"
                ) from exc
            reserve = estimate_request_reservation(
                request, input_rate, output_rate,
                input_tokens_upper_bound=input_tokens,
            )
            budget = Decimal(provider_config["budget"])
            reserved = Decimal(provider_config.get("reserved", "0"))
            spent = Decimal(provider_config.get("spent", "0"))
            from resumematch.services.llm.deepseek_tokenizer import max_input_tokens_for_budget

            allowed_input_tokens = max_input_tokens_for_budget(
                remaining_budget=budget - reserved - spent,
                input_price_per_million=input_rate,
                output_price_per_million=output_rate,
                output_tokens=request.max_output_tokens,
                # The tokenizer callback already returns token count plus its
                # safety margin, so do not subtract that margin a second time.
                safety_margin_tokens=0,
            )
            if input_tokens > allowed_input_tokens:
                raise BudgetExceeded("The request input token upper bound exceeds the remaining batch budget")
            if spent + reserved + reserve > budget:
                raise BudgetExceeded()
            provider_config["reserved"] = str(reserved + reserve)
            provider_config["http_requests"] = int(provider_config.get("http_requests", 0)) + 1
            config["providers"] = {**config["providers"], provider: provider_config}
            config["http_requests"] = int(config.get("http_requests", 0)) + 1
            batch.llm_budget_config = config
            batch.llm_http_request_count += 1
            reservation_id = uuid4()
            session.add(LLMBudgetReservation(
                id=reservation_id, batch_job_id=batch.id, provider=provider, model=model,
                idempotency_key=key, status="RESERVED", reserved_amount=reserve,
                currency=provider_config["currency"],
            ))
            session.commit()
            return reservation_id

    def mark_unknown(self, reservation_id: UUID) -> None:
        """Keep the full amount reserved while a timed-out call is reconciled."""
        with SessionLocal() as session:
            reservation = session.scalar(
                select(LLMBudgetReservation).where(
                    LLMBudgetReservation.id == reservation_id
                ).with_for_update()
            )
            if reservation is None:
                raise RuntimeError("LLM budget reservation disappeared")
            if reservation.status == "SETTLED":
                return
            batch = session.scalar(
                select(BatchJob).where(
                    BatchJob.id == reservation.batch_job_id
                ).with_for_update()
            )
            if batch is None or not batch.llm_budget_config:
                raise RuntimeError("LLM batch budget disappeared")
            # The reservation remains in RESERVED and its amount remains in the
            # provider's aggregate `reserved` field until explicit reconciliation.
            session.commit()

    def settle(
        self, reservation_id: UUID, prompt_tokens: int | None, completion_tokens: int | None,
    ) -> tuple[Decimal, str]:
        with SessionLocal() as session:
            reservation = session.scalar(
                select(LLMBudgetReservation).where(
                    LLMBudgetReservation.id == reservation_id
                ).with_for_update()
            )
            if reservation is None:
                raise RuntimeError("LLM budget reservation disappeared")
            batch = session.scalar(
                select(BatchJob).where(BatchJob.id == reservation.batch_job_id).with_for_update()
            )
            if batch is None or not batch.llm_budget_config:
                raise RuntimeError("LLM batch budget disappeared")
            if reservation.status == "SETTLED":
                return Decimal(reservation.charged_amount or 0), reservation.currency
            config = dict(batch.llm_budget_config)
            provider_config = dict(config["providers"][reservation.provider])
            reserved = Decimal(reservation.reserved_amount)
            input_rate = Decimal(provider_config["input_price_per_million"])
            output_rate = Decimal(provider_config["output_price_per_million"])
            if (type(prompt_tokens) is not int or type(completion_tokens) is not int
                    or prompt_tokens < 0 or completion_tokens < 0):
                prompt_tokens = completion_tokens = None
                charged = reserved  # Unknown usage is charged at the full reserved ceiling.
            else:
                charged = (
                    Decimal(prompt_tokens) * input_rate
                    + Decimal(completion_tokens) * output_rate
                ) / Decimal(1_000_000)
            provider_config["reserved"] = str(max(Decimal("0"), Decimal(provider_config["reserved"]) - reserved))
            provider_config["spent"] = str(Decimal(provider_config["spent"]) + charged)
            if charged > reserved:
                provider_config["over_budget"] = True
            config["providers"] = {**config["providers"], reservation.provider: provider_config}
            batch.llm_budget_config = config
            reservation.status = "SETTLED"
            reservation.charged_amount = charged
            reservation.prompt_tokens = prompt_tokens
            reservation.completion_tokens = completion_tokens
            reservation.settled_at = datetime.now(UTC)
            session.commit()
            return charged, reservation.currency


class EncryptedLLMCache:
    def __init__(self, organization_id: UUID, settings: Settings) -> None:
        self.organization_id = organization_id
        self.protector = DataProtector.from_settings(settings)
        self.ttl_days = settings.llm_response_cache_days

    def get(self, key: str) -> tuple[dict[str, Any], str, str] | None:
        with SessionLocal() as session:
            item = session.scalar(select(LLMResponseCache).where(
                LLMResponseCache.organization_id == self.organization_id,
                LLMResponseCache.cache_key == key,
                LLMResponseCache.expires_at > datetime.now(UTC),
            ))
            if item is None:
                return None
            payload = json.loads(self.protector.decrypt_text(item.payload_enc))
            return payload, item.provider, item.model

    def put(self, key: str, value: dict[str, Any], response: RawLLMResponse) -> None:
        now = datetime.now(UTC)
        with SessionLocal() as session:
            existing = session.scalar(select(LLMResponseCache).where(
                LLMResponseCache.organization_id == self.organization_id,
                LLMResponseCache.cache_key == key,
            ).with_for_update())
            encrypted = self.protector.encrypt_text(json.dumps(value, ensure_ascii=False))
            if existing is None:
                session.add(LLMResponseCache(
                    organization_id=self.organization_id, cache_key=key,
                    payload_enc=encrypted, provider=response.provider, model=response.model,
                    created_at=now, expires_at=now + timedelta(days=self.ttl_days),
                ))
            else:
                existing.payload_enc = encrypted
                existing.provider = response.provider
                existing.model = response.model
                existing.created_at = now
                existing.expires_at = now + timedelta(days=self.ttl_days)
            session.commit()
