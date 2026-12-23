import re
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from resumematch.core.config import Settings
from resumematch.core.security import DataProtector
from resumematch.models import (
    JobRequirement, JobVersion, MatchEvidence, MatchRequirementResult, MatchRun,
    ResumeProfile, ResumeTextBlock, Skill,
)
from resumematch.models.enums import ProcessingStatus, RequirementMatchStatus, RequirementType
from resumematch.schemas.profile import EvidenceRef, ResumeProfileSchema, WorkExperienceEntry
from resumematch.services.embeddings import EmbeddingService, EmbeddingUnavailable, cosine_similarity
from resumematch.services.skills import normalize_skill_key, resolve_skill
from resumematch.services.matching.scoring import calculate_match_metrics


ALGORITHM_VERSION = "matching-v2"
DIMENSION_BY_TYPE = {
    RequirementType.MUST_SKILL.value: "must_skills",
    RequirementType.PREFERRED_SKILL.value: "preferred_skills",
    RequirementType.PROJECT.value: "project_experience",
    RequirementType.WORK_EXPERIENCE.value: "work_experience",
    RequirementType.OTHER.value: "other",
}
VECTOR_DATABASE_SKILLS = {"向量数据库", "vector database", "vector databases"}
RELATIONAL_DATABASE_SKILLS = {
    "postgresql", "postgres", "mysql", "mariadb", "sqlite", "oracle database",
    "sql server", "microsoft sql server",
}


def _parse_year(value: str | None) -> int | None:
    if not value:
        return None
    match = re.search(r"(?:19|20)\d{2}", value)
    return int(match.group()) if match else None


def _work_years(items: list[WorkExperienceEntry]) -> float | None:
    now = datetime.now(UTC)
    intervals: list[tuple[int, int]] = []
    for item in items:
        start = _parse_year(item.start_date)
        end = _parse_year(item.end_date) or (now.year if item.end_date and item.end_date.casefold() in {"present", "current", "至今"} else None)
        if start and end and end >= start:
            intervals.append((start, end))
    if not intervals:
        return None
    merged: list[list[int]] = []
    for start, end in sorted(intervals):
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return float(sum(end - start for start, end in merged))


def _role_rule_relevant(job_title: str, work_title: str | None) -> bool:
    if not work_title:
        return False
    left = normalize_skill_key(job_title)
    right = normalize_skill_key(work_title)
    if left == right:
        return True
    generic = {"engineer", "developer", "manager", "senior", "junior", "lead", "工程师", "开发", "经理"}
    left_tokens = {x for x in re.findall(r"[\w+#.]+", left) if x not in generic and len(x) > 2}
    right_tokens = {x for x in re.findall(r"[\w+#.]+", right) if x not in generic and len(x) > 2}
    return bool(left_tokens & right_tokens)


def _texts_with_evidence(profile: ResumeProfileSchema, kind: str) -> list[tuple[str, list[EvidenceRef]]]:
    if kind == "skill":
        return [(x.name, x.evidence) for x in profile.skills]
    if kind == "project":
        return [(" ".join(filter(None, [x.name, x.description, x.responsibilities, " ".join(x.tech_stack)])), x.evidence)
                for x in profile.projects]
    return [(" ".join(filter(None, [x.title, x.company, x.description])), x.evidence)
            for x in profile.work_experience]


def _save_evidence(session: Session, result: MatchRequirementResult, refs: list[EvidenceRef],
                   protector: DataProtector, parse_run_id: UUID,
                   score: float | None = None) -> None:
    for ref in refs[:5]:
        block = session.get(ResumeTextBlock, ref.block_id)
        if block is None or block.parse_run_id != parse_run_id or block.location_id != ref.location:
            raise ValueError("Profile evidence does not belong to the matched resume parse run")
        normalized_quote = " ".join(ref.quote.split()).casefold()
        normalized_text = " ".join(protector.decrypt_text(block.text_enc).split()).casefold()
        if normalized_quote not in normalized_text:
            raise ValueError("Profile evidence quote is not present in its cited text block")
        session.add(MatchEvidence(
            requirement_result_id=result.id,
            text_block_id=ref.block_id,
            location_id=ref.location,
            quote_enc=protector.encrypt_text(ref.quote),
            source_content_hash=block.content_hash,
            evidence_role="SUPPORT",
            retrieval_score=score,
        ))


def execute_match(session: Session, run_id: UUID, settings: Settings,
                  embedding_service: EmbeddingService | None) -> MatchRun:
    run = session.scalar(select(MatchRun).options(
        selectinload(MatchRun.results).selectinload(MatchRequirementResult.evidences)
    ).where(MatchRun.id == run_id).with_for_update())
    if run is None:
        raise ValueError("Match run not found")
    if run.status == ProcessingStatus.SUCCEEDED.value:
        return run
    for previous_result in list(run.results):
        session.delete(previous_result)
    session.flush()
    run.status = ProcessingStatus.PROCESSING.value
    run.started_at = datetime.now(UTC)
    session.flush()
    profile_row = session.get(ResumeProfile, run.resume_profile_id)
    version = session.scalar(select(JobVersion).options(
        selectinload(JobVersion.requirements).selectinload(JobRequirement.skill)
    ).where(JobVersion.id == run.job_version_id))
    if profile_row is None or version is None:
        raise ValueError("Matching inputs no longer exist")
    profile = ResumeProfileSchema.model_validate(profile_row.profile_json)
    protector = DataProtector.from_settings(settings)
    score_inputs: list[dict[str, object]] = []
    semantic_available = embedding_service is not None
    semantic_error = None if embedding_service is not None else "EMBEDDING_NOT_CONFIGURED"

    for requirement in version.requirements:
        dimension = DIMENSION_BY_TYPE[requirement.requirement_type]
        status = RequirementMatchStatus.UNKNOWN.value
        rule_score = semantic_score = combined_score = None
        code = "INSUFFICIENT_INFORMATION"
        refs: list[EvidenceRef] = []

        if requirement.requirement_type in {RequirementType.MUST_SKILL.value, RequirementType.PREFERRED_SKILL.value}:
            assert requirement.skill is not None
            target = requirement.skill
            for item in profile.skills:
                resolved = resolve_skill(session, run.organization_id, item.name)
                if (resolved and resolved.id == target.id) or normalize_skill_key(item.name) == target.normalized_key:
                    status, rule_score, combined_score = RequirementMatchStatus.MATCHED.value, 1.0, 1.0
                    code, refs = "CANONICAL_OR_ALIAS_SKILL_EVIDENCE", item.evidence
                    break
            if rule_score is None:
                candidates = _texts_with_evidence(profile, "skill")
                if candidates and embedding_service is not None:
                    try:
                        vectors = embedding_service.embed(run.organization_id,
                            [target.canonical_name, *[text for text, _ in candidates]])
                        scores = [cosine_similarity(vectors[0], vector) for vector in vectors[1:]]
                        best = max(range(len(scores)), key=scores.__getitem__)
                        semantic_score = scores[best]
                        target_is_vector_database = normalize_skill_key(target.canonical_name) in {
                            normalize_skill_key(value) for value in VECTOR_DATABASE_SKILLS
                        }
                        candidate_is_relational_database = normalize_skill_key(
                            candidates[best][0]
                        ) in {normalize_skill_key(value) for value in RELATIONAL_DATABASE_SKILLS}
                        if target_is_vector_database and candidate_is_relational_database:
                            status, combined_score, code = (
                                RequirementMatchStatus.NOT_FOUND.value,
                                None,
                                "RELATED_DATABASE_IS_NOT_VECTOR_DATABASE",
                            )
                        elif semantic_score >= settings.embedding_match_threshold:
                            status, combined_score, code = RequirementMatchStatus.PARTIAL.value, semantic_score, "SEMANTIC_SKILL_RELATED"
                            refs = candidates[best][1]
                        elif semantic_score >= settings.embedding_partial_threshold:
                            status, combined_score, code = RequirementMatchStatus.PARTIAL.value, semantic_score, "SEMANTIC_SKILL_WEAK"
                            refs = candidates[best][1]
                        else:
                            status, combined_score, code = RequirementMatchStatus.NOT_FOUND.value, None, "NO_SKILL_EVIDENCE_FOUND"
                    except EmbeddingUnavailable as exc:
                        semantic_available, semantic_error = False, exc.code
                        status, combined_score, code = RequirementMatchStatus.UNKNOWN.value, None, "NO_RULE_EVIDENCE_SEMANTIC_UNAVAILABLE"
                elif not candidates:
                    status, code = RequirementMatchStatus.UNKNOWN.value, "NO_SKILL_INFORMATION"
                else:
                    status, code = RequirementMatchStatus.UNKNOWN.value, "SEMANTIC_UNAVAILABLE_FOR_SKILL"

        elif requirement.requirement_type == RequirementType.PROJECT.value:
            candidates = _texts_with_evidence(profile, "project")
            if not candidates:
                status, code = RequirementMatchStatus.UNKNOWN.value, "NO_PROJECT_INFORMATION"
            elif embedding_service is None:
                status, code = RequirementMatchStatus.UNKNOWN.value, "SEMANTIC_UNAVAILABLE_FOR_PROJECT"
                semantic_available, semantic_error = False, "EMBEDDING_NOT_CONFIGURED"
            else:
                try:
                    vectors = embedding_service.embed(run.organization_id,
                        [requirement.description, *[text for text, _ in candidates]])
                    scores = [cosine_similarity(vectors[0], vector) for vector in vectors[1:]]
                    best = max(range(len(scores)), key=scores.__getitem__)
                    semantic_score = scores[best]
                    if semantic_score >= settings.embedding_match_threshold:
                        status, combined_score, code = RequirementMatchStatus.MATCHED.value, semantic_score, "RELEVANT_PROJECT_EVIDENCE"
                        refs = candidates[best][1]
                    elif semantic_score >= settings.embedding_partial_threshold:
                        status, combined_score, code = RequirementMatchStatus.PARTIAL.value, semantic_score, "PARTIAL_PROJECT_RELEVANCE"
                        refs = candidates[best][1]
                    else:
                        status, combined_score, code = RequirementMatchStatus.NOT_FOUND.value, None, "NO_RELEVANT_PROJECT_EVIDENCE"
                except EmbeddingUnavailable as exc:
                    semantic_available, semantic_error = False, exc.code
                    status, code = RequirementMatchStatus.UNKNOWN.value, "SEMANTIC_UNAVAILABLE_FOR_PROJECT"

        elif requirement.requirement_type == RequirementType.WORK_EXPERIENCE.value:
            dated_items = [item for item in profile.work_experience
                           if _work_years([item]) is not None]
            relevant_items = [item for item in dated_items
                              if _role_rule_relevant(version.title, item.title)]
            remaining_items = [item for item in dated_items if item not in relevant_items]
            if remaining_items and embedding_service is not None:
                try:
                    query = f"{version.title}\n{version.description}"
                    texts = [" ".join(filter(None, [item.title, item.company, item.description]))
                             for item in remaining_items]
                    vectors = embedding_service.embed(run.organization_id, [query, *texts])
                    relevance_scores = [cosine_similarity(vectors[0], vector)
                                        for vector in vectors[1:]]
                    semantic_score = max(relevance_scores, default=None)
                    relevant_items.extend(item for item, score in zip(
                        remaining_items, relevance_scores, strict=True
                    ) if score >= settings.embedding_partial_threshold)
                except EmbeddingUnavailable as exc:
                    semantic_available, semantic_error = False, exc.code
            years = _work_years(relevant_items)
            if not dated_items:
                status, code = RequirementMatchStatus.UNKNOWN.value, "WORK_DURATION_UNKNOWN"
            elif years is None and not semantic_available and not relevant_items:
                status, code = RequirementMatchStatus.UNKNOWN.value, "WORK_RELEVANCE_UNAVAILABLE"
            elif years is None:
                status, rule_score, combined_score, code = RequirementMatchStatus.NOT_FOUND.value, None, None, "NO_RELEVANT_WORK_EVIDENCE"
            elif years >= float(requirement.min_years or 0):
                status, rule_score, combined_score, code = RequirementMatchStatus.MATCHED.value, 1.0, 1.0, "EXPLICIT_WORK_DURATION_MET"
                refs = [ref for item in relevant_items for ref in item.evidence][:5]
            elif years > 0:
                ratio = min(years / float(requirement.min_years or 1), 1.0)
                status, rule_score, combined_score, code = RequirementMatchStatus.PARTIAL.value, ratio, ratio, "EXPLICIT_WORK_DURATION_PARTIAL"
                refs = [ref for item in relevant_items for ref in item.evidence][:5]
            else:
                status, rule_score, combined_score, code = RequirementMatchStatus.NOT_FOUND.value, None, None, "NO_WORK_DURATION_EVIDENCE"
        else:
            status, code = RequirementMatchStatus.UNKNOWN.value, "MANUAL_VERIFICATION_REQUIRED"

        if status in {RequirementMatchStatus.MATCHED.value, RequirementMatchStatus.PARTIAL.value} and not refs:
            status, rule_score, combined_score, code = (
                RequirementMatchStatus.UNKNOWN.value,
                None,
                None,
                "SUPPORTING_EVIDENCE_UNAVAILABLE",
            )

        result = MatchRequirementResult(
            match_run_id=run.id, job_requirement_id=requirement.id, dimension=dimension,
            status=status, rule_score=rule_score, semantic_score=semantic_score,
            combined_score=combined_score, explanation_code=code,
            explanation_params={"missing_evidence_is_not_disproof": True},
        )
        session.add(result)
        session.flush()
        _save_evidence(session, result, refs, protector, profile_row.parse_run_id, semantic_score)
        score_inputs.append({
            "dimension": dimension,
            "status": status,
            "score": combined_score,
            "weight": float(requirement.weight),
            "has_valid_evidence": bool(refs),
        })

    scores, total, coverage, requirement_summary = calculate_match_metrics(
        score_inputs, run.weights
    )
    run.dimension_scores = scores
    run.match_score = total
    run.evidence_coverage = coverage
    run.calculation_details = {
        "formula": "mean(evidence-backed MATCHED/PARTIAL scores per dimension); weighted mean of scored dimensions using configured weights, renormalized over scored dimensions",
        "unknown_policy": "NOT_FOUND and UNKNOWN are excluded from score; only evidence-backed MATCHED/PARTIAL are scoreable",
        "effective_weights": {key: weight for key, weight in run.weights.items()
                              if scores.get(key) is not None},
        "requirement_summary": requirement_summary,
        "semantic_thresholds": {
            "partial": settings.embedding_partial_threshold,
            "match": settings.embedding_match_threshold,
        },
        "embedding_model": {
            "name": embedding_service.encoder.model_name if embedding_service else None,
            "version": embedding_service.encoder.model_version if embedding_service else None,
        },
    }
    run.semantic_available = semantic_available
    run.semantic_error_code = semantic_error
    run.status = ProcessingStatus.SUCCEEDED.value
    run.finished_at = datetime.now(UTC)
    session.commit()
    session.expire(run, ["results"])
    return run
