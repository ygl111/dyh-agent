from resumematch.core.config import get_settings
from resumematch.db.session import SessionLocal
from resumematch.services.task_reliability import recover_stuck_tasks
from resumematch.tasks.celery_app import celery_app
from resumematch.tools.llm_diagnostics import purge_expired_responses


@celery_app.task(name="resumematch.recover_stuck_processing_tasks")
def recover_stuck_processing_tasks(limit: int = 100) -> int:
    with SessionLocal() as session:
        return len(recover_stuck_tasks(session, get_settings(), limit=limit))


@celery_app.task(name="resumematch.purge_expired_llm_responses")
def purge_expired_llm_responses() -> int:
    return purge_expired_responses()
