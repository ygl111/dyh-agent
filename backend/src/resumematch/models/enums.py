from enum import StrEnum


class UserStatus(StrEnum):
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class OrganizationStatus(StrEnum):
    ACTIVE = "ACTIVE"
    SUSPENDED = "SUSPENDED"


class MembershipRole(StrEnum):
    ADMIN = "ADMIN"
    RECRUITER = "RECRUITER"
    REVIEWER = "REVIEWER"


class ProcessingStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    OCR_REQUIRED = "OCR_REQUIRED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    DELETED = "DELETED"


class ParseBlockType(StrEnum):
    PARAGRAPH = "PARAGRAPH"
    TABLE_CELL = "TABLE_CELL"
    PDF_BLOCK = "PDF_BLOCK"
    OCR = "OCR"


class TextSource(StrEnum):
    NATIVE = "NATIVE"
    OCR = "OCR"


class ProfileSource(StrEnum):
    LLM = "LLM"
    HUMAN = "HUMAN"
    MERGED = "MERGED"
    RULE = "RULE"


class ValidationStatus(StrEnum):
    VALID = "VALID"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class BatchStatus(StrEnum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    COMPLETED_WITH_ERRORS = "COMPLETED_WITH_ERRORS"


class OutboxStatus(StrEnum):
    PENDING = "PENDING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


class LLMCallStatus(StrEnum):
    IN_FLIGHT = "IN_FLIGHT"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class JobStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


class JobVersionStatus(StrEnum):
    DRAFT = "DRAFT"
    PUBLISHED = "PUBLISHED"
    RETIRED = "RETIRED"


class RequirementType(StrEnum):
    MUST_SKILL = "MUST_SKILL"
    PREFERRED_SKILL = "PREFERRED_SKILL"
    PROJECT = "PROJECT"
    WORK_EXPERIENCE = "WORK_EXPERIENCE"
    OTHER = "OTHER"


class RequirementImportance(StrEnum):
    MUST = "MUST"
    SHOULD = "SHOULD"
    NICE = "NICE"


class RequirementMatchStatus(StrEnum):
    MATCHED = "MATCHED"
    PARTIAL = "PARTIAL"
    NOT_FOUND = "NOT_FOUND"
    UNKNOWN = "UNKNOWN"


class MatchReviewDecision(StrEnum):
    CONFIRMED = "CONFIRMED"
    NEEDS_CORRECTION = "NEEDS_CORRECTION"
    FLAGGED = "FLAGGED"

