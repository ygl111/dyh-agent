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
    task_row = session.execute(
        select(
            func.count(ProcessingTask.id),
            func.count(ProcessingTask.id).filter(
                ProcessingTask.status == ProcessingStatus.SUCCEEDED.value
            ),
            func.count(ProcessingTask.id).filter(
                ProcessingTask.status == ProcessingStatus.FAILED.value
            ),
            func.coalesce(
                func.sum(ProcessingTask.attempt_count - 1).filter(ProcessingTask.attempt_count > 1),
                0,
            ),
            func.count(ProcessingTask.id).filter(ProcessingTask.degraded.is_(True)),
            func.coalesce(func.sum(ProcessingTask.recovered_count), 0),
            func.avg(ProcessingTask.duration_ms),
        )
    ).one()

    call_row = session.execute(
        select(
            func.count(LLMCallRecord.id).filter(LLMCallRecord.retry_delay_ms.is_not(None)),
            func.count(LLMCallRecord.id).filter(
                LLMCallRecord.is_fallback.is_(True),
                LLMCallRecord.status == LLMCallStatus.SUCCEEDED.value,
            ),
            func.count(LLMCallRecord.id).filter(
                LLMCallRecord.status == LLMCallStatus.UNKNOWN.value
            ),
        )
    ).one()

    total_tasks = int(task_row[0] or 0)
    successful = int(task_row[1] or 0)
    failed = int(task_row[2] or 0)
    task_retry_count = int(task_row[3] or 0)
    degraded = int(task_row[4] or 0)
    recovered = int(task_row[5] or 0)
    avg_duration = round(float(task_row[6]), 2) if task_row[6] is not None else None

    model_retry_count = int(call_row[0] or 0)
    fallback_takeovers = int(call_row[1] or 0)
    unknown_provider_calls = int(call_row[2] or 0)

    return {
        "total_tasks": total_tasks,
        "successful_tasks": successful,
        "failed_tasks": failed,
        "retry_count": task_retry_count + model_retry_count,
        "task_retry_count": task_retry_count,
        "model_retry_count": model_retry_count,
        "fallback_takeovers": fallback_takeovers,
        "unknown_provider_calls": unknown_provider_calls,
        "degraded_tasks": degraded,
        "average_duration_ms": avg_duration,
        "recovered_tasks": recovered,
    }
