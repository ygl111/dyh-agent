from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


SkillName = Annotated[str, Field(min_length=1, max_length=200)]
RequirementText = Annotated[str, Field(min_length=1, max_length=2000)]
ResponsibilityText = Annotated[str, Field(min_length=1, max_length=2000)]


class JobRequirementsInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    must_have_skills: list[SkillName] = Field(default_factory=list, max_length=100)
    preferred_skills: list[SkillName] = Field(default_factory=list, max_length=100)
    min_relevant_experience_years: float | None = Field(default=None, ge=0, le=60)
    project_requirements: list[RequirementText] = Field(default_factory=list, max_length=50)
    other_conditions: list[RequirementText] = Field(default_factory=list, max_length=50)


class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=20_000)
    responsibilities: list[ResponsibilityText] = Field(default_factory=list, max_length=100)
    requirements: JobRequirementsInput
    source: str = Field(default="MANUAL", pattern="^(MANUAL|LLM_CONFIRMED)$")

    @model_validator(mode="after")
    def require_job_content(self) -> "JobCreate":
        req = self.requirements
        if not any(
            [
                req.must_have_skills,
                req.preferred_skills,
                req.min_relevant_experience_years is not None,
                req.project_requirements,
                req.other_conditions,
            ]
        ):
            raise ValueError("At least one explicit job requirement is required")
        return self


class JobUpdate(JobCreate):
    """A complete replacement that always produces a new immutable job version."""


class JobRequirementResponse(BaseModel):
    id: UUID
    sequence_no: int
    requirement_type: str
    importance: str
    description: str
    skill_id: UUID | None
    canonical_skill: str | None
    min_years: float | None
    weight: float


class JobVersionResponse(BaseModel):
    id: UUID
    version_no: int
    title: str
    description: str
    responsibilities: list[str]
    status: str
    source: str
    requirements: list[JobRequirementResponse]
    created_at: datetime


class JobRequirementAuditResponse(BaseModel):
    id: UUID
    job_version_id: UUID
    job_version_no: int
    previous_job_version_id: UUID | None
    requirement_id: UUID
    related_requirement_id: UUID | None
    operation_type: str
    before_state: dict | None
    after_state: dict | None
    actor_user_id: UUID | None
    changed_at: datetime


class JobResponse(BaseModel):
    id: UUID
    title: str
    status: str
    current_version_id: UUID
    current_version: JobVersionResponse
    created_at: datetime
    updated_at: datetime


class JobListItem(BaseModel):
    id: UUID
    title: str
    status: str
    current_version_id: UUID
    current_version_no: int
    created_at: datetime
    updated_at: datetime


class JobListResponse(BaseModel):
    items: list[JobListItem]
    total: int
    offset: int
    limit: int


class JobExtractionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=20_000)


class JobExtractionResponse(BaseModel):
    requirements: JobRequirementsInput
    responsibilities: list[str]
    provider: str
    model: str
    prompt_version: str

