from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from resumematch.db.session import SessionLocal
from resumematch.models import OutboxEvent, ProcessingTask
from resumematch.models.enums import OutboxStatus
from resumematch.tasks.celery_app import celery_app
from resumematch.tasks.resumes import process_resume_document_task
from resumematch.tasks.matching import process_match_run_task


MAX_OUTBOX_ATTEMPTS = 3


def dispatch_event_now(event_id: UUID) -> bool:
    with SessionLocal() as session:
        event = session.scalar(
            select(OutboxEvent)
            .where(OutboxEvent.id == event_id)
            .with_for_update(skip_locked=True)
        )
        if event is None:
            # Another concurrent publisher holds the row lock or event was deleted.
            return False
        if event.status in {OutboxStatus.PUBLISHED.value, OutboxStatus.FAILED.value}:
            return event.status == OutboxStatus.PUBLISHED.value
        try:
            if event.event_type == "MATCH_REQUESTED":
                result = process_match_run_task.apply_async(
                    args=[event.payload["match_run_id"]], task_id=str(event.id), queue="matching"
                )
            elif event.event_type == "RESUME_PARSE_REQUESTED":
                result = process_resume_document_task.apply_async(
                    args=[event.payload["document_id"], int(event.payload["generation"])],
                    task_id=str(event.id), queue="documents",
                )
            else:
                event.status = OutboxStatus.FAILED.value
                event.attempt_count += 1
                event.error_detail_safe = "Unsupported outbox event type"
                session.commit()
                return False
        except Exception:
            event.attempt_count += 1
            if event.attempt_count >= MAX_OUTBOX_ATTEMPTS:
                event.status = OutboxStatus.FAILED.value
                event.error_detail_safe = "Task dispatch exhausted retry limit (dead-lettered)"
            else:
                event.error_detail_safe = "Task dispatch failed"
            session.commit()
            return False
        event.status = OutboxStatus.PUBLISHED.value
        event.published_at = datetime.now(UTC)
        event.attempt_count += 1
        event.error_detail_safe = None
        if event.event_type != "MATCH_REQUESTED":
            task = session.scalar(
                select(ProcessingTask).where(
                    ProcessingTask.resume_document_id == event.aggregate_id,
                    ProcessingTask.generation == int(event.payload["generation"]),
                )
            )
            if task is not None:
                task.celery_task_id = result.id
        session.commit()
        return True


@celery_app.task(name="resumematch.publish_outbox_events")
def publish_outbox_events(limit: int = 100) -> int:
    with SessionLocal() as session:
        ids = list(
            session.scalars(
                select(OutboxEvent.id)
                .where(OutboxEvent.status == OutboxStatus.PENDING.value)
                .order_by(OutboxEvent.attempt_count.asc(), OutboxEvent.created_at.asc())
                .limit(limit)
            )
        )
    published = 0
    for event_id in ids:
        if dispatch_event_now(event_id):
            published += 1
    return published

