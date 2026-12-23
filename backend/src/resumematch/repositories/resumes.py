from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from resumematch.models import ProcessingTask, ResumeDocument, ResumeParseRun, ResumeProfile


def get_active_by_hash(session: Session, organization_id: UUID, sha256: str) -> ResumeDocument | None:
    return session.scalar(
        select(ResumeDocument).where(
            ResumeDocument.organization_id == organization_id,
            ResumeDocument.sha256 == sha256,
            ResumeDocument.deleted_at.is_(None),
        )
    )


def get_for_organization(
    session: Session, organization_id: UUID, document_id: UUID
) -> ResumeDocument | None:
    return session.scalar(
        select(ResumeDocument)
        .options(selectinload(ResumeDocument.parse_runs).selectinload(ResumeParseRun.text_blocks))
        .where(
            ResumeDocument.id == document_id,
            ResumeDocument.organization_id == organization_id,
            ResumeDocument.deleted_at.is_(None),
        )
    )


def list_for_organization(
    session: Session, organization_id: UUID, offset: int, limit: int
) -> tuple[list[ResumeDocument], int]:
    filters = (
        ResumeDocument.organization_id == organization_id,
        ResumeDocument.deleted_at.is_(None),
    )
    total = session.scalar(select(func.count()).select_from(ResumeDocument).where(*filters)) or 0
    documents = list(
        session.scalars(
            select(ResumeDocument)
            .where(*filters)
            .order_by(ResumeDocument.created_at.desc(), ResumeDocument.id.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    return documents, total


def latest_task(session: Session, document_id: UUID) -> ProcessingTask | None:
    return session.scalar(
        select(ProcessingTask)
        .where(ProcessingTask.resume_document_id == document_id)
        .order_by(ProcessingTask.generation.desc())
        .limit(1)
    )


def current_profile(session: Session, candidate_id: UUID) -> ResumeProfile | None:
    return session.scalar(
        select(ResumeProfile).where(
            ResumeProfile.candidate_id == candidate_id, ResumeProfile.is_current.is_(True)
        )
    )

