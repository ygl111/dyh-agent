from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from resumematch.api.deps import AppSettings, CurrentUser, DbSession
from resumematch.core.errors import AppError
from resumematch.models import Job, JobRequirementAudit, JobVersion
from resumematch.schemas.jobs import (
    JobCreate, JobExtractionRequest, JobExtractionResponse, JobListItem, JobListResponse,
    JobRequirementAuditResponse, JobRequirementResponse, JobResponse, JobUpdate,
    JobVersionResponse,
)
from resumematch.services.jobs.extractor import extract_job_requirements, prepare_job_extraction
from resumematch.services.jobs.service import archive_job, create_job, get_job, list_jobs, update_job
from resumematch.services.llm.audit import make_independent_attempt_recorder
from resumematch.services.llm.base import LLMExhaustedError
from resumematch.services.llm.manager import create_llm_manager


router = APIRouter(prefix="/jobs", tags=["jobs"])


def _version(value: JobVersion) -> JobVersionResponse:
    return JobVersionResponse(
        id=value.id, version_no=value.version_no, title=value.title,
        description=value.description, responsibilities=value.responsibilities,
        status=value.status, source=value.source, created_at=value.created_at,
        requirements=[JobRequirementResponse(
            id=x.id, sequence_no=x.sequence_no, requirement_type=x.requirement_type,
            importance=x.importance, description=x.description, skill_id=x.skill_id,
            canonical_skill=x.skill.canonical_name if x.skill else None,
            min_years=float(x.min_years) if x.min_years is not None else None,
            weight=float(x.weight),
        ) for x in value.requirements],
    )


def _job(value: Job) -> JobResponse:
    current = next(x for x in value.versions if x.id == value.current_version_id)
    return JobResponse(id=value.id, title=value.title, status=value.status,
                       current_version_id=current.id, current_version=_version(current),
                       created_at=value.created_at, updated_at=value.updated_at)


@router.post("", response_model=JobResponse, status_code=status.HTTP_201_CREATED)
def create(payload: JobCreate, session: DbSession, user: CurrentUser) -> JobResponse:
    return _job(create_job(session, user.organization_id, user.id, payload))


@router.get("", response_model=JobListResponse)
def list_all(session: DbSession, user: CurrentUser,
             offset: Annotated[int, Query(ge=0)] = 0,
             limit: Annotated[int, Query(ge=1, le=100)] = 20) -> JobListResponse:
    rows, total = list_jobs(session, user.organization_id, offset, limit)
    items = []
    for value in rows:
        current = next(x for x in value.versions if x.id == value.current_version_id)
        items.append(JobListItem(id=value.id, title=value.title, status=value.status,
                                 current_version_id=current.id, current_version_no=current.version_no,
                                 created_at=value.created_at, updated_at=value.updated_at))
    return JobListResponse(items=items, total=total, offset=offset, limit=limit)


@router.get("/{job_id}", response_model=JobResponse)
def detail(job_id: UUID, session: DbSession, user: CurrentUser) -> JobResponse:
    return _job(get_job(session, user.organization_id, job_id))


@router.get("/{job_id}/versions", response_model=list[JobVersionResponse])
def versions(job_id: UUID, session: DbSession, user: CurrentUser) -> list[JobVersionResponse]:
    job = get_job(session, user.organization_id, job_id)
    return [_version(value) for value in sorted(job.versions, key=lambda x: x.version_no)]


@router.get("/{job_id}/requirement-audits", response_model=list[JobRequirementAuditResponse])
def requirement_audits(
    job_id: UUID,
    session: DbSession,
    user: CurrentUser,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[JobRequirementAuditResponse]:
    get_job(session, user.organization_id, job_id)
    rows = session.execute(
        select(JobRequirementAudit, JobVersion.version_no)
        .join(JobVersion, JobVersion.id == JobRequirementAudit.job_version_id)
        .where(
            JobVersion.job_id == job_id,
            JobRequirementAudit.organization_id == user.organization_id,
        )
        .order_by(JobRequirementAudit.changed_at.desc(), JobRequirementAudit.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return [JobRequirementAuditResponse(
        id=audit.id,
        job_version_id=audit.job_version_id,
        job_version_no=version_no,
        previous_job_version_id=audit.previous_job_version_id,
        requirement_id=audit.requirement_id,
        related_requirement_id=audit.related_requirement_id,
        operation_type=audit.operation_type,
        before_state=audit.before_state,
        after_state=audit.after_state,
        actor_user_id=audit.actor_user_id,
        changed_at=audit.changed_at,
    ) for audit, version_no in rows]


@router.put("/{job_id}", response_model=JobResponse)
def update(job_id: UUID, payload: JobUpdate, session: DbSession, user: CurrentUser) -> JobResponse:
    return _job(update_job(session, user.organization_id, user.id, job_id, payload))


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(job_id: UUID, session: DbSession, user: CurrentUser) -> None:
    archive_job(session, user.organization_id, job_id)


@router.post("/actions/extract-requirements", response_model=JobExtractionResponse)
async def extract(payload: JobExtractionRequest, session: DbSession, settings: AppSettings,
                  user: CurrentUser) -> JobExtractionResponse:
    prepared = prepare_job_extraction(
        payload, max_output_tokens=settings.llm_job_output_tokens
    )
    manager = create_llm_manager(settings, organization_id=user.organization_id)
    manager.attempt_recorder = make_independent_attempt_recorder(
        organization_id=user.organization_id,
        request_hash=prepared.request_hash,
        task_id=prepared.request.request_id,
        settings=settings,
    )
    try:
        outcome = await extract_job_requirements(manager, payload, prepared)
    except LLMExhaustedError as exc:
        raise AppError(exc.code, exc.safe_message, 503) from exc
    finally:
        await manager.aclose()
    return outcome.value
