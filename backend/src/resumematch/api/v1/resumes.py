import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from resumematch.api.deps import AppSettings, CurrentUser, DbSession
from resumematch.core.config import Settings
from resumematch.core.errors import AppError
from resumematch.core.security import DataProtector
from resumematch.models import BatchItem, BatchJob, ProcessingTask, ResumeParseRun
from resumematch.models.enums import BatchStatus, ProcessingStatus
from resumematch.repositories.resumes import (
    current_profile,
    get_for_organization,
    latest_task,
    list_for_organization,
)
from resumematch.schemas.resumes import (
    BatchUploadItemResponse,
    BatchUploadResponse,
    MessageResponse,
    ResumeDetailResponse,
    ResumeListItem,
    ResumeListResponse,
    ResumeStatusResponse,
    ResumeUploadResponse,
    TextBlockResponse,
)
from resumematch.schemas.auth import AuthenticatedUser
from resumematch.services.resumes import ResumeIngestionService, safe_display_filename
from resumematch.services.storage import LocalStorage
from resumematch.services.llm.cost_control import build_batch_budget_config
from resumematch.tasks.outbox import dispatch_event_now


router = APIRouter(prefix="/resumes", tags=["resumes"])
logger = logging.getLogger(__name__)

_BATCH_TERMINAL_STATUSES = {
    ProcessingStatus.SUCCEEDED.value,
    ProcessingStatus.PARTIAL.value,
    ProcessingStatus.FAILED.value,
    ProcessingStatus.NEEDS_REVIEW.value,
    ProcessingStatus.OCR_REQUIRED.value,
    ProcessingStatus.BUDGET_EXCEEDED.value,
}


def _create_budgeted_batch(
    session: Session, settings: Settings, user: AuthenticatedUser, total_count: int,
) -> BatchJob:
    if not settings.llm_requests_enabled:
        raise AppError("LLM_PAUSED", "New batch processing is paused", 503)
    try:
        budget_config = build_batch_budget_config(settings)
    except ValueError as exc:
        raise AppError(
            "LLM_BUDGET_NOT_CONFIGURED",
            "Batch upload is disabled until provider prices and per-provider budgets are configured",
            422,
        ) from exc
    batch = BatchJob(
        organization_id=user.organization_id,
        status=BatchStatus.PROCESSING.value,
        total_count=total_count,
        created_by=user.id,
        llm_budget_config=budget_config,
    )
    session.add(batch)
    session.commit()
    return batch


def _refresh_batch_summary(session: Session, batch: BatchJob) -> None:
    statuses = list(session.scalars(
        select(BatchItem.status).where(BatchItem.batch_job_id == batch.id)
    ))
    batch.succeeded_count = statuses.count(ProcessingStatus.SUCCEEDED.value)
    batch.failed_count = sum(
        status_value in _BATCH_TERMINAL_STATUSES
        and status_value != ProcessingStatus.SUCCEEDED.value
        for status_value in statuses
    )
    if statuses and all(value in _BATCH_TERMINAL_STATUSES for value in statuses):
        batch.status = (
            BatchStatus.COMPLETED.value
            if batch.failed_count == 0
            else BatchStatus.COMPLETED_WITH_ERRORS.value
        )
        batch.finished_at = datetime.now(UTC)
    else:
        batch.status = BatchStatus.PROCESSING.value
        batch.finished_at = None


def _filename(document: object, settings: object) -> str:
    protector = DataProtector.from_settings(settings)  # type: ignore[arg-type]
    return protector.decrypt_text(document.original_filename_enc)  # type: ignore[attr-defined]


def _list_item(document: object, settings: object) -> ResumeListItem:
    return ResumeListItem(
        id=document.id,  # type: ignore[attr-defined]
        filename=_filename(document, settings),
        media_type=document.media_type,  # type: ignore[attr-defined]
        size_bytes=document.size_bytes,  # type: ignore[attr-defined]
        status=document.status,  # type: ignore[attr-defined]
        scan_suspected=document.scan_suspected,  # type: ignore[attr-defined]
        error_code=document.error_code,  # type: ignore[attr-defined]
        error_detail=document.error_detail_safe,  # type: ignore[attr-defined]
        created_at=document.created_at,  # type: ignore[attr-defined]
    )


@router.post("/upload", response_model=ResumeUploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_resume(
    session: DbSession,
    settings: AppSettings,
    user: CurrentUser,
    file: Annotated[UploadFile, File(...)],
) -> ResumeUploadResponse:
    batch = _create_budgeted_batch(session, settings, user, total_count=1)
    filename = safe_display_filename(file.filename)
    safe_filename = f"file-1{Path(filename).suffix.lower()}"
    try:
        result = await ResumeIngestionService(settings).upload(
            session, user, file, batch_job_id=batch.id
        )
        session.add(BatchItem(
            batch_job_id=batch.id,
            resume_document_id=result.document.id,
            original_filename_safe=safe_filename,
            status=result.document.status,
        ))
        session.flush()
        _refresh_batch_summary(session, batch)
        session.commit()
    except AppError as exc:
        session.rollback()
        batch = session.get(BatchJob, batch.id)
        if batch is not None:
            session.add(BatchItem(
                batch_job_id=batch.id,
                original_filename_safe=safe_filename,
                status=ProcessingStatus.FAILED.value,
                error_code=exc.code,
                error_detail_safe=exc.message,
            ))
            session.flush()
            _refresh_batch_summary(session, batch)
            session.commit()
        raise
    except Exception:
        session.rollback()
        batch = session.get(BatchJob, batch.id)
        if batch is not None:
            session.add(BatchItem(
                batch_job_id=batch.id,
                original_filename_safe=safe_filename,
                status=ProcessingStatus.FAILED.value,
                error_code="UPLOAD_INTERNAL_ERROR",
                error_detail_safe="An unexpected upload error occurred",
            ))
            session.flush()
            _refresh_batch_summary(session, batch)
            session.commit()
        raise
    if result.outbox_event_id is not None:
        dispatch_event_now(result.outbox_event_id)
    return ResumeUploadResponse(
        id=result.document.id,
        status=result.document.status,
        duplicate=result.duplicate,
        filename=result.filename,
        size_bytes=result.document.size_bytes,
        sha256=result.document.sha256,
        batch_id=batch.id,
    )


@router.post(
    "/batch-upload", response_model=BatchUploadResponse, status_code=status.HTTP_202_ACCEPTED
)
async def batch_upload_resumes(
    session: DbSession,
    settings: AppSettings,
    user: CurrentUser,
    files: Annotated[list[UploadFile], File(...)],
) -> BatchUploadResponse:
    if not files:
        raise AppError("EMPTY_BATCH", "At least one file is required", 422)
    if len(files) > settings.max_batch_files:
        raise AppError("BATCH_LIMIT", "The batch contains too many files", 413)
    batch = _create_budgeted_batch(session, settings, user, total_count=len(files))
    results: list[BatchUploadItemResponse] = []
    accepted = 0
    failed = 0
    service = ResumeIngestionService(settings)

    for index, file in enumerate(files, start=1):
        filename = safe_display_filename(file.filename)
        event_id: UUID | None = None
        try:
            result = await service.upload(session, user, file, batch_job_id=batch.id)
            item = BatchItem(
                batch_job_id=batch.id,
                resume_document_id=result.document.id,
                original_filename_safe=f"file-{index}{Path(filename).suffix.lower()}",
                status=result.document.status,
            )
            session.add(item)
            session.commit()
            event_id = result.outbox_event_id
            accepted += 1
            results.append(
                BatchUploadItemResponse(
                    filename=filename,
                    accepted=True,
                    resume_id=result.document.id,
                    status=result.document.status,
                    duplicate=result.duplicate,
                )
            )
        except AppError as exc:
            session.rollback()
            session.add(
                BatchItem(
                    batch_job_id=batch.id,
                    original_filename_safe=f"file-{index}{Path(filename).suffix.lower()}",
                    status=ProcessingStatus.FAILED.value,
                    error_code=exc.code,
                    error_detail_safe=exc.message,
                )
            )
            session.commit()
            failed += 1
            results.append(
                BatchUploadItemResponse(
                    filename=filename,
                    accepted=False,
                    status=ProcessingStatus.FAILED.value,
                    error_code=exc.code,
                    message=exc.message,
                )
            )
        except Exception:
            session.rollback()
            logger.exception(
                "Unexpected batch upload item failure",
                extra={"batch_id": str(batch.id), "item_index": index},
            )
            session.add(
                BatchItem(
                    batch_job_id=batch.id,
                    original_filename_safe=f"file-{index}{Path(filename).suffix.lower()}",
                    status=ProcessingStatus.FAILED.value,
                    error_code="UPLOAD_INTERNAL_ERROR",
                    error_detail_safe="An unexpected upload error occurred",
                )
            )
            session.commit()
            failed += 1
            results.append(
                BatchUploadItemResponse(
                    filename=filename,
                    accepted=False,
                    status=ProcessingStatus.FAILED.value,
                    error_code="UPLOAD_INTERNAL_ERROR",
                    message="An unexpected upload error occurred",
                )
            )
        if event_id is not None:
            dispatch_event_now(event_id)

    session.refresh(batch)
    _refresh_batch_summary(session, batch)
    session.commit()
    return BatchUploadResponse(
        batch_id=batch.id,
        total_count=len(files),
        accepted_count=accepted,
        failed_count=failed,
        items=results,
    )


@router.get("", response_model=ResumeListResponse)
def list_resumes(
    session: DbSession,
    settings: AppSettings,
    user: CurrentUser,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> ResumeListResponse:
    documents, total = list_for_organization(session, user.organization_id, offset, limit)
    return ResumeListResponse(
        items=[_list_item(document, settings) for document in documents],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/{document_id}", response_model=ResumeDetailResponse)
def get_resume(
    document_id: UUID, session: DbSession, settings: AppSettings, user: CurrentUser
) -> ResumeDetailResponse:
    document = get_for_organization(session, user.organization_id, document_id)
    if document is None:
        raise AppError("RESUME_NOT_FOUND", "The resume was not found", 404)
    parse_run = max(document.parse_runs, key=lambda item: item.run_generation, default=None)
    profile = current_profile(session, document.candidate_id)
    base = _list_item(document, settings).model_dump()
    return ResumeDetailResponse(
        **base,
        quality_flags=document.quality_flags,
        latest_parse_run_id=parse_run.id if parse_run else None,
        page_count=parse_run.page_count if parse_run else None,
        text_char_count=parse_run.text_char_count if parse_run else None,
        text_blocks=[
            TextBlockResponse(
                id=block.id,
                sequence_no=block.sequence_no,
                location=block.location_id,
                page_no=block.page_no,
                block_type=block.block_type,
            )
            for block in (parse_run.text_blocks if parse_run else [])
        ],
        profile=profile.profile_json if profile else None,
        profile_version=profile.version_no if profile else None,
    )


@router.get("/{document_id}/file", response_class=FileResponse)
def get_resume_file(
    document_id: UUID, session: DbSession, settings: AppSettings, user: CurrentUser
) -> FileResponse:
    document = get_for_organization(session, user.organization_id, document_id)
    if document is None:
        raise AppError("RESUME_NOT_FOUND", "The resume was not found", 404)
    path = LocalStorage(settings).resolve_key(document.storage_key)
    if not path.is_file():
        raise AppError("RESUME_FILE_MISSING", "The stored resume file is unavailable", 404)
    return FileResponse(
        path,
        media_type=document.media_type,
        filename=_filename(document, settings),
        content_disposition_type="inline" if document.extension == "pdf" else "attachment",
    )


@router.get("/{document_id}/status", response_model=ResumeStatusResponse)
def get_resume_status(
    document_id: UUID, session: DbSession, user: CurrentUser
) -> ResumeStatusResponse:
    document = get_for_organization(session, user.organization_id, document_id)
    if document is None:
        raise AppError("RESUME_NOT_FOUND", "The resume was not found", 404)
    task = latest_task(session, document.id)
    return ResumeStatusResponse(
        id=document.id,
        status=document.status,
        current_step=task.current_step if task else None,
        attempt_count=task.attempt_count if task else 0,
        error_code=document.error_code,
        error_detail=document.error_detail_safe,
        updated_at=document.updated_at,
    )


@router.delete("/{document_id}", response_model=MessageResponse)
def delete_resume(
    document_id: UUID, session: DbSession, settings: AppSettings, user: CurrentUser
) -> MessageResponse:
    ResumeIngestionService(settings).delete(session, user, document_id)
    return MessageResponse(message="Resume and derived data deleted")


@router.post("/{document_id}/reprocess", response_model=ResumeStatusResponse, status_code=202)
def reprocess_resume(
    document_id: UUID, session: DbSession, settings: AppSettings, user: CurrentUser
) -> ResumeStatusResponse:
    task, event_id = ResumeIngestionService(settings).reprocess(session, user, document_id)
    dispatch_event_now(event_id)
    document = get_for_organization(session, user.organization_id, document_id)
    assert document is not None
    return ResumeStatusResponse(
        id=document.id,
        status=document.status,
        current_step=task.current_step,
        attempt_count=task.attempt_count,
        error_code=None,
        error_detail=None,
        updated_at=document.updated_at,
    )

