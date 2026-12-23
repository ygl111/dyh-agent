from celery import Celery

from resumematch.core.config import get_settings


settings = get_settings()
celery_app = Celery(
    "resumematch",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=[
        "resumematch.tasks.resumes", "resumematch.tasks.matching",
        "resumematch.tasks.outbox", "resumematch.tasks.maintenance",
    ],
)
celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
    result_expires=3600,
    task_always_eager=settings.celery_task_always_eager,
    task_eager_propagates=True,
    task_routes={
        "resumematch.process_resume_document": {"queue": "documents"},
        "resumematch.process_match_run": {"queue": "matching"},
        "resumematch.publish_outbox_events": {"queue": "maintenance"},
        "resumematch.recover_stuck_processing_tasks": {"queue": "maintenance"},
        "resumematch.purge_expired_llm_responses": {"queue": "maintenance"},
    },
    beat_schedule={
        "publish-resume-outbox-every-10-seconds": {
            "task": "resumematch.publish_outbox_events",
            "schedule": 10.0,
        },
        "recover-stuck-processing-every-60-seconds": {
            "task": "resumematch.recover_stuck_processing_tasks",
            "schedule": 60.0,
        },
        "purge-expired-encrypted-llm-responses-daily": {
            "task": "resumematch.purge_expired_llm_responses",
            "schedule": 86400.0,
        },
    },
)

