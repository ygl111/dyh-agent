import hashlib
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from billiard.exceptions import SoftTimeLimitExceeded

from resumematch.core.config import Settings, get_settings
from resumematch.core.errors import AppError
from resumematch.core.security import DataProtector
from resumematch.db.session import SessionLocal
from resumematch.models import (
    BatchItem,
    BatchJob,
    Candidate,
    ProcessingTask,
    ResumeDocument,
    ResumeParseRun,
    ResumeProfile,
    ResumeTextBlock,
)
from resumematch.models.enums import (
    BatchStatus,
    ProcessingStatus,
    ProfileSource,
    ValidationStatus,
)
from resumematch.schemas.profile import PROMPT_VERSION, SCHEMA_VERSION, ResumeProfileSchema
from resumematch.services.documents.base import PARSER_VERSION
from resumematch.services.documents.parser import ParserRegistry
from resumematch.services.extraction.extractor import EvidenceBlock, ExtractionOutcome, ResumeExtractor
from resumematch.services.extraction.rule_fallback import extract_safe_contact_fields, merge_with_existing
from resumematch.services.llm.audit import make_independent_attempt_recorder
from resumematch.services.llm.base import LLMExhaustedError
from resumematch.services.llm.manager import LLMManager, create_llm_manager
from resumematch.services.storage import LocalStorage
from resumematch.services.async_runtime import run_coroutine_from_sync


logger = logging.getLogger(__name__)


def set_terminal_state(
    session: Session,
    document_id: UUID,
    generation: int,
    status: ProcessingStatus,
    error_code: str | None = None,
    error_detail: str | None = None,
) -> None:
    document = session.get(ResumeDocument, document_id)
    task = session.scalar(
        select(ProcessingTask).where(
            ProcessingTask.resume_document_id == document_id,
            ProcessingTask.generation == generation,
        )
    )
    if document is not None:
        document.status = status.value
        document.error_code = error_code
        document.error_detail_safe = error_detail
    if task is not None:
        task.status = status.value
        task.current_step = "COMPLETED" if status == ProcessingStatus.SUCCEEDED else status.value
        task.error_code = error_code
        task.error_detail_safe = error_detail
        task.finished_at = datetime.now(UTC)
        task.lease_expires_at = None
        task.heartbeat_at = datetime.now(UTC)
        if task.started_at is not None:
            task.duration_ms = max(
                0, int((task.finished_at - task.started_at).total_seconds() * 1000)
            )
    parse_run = session.scalar(
        select(ResumeParseRun).where(
            ResumeParseRun.resume_document_id == document_id,
            ResumeParseRun.run_generation == generation,
        )
    )
    if parse_run is not None:
        parse_run.status = status.value
        parse_run.error_code = error_code
        parse_run.error_detail_safe = error_detail
        parse_run.finished_at = datetime.now(UTC)
    _update_batch_items(session, document_id, status, error_code, error_detail)


def _update_batch_items(
    session: Session,
    document_id: UUID,
    status: ProcessingStatus,
    error_code: str | None,
    error_detail: str | None,
) -> None:
    items = list(
        session.scalars(select(BatchItem).where(BatchItem.resume_document_id == document_id))
    )
    batch_ids: set[UUID] = set()
    for item in items:
        item.status = status.value
        item.error_code = error_code
        item.error_detail_safe = error_detail
        batch_ids.add(item.batch_job_id)
    for batch_id in batch_ids:
        batch = session.get(BatchJob, batch_id)
        if batch is None:
            continue
        statuses = list(session.scalars(select(BatchItem.status).where(BatchItem.batch_job_id == batch_id)))
        terminal = {
            ProcessingStatus.SUCCEEDED.value,
            ProcessingStatus.PARTIAL.value,
            ProcessingStatus.FAILED.value,
            ProcessingStatus.NEEDS_REVIEW.value,
            ProcessingStatus.OCR_REQUIRED.value,
            ProcessingStatus.BUDGET_EXCEEDED.value,
        }
        batch.succeeded_count = statuses.count(ProcessingStatus.SUCCEEDED.value)
        batch.failed_count = sum(1 for value in statuses if value in terminal and value != ProcessingStatus.SUCCEEDED.value)
        if statuses and all(value in terminal for value in statuses):
            batch.status = (
                BatchStatus.COMPLETED.value
                if batch.failed_count == 0
                else BatchStatus.COMPLETED_WITH_ERRORS.value
            )
            batch.finished_at = datetime.now(UTC)
        else:
            batch.status = BatchStatus.PROCESSING.value


def _begin_processing(
    document_id: UUID, generation: int, settings: Settings
) -> tuple[str, str, str | None]:
    with SessionLocal() as session:
        document = session.get(ResumeDocument, document_id)
        task = session.scalar(
            select(ProcessingTask).where(
                ProcessingTask.resume_document_id == document_id,
                ProcessingTask.generation == generation,
            ).with_for_update()
        )
        if document is None or task is None:
            raise AppError("PROCESSING_TARGET_NOT_FOUND", "The processing target no longer exists", 404)
        terminal = {
            ProcessingStatus.SUCCEEDED.value,
            ProcessingStatus.PARTIAL.value,
            ProcessingStatus.FAILED.value,
            ProcessingStatus.NEEDS_REVIEW.value,
            ProcessingStatus.OCR_REQUIRED.value,
            ProcessingStatus.BUDGET_EXCEEDED.value,
        }
        if task.status in terminal:
            return document.storage_key, document.extension, task.status
        now = datetime.now(UTC)
        if (
            task.status == ProcessingStatus.PROCESSING.value
            and task.lease_expires_at is not None
            and task.lease_expires_at > now
        ):
            return document.storage_key, document.extension, ProcessingStatus.PROCESSING.value
        task.status = ProcessingStatus.PROCESSING.value
        task.current_step = "PARSING"
        task.attempt_count += 1
        task.started_at = task.started_at or now
        task.heartbeat_at = now
        task.lease_expires_at = now + timedelta(seconds=settings.processing_lease_seconds)
        document.status = ProcessingStatus.PROCESSING.value
        session.commit()
        return document.storage_key, document.extension, None


def _heartbeat(document_id: UUID, generation: int, step: str, settings: Settings) -> None:
    with SessionLocal() as session:
        task = session.scalar(select(ProcessingTask).where(
            ProcessingTask.resume_document_id == document_id,
            ProcessingTask.generation == generation,
        ))
        if task is not None:
            now = datetime.now(UTC)
            task.current_step = step
            task.heartbeat_at = now
            task.lease_expires_at = now + timedelta(seconds=settings.processing_lease_seconds)
            session.commit()


def _release_for_task_retry(document_id: UUID, generation: int) -> None:
    with SessionLocal() as session:
        task = session.scalar(select(ProcessingTask).where(
            ProcessingTask.resume_document_id == document_id,
            ProcessingTask.generation == generation,
        ))
        if task is not None and task.status == ProcessingStatus.PROCESSING.value:
            task.status = ProcessingStatus.PENDING.value
            task.current_step = "RETRY_QUEUED"
            task.lease_expires_at = None
            task.heartbeat_at = datetime.now(UTC)
            document = session.get(ResumeDocument, document_id)
            if document is not None:
                document.status = ProcessingStatus.PENDING.value
            session.commit()


def mark_task_retry_exhausted(document_id: UUID, generation: int) -> None:
    with SessionLocal() as session:
        set_terminal_state(
            session,
            document_id,
            generation,
            ProcessingStatus.FAILED,
            "TASK_RETRY_EXHAUSTED",
            "The processing task exhausted its transient retry limit",
        )
        session.commit()


def process_resume_document(
    document_id: UUID,
    generation: int,
    *,
    manager: LLMManager | None = None,
    close_manager: bool = False,
    settings: Settings | None = None,
) -> str:
    settings = settings or get_settings()
    protector = DataProtector.from_settings(settings)
    storage = LocalStorage(settings)
    try:
        storage_key, extension, existing_status = _begin_processing(document_id, generation, settings)
        if existing_status is not None:
            return existing_status
        parsed = ParserRegistry(settings).parse(storage.resolve_key(storage_key), extension)

        with SessionLocal() as session:
            document = session.get(ResumeDocument, document_id)
            if document is None:
                raise AppError("PROCESSING_TARGET_NOT_FOUND", "The resume no longer exists", 404)
            parse_run = session.scalar(
                select(ResumeParseRun).where(
                    ResumeParseRun.resume_document_id == document_id,
                    ResumeParseRun.parser_version == PARSER_VERSION,
                    ResumeParseRun.run_generation == generation,
                )
            )
            if parse_run is None:
                parse_run = ResumeParseRun(
                    resume_document_id=document_id,
                    parser_version=PARSER_VERSION,
                    run_generation=generation,
                    status=ProcessingStatus.PROCESSING.value,
                    started_at=datetime.now(UTC),
                )
                session.add(parse_run)
                session.flush()
            else:
                session.execute(delete(ResumeTextBlock).where(ResumeTextBlock.parse_run_id == parse_run.id))

            for block in parsed.blocks:
                session.add(
                    ResumeTextBlock(
                        parse_run_id=parse_run.id,
                        sequence_no=block.sequence_no,
                        location_id=block.location_id,
                        page_no=block.page_no,
                        block_type=block.block_type,
                        text_enc=protector.encrypt_text(block.text),
                        char_start=block.char_start,
                        char_end=block.char_end,
                        bbox=block.bbox,
                        source=block.source,
                        confidence=block.confidence,
                        content_hash=hashlib.sha256(block.text.encode("utf-8")).hexdigest(),
                    )
                )
            parse_run.page_count = parsed.page_count
            parse_run.text_char_count = parsed.text_char_count
            parse_run.text_sha256 = hashlib.sha256(parsed.full_text.encode("utf-8")).hexdigest()
            parse_run.quality_metrics = parsed.quality_metrics
            document.scan_suspected = parsed.scan_suspected
            document.quality_flags = {
                **parsed.quality_metrics,
                "scan_suspected": parsed.scan_suspected,
            }
            if parsed.ocr_required:
                parse_run.status = ProcessingStatus.OCR_REQUIRED.value
                parse_run.finished_at = datetime.now(UTC)
                set_terminal_state(
                    session,
                    document_id,
                    generation,
                    ProcessingStatus.OCR_REQUIRED,
                    "OCR_REQUIRED",
                    "The PDF appears to be scanned and requires OCR",
                )
                session.commit()
                return ProcessingStatus.OCR_REQUIRED.value

            task = session.scalar(
                select(ProcessingTask).where(
                    ProcessingTask.resume_document_id == document_id,
                    ProcessingTask.generation == generation,
                )
            )
            if task is not None:
                task.current_step = "LLM_EXTRACTION"
            session.commit()
            parse_run_id = parse_run.id

        _heartbeat(document_id, generation, "LLM_EXTRACTION", settings)

        with SessionLocal() as session:
            blocks = list(
                session.scalars(
                    select(ResumeTextBlock)
                    .where(ResumeTextBlock.parse_run_id == parse_run_id)
                    .order_by(ResumeTextBlock.sequence_no)
                )
            )
            evidence_blocks = [
                EvidenceBlock(
                    id=block.id,
                    location=block.location_id,
                    text=protector.decrypt_text(block.text_enc),
                )
                for block in blocks
            ]

        extractor = ResumeExtractor(settings)
        with SessionLocal() as session:
            processing_task = session.scalar(select(ProcessingTask).where(
                ProcessingTask.resume_document_id == document_id,
                ProcessingTask.generation == generation,
            ))
            task_id = (
                (processing_task.celery_task_id or str(processing_task.id))
                if processing_task is not None else None
            )
            document = session.get(ResumeDocument, document_id)
            organization_id = document.organization_id if document is not None else None
            batch_job_id = (
                str(processing_task.batch_job_id)
                if processing_task is not None and processing_task.batch_job_id is not None
                else None
            )
            source_sha256 = document.sha256 if document is not None else None
        prepared_segments, segments_truncated = extractor.prepare_segments(
            evidence_blocks, f"{document_id}:generation:{generation}"
        )
        prepared_segments = [
            replace(item, request=replace(
                item.request, batch_job_id=batch_job_id, source_sha256=source_sha256
            ))
            for item in prepared_segments
        ]
        combined_request_hash = hashlib.sha256(
            "".join(item.request_hash for item in prepared_segments).encode()
        ).hexdigest()
        llm_manager = manager or create_llm_manager(settings, organization_id=organization_id)
        if organization_id is not None and llm_manager.attempt_recorder is None:
            llm_manager.attempt_recorder = make_independent_attempt_recorder(
                organization_id=organization_id,
                resume_document_id=document_id,
                request_hash=combined_request_hash,
                task_id=task_id,
                settings=settings,
            )
        owns_manager = manager is None

        async def run_extraction() -> ExtractionOutcome:
            try:
                results = []
                partial_failure_code = None
                for prepared in prepared_segments:
                    try:
                        results.append(await llm_manager.generate_validated(
                            prepared.request,
                            lambda response, current=prepared: extractor.validate_response(
                                response, current
                            ),
                        ))
                    except LLMExhaustedError as exc:
                        if not results:
                            raise
                        partial_failure_code = exc.code
                        break
                merged_profile, segment_conflict = extractor.merge_profiles(
                    [result.value for result in results]
                )
                providers = list(dict.fromkeys(result.response.provider for result in results))
                models = list(dict.fromkeys(result.response.model for result in results))
                return ExtractionOutcome(
                    profile=merged_profile,
                    response=results[-1].response,
                    request_hash=combined_request_hash,
                    input_truncated=segments_truncated,
                    attempts=[attempt for result in results for attempt in result.attempts],
                    repaired=any(result.repaired for result in results),
                    segment_conflict=segment_conflict,
                    providers=providers,
                    models=models,
                    partial_failure_code=partial_failure_code,
                )
            finally:
                if owns_manager or close_manager:
                    await llm_manager.aclose()

        try:
            outcome = run_coroutine_from_sync(run_extraction())
        except LLMExhaustedError as exc:
            with SessionLocal() as session:
                document = session.get(ResumeDocument, document_id)
                parse_run = session.get(ResumeParseRun, parse_run_id)
                if document is None or parse_run is None:
                    raise AppError(
                        "PROCESSING_TARGET_NOT_FOUND", "The resume no longer exists", 404
                    )
                rule = extract_safe_contact_fields(evidence_blocks)
                current = session.scalar(select(ResumeProfile).where(
                    ResumeProfile.candidate_id == document.candidate_id,
                    ResumeProfile.is_current.is_(True),
                ))
                existing = (
                    ResumeProfileSchema.model_validate(current.profile_json) if current else None
                )
                merged = merge_with_existing(existing, rule.profile)
                should_create = current is None or merged.model_dump(mode="json") != current.profile_json
                if should_create:
                    if current is not None:
                        current.is_current = False
                    version = (session.scalar(select(func.max(ResumeProfile.version_no)).where(
                        ResumeProfile.candidate_id == document.candidate_id
                    )) or 0) + 1
                    session.add(ResumeProfile(
                        organization_id=document.organization_id,
                        candidate_id=document.candidate_id,
                        parse_run_id=parse_run.id,
                        version_no=version,
                        parent_profile_id=current.id if current else None,
                        source_type=(ProfileSource.MERGED.value if current else ProfileSource.RULE.value),
                        schema_version=SCHEMA_VERSION,
                        prompt_version="rule-fallback-v1",
                        provider="rule-fallback",
                        model="contact-regex-v1",
                        profile_json=merged.model_dump(mode="json"),
                        validation_status=ValidationStatus.NEEDS_REVIEW.value,
                        validation_issues=[{"code": exc.code}, {"code": "RULE_FALLBACK"}],
                        is_current=True,
                    ))
                candidate = session.get(Candidate, document.candidate_id)
                if candidate is not None:
                    basic = merged.basic_information
                    if basic.email.value:
                        candidate.email_enc = protector.encrypt_text(basic.email.value)
                    if basic.phone.value:
                        candidate.phone_enc = protector.encrypt_text(basic.phone.value)
                if exc.code == "BUDGET_EXCEEDED":
                    final_status = ProcessingStatus.BUDGET_EXCEEDED
                elif exc.code == "LLM_DUPLICATE_REQUEST_BLOCKED":
                    final_status = ProcessingStatus.NEEDS_REVIEW
                elif current is not None or rule.extracted_count > 0:
                    final_status = ProcessingStatus.PARTIAL
                else:
                    final_status = ProcessingStatus.NEEDS_REVIEW
                set_terminal_state(
                    session, document_id, generation, final_status,
                    exc.code, exc.safe_message,
                )
                task = session.scalar(select(ProcessingTask).where(
                    ProcessingTask.resume_document_id == document_id,
                    ProcessingTask.generation == generation,
                ))
                if task is not None:
                    task.degraded = True
                    task.current_step = "DEGRADED_RULE_FALLBACK"
                parse_run.status = final_status.value
                parse_run.finished_at = datetime.now(UTC)
                session.commit()
                return final_status.value

        with SessionLocal() as session:
            document = session.get(ResumeDocument, document_id)
            parse_run = session.get(ResumeParseRun, parse_run_id)
            if document is None or parse_run is None:
                raise AppError("PROCESSING_TARGET_NOT_FOUND", "The resume no longer exists", 404)
            session.query(ResumeProfile).filter(
                ResumeProfile.candidate_id == document.candidate_id,
                ResumeProfile.is_current.is_(True),
            ).update({ResumeProfile.is_current: False}, synchronize_session=False)
            version = (
                session.scalar(
                    select(func.max(ResumeProfile.version_no)).where(
                        ResumeProfile.candidate_id == document.candidate_id
                    )
                )
                or 0
            ) + 1
            validation_issues = []
            final_status = ProcessingStatus.SUCCEEDED
            error_code = None
            if outcome.input_truncated:
                validation_issues.append({"code": "INPUT_TRUNCATED"})
                final_status = ProcessingStatus.PARTIAL
            if outcome.partial_failure_code:
                validation_issues.append({"code": outcome.partial_failure_code})
                error_code = outcome.partial_failure_code
                final_status = (
                    ProcessingStatus.BUDGET_EXCEEDED
                    if outcome.partial_failure_code == "BUDGET_EXCEEDED"
                    else ProcessingStatus.PARTIAL
                )
            if outcome.segment_conflict:
                validation_issues.append({"code": "SEGMENT_CONFLICT_REQUIRES_REVIEW"})
                final_status = ProcessingStatus.PARTIAL
            profile_provider = (
                outcome.providers[0] if outcome.providers and len(outcome.providers) == 1 else "mixed"
            )
            profile_model = (
                outcome.models[0] if outcome.models and len(outcome.models) == 1 else "multiple"
            )
            profile = ResumeProfile(
                organization_id=document.organization_id,
                candidate_id=document.candidate_id,
                parse_run_id=parse_run.id,
                version_no=version,
                source_type=ProfileSource.LLM.value,
                schema_version=SCHEMA_VERSION,
                prompt_version=PROMPT_VERSION,
                provider=profile_provider,
                model=profile_model,
                profile_json=outcome.profile.model_dump(mode="json"),
                validation_status=(
                    ValidationStatus.NEEDS_REVIEW.value
                    if validation_issues else ValidationStatus.VALID.value
                ),
                validation_issues=validation_issues,
                is_current=True,
            )
            candidate = session.get(Candidate, document.candidate_id)
            if candidate is not None:
                basic = outcome.profile.basic_information
                candidate.display_name_enc = (
                    protector.encrypt_text(basic.name.value) if basic.name.value else None
                )
                candidate.email_enc = protector.encrypt_text(basic.email.value) if basic.email.value else None
                candidate.phone_enc = protector.encrypt_text(basic.phone.value) if basic.phone.value else None
            session.add(profile)
            parse_run.status = final_status.value
            parse_run.finished_at = datetime.now(UTC)
            set_terminal_state(session, document_id, generation, final_status, error_code)
            session.commit()
            return final_status.value
    except (OperationalError, SoftTimeLimitExceeded):
        _release_for_task_retry(document_id, generation)
        raise
    except AppError as exc:
        with SessionLocal() as session:
            set_terminal_state(
                session,
                document_id,
                generation,
                ProcessingStatus.FAILED,
                exc.code,
                exc.message,
            )
            session.commit()
        return ProcessingStatus.FAILED.value
    except Exception:
        logger.exception("Resume processing failed", extra={"document_id": str(document_id)})
        with SessionLocal() as session:
            set_terminal_state(
                session,
                document_id,
                generation,
                ProcessingStatus.FAILED,
                "INTERNAL_PROCESSING_ERROR",
                "An unexpected processing error occurred",
            )
            session.commit()
        return ProcessingStatus.FAILED.value

