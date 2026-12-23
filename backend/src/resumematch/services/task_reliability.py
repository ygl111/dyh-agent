from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from resumematch.core.config import Settings
from resumematch.models import LLMCallRecord, OutboxEvent, ProcessingTask, ResumeDocument
from resumematch.models.enums import LLMCallStatus, OutboxStatus, ProcessingStatus
from resumematch.services.processing import set_terminal_state


def recover_stuck_tasks(
    session: Session,
    settings: Settings,
    *,
    limit: int = 100,
    now: datetime | None = None,
) -> list[ProcessingTask]:
    now = now or datetime.now(UTC)
    candidates = list(session.scalars(
        select(ProcessingTask)
        .where(
            ProcessingTask.status == ProcessingStatus.PROCESSING.value,
            ProcessingTask.lease_expires_at.is_not(None),
            ProcessingTask.lease_expires_at < now,
        )
        .order_by(ProcessingTask.lease_expires_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ))
    recovered: list[ProcessingTask] = []
    for task in candidates:
        uncertain_provider_calls = list(session.scalars(
            select(LLMCallRecord)
            .where(
                LLMCallRecord.resume_document_id == task.resume_document_id,
                LLMCallRecord.status == LLMCallStatus.IN_FLIGHT.value,
            )
            .with_for_update()
        ))
        for call in uncertain_provider_calls:
            call.status = LLMCallStatus.UNKNOWN.value
            call.error_category = "WORKER_LOST_PROVIDER_RESPONSE_UNKNOWN"
            call.finished_at = now
        if task.recovered_count >= settings.processing_max_recoveries:
            set_terminal_state(
                session,
                task.resume_document_id,
                task.generation,
                ProcessingStatus.FAILED,
                "WORKER_RECOVERY_EXHAUSTED",
                "The task exceeded its worker recovery limit",
            )
            continue
        recovered.append(task)
        task.status = ProcessingStatus.PENDING.value
        task.current_step = "RECOVERED_QUEUED"
        task.recovered_count += 1
        task.lease_expires_at = None
        task.heartbeat_at = now
        task.error_code = "WORKER_LEASE_EXPIRED"
        task.error_detail_safe = "Recovered after the worker processing lease expired"
        document = session.get(ResumeDocument, task.resume_document_id)
        if document is not None:
            document.status = ProcessingStatus.PENDING.value
            document.error_code = None
            document.error_detail_safe = None
        session.add(OutboxEvent(
            aggregate_type="RESUME_DOCUMENT",
            aggregate_id=task.resume_document_id,
            event_type="RESUME_PARSE_REQUESTED",
            payload={
                "document_id": str(task.resume_document_id),
                "generation": task.generation,
                "recovered": True,
            },
            status=OutboxStatus.PENDING.value,
        ))
    session.commit()
    return recovered


def reliability_report(session: Session) -> dict[str, int | float | None]:
    tasks = list(session.scalars(select(ProcessingTask)))
    calls = list(session.scalars(select(LLMCallRecord)))
    successful = sum(task.status == ProcessingStatus.SUCCEEDED.value for task in tasks)
    failed = sum(task.status == ProcessingStatus.FAILED.value for task in tasks)
    task_retry_count = sum(max(task.attempt_count - 1, 0) for task in tasks)
    model_retry_count = sum(call.retry_delay_ms is not None for call in calls)
    degraded = sum(task.degraded for task in tasks)
    recovered = sum(task.recovered_count for task in tasks)
    durations = [task.duration_ms for task in tasks if task.duration_ms is not None]
    fallback_takeovers = len(list(session.scalars(select(LLMCallRecord.id).where(
        LLMCallRecord.is_fallback.is_(True),
        LLMCallRecord.status == LLMCallStatus.SUCCEEDED.value,
    ))))
    unknown_provider_calls = session.scalar(select(func.count()).select_from(LLMCallRecord).where(
        LLMCallRecord.status == LLMCallStatus.UNKNOWN.value,
    )) or 0
    return {
        "total_tasks": len(tasks),
        "successful_tasks": successful,
        "failed_tasks": failed,
        "retry_count": task_retry_count + model_retry_count,
        "task_retry_count": task_retry_count,
        "model_retry_count": model_retry_count,
        "fallback_takeovers": fallback_takeovers,
        "unknown_provider_calls": int(unknown_provider_calls),
        "degraded_tasks": degraded,
        "average_duration_ms": (
            round(sum(durations) / len(durations), 2) if durations else None
        ),
        "recovered_tasks": recovered,
    }
