from datetime import UTC, datetime, timedelta
import logging
import os
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from resumematch.models import LLMCallRecord, LLMCallResponse
from resumematch.models.enums import LLMCallStatus
from resumematch.services.llm.base import LLMCallAttempt, StructuredLLMRequest
from resumematch.db.session import SessionLocal
from resumematch.core.config import Settings
from resumematch.services.llm.base import RawLLMResponse
from resumematch.services.llm.response_crypto import LLMResponseCipher
from resumematch.services.llm.json_parser import StructuredOutputError, parse_json_object


logger = logging.getLogger(__name__)


def record_llm_attempts(
    session: Session,
    *,
    organization_id: UUID,
    request: StructuredLLMRequest,
    request_hash: str,
    attempts: list[LLMCallAttempt],
    resume_document_id: UUID | None = None,
    task_id: str | None = None,
    sequence_offset: int = 0,
) -> None:
    finished = datetime.now(UTC)
    for sequence, attempt in enumerate(attempts, start=sequence_offset + 1):
        if attempt.error_code in {
            "LLM_DUPLICATE_REQUEST_BLOCKED", "LLM_CALL_AUDIT_UNAVAILABLE",
            "BUDGET_EXCEEDED", "LLM_PROVIDER_GATE_UNAVAILABLE", "LLM_PROVIDER_RATE_LIMITED",
        }:
            # A rejected delivery must neither claim nor overwrite the
            # original worker's attempt, even before its transaction commits.
            continue
        latency = attempt.latency_ms or 0
        attempt_no = attempt.attempt_no or sequence
        row = session.scalar(select(LLMCallRecord).where(
            LLMCallRecord.organization_id == organization_id,
            LLMCallRecord.request_id == request.request_id,
            LLMCallRecord.provider == attempt.provider,
            LLMCallRecord.attempt_no == attempt_no,
        ).with_for_update())
        if row is not None and row.status != LLMCallStatus.IN_FLIGHT.value:
            # Only the first terminal outcome is authoritative. Recovery may
            # already have recorded worker loss by the time a late reply arrives.
            continue
        if row is None:
            row = LLMCallRecord(
                organization_id=organization_id,
                resume_document_id=resume_document_id,
                task_id=task_id,
                purpose=request.purpose,
                request_id=request.request_id,
                attempt_no=attempt_no,
                started_at=finished - timedelta(milliseconds=latency),
            )
            session.add(row)
        row.is_fallback = attempt.is_fallback
        row.fallback_reason = attempt.fallback_reason
        row.retry_delay_ms = attempt.retry_delay_ms
        row.provider = attempt.provider
        row.model = attempt.model
        row.schema_version = request.schema_version
        row.prompt_version = request.prompt_version
        row.request_hash = request_hash
        row.status = (
            LLMCallStatus.SUCCEEDED.value if attempt.status == "SUCCEEDED"
            else LLMCallStatus.UNKNOWN.value if attempt.status == "UNKNOWN"
            else LLMCallStatus.FAILED.value
        )
        row.http_status = attempt.http_status
        row.error_category = attempt.error_code
        row.latency_ms = attempt.latency_ms
        row.finished_at = finished
        row.pydantic_valid = attempt.pydantic_valid
        row.validation_issues = attempt.validation_issues
        if attempt.pydantic_valid is not None:
            response_row = session.scalar(select(LLMCallResponse).where(
                LLMCallResponse.llm_call_record_id == row.id
            ).with_for_update())
            if response_row is not None:
                response_row.pydantic_valid = attempt.pydantic_valid
                response_row.validation_issues = attempt.validation_issues
        row.prompt_tokens = attempt.prompt_tokens
        row.completion_tokens = attempt.completion_tokens
        row.cost_amount = attempt.cost_amount
        row.cost_currency = attempt.cost_currency


def make_independent_attempt_recorder(
    *,
    organization_id: UUID,
    request_hash: str,
    resume_document_id: UUID | None = None,
    task_id: str | None = None,
    settings: Settings | None = None,
    cipher: LLMResponseCipher | None = None,
):
    """Create a best-effort recorder that commits each provider segment separately."""
    sequence = 0
    if cipher is None:
        if settings is not None:
            cipher = LLMResponseCipher.from_file(settings.llm_response_encryption_key_file)
        elif os.getenv("APP_ENV", "").lower() == "test":
            # Ephemeral key is strictly for isolated tests and cannot decrypt
            # persisted data after the process exits.
            cipher = LLMResponseCipher(os.urandom(32))
        else:
            raise RuntimeError("LLM response encryption key must be configured before Provider calls")

    def begin(
        request: StructuredLLMRequest,
        *,
        provider: str,
        model: str,
        attempt_no: int,
        is_fallback: bool,
        fallback_reason: str | None,
    ) -> None:
        now = datetime.now(UTC)
        try:
            with SessionLocal() as session:
                row = session.scalar(select(LLMCallRecord).where(
                    LLMCallRecord.organization_id == organization_id,
                    LLMCallRecord.request_id == request.request_id,
                    LLMCallRecord.provider == provider,
                    LLMCallRecord.attempt_no == attempt_no,
                ).with_for_update())
                if row is None:
                    row = LLMCallRecord(
                        organization_id=organization_id,
                        resume_document_id=resume_document_id,
                        task_id=task_id,
                        purpose=request.purpose,
                        request_id=request.request_id,
                        attempt_no=attempt_no,
                        provider=provider,
                        model=model,
                        schema_version=request.schema_version,
                        prompt_version=request.prompt_version,
                        request_hash=request_hash,
                        status=LLMCallStatus.IN_FLIGHT.value,
                        started_at=now,
                    )
                    session.add(row)
                else:
                    raise RuntimeError("This Provider attempt already exists")
                row.is_fallback = is_fallback
                row.fallback_reason = fallback_reason
                row.error_category = None
                row.http_status = None
                session.commit()
        except Exception as exc:
            logger.error("LLM in-flight attempt persistence failed (%s)", type(exc).__name__)
            raise

    def record(request: StructuredLLMRequest, attempts: list[LLMCallAttempt]) -> None:
        nonlocal sequence
        if not attempts:
            return
        offset = sequence
        sequence += len(attempts)
        try:
            with SessionLocal() as session:
                record_llm_attempts(
                    session,
                    organization_id=organization_id,
                    request=request,
                    request_hash=request_hash,
                    attempts=attempts,
                    resume_document_id=resume_document_id,
                    task_id=task_id,
                    sequence_offset=offset,
                )
                session.commit()
        except Exception as exc:
            # Do not include exception text; DB driver errors can contain SQL values.
            logger.warning("LLM attempt persistence failed (%s)", type(exc).__name__)

    def persist_response(
        request: StructuredLLMRequest,
        response: RawLLMResponse,
        *, attempt_no: int,
        is_fallback: bool,
    ) -> None:
        assert cipher is not None
        with SessionLocal() as session:
            row = session.scalar(select(LLMCallRecord).where(
                LLMCallRecord.organization_id == organization_id,
                LLMCallRecord.request_id == request.request_id,
                LLMCallRecord.provider == response.provider,
                LLMCallRecord.attempt_no == attempt_no,
            ).with_for_update())
            if row is None or row.status != LLMCallStatus.IN_FLIGHT.value:
                raise RuntimeError("Provider attempt is not in a persistable state")
            aad = cipher.aad(
                call_id=str(row.id), task_id=row.task_id,
                provider=response.provider, model=response.model,
            )
            encrypted = cipher.encrypt(response.content, aad=aad)
            now = datetime.now(UTC)
            retention_days = settings.llm_response_retention_days if settings else 7
            response_row = LLMCallResponse(
                llm_call_record_id=row.id,
                nonce=encrypted.nonce,
                ciphertext=encrypted.ciphertext,
                response_sha256=encrypted.sha256,
                storage_location=f"postgresql://llm_call_responses/{row.id}",
                json_valid=None,
                created_at=now,
                expires_at=now + timedelta(days=retention_days),
            )
            session.add(response_row)
            row.http_status = response.http_status
            row.latency_ms = response.latency_ms
            row.prompt_tokens = response.prompt_tokens
            row.completion_tokens = response.completion_tokens
            row.finished_at = now
            session.commit()
            call_id = row.id
        # The ciphertext is committed before any JSON/Pydantic parsing begins.
        try:
            parse_json_object(response.content)
            json_valid = True
        except (StructuredOutputError, ValueError, TypeError):
            json_valid = False
        with SessionLocal() as session:
            response_row = session.scalar(select(LLMCallResponse).where(
                LLMCallResponse.llm_call_record_id == call_id
            ).with_for_update())
            call_row = session.get(LLMCallRecord, call_id, with_for_update=True)
            if response_row is None or call_row is None:
                raise RuntimeError("Persisted Provider response metadata is missing")
            response_row.json_valid = json_valid
            call_row.json_valid = json_valid
            session.commit()

    record.begin_attempt = begin  # type: ignore[attr-defined]
    record.persist_response = persist_response  # type: ignore[attr-defined]
    return record
