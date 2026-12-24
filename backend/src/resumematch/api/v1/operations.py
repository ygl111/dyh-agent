from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from resumematch.api.deps import AppSettings, CurrentUser, DbSession
from resumematch.core.security import DataProtector
from resumematch.models import Job, LLMCallRecord, LLMCallResponse, MatchRun, ProcessingTask, ResumeDocument
from resumematch.services.llm import qwen_budget
from resumematch.services.llm.deepseek_tokenizer import EXPECTED_MODEL_ALIAS
from resumematch.models.enums import JobStatus, LLMCallStatus, ProcessingStatus
from resumematch.schemas.operations import (
    DashboardSummaryResponse,
    ModelServiceStatusResponse,
    ModelSwitchRecord,
    ProviderStatus,
    ProcessingTaskItem,
    ProcessingTaskListResponse,
    TaskSummary,
)


router = APIRouter(prefix="/operations", tags=["operations"])


def _count(session: DbSession, model: object, *filters: object) -> int:
    return int(session.scalar(select(func.count()).select_from(model).where(*filters)) or 0)


@router.get("/dashboard", response_model=DashboardSummaryResponse)
def dashboard(session: DbSession, user: CurrentUser) -> DashboardSummaryResponse:
    resume_filters = (
        ResumeDocument.organization_id == user.organization_id,
        ResumeDocument.deleted_at.is_(None),
    )
    resume_total = _count(session, ResumeDocument, *resume_filters)
    resume_parsed = _count(
        session,
        ResumeDocument,
        *resume_filters,
        ResumeDocument.status.in_([
            ProcessingStatus.SUCCEEDED.value,
            ProcessingStatus.PARTIAL.value,
        ]),
    )
    resume_failed = _count(
        session, ResumeDocument, *resume_filters,
        ResumeDocument.status == ProcessingStatus.FAILED.value,
    )
    job_total = _count(
        session,
        Job,
        Job.organization_id == user.organization_id,
        Job.deleted_at.is_(None),
        Job.status == JobStatus.ACTIVE.value,
    )
    match_completed = _count(
        session,
        MatchRun,
        MatchRun.organization_id == user.organization_id,
        MatchRun.status.in_([ProcessingStatus.SUCCEEDED.value, ProcessingStatus.PARTIAL.value]),
    )
    resume_review = _count(
        session,
        ResumeDocument,
        *resume_filters,
        ResumeDocument.status.in_([
            ProcessingStatus.NEEDS_REVIEW.value,
            ProcessingStatus.OCR_REQUIRED.value,
        ]),
    )
    match_review = _count(
        session,
        MatchRun,
        MatchRun.organization_id == user.organization_id,
        MatchRun.explanation_status == ProcessingStatus.NEEDS_REVIEW.value,
    )
    return DashboardSummaryResponse(
        resume_total=resume_total,
        resume_parsed=resume_parsed,
        resume_failed=resume_failed,
        job_total=job_total,
        match_completed=match_completed,
        needs_review=resume_review + match_review,
    )


@router.get("/tasks", response_model=ProcessingTaskListResponse)
def tasks(
    session: DbSession,
    settings: AppSettings,
    user: CurrentUser,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ProcessingTaskListResponse:
    latest = (
        select(
            ProcessingTask.resume_document_id.label("resume_id"),
            func.max(ProcessingTask.generation).label("generation"),
        )
        .where(ProcessingTask.organization_id == user.organization_id)
        .group_by(ProcessingTask.resume_document_id)
        .subquery()
    )
    query = (
        select(ProcessingTask, ResumeDocument)
        .join(
            latest,
            (latest.c.resume_id == ProcessingTask.resume_document_id)
            & (latest.c.generation == ProcessingTask.generation),
        )
        .join(ResumeDocument, ResumeDocument.id == ProcessingTask.resume_document_id)
        .where(
            ProcessingTask.organization_id == user.organization_id,
            ResumeDocument.deleted_at.is_(None),
        )
    )
    rows = list(session.execute(
        query.order_by(ProcessingTask.updated_at.desc(), ProcessingTask.id.desc())
        .offset(offset)
        .limit(limit)
    ))
    status_counts = dict(
        session.execute(
            select(ProcessingTask.status, func.count(ProcessingTask.id))
            .join(
                latest,
                (latest.c.resume_id == ProcessingTask.resume_document_id)
                & (latest.c.generation == ProcessingTask.generation),
            )
            .join(ResumeDocument, ResumeDocument.id == ProcessingTask.resume_document_id)
            .where(
                ProcessingTask.organization_id == user.organization_id,
                ResumeDocument.deleted_at.is_(None),
            )
            .group_by(ProcessingTask.status)
        ).all()
    )
    total_tasks = int(sum(status_counts.values()))
    protector = DataProtector.from_settings(settings)
    count_status = lambda key: int(status_counts.get(key, 0))
    return ProcessingTaskListResponse(
        summary=TaskSummary(
            total=total_tasks,
            pending=count_status(ProcessingStatus.PENDING.value),
            processing=count_status(ProcessingStatus.PROCESSING.value),
            succeeded=count_status(ProcessingStatus.SUCCEEDED.value),
            partial=count_status(ProcessingStatus.PARTIAL.value),
            failed=count_status(ProcessingStatus.FAILED.value),
            needs_review=count_status(ProcessingStatus.NEEDS_REVIEW.value),
            ocr_required=count_status(ProcessingStatus.OCR_REQUIRED.value),
        ),
        items=[ProcessingTaskItem(
            id=task.id,
            resume_id=document.id,
            filename=protector.decrypt_text(document.original_filename_enc),
            generation=task.generation,
            status=task.status,
            current_step=task.current_step,
            attempt_count=task.attempt_count,
            recovered_count=task.recovered_count,
            degraded=task.degraded,
            duration_ms=task.duration_ms,
            error_code=task.error_code,
            error_detail=task.error_detail_safe,
            created_at=task.created_at,
            updated_at=task.updated_at,
        ) for task, document in rows],
        total=total_tasks,
        offset=offset,
        limit=limit,
    )


@router.get("/model-status", response_model=ModelServiceStatusResponse)
def model_status(
    session: DbSession, settings: AppSettings, user: CurrentUser
) -> ModelServiceStatusResponse:
    since = datetime.now(UTC) - timedelta(hours=24)
    base = LLMCallRecord.organization_id == user.organization_id
    latest = session.scalar(select(LLMCallRecord).where(base).order_by(
        LLMCallRecord.started_at.desc(), LLMCallRecord.id.desc()
    ).limit(1))
    recent_failure = session.scalar(select(LLMCallRecord).where(
        base, LLMCallRecord.status == LLMCallStatus.FAILED.value,
    ).order_by(LLMCallRecord.started_at.desc(), LLMCallRecord.id.desc()).limit(1))
    timeouts = _count(
        session,
        LLMCallRecord,
        base,
        LLMCallRecord.started_at >= since,
        LLMCallRecord.error_category.in_(["LLM_REQUEST_TIMEOUT", "LLM_OPERATION_TIMEOUT"]),
    )
    retries = _count(
        session,
        LLMCallRecord,
        base,
        LLMCallRecord.started_at >= since,
        LLMCallRecord.retry_delay_ms.is_not(None),
    )
    switch_rows = list(session.scalars(select(LLMCallRecord).where(
        base, LLMCallRecord.is_fallback.is_(True),
    ).order_by(LLMCallRecord.started_at.desc()).limit(20)))
    providers = []
    for fallback in (False, True):
        name = settings.llm_fallback_provider if fallback else "deepseek"
        model = settings.llm_fallback_model if fallback else settings.deepseek_model
        key = settings.llm_fallback_api_key if fallback else settings.deepseek_api_key
        currency = settings.fallback_currency if fallback else settings.deepseek_currency
        limit = settings.fallback_batch_budget if fallback else settings.deepseek_batch_budget
        mode = None
        if limit and settings.llm_batch_max_http_requests:
            if fallback and qwen_budget.supported(settings):
                mode = "CONTEXT_CEILING"
            elif (not fallback and model == EXPECTED_MODEL_ALIAS and currency
                  and settings.deepseek_input_price_per_million
                  and settings.deepseek_output_price_per_million):
                mode = "LOCAL_TOKENIZER"
        filters = (base, LLMCallRecord.is_fallback.is_(fallback),
                   LLMCallRecord.provider == name, LLMCallRecord.model == model)
        last = session.scalar(select(LLMCallRecord).where(*filters).order_by(
            LLMCallRecord.started_at.desc(), LLMCallRecord.id.desc()
        ).limit(1))
        providers.append(ProviderStatus(
            provider=name, model=model, is_fallback=fallback,
            key_configured=bool(key and key.get_secret_value().strip()),
            enabled=settings.llm_requests_enabled and (not fallback or settings.llm_fallback_enabled),
            max_attempts=settings.llm_fallback_max_attempts if fallback else settings.llm_max_attempts,
            budget_mode=mode, budget_currency=currency, batch_limit=str(limit) if limit else None,
            latest_status=last.status if last else None,
            latest_latency_ms=last.latency_ms if last else None,
            latest_at=(last.finished_at or last.started_at) if last else None,
            latest_error=last.error_category if last else None,
            latest_http=last.http_status if last else None,
            latest_valid=last.pydantic_valid if last else None,
            takeover_count=_count(session, LLMCallRecord, *filters) if fallback else None,
            valid_takeovers=_count(session, LLMCallRecord, *filters,
                                   LLMCallRecord.status == "SUCCEEDED",
                                   LLMCallRecord.pydantic_valid.is_(True)) if fallback else None,
        ))
    return ModelServiceStatusResponse(
        providers=providers, max_http_requests=settings.llm_batch_max_http_requests,
        unknown_count=_count(session, LLMCallRecord, base, LLMCallRecord.status == "UNKNOWN"),
        encrypted_unexpired=session.scalar(select(func.count()).select_from(LLMCallResponse)
            .join(LLMCallRecord, LLMCallRecord.id == LLMCallResponse.llm_call_record_id)
            .where(base, LLMCallResponse.expires_at > datetime.now(UTC))) or 0,
        primary_model=settings.deepseek_model,
        fallback_configured=settings.llm_fallback_enabled,
        fallback_provider=(settings.llm_fallback_provider if settings.llm_fallback_enabled else None),
        fallback_model=(settings.llm_fallback_model if settings.llm_fallback_enabled else None),
        latest_call_succeeded=(
            latest.status == LLMCallStatus.SUCCEEDED.value and latest.pydantic_valid is not False
            if latest and latest.status in {"SUCCEEDED", "FAILED"} else None
        ),
        latest_call_at=latest.finished_at or latest.started_at if latest else None,
        recent_timeout_count=timeouts,
        recent_retry_count=retries,
        recent_failure_code=recent_failure.error_category if recent_failure else None,
        recent_failure_at=recent_failure.finished_at or recent_failure.started_at
        if recent_failure else None,
        switches=[ModelSwitchRecord(
            request_id=value.request_id,
            purpose=value.purpose,
            provider=value.provider,
            model=value.model,
            reason=value.fallback_reason,
            status=value.status,
            latency_ms=value.latency_ms,
            http_status=value.http_status,
            pydantic_valid=value.pydantic_valid,
            occurred_at=value.finished_at or value.started_at,
        ) for value in switch_rows],
    )
