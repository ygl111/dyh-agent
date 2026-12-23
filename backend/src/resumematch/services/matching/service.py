from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from resumematch.core.errors import AppError
from resumematch.models import (
    Job, JobVersion, MatchRequirementResult, MatchRun, OutboxEvent, ResumeDocument,
    ResumeProfile,
)
from resumematch.models.enums import OutboxStatus, ProcessingStatus
from resumematch.schemas.matching import MatchCreate, MatchingWeights
from resumematch.services.matching.engine import ALGORITHM_VERSION


def create_match_run(session: Session, organization_id: UUID, user_id: UUID,
                     payload: MatchCreate) -> tuple[MatchRun, UUID]:
    document = session.scalar(select(ResumeDocument).where(
        ResumeDocument.id == payload.resume_id,
        ResumeDocument.organization_id == organization_id,
        ResumeDocument.deleted_at.is_(None)))
    if document is None:
        raise AppError("RESUME_NOT_FOUND", "Resume was not found", 404)
    profile = session.scalar(select(ResumeProfile).where(
        ResumeProfile.candidate_id == document.candidate_id,
        ResumeProfile.organization_id == organization_id,
        ResumeProfile.is_current.is_(True)).with_for_update())
    if profile is None:
        raise AppError("RESUME_PROFILE_NOT_READY", "Resume structured data is not ready", 409)
    job = session.scalar(select(Job).where(Job.id == payload.job_id,
                                            Job.organization_id == organization_id,
                                            Job.deleted_at.is_(None)))
    if job is None:
        raise AppError("JOB_NOT_FOUND", "Job was not found", 404)
    version_id = payload.job_version_id or job.current_version_id
    version = session.scalar(select(JobVersion).where(JobVersion.id == version_id,
                                                       JobVersion.job_id == job.id,
                                                       JobVersion.organization_id == organization_id))
    if version is None:
        raise AppError("JOB_VERSION_NOT_FOUND", "Job version was not found", 404)
    generation = (session.scalar(select(func.max(MatchRun.run_generation)).where(
        MatchRun.resume_profile_id == profile.id, MatchRun.job_version_id == version.id,
        MatchRun.algorithm_version == ALGORITHM_VERSION)) or 0) + 1
    run = MatchRun(organization_id=organization_id, resume_profile_id=profile.id,
                   job_version_id=version.id, algorithm_version=ALGORITHM_VERSION,
                   run_generation=generation, weights=payload.weights.normalized(),
                   status=ProcessingStatus.PENDING.value, created_by=user_id)
    session.add(run)
    session.flush()
    event = OutboxEvent(aggregate_type="MATCH_RUN", aggregate_id=run.id,
                        event_type="MATCH_REQUESTED", payload={"match_run_id": str(run.id)},
                        status=OutboxStatus.PENDING.value)
    session.add(event)
    session.commit()
    return run, event.id


def get_match_run(session: Session, organization_id: UUID, run_id: UUID) -> MatchRun:
    run = session.scalar(select(MatchRun).options(
        selectinload(MatchRun.results).selectinload(MatchRequirementResult.evidences)
    ).where(MatchRun.id == run_id, MatchRun.organization_id == organization_id))
    if run is None:
        raise AppError("MATCH_NOT_FOUND", "Match report was not found", 404)
    return run
