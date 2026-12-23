from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def unknown_to_none(value: object) -> object:
    if isinstance(value, str) and value.strip().lower() in {"", "unknown", "未知", "null", "n/a"}:
        return None
    return value


class StrictSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EvidenceRef(StrictSchema):
    block_id: UUID
    location: str = Field(min_length=1, max_length=200)
    quote: str = Field(min_length=1, max_length=500)


class SourcedValue(StrictSchema):
    value: str | None = Field(default=None, max_length=500)
    evidence: list[EvidenceRef] = Field(default_factory=list, max_length=5)

    _unknown_to_none = field_validator("value", mode="before")(unknown_to_none)

    @model_validator(mode="after")
    def require_evidence_for_value(self) -> Self:
        if self.value is not None and not self.evidence:
            raise ValueError("A non-null value requires source evidence")
        return self


class BasicInformation(StrictSchema):
    name: SourcedValue
    email: SourcedValue
    phone: SourcedValue


class EducationEntry(StrictSchema):
    school: str | None = Field(default=None, max_length=300)
    major: str | None = Field(default=None, max_length=300)
    degree: str | None = Field(default=None, max_length=100)
    start_date: str | None = Field(default=None, max_length=30)
    end_date: str | None = Field(default=None, max_length=30)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=8)

    _normalize_unknown = field_validator(
        "school", "major", "degree", "start_date", "end_date", mode="before"
    )(unknown_to_none)


class WorkExperienceEntry(StrictSchema):
    company: str | None = Field(default=None, max_length=300)
    title: str | None = Field(default=None, max_length=200)
    start_date: str | None = Field(default=None, max_length=30)
    end_date: str | None = Field(default=None, max_length=30)
    description: str | None = Field(default=None, max_length=5000)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=12)

    _normalize_unknown = field_validator(
        "company", "title", "start_date", "end_date", "description", mode="before"
    )(unknown_to_none)


class ProjectEntry(StrictSchema):
    name: str | None = Field(default=None, max_length=300)
    description: str | None = Field(default=None, max_length=5000)
    tech_stack: list[str] = Field(default_factory=list, max_length=100)
    responsibilities: str | None = Field(default=None, max_length=5000)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=12)

    _normalize_unknown = field_validator("name", "description", "responsibilities", mode="before")(
        unknown_to_none
    )


class SkillEntry(StrictSchema):
    name: str = Field(min_length=1, max_length=200)
    proficiency: str | None = Field(default=None, max_length=100)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=8)

    _normalize_unknown = field_validator("proficiency", mode="before")(unknown_to_none)


class CertificateEntry(StrictSchema):
    name: str = Field(min_length=1, max_length=300)
    obtained_at: str | None = Field(default=None, max_length=30)
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=8)

    _normalize_unknown = field_validator("obtained_at", mode="before")(unknown_to_none)


class ResumeProfileSchema(StrictSchema):
    basic_information: BasicInformation
    education: list[EducationEntry] = Field(default_factory=list, max_length=50)
    work_experience: list[WorkExperienceEntry] = Field(default_factory=list, max_length=100)
    projects: list[ProjectEntry] = Field(default_factory=list, max_length=100)
    skills: list[SkillEntry] = Field(default_factory=list, max_length=200)
    certificates: list[CertificateEntry] = Field(default_factory=list, max_length=100)

    @classmethod
    def empty(cls) -> "ResumeProfileSchema":
        empty = SourcedValue(value=None, evidence=[])
        return cls(
            basic_information=BasicInformation(name=empty, email=empty, phone=empty),
            education=[],
            work_experience=[],
            projects=[],
            skills=[],
            certificates=[],
        )


SCHEMA_VERSION = "resume-profile-v1"
PROMPT_VERSION = "resume-extraction-v2"

