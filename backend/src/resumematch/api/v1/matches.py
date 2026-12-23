from uuid import UUID

from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from resumematch.api.deps import AppSettings, CurrentUser, DbSession
from resumematch.core.security import DataProtector
from resumematch.models import (
    JobRequirement, JobVersion, MatchReview, MatchRun, ResumeDocument,
    ResumeParseRun, ResumeProfile,
)
from resumematch.schemas.matching import (
    MatchCreate, MatchCreateResponse, MatchEvidenceResponse, MatchExplanation,
    MatchListItem, MatchListResponse, MatchReportResponse, MatchReviewCreate,
    MatchReviewResponse, RequirementMatchResponse, RequirementSummary,
)
from resumematch.services.matching.service import create_match_run, get_match_run
from resumematch.services.matching.scoring import LOW_EVIDENCE_COVERAGE_THRESHOLD
from resumematch.tasks.outbox import dispatch_event_now


router = APIRouter(prefix="/matches", tags=["matches"])


@router.post("", response_model=MatchCreateResponse, status_code=status.HTTP_202_ACCEPTED)
def create(payload: MatchCreate, session: DbSession, user: CurrentUser) -> MatchCreateResponse:
    run, event_id = create_match_run(session, user.organization_id, user.id, payload)
    session.commit()
    dispatch_event_now(event_id)
    session.refresh(run)
    return MatchCreateResponse(id=run.id, status=run.status, job_version_id=run.job_version_id,
                               resume_profile_id=run.resume_profile_id,
                               algorithm_version=run.algorithm_version)


@router.get("", response_model=MatchListResponse)
def list_all(
    session: DbSession,
    settings: AppSettings,
    user: CurrentUser,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> MatchListResponse:
    filters = (MatchRun.organization_id == user.organization_id,)
    total = int(session.scalar(select(func.count()).select_from(MatchRun).where(*filters)) or 0)
    rows = list(session.execute(
        select(MatchRun, ResumeProfile, ResumeDocument, JobVersion)
        .join(ResumeProfile, ResumeProfile.id == MatchRun.resume_profile_id)
        .join(ResumeParseRun, ResumeParseRun.id == ResumeProfile.parse_run_id)
        .join(ResumeDocument, ResumeDocument.id == ResumeParseRun.resume_document_id)
        .join(JobVersion, JobVersion.id == MatchRun.job_version_id)
        .where(*filters)
        .order_by(MatchRun.created_at.desc(), MatchRun.id.desc())
        .offset(offset)
        .limit(limit)
    ))
    protector = DataProtector.from_settings(settings)
    return MatchListResponse(
        items=[MatchListItem(
            id=run.id,
            status=run.status,
            candidate_id=profile.candidate_id,
            resume_id=document.id,
            resume_filename=protector.decrypt_text(document.original_filename_enc),
            resume_profile_id=profile.id,
            profile_version_no=profile.version_no,
            job_version_id=version.id,
            job_version_no=version.version_no,
            job_title=version.title,
            match_score=float(run.match_score) if run.match_score is not None else None,
            evidence_coverage=(
                float(run.evidence_coverage) if run.evidence_coverage is not None else None
            ),
            explanation_status=run.explanation_status,
            algorithm_version=run.algorithm_version,
            created_at=run.created_at,
            finished_at=run.finished_at,
        ) for run, profile, document, version in rows],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/{match_id}", response_model=MatchReportResponse)
def report(match_id: UUID, session: DbSession, settings: AppSettings,
           user: CurrentUser) -> MatchReportResponse:
    run = get_match_run(session, user.organization_id, match_id)
    requirement_ids = [x.job_requirement_id for x in run.results]
    requirements = {x.id: x for x in session.scalars(select(JobRequirement).where(
        JobRequirement.id.in_(requirement_ids)))} if requirement_ids else {}
    version = session.get(JobVersion, run.job_version_id)
    assert version is not None
    profile = session.get(ResumeProfile, run.resume_profile_id)
    assert profile is not None
    parse_run = session.get(ResumeParseRun, profile.parse_run_id)
    assert parse_run is not None
    document = session.get(ResumeDocument, parse_run.resume_document_id)
    assert document is not None
    protector = DataProtector.from_settings(settings)
    results = []
    for value in run.results:
        req = requirements[value.job_requirement_id]
        results.append(RequirementMatchResponse(
            requirement_id=req.id, requirement_type=req.requirement_type,
            description=req.description, dimension=value.dimension, status=value.status,
            rule_score=float(value.rule_score) if value.rule_score is not None else None,
            semantic_score=float(value.semantic_score) if value.semantic_score is not None else None,
            combined_score=float(value.combined_score) if value.combined_score is not None else None,
            explanation_code=value.explanation_code, explanation_params=value.explanation_params,
            evidences=[MatchEvidenceResponse(
                text_block_id=e.text_block_id, location=e.location_id,
                quote=protector.decrypt_text(e.quote_enc), evidence_role=e.evidence_role,
                source_content_hash=e.source_content_hash,
                retrieval_score=float(e.retrieval_score) if e.retrieval_score is not None else None,
            ) for e in value.evidences],
        ))
    requirement_summary = run.calculation_details.get("requirement_summary")
    if requirement_summary is None:
        supported_count = sum(
            value.status in {"MATCHED", "PARTIAL"}
            and value.combined_score is not None
            and bool(value.evidences)
            for value in run.results
        )
        total_count = len(run.results)
        coverage = supported_count / total_count * 100 if total_count else 0.0
        requirement_summary = {
            "total_requirement_count": total_count,
            "evaluated_requirement_count": supported_count + sum(
                value.status == "NOT_FOUND" for value in run.results
            ),
            "not_found_count": sum(value.status == "NOT_FOUND" for value in run.results),
            "unknown_count": sum(value.status == "UNKNOWN" for value in run.results),
            "supported_requirement_count": supported_count,
            "evidence_coverage_percent": round(coverage, 2),
            "coverage_basis": "supported MATCHED/PARTIAL requirements / all job requirements",
            "low_confidence": coverage < LOW_EVIDENCE_COVERAGE_THRESHOLD,
            "low_confidence_threshold_percent": LOW_EVIDENCE_COVERAGE_THRESHOLD,
        }
    return MatchReportResponse(
        id=run.id, status=run.status, candidate_id=profile.candidate_id,
        resume_id=document.id, resume_profile_id=run.resume_profile_id,
        profile_version_no=profile.version_no,
        job_version_id=run.job_version_id, job_version_no=version.version_no,
        algorithm_version=run.algorithm_version, weights=run.weights,
        match_score=float(run.match_score) if run.match_score is not None else None,
        evidence_coverage=float(run.evidence_coverage) if run.evidence_coverage is not None else None,
        requirement_summary=RequirementSummary.model_validate(requirement_summary),
        dimension_scores=run.dimension_scores, calculation_details=run.calculation_details,
        semantic_available=run.semantic_available, semantic_error_code=run.semantic_error_code,
        explanation_status=run.explanation_status,
        explanation=MatchExplanation.model_validate(run.explanation_json) if run.explanation_json else None,
        results=results, created_at=run.created_at, finished_at=run.finished_at,
    )


@router.post("/{match_id}/reviews", response_model=MatchReviewResponse,
             status_code=status.HTTP_201_CREATED)
def review(match_id: UUID, payload: MatchReviewCreate, session: DbSession,
           user: CurrentUser) -> MatchReviewResponse:
    get_match_run(session, user.organization_id, match_id)
    value = MatchReview(organization_id=user.organization_id, match_run_id=match_id,
                        decision=payload.decision, note=payload.note, reviewer_id=user.id)
    session.add(value)
    session.commit()
    return MatchReviewResponse(id=value.id, match_run_id=value.match_run_id,
                               decision=value.decision, note=value.note,
                               reviewer_id=value.reviewer_id, created_at=value.created_at)
