from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from resumematch.core.config import Settings
from resumematch.core.errors import AppError
from resumematch.core.security import DataProtector
from resumematch.models import (
    AuditLog,
    Candidate,
    OutboxEvent,
    ProcessingTask,
    ResumeDocument,
)
from resumematch.models.enums import OutboxStatus, ProcessingStatus
from resumematch.repositories.resumes import get_active_by_hash, get_for_organization, latest_task
from resumematch.schemas.auth import AuthenticatedUser
from resumematch.services.documents.validator import validate_file
from resumematch.services.storage import LocalStorage


@dataclass(frozen=True, slots=True)
class UploadResult:
    document: ResumeDocument
    filename: str
    duplicate: bool
    outbox_event_id: UUID | None


def safe_display_filename(filename: str | None) -> str:
    value = Path(filename or "resume").name.replace("\x00", "").strip()
    return (value or "resume")[:255]


class ResumeIngestionService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.storage = LocalStorage(settings)
        self.protector = DataProtector.from_settings(settings)

    async def upload(
        self, session: Session, actor: AuthenticatedUser, upload: UploadFile,
        *, batch_job_id: UUID | None = None,
    ) -> UploadResult:
        filename = safe_display_filename(upload.filename)
        staged = await self.storage.stage_upload(upload)
        stored_key: str | None = None
        try:
            validated = validate_file(staged.path, filename, self.settings)
            existing = get_active_by_hash(session, actor.organization_id, staged.sha256)
            if existing is not None:
                self.storage.discard_staged(staged)
                if batch_job_id is not None:
                    previous = latest_task(session, existing.id)
                    if (
                        previous is not None
                        and previous.batch_job_id is None
                        and previous.status in {
                            ProcessingStatus.PENDING.value,
                            ProcessingStatus.PROCESSING.value,
                        }
                    ):
                        previous.batch_job_id = batch_job_id
                        session.commit()
                return UploadResult(existing, filename, True, None)

            candidate = Candidate(
                id=uuid4(),
                organization_id=actor.organization_id,
                source="UPLOAD",
                created_by=actor.id,
            )
            document_id = uuid4()
            stored_key = self.storage.build_storage_key(
                actor.organization_id, document_id, validated.extension
            )
            self.storage.commit_staged(staged, stored_key)
            document = ResumeDocument(
                id=document_id,
                organization_id=actor.organization_id,
                candidate_id=candidate.id,
                original_filename_enc=self.protector.encrypt_text(filename),
                storage_key=stored_key,
                media_type=validated.media_type,
                extension=validated.extension,
                size_bytes=staged.size_bytes,
                sha256=staged.sha256,
                status=ProcessingStatus.PENDING.value,
                uploaded_by=actor.id,
            )
            task = ProcessingTask(
                organization_id=actor.organization_id,
                resume_document_id=document_id,
                batch_job_id=batch_job_id,
                generation=1,
                idempotency_key=f"resume:{document_id}:generation:1",
                status=ProcessingStatus.PENDING.value,
                current_step="QUEUED",
            )
            event = OutboxEvent(
                aggregate_type="RESUME_DOCUMENT",
                aggregate_id=document_id,
                event_type="RESUME_PARSE_REQUESTED",
                payload={"document_id": str(document_id), "generation": 1},
                status=OutboxStatus.PENDING.value,
            )
            audit = AuditLog(
                organization_id=actor.organization_id,
                actor_user_id=actor.id,
                action="RESUME_UPLOADED",
                resource_type="RESUME_DOCUMENT",
                resource_id=document_id,
                metadata_safe={"media_type": validated.media_type, "size_bytes": staged.size_bytes},
            )
            # Flush in dependency order because IDs are application-assigned and these
            # models intentionally do not expose broad ORM cascades across service boundaries.
            session.add(candidate)
            session.flush()
            session.add(document)
            session.flush()
            session.add_all([task, event, audit])
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                self.storage.delete(stored_key)
                existing = get_active_by_hash(session, actor.organization_id, staged.sha256)
                if existing is None:
                    raise
                return UploadResult(existing, filename, True, None)
            return UploadResult(document, filename, False, event.id)
        except Exception:
            session.rollback()
            self.storage.discard_staged(staged)
            if stored_key is not None:
                self.storage.delete(stored_key)
            raise

    def reprocess(
        self, session: Session, actor: AuthenticatedUser, document_id: UUID
    ) -> tuple[ProcessingTask, UUID]:
        session.execute(
            select(ResumeDocument.id)
            .where(
                ResumeDocument.id == document_id,
                ResumeDocument.organization_id == actor.organization_id,
            )
            .with_for_update()
        )
        document = get_for_organization(session, actor.organization_id, document_id)
        if document is None:
            raise AppError("RESUME_NOT_FOUND", "The resume was not found", 404)
        previous = latest_task(session, document.id)
        generation = (previous.generation if previous else 0) + 1
        task = ProcessingTask(
            organization_id=actor.organization_id,
            resume_document_id=document.id,
            generation=generation,
            idempotency_key=f"resume:{document.id}:generation:{generation}",
            batch_job_id=previous.batch_job_id if previous is not None else None,
            status=ProcessingStatus.PENDING.value,
            current_step="QUEUED",
        )
        event = OutboxEvent(
            aggregate_type="RESUME_DOCUMENT",
            aggregate_id=document.id,
            event_type="RESUME_PARSE_REQUESTED",
            payload={"document_id": str(document.id), "generation": generation},
            status=OutboxStatus.PENDING.value,
        )
        document.status = ProcessingStatus.PENDING.value
        document.error_code = None
        document.error_detail_safe = None
        session.add_all([task, event])
        session.commit()
        return task, event.id

    def delete(self, session: Session, actor: AuthenticatedUser, document_id: UUID) -> None:
        document = get_for_organization(session, actor.organization_id, document_id)
        if document is None:
            raise AppError("RESUME_NOT_FOUND", "The resume was not found", 404)
        storage_key = document.storage_key
        candidate_id = document.candidate_id
        session.execute(
            delete(OutboxEvent).where(
                OutboxEvent.aggregate_type == "RESUME_DOCUMENT",
                OutboxEvent.aggregate_id == document.id,
            )
        )
        candidate = session.get(Candidate, candidate_id)
        if candidate is not None:
            session.delete(candidate)
        else:
            session.delete(document)
        session.add(
            AuditLog(
                organization_id=actor.organization_id,
                actor_user_id=actor.id,
                action="RESUME_DELETED",
                resource_type="RESUME_DOCUMENT",
                resource_id=document_id,
                metadata_safe={},
            )
        )
        self.storage.delete(storage_key)
        session.commit()

