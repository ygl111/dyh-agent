from datetime import datetime
from decimal import Decimal
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class MatchingWeights(BaseModel):
    model_config = ConfigDict(extra="forbid")

    must_skills: Decimal = Field(default=Decimal("0.50"), ge=0)
    preferred_skills: Decimal = Field(default=Decimal("0.20"), ge=0)
    project_experience: Decimal = Field(default=Decimal("0.20"), ge=0)
    work_experience: Decimal = Field(default=Decimal("0.10"), ge=0)

    @model_validator(mode="after")
    def validate_total(self) -> Self:
        total = sum(self.model_dump().values(), Decimal("0"))
        if total <= 0:
            raise ValueError("At least one matching weight must be positive")
        return self

    def normalized(self) -> dict[str, float]:
        values = self.model_dump()
        total = sum(values.values(), Decimal("0"))
        return {key: float(value / total) for key, value in values.items()}


class MatchCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resume_id: UUID
    job_id: UUID
    job_version_id: UUID | None = None
    weights: MatchingWeights = Field(default_factory=MatchingWeights)


class MatchCreateResponse(BaseModel):
    id: UUID
    status: str
    job_version_id: UUID
    resume_profile_id: UUID
    algorithm_version: str


class MatchListItem(BaseModel):
    id: UUID
    status: str
    candidate_id: UUID
    resume_id: UUID
    resume_filename: str
    resume_profile_id: UUID
    profile_version_no: int
    job_version_id: UUID
    job_version_no: int
    job_title: str
    match_score: float | None
    evidence_coverage: float | None
    explanation_status: str
    algorithm_version: str
    created_at: datetime
    finished_at: datetime | None


class MatchListResponse(BaseModel):
    items: list[MatchListItem]
    total: int
    offset: int
    limit: int


class MatchEvidenceResponse(BaseModel):
    text_block_id: UUID
    location: str
    quote: str
    source_content_hash: str | None
    evidence_role: str
    retrieval_score: float | None


class RequirementMatchResponse(BaseModel):
    requirement_id: UUID
    requirement_type: str
    description: str
    dimension: str
    status: str
    rule_score: float | None
    semantic_score: float | None
    combined_score: float | None
    explanation_code: str
    explanation_params: dict
    evidences: list[MatchEvidenceResponse]


class MatchExplanation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    strengths: list[str] = Field(default_factory=list, max_length=30)
    skill_gaps: list[str] = Field(default_factory=list, max_length=30)
    relevant_projects: list[str] = Field(default_factory=list, max_length=30)
    verification_needed: list[str] = Field(default_factory=list, max_length=30)


class RequirementSummary(BaseModel):
    total_requirement_count: int
    evaluated_requirement_count: int
    not_found_count: int
    unknown_count: int
    supported_requirement_count: int
    evidence_coverage_percent: float
    coverage_basis: str
    low_confidence: bool
    low_confidence_threshold_percent: float


class MatchReportResponse(BaseModel):
    id: UUID
    status: str
    candidate_id: UUID
    resume_id: UUID
    resume_profile_id: UUID
    profile_version_no: int
    job_version_id: UUID
    job_version_no: int
    algorithm_version: str
    weights: dict[str, float]
    match_score: float | None
    evidence_coverage: float | None
    requirement_summary: RequirementSummary
    dimension_scores: dict
    calculation_details: dict
    semantic_available: bool
    semantic_error_code: str | None
    explanation_status: str
    explanation: MatchExplanation | None
    results: list[RequirementMatchResponse]
    created_at: datetime
    finished_at: datetime | None
    disclaimer: str = "This report assists human review and must not be used for automatic rejection."


class MatchReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: str = Field(pattern="^(CONFIRMED|NEEDS_CORRECTION|FLAGGED)$")
    note: str | None = Field(default=None, max_length=5000)


class MatchReviewResponse(BaseModel):
    id: UUID
    match_run_id: UUID
    decision: str
    note: str | None
    reviewer_id: UUID
    created_at: datetime


class ProfileCorrectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    field_path: str = Field(min_length=2, max_length=500, pattern=r"^/")
    new_value: object
    reason: str | None = Field(default=None, max_length=2000)


class ProfileCorrectionResponse(BaseModel):
    profile_id: UUID
    version_no: int
    field_path: str
    validation_status: str

