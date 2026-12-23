import random
from uuid import UUID

from sqlalchemy.exc import OperationalError
from billiard.exceptions import SoftTimeLimitExceeded

from resumematch.core.config import get_settings
from resumematch.services.processing import mark_task_retry_exhausted
from resumematch.services.processing import process_resume_document as process_service
from resumematch.tasks.celery_app import celery_app


settings = get_settings()


@celery_app.task(
    bind=True,
    name="resumematch.process_resume_document",
    acks_late=True,
    reject_on_worker_lost=True,
    soft_time_limit=settings.resume_task_soft_time_limit_seconds,
    time_limit=settings.resume_task_hard_time_limit_seconds,
    max_retries=2,
)
def process_resume_document_task(self: object, document_id: str, generation: int) -> str:
    parsed_id = UUID(document_id)
    try:
        return process_service(parsed_id, generation)
    except (OperationalError, SoftTimeLimitExceeded) as exc:
        retries = self.request.retries  # type: ignore[attr-defined]
        if retries >= 2:
            mark_task_retry_exhausted(parsed_id, generation)
            raise
        delay = random.uniform(0, min(8.0, 0.5 * 2 ** retries))
        raise self.retry(exc=exc, countdown=delay, max_retries=2)  # type: ignore[attr-defined]

