from uuid import UUID

from sqlalchemy import select

from resumematch.core.config import get_settings
from resumematch.db.session import SessionLocal
from resumematch.models import JobRequirement, ProcessingTask, ResumeParseRun, ResumeProfile
from resumematch.models.enums import ProcessingStatus
from resumematch.core.security import DataProtector
from resumematch.services.llm.audit import make_independent_attempt_recorder
from resumematch.services.llm.base import LLMExhaustedError
from resumematch.services.llm.manager import create_llm_manager
from resumematch.services.matching.explanation import (
    explain_computed_match,
    prepare_match_explanation,
)
from resumematch.services.async_runtime import run_coroutine_from_sync
from resumematch.services.embeddings.bge_m3 import get_bge_m3_encoder
from resumematch.services.embeddings.service import EmbeddingService
from resumematch.services.matching.engine import execute_match
from resumematch.tasks.celery_app import celery_app


@celery_app.task(name="resumematch.process_match_run")
def process_match_run_task(match_run_id: str) -> None:
    settings = get_settings()
    parsed_run_id = UUID(match_run_id)

    # Phase 1: Short DB session for deterministic scoring and assembling the plain-dict packet.
    # Never hold a pooled PostgreSQL connection open across external LLM HTTP calls.
    organization_id = None
    batch_job_id = None
    packet: dict[str, object] | None = None
    with SessionLocal() as session:
        try:
            service = EmbeddingService(session, get_bge_m3_encoder(settings))
            run = execute_match(session, parsed_run_id, settings, service)
            # Explanation is downstream from deterministic scoring and cannot alter it.
            if run.explanation_status == ProcessingStatus.SUCCEEDED.value:
                session.commit()
                return
            if not settings.llm_requests_enabled:
                # A rule-only run needs neither a provider client nor a diagnostic key.
                run.explanation_status = ProcessingStatus.NEEDS_REVIEW.value
                session.commit()
                return
            protector = DataProtector.from_settings(settings)
            organization_id = run.organization_id
            profile_parse_run_id = session.scalar(select(ResumeProfile.parse_run_id).where(
                ResumeProfile.id == run.resume_profile_id
            ))
            resume_document_id = session.scalar(select(ResumeParseRun.resume_document_id).where(
                ResumeParseRun.id == profile_parse_run_id
            )) if profile_parse_run_id is not None else None
            batch_job_id = session.scalar(select(ProcessingTask.batch_job_id).where(
                ProcessingTask.resume_document_id == resume_document_id,
                ProcessingTask.batch_job_id.is_not(None),
            ).order_by(ProcessingTask.generation.desc()).limit(1)) if resume_document_id else None
            req_ids = [result.job_requirement_id for result in run.results]
            req_descriptions = dict(
                session.execute(
                    select(JobRequirement.id, JobRequirement.description).where(
                        JobRequirement.id.in_(req_ids)
                    )
                ).all()
            ) if req_ids else {}
            packet = {
                "score": float(run.match_score) if run.match_score is not None else None,
                "weights": run.weights,
                "dimension_scores": run.dimension_scores,
                "calculation": run.calculation_details,
                "requirements": [
                    {
                        "description": req_descriptions[result.job_requirement_id],
                        "dimension": result.dimension,
                        "status": result.status,
                        "code": result.explanation_code,
                        "rule_score": (
                            float(result.rule_score) if result.rule_score is not None else None
                        ),
                        "semantic_score": (
                            float(result.semantic_score)
                            if result.semantic_score is not None else None
                        ),
                        "combined_score": (
                            float(result.combined_score)
                            if result.combined_score is not None else None
                        ),
                        "evidence": [protector.decrypt_text(e.quote_enc) for e in result.evidences],
                    }
                    for result in run.results
                ],
            }
            session.commit()
        except Exception:
            session.rollback()
            from resumematch.models import MatchRun
            run = session.get(MatchRun, parsed_run_id)
            if run is not None:
                if run.status == ProcessingStatus.SUCCEEDED.value:
                    if run.explanation_status != ProcessingStatus.SUCCEEDED.value:
                        run.explanation_status = ProcessingStatus.FAILED.value
                        session.commit()
                    raise
                run.status = ProcessingStatus.FAILED.value
                run.error_code = "MATCH_EXECUTION_FAILED"
                run.error_detail_safe = "The deterministic matching task failed"
                session.commit()
            raise

    # Phase 2: Pure network/async LLM call with ZERO pooled DB connections checked out.
    assert packet is not None and organization_id is not None
    prepared = prepare_match_explanation(
        packet,
        request_id=f"match-run:{match_run_id}:explanation",
        max_output_tokens=settings.llm_match_output_tokens,
        batch_job_id=str(batch_job_id) if batch_job_id else None,
    )

    async def generate_explanation():
        recorder = make_independent_attempt_recorder(
            organization_id=organization_id,
            request_hash=prepared.request_hash,
            task_id=match_run_id,
            settings=settings,
        )
        manager = create_llm_manager(settings, organization_id=organization_id)
        try:
            manager.attempt_recorder = recorder
            return await explain_computed_match(manager, packet, prepared)
        finally:
            await manager.aclose()

    explanation_payload = None
    explanation_status = ProcessingStatus.FAILED.value
    try:
        explanation = run_coroutine_from_sync(generate_explanation())
    except LLMExhaustedError:
        explanation_status = ProcessingStatus.NEEDS_REVIEW.value
    except Exception:
        explanation_status = ProcessingStatus.FAILED.value
    else:
        explanation_payload = explanation.value.model_dump(mode="json")
        explanation_status = ProcessingStatus.SUCCEEDED.value

    # Phase 3: Short DB session (<5ms) to persist downstream explanation outcome.
    from resumematch.models import MatchRun
    with SessionLocal() as session:
        run = session.get(MatchRun, parsed_run_id)
        if run is not None:
            if explanation_payload is not None:
                run.explanation_json = explanation_payload
            run.explanation_status = explanation_status
            session.commit()
