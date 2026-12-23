import re
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from resumematch.core.errors import AppError
from resumematch.models import Job, JobRequirement, JobVersion
from resumematch.models.enums import (
    JobStatus,
    JobVersionStatus,
    RequirementImportance,
    RequirementType,
)
from resumematch.schemas.jobs import JobCreate
from resumematch.services.jobs.audit import (
    record_initial_requirements,
    record_requirement_version_changes,
)
from resumematch.services.skills import get_or_create_skill, seed_default_skills


FORBIDDEN_ENGLISH_TERMS = {
    "age", "gender", "sex", "race", "ethnicity", "religion", "marital",
    "pregnant", "pregnancy", "disability", "health condition", "photo",
}
FORBIDDEN_CJK_TERMS = {
    "年龄", "性别", "民族", "种族", "宗教", "婚姻", "已婚", "未婚",
    "怀孕", "孕妇", "残疾", "健康状况", "照片", "籍贯",
}


def validate_fair_job_content(payload: JobCreate) -> None:
    values = [payload.title, payload.description, *payload.responsibilities]
    values.extend(payload.requirements.must_have_skills)
    values.extend(payload.requirements.preferred_skills)
    values.extend(payload.requirements.project_requirements)
    values.extend(payload.requirements.other_conditions)
    corpus = "\n".join(values).casefold()
    found = sorted(
        [term for term in FORBIDDEN_ENGLISH_TERMS
         if re.search(rf"(?<![\w]){re.escape(term)}(?![\w])", corpus)]
        + [term for term in FORBIDDEN_CJK_TERMS if term in corpus]
    )
    if found:
        raise AppError(
            "SENSITIVE_JOB_CONDITION",
            "Job content contains a prohibited sensitive or non-job-related condition",
            422,
            details={"terms": found},
        )


def _requirements(
    session: Session,
    version: JobVersion,
    payload: JobCreate,
    organization_id: UUID,
    user_id: UUID,
) -> None:
    sequence = 0

    def add(requirement_type: str, importance: str, description: str, **kwargs: object) -> None:
        nonlocal sequence
        sequence += 1
        session.add(JobRequirement(
            job_version_id=version.id,
            organization_id=organization_id,
            sequence_no=sequence,
            requirement_type=requirement_type,
            importance=importance,
            description=description,
            weight=1.0,
            **kwargs,
        ))

    seen_skill_ids: set[UUID] = set()
    for name in payload.requirements.must_have_skills:
        skill = get_or_create_skill(session, organization_id, user_id, name)
        if skill.id in seen_skill_ids:
            raise AppError("DUPLICATE_JOB_SKILL_REQUIREMENT",
                           "A canonical skill may appear only once in job requirements", 422)
        seen_skill_ids.add(skill.id)
        add(RequirementType.MUST_SKILL.value, RequirementImportance.MUST.value,
            f"Required skill: {skill.canonical_name}", skill_id=skill.id)
    for name in payload.requirements.preferred_skills:
        skill = get_or_create_skill(session, organization_id, user_id, name)
        if skill.id in seen_skill_ids:
            raise AppError("DUPLICATE_JOB_SKILL_REQUIREMENT",
                           "A canonical skill may appear only once in job requirements", 422)
        seen_skill_ids.add(skill.id)
        add(RequirementType.PREFERRED_SKILL.value, RequirementImportance.SHOULD.value,
            f"Preferred skill: {skill.canonical_name}", skill_id=skill.id)
    if payload.requirements.min_relevant_experience_years is not None:
        years = payload.requirements.min_relevant_experience_years
        add(RequirementType.WORK_EXPERIENCE.value, RequirementImportance.MUST.value,
            f"At least {years:g} years of relevant work experience", min_years=years)
    for text in payload.requirements.project_requirements:
        add(RequirementType.PROJECT.value, RequirementImportance.SHOULD.value, text)
    for text in payload.requirements.other_conditions:
        add(RequirementType.OTHER.value, RequirementImportance.SHOULD.value, text,
            config={"manual_review_required": True})


def _version(
    session: Session,
    job: Job,
    payload: JobCreate,
    organization_id: UUID,
    user_id: UUID,
    version_no: int,
) -> JobVersion:
    version = JobVersion(
        job_id=job.id,
        organization_id=organization_id,
        version_no=version_no,
        title=payload.title,
        description=payload.description,
        responsibilities=payload.responsibilities,
        status=JobVersionStatus.PUBLISHED.value,
        source=payload.source,
        created_by=user_id,
    )
    session.add(version)
    session.flush()
    _requirements(session, version, payload, organization_id, user_id)
    session.flush()
    return version


def create_job(session: Session, organization_id: UUID, user_id: UUID, payload: JobCreate) -> Job:
    validate_fair_job_content(payload)
    seed_default_skills(session, organization_id, user_id)
    job = Job(organization_id=organization_id, title=payload.title,
              status=JobStatus.ACTIVE.value, created_by=user_id)
    session.add(job)
    session.flush()
    version = _version(session, job, payload, organization_id, user_id, 1)
    record_initial_requirements(
        session,
        organization_id=organization_id,
        version=version,
        requirements=list(session.scalars(select(JobRequirement).where(
            JobRequirement.job_version_id == version.id
        ))),
        actor_user_id=user_id,
    )
    job.current_version_id = version.id
    session.commit()
    return get_job(session, organization_id, job.id)


def update_job(session: Session, organization_id: UUID, user_id: UUID,
               job_id: UUID, payload: JobCreate) -> Job:
    validate_fair_job_content(payload)
    locked_id = session.scalar(select(Job.id).where(
        Job.id == job_id,
        Job.organization_id == organization_id,
        Job.deleted_at.is_(None),
    ).with_for_update())
    if locked_id is None:
        raise AppError("JOB_NOT_FOUND", "Job was not found", 404)
    job = get_job(session, organization_id, job_id)
    current = next(v for v in job.versions if v.id == job.current_version_id)
    current.status = JobVersionStatus.RETIRED.value
    version = _version(session, job, payload, organization_id, user_id,
                       max(v.version_no for v in job.versions) + 1)
    record_requirement_version_changes(
        session,
        organization_id=organization_id,
        job_id=job.id,
        previous_version=current,
        new_version=version,
        new_requirements=list(session.scalars(select(JobRequirement).where(
            JobRequirement.job_version_id == version.id
        ))),
        actor_user_id=user_id,
    )
    job.title = payload.title
    job.current_version_id = version.id
    session.commit()
    return get_job(session, organization_id, job_id)


def get_job(session: Session, organization_id: UUID, job_id: UUID) -> Job:
    job = session.scalar(select(Job).execution_options(populate_existing=True).options(
        selectinload(Job.versions).selectinload(JobVersion.requirements).selectinload(JobRequirement.skill)
    ).where(Job.id == job_id, Job.organization_id == organization_id,
            Job.deleted_at.is_(None)))
    if job is None:
        raise AppError("JOB_NOT_FOUND", "Job was not found", 404)
    return job


def list_jobs(session: Session, organization_id: UUID, offset: int, limit: int) -> tuple[list[Job], int]:
    where = (Job.organization_id == organization_id, Job.deleted_at.is_(None))
    total = session.scalar(select(func.count()).select_from(Job).where(*where)) or 0
    items = list(session.scalars(select(Job).options(selectinload(Job.versions)).where(*where)
                                 .order_by(Job.created_at.desc()).offset(offset).limit(limit)))
    return items, total


def archive_job(session: Session, organization_id: UUID, job_id: UUID) -> None:
    job = get_job(session, organization_id, job_id)
    job.status = JobStatus.ARCHIVED.value
    job.deleted_at = datetime.now(UTC)
    session.commit()
