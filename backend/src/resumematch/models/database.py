from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from resumematch.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from resumematch.models.enums import (
    BatchStatus,
    LLMCallStatus,
    JobStatus,
    JobVersionStatus,
    MatchReviewDecision,
    MembershipRole,
    OrganizationStatus,
    OutboxStatus,
    ParseBlockType,
    ProcessingStatus,
    RequirementImportance,
    RequirementMatchStatus,
    RequirementType,
    ProfileSource,
    TextSource,
    UserStatus,
    ValidationStatus,
)


def enum_values(enum_type: type) -> str:
    return ",".join(f"'{value.value}'" for value in enum_type)


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({enum_values(OrganizationStatus)})", name="status_allowed"
        ),
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=OrganizationStatus.ACTIVE.value, nullable=False
    )
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(f"status IN ({enum_values(UserStatus)})", name="status_allowed"),
    )

    email_normalized: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=UserStatus.ACTIVE.value, nullable=False
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    memberships: Mapped[list["OrganizationMembership"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class OrganizationMembership(Base):
    __tablename__ = "organization_memberships"
    __table_args__ = (
        CheckConstraint(f"role IN ({enum_values(MembershipRole)})", name="role_allowed"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(
        String(20), default=MembershipRole.RECRUITER.value, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    organization: Mapped[Organization] = relationship()
    user: Mapped[User] = relationship(back_populates="memberships")


class Candidate(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "candidates"

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    display_name_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    email_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    phone_enc: Mapped[bytes | None] = mapped_column(LargeBinary)
    source: Mapped[str] = mapped_column(String(40), default="UPLOAD", nullable=False)
    created_by: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ResumeDocument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "resume_documents"
    __table_args__ = (
        CheckConstraint("size_bytes > 0", name="size_positive"),
        CheckConstraint(
            f"status IN ({enum_values(ProcessingStatus)})", name="status_allowed"
        ),
        Index(
            "uq_resume_documents_org_sha_active",
            "organization_id",
            "sha256",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
        Index("ix_resume_documents_org_status_created", "organization_id", "status", "created_at"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    candidate_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("candidates.id", ondelete="CASCADE")
    )
    original_filename_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), unique=True, nullable=False)
    media_type: Mapped[str] = mapped_column(String(100), nullable=False)
    extension: Mapped[str] = mapped_column(String(10), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), default=ProcessingStatus.PENDING.value, nullable=False
    )
    scan_suspected: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    quality_flags: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_detail_safe: Mapped[str | None] = mapped_column(Text)
    uploaded_by: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    parse_runs: Mapped[list["ResumeParseRun"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class ResumeParseRun(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "resume_parse_runs"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({enum_values(ProcessingStatus)})", name="status_allowed"
        ),
        UniqueConstraint(
            "resume_document_id", "parser_version", "run_generation", name="uq_parse_run_generation"
        ),
    )

    resume_document_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("resume_documents.id", ondelete="CASCADE"), index=True
    )
    parser_version: Mapped[str] = mapped_column(String(50), nullable=False)
    ocr_engine_version: Mapped[str | None] = mapped_column(String(100))
    run_generation: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), default=ProcessingStatus.PENDING.value, nullable=False
    )
    page_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    text_char_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    text_sha256: Mapped[str | None] = mapped_column(String(64))
    quality_metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_detail_safe: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    document: Mapped[ResumeDocument] = relationship(back_populates="parse_runs")
    text_blocks: Mapped[list["ResumeTextBlock"]] = relationship(
        back_populates="parse_run", cascade="all, delete-orphan", order_by="ResumeTextBlock.sequence_no"
    )
    profiles: Mapped[list["ResumeProfile"]] = relationship(
        back_populates="parse_run", cascade="all, delete-orphan"
    )


class ResumeTextBlock(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "resume_text_blocks"
    __table_args__ = (
        CheckConstraint(f"block_type IN ({enum_values(ParseBlockType)})", name="block_type_allowed"),
        CheckConstraint(f"source IN ({enum_values(TextSource)})", name="source_allowed"),
        UniqueConstraint("parse_run_id", "sequence_no", name="uq_text_block_sequence"),
        Index("ix_text_blocks_run_page_sequence", "parse_run_id", "page_no", "sequence_no"),
    )

    parse_run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("resume_parse_runs.id", ondelete="CASCADE")
    )
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    location_id: Mapped[str] = mapped_column(String(200), nullable=False)
    page_no: Mapped[int | None] = mapped_column(Integer)
    block_type: Mapped[str] = mapped_column(String(30), nullable=False)
    text_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    char_start: Mapped[int] = mapped_column(Integer, nullable=False)
    char_end: Mapped[int] = mapped_column(Integer, nullable=False)
    bbox: Mapped[list[float] | None] = mapped_column(JSONB)
    source: Mapped[str] = mapped_column(String(20), default=TextSource.NATIVE.value)
    confidence: Mapped[float | None]
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    parse_run: Mapped[ResumeParseRun] = relationship(back_populates="text_blocks")


class ResumeProfile(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "resume_profiles"
    __table_args__ = (
        CheckConstraint(f"source_type IN ({enum_values(ProfileSource)})", name="source_type_allowed"),
        CheckConstraint(
            f"validation_status IN ({enum_values(ValidationStatus)})",
            name="validation_status_allowed",
        ),
        UniqueConstraint("candidate_id", "version_no", name="uq_profile_candidate_version"),
        Index(
            "uq_resume_profiles_candidate_current",
            "candidate_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    candidate_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("candidates.id", ondelete="CASCADE"), index=True
    )
    parse_run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("resume_parse_runs.id", ondelete="CASCADE")
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_profile_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("resume_profiles.id", ondelete="SET NULL")
    )
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(50), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(50), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    profile_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    validation_status: Mapped[str] = mapped_column(String(20), nullable=False)
    validation_issues: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    parse_run: Mapped[ResumeParseRun] = relationship(back_populates="profiles")


class ProfileCorrection(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "profile_corrections"

    profile_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("resume_profiles.id", ondelete="CASCADE"), index=True
    )
    field_path: Mapped[str] = mapped_column(String(500), nullable=False)
    change_type: Mapped[str] = mapped_column(String(20), nullable=False)
    old_value_hash: Mapped[str | None] = mapped_column(String(64))
    new_value_hash: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)
    reviewer_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


class ProcessingTask(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "processing_tasks"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({enum_values(ProcessingStatus)})", name="status_allowed"
        ),
        UniqueConstraint("resume_document_id", "generation", name="uq_task_document_generation"),
        UniqueConstraint("idempotency_key", name="uq_processing_task_idempotency_key"),
        Index("ix_processing_tasks_status_updated", "status", "updated_at"),
        Index("ix_processing_tasks_status_lease", "status", "lease_expires_at"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    batch_job_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("batch_jobs.id", ondelete="SET NULL"), index=True
    )
    resume_document_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("resume_documents.id", ondelete="CASCADE")
    )
    generation: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), default=ProcessingStatus.PENDING.value, nullable=False
    )
    current_step: Mapped[str] = mapped_column(String(50), default="QUEUED", nullable=False)
    celery_task_id: Mapped[str | None] = mapped_column(String(100))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    recovered_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    degraded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_detail_safe: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BatchJob(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "batch_jobs"
    __table_args__ = (
        CheckConstraint(f"status IN ({enum_values(BatchStatus)})", name="status_allowed"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(
        String(30), default=BatchStatus.PENDING.value, nullable=False
    )
    total_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_by: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    llm_budget_config: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    llm_http_request_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BatchItem(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "batch_items"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({enum_values(ProcessingStatus)})", name="status_allowed"
        ),
    )

    batch_job_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("batch_jobs.id", ondelete="CASCADE"), index=True
    )
    resume_document_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("resume_documents.id", ondelete="SET NULL")
    )
    original_filename_safe: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_detail_safe: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


class OutboxEvent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint(f"status IN ({enum_values(OutboxStatus)})", name="status_allowed"),
        Index("ix_outbox_status_created", "status", "created_at"),
    )

    aggregate_type: Mapped[str] = mapped_column(String(50), nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=OutboxStatus.PENDING.value, nullable=False
    )
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_detail_safe: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LLMCallRecord(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "llm_call_records"
    __table_args__ = (
        CheckConstraint(f"status IN ({enum_values(LLMCallStatus)})", name="status_allowed"),
        Index("ix_llm_calls_request_attempt", "request_id", "attempt_no"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    resume_document_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("resume_documents.id", ondelete="CASCADE")
    )
    task_id: Mapped[str | None] = mapped_column(String(100))
    purpose: Mapped[str] = mapped_column(String(50), nullable=False)
    request_id: Mapped[str] = mapped_column(String(100), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    is_fallback: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fallback_reason: Mapped[str | None] = mapped_column(String(100))
    retry_delay_ms: Mapped[int | None] = mapped_column(Integer)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(50), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(50), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer)
    error_category: Mapped[str | None] = mapped_column(String(100))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pydantic_valid: Mapped[bool | None] = mapped_column(Boolean)
    json_valid: Mapped[bool | None] = mapped_column(Boolean)
    validation_issues: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_amount: Mapped[float | None] = mapped_column(Numeric(18, 8))
    cost_currency: Mapped[str | None] = mapped_column(String(3))


class LLMCallResponse(UUIDPrimaryKeyMixin, Base):
    """Encrypted raw response retained only for bounded diagnostic replay."""
    __tablename__ = "llm_call_responses"
    __table_args__ = (
        Index("ix_llm_call_responses_expiry", "expires_at"),
        UniqueConstraint(
            "llm_call_record_id", name="uq_llm_call_responses_call"
        ),
    )

    llm_call_record_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("llm_call_records.id", ondelete="CASCADE"),
        nullable=False,
    )
    nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    response_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_location: Mapped[str] = mapped_column(String(120), nullable=False)
    json_valid: Mapped[bool | None] = mapped_column(Boolean)
    pydantic_valid: Mapped[bool | None] = mapped_column(Boolean)
    validation_issues: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class LLMResponseReplayAudit(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "llm_response_replay_audits"
    __table_args__ = (Index("ix_llm_response_replay_audits_created", "created_at"),)

    task_id: Mapped[str] = mapped_column(String(100), nullable=False)
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    outcome: Mapped[str] = mapped_column(String(50), nullable=False)
    details_safe: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


class LLMBudgetReservation(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "llm_budget_reservations"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_llm_budget_reservation_idempotency"),
        CheckConstraint("status IN ('RESERVED','SETTLED','REJECTED')", name="status_allowed"),
        Index("ix_llm_budget_reservations_batch_provider", "batch_job_id", "provider"),
    )

    batch_job_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("batch_jobs.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    reserved_amount: Mapped[float] = mapped_column(Numeric(18, 8), nullable=False)
    charged_amount: Mapped[float | None] = mapped_column(Numeric(18, 8))
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LLMRequestAttemptClaim(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "llm_request_attempt_claims"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_llm_request_attempt_claim_key"),
        Index("ix_llm_request_attempt_claim_request", "request_id", "provider"),
    )

    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    request_id: Mapped[str] = mapped_column(String(100), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    claimed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


class LLMResponseCache(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "llm_response_cache"
    __table_args__ = (
        UniqueConstraint("organization_id", "cache_key", name="uq_llm_response_cache_org_key"),
        Index("ix_llm_response_cache_expiry", "expires_at"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    cache_key: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuditLog(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "audit_logs"

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    actor_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(50), nullable=False)
    resource_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    metadata_safe: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


class Skill(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "skills"
    __table_args__ = (
        UniqueConstraint("organization_id", "normalized_key", name="uq_skill_org_normalized_key"),
        Index("ix_skills_org_category", "organization_id", "category"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    canonical_name: Mapped[str] = mapped_column(String(200), nullable=False)
    normalized_key: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    corrected_by: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    aliases: Mapped[list["SkillAlias"]] = relationship(
        back_populates="skill", cascade="all, delete-orphan"
    )


class SkillAlias(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "skill_aliases"
    __table_args__ = (
        UniqueConstraint("organization_id", "normalized_alias", name="uq_skill_alias_org_key"),
        Index("ix_skill_aliases_skill", "skill_id"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    skill_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("skills.id", ondelete="CASCADE")
    )
    alias: Mapped[str] = mapped_column(String(200), nullable=False)
    normalized_alias: Mapped[str] = mapped_column(String(200), nullable=False)
    created_by: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    skill: Mapped[Skill] = relationship(back_populates="aliases")


class Job(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(f"status IN ({enum_values(JobStatus)})", name="status_allowed"),
        Index("ix_jobs_org_status_created", "organization_id", "status", "created_at"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default=JobStatus.ACTIVE.value, nullable=False)
    current_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey(
            "job_versions.id",
            name="fk_jobs_current_version_id_job_versions",
            use_alter=True,
            ondelete="SET NULL",
        ),
    )
    created_by: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    versions: Mapped[list["JobVersion"]] = relationship(
        back_populates="job",
        cascade="all, delete-orphan",
        foreign_keys="JobVersion.job_id",
        order_by="JobVersion.version_no",
    )


class JobVersion(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "job_versions"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({enum_values(JobVersionStatus)})", name="status_allowed"
        ),
        UniqueConstraint("job_id", "version_no", name="uq_job_version_number"),
        Index("ix_job_versions_org_created", "organization_id", "created_at"),
    )

    job_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE")
    )
    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    responsibilities: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=JobVersionStatus.PUBLISHED.value, nullable=False
    )
    source: Mapped[str] = mapped_column(String(20), default="MANUAL", nullable=False)
    created_by: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    job: Mapped[Job] = relationship(back_populates="versions", foreign_keys=[job_id])
    requirements: Mapped[list["JobRequirement"]] = relationship(
        back_populates="job_version",
        cascade="all, delete-orphan",
        order_by="JobRequirement.sequence_no",
    )


class JobRequirement(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "job_requirements"
    __table_args__ = (
        CheckConstraint(
            f"requirement_type IN ({enum_values(RequirementType)})",
            name="requirement_type_allowed",
        ),
        CheckConstraint(
            f"importance IN ({enum_values(RequirementImportance)})",
            name="importance_allowed",
        ),
        CheckConstraint("weight > 0", name="weight_positive"),
        UniqueConstraint("job_version_id", "sequence_no", name="uq_job_requirement_sequence"),
    )

    job_version_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("job_versions.id", ondelete="CASCADE")
    )
    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    requirement_type: Mapped[str] = mapped_column(String(30), nullable=False)
    importance: Mapped[str] = mapped_column(String(20), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    skill_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("skills.id", ondelete="RESTRICT")
    )
    min_years: Mapped[float | None] = mapped_column(Numeric(5, 2))
    weight: Mapped[float] = mapped_column(Numeric(7, 4), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    job_version: Mapped[JobVersion] = relationship(back_populates="requirements")
    skill: Mapped[Skill | None] = relationship()


class JobRequirementAudit(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "job_requirement_audits"
    __table_args__ = (
        CheckConstraint(
            "operation_type IN ('CREATE','MODIFY','DELETE','RESTORE')",
            name="operation_type_allowed",
        ),
        Index("ix_job_requirement_audits_org_version_time",
              "organization_id", "job_version_id", "changed_at"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    job_version_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("job_versions.id", ondelete="CASCADE")
    )
    previous_job_version_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("job_versions.id", ondelete="SET NULL")
    )
    # Requirement IDs intentionally are not foreign keys: DELETE audit rows must
    # remain queryable after a requirement row is removed from a draft version.
    requirement_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    related_requirement_id: Mapped[UUID | None] = mapped_column(PGUUID(as_uuid=True))
    operation_type: Mapped[str] = mapped_column(String(20), nullable=False)
    before_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    actor_user_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


class EmbeddingCache(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "embedding_cache"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "content_hash",
            "model_name",
            "model_version",
            name="uq_embedding_cache_key",
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    model_version: Mapped[str] = mapped_column(String(100), nullable=False)
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    vector_bytes: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )


class MatchRun(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "match_runs"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({enum_values(ProcessingStatus)})", name="status_allowed"
        ),
        UniqueConstraint(
            "resume_profile_id",
            "job_version_id",
            "algorithm_version",
            "run_generation",
            name="uq_match_run_generation",
        ),
        Index("ix_match_runs_org_created", "organization_id", "created_at"),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    resume_profile_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("resume_profiles.id", ondelete="CASCADE")
    )
    job_version_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("job_versions.id", ondelete="CASCADE")
    )
    algorithm_version: Mapped[str] = mapped_column(String(100), nullable=False)
    run_generation: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    weights: Mapped[dict[str, float]] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), default=ProcessingStatus.PENDING.value, nullable=False
    )
    match_score: Mapped[float | None] = mapped_column(Numeric(5, 2))
    evidence_coverage: Mapped[float | None] = mapped_column(Numeric(5, 2))
    dimension_scores: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    calculation_details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    semantic_available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    semantic_error_code: Mapped[str | None] = mapped_column(String(100))
    explanation_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    explanation_status: Mapped[str] = mapped_column(
        String(30), default=ProcessingStatus.PENDING.value, nullable=False
    )
    error_code: Mapped[str | None] = mapped_column(String(100))
    error_detail_safe: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    results: Mapped[list["MatchRequirementResult"]] = relationship(
        back_populates="match_run", cascade="all, delete-orphan"
    )


class MatchRequirementResult(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "match_requirement_results"
    __table_args__ = (
        CheckConstraint(
            f"status IN ({enum_values(RequirementMatchStatus)})", name="status_allowed"
        ),
        UniqueConstraint("match_run_id", "job_requirement_id", name="uq_match_requirement"),
    )

    match_run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("match_runs.id", ondelete="CASCADE")
    )
    job_requirement_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("job_requirements.id", ondelete="CASCADE")
    )
    dimension: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    rule_score: Mapped[float | None] = mapped_column(Numeric(6, 5))
    semantic_score: Mapped[float | None] = mapped_column(Numeric(6, 5))
    combined_score: Mapped[float | None] = mapped_column(Numeric(6, 5))
    explanation_code: Mapped[str] = mapped_column(String(100), nullable=False)
    explanation_params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    match_run: Mapped[MatchRun] = relationship(back_populates="results")
    evidences: Mapped[list["MatchEvidence"]] = relationship(
        back_populates="result", cascade="all, delete-orphan"
    )


class MatchEvidence(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "match_evidences"

    requirement_result_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("match_requirement_results.id", ondelete="CASCADE")
    )
    text_block_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("resume_text_blocks.id", ondelete="CASCADE")
    )
    location_id: Mapped[str] = mapped_column(String(200), nullable=False)
    quote_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    source_content_hash: Mapped[str | None] = mapped_column(String(64))
    evidence_role: Mapped[str] = mapped_column(String(20), default="SUPPORT", nullable=False)
    retrieval_score: Mapped[float | None] = mapped_column(Numeric(6, 5))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    result: Mapped[MatchRequirementResult] = relationship(back_populates="evidences")


class MatchReview(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "match_reviews"
    __table_args__ = (
        CheckConstraint(
            f"decision IN ({enum_values(MatchReviewDecision)})", name="decision_allowed"
        ),
    )

    organization_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE")
    )
    match_run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("match_runs.id", ondelete="CASCADE")
    )
    decision: Mapped[str] = mapped_column(String(30), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    reviewer_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

