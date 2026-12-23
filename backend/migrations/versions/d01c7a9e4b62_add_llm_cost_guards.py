"""Add per-batch LLM budgets, request cache and explicit budget status.

Revision ID: d01c7a9e4b62
Revises: b63a2f1e9c44
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "d01c7a9e4b62"
down_revision: Union[str, Sequence[str], None] = "b63a2f1e9c44"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

STATUS_CONSTRAINTS = {
    "resume_documents": "ck_resume_documents_status_allowed",
    "resume_parse_runs": "ck_resume_parse_runs_status_allowed",
    "processing_tasks": "ck_processing_tasks_status_allowed",
    "batch_items": "ck_batch_items_status_allowed",
    "match_runs": "ck_match_runs_status_allowed",
}
STATUS_VALUES = (
    "'PENDING','PROCESSING','SUCCEEDED','PARTIAL','FAILED','NEEDS_REVIEW',"
    "'OCR_REQUIRED','BUDGET_EXCEEDED','DELETED'"
)
PREVIOUS_STATUS_VALUES = (
    "'PENDING','PROCESSING','SUCCEEDED','PARTIAL','FAILED','NEEDS_REVIEW',"
    "'OCR_REQUIRED','DELETED'"
)


def upgrade() -> None:
    for table, constraint in STATUS_CONSTRAINTS.items():
        op.drop_constraint(op.f(constraint), table, type_="check")
        op.create_check_constraint(
            "status_allowed", table, f"status IN ({STATUS_VALUES})"
        )

    op.add_column(
        "batch_jobs",
        sa.Column("llm_budget_config", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "batch_jobs",
        sa.Column("llm_http_request_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "processing_tasks",
        sa.Column("batch_job_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index("ix_processing_tasks_batch_job_id", "processing_tasks", ["batch_job_id"])
    op.create_foreign_key(
        "fk_processing_tasks_batch_job_id_batch_jobs",
        "processing_tasks", "batch_jobs", ["batch_job_id"], ["id"], ondelete="SET NULL",
    )
    op.add_column("llm_call_records", sa.Column("prompt_tokens", sa.Integer(), nullable=True))
    op.add_column("llm_call_records", sa.Column("completion_tokens", sa.Integer(), nullable=True))
    op.add_column("llm_call_records", sa.Column("cost_amount", sa.Numeric(18, 8), nullable=True))
    op.add_column("llm_call_records", sa.Column("cost_currency", sa.String(3), nullable=True))

    op.create_table(
        "llm_budget_reservations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("idempotency_key", sa.String(255), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("reserved_amount", sa.Numeric(18, 8), nullable=False),
        sa.Column("charged_amount", sa.Numeric(18, 8), nullable=True),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('RESERVED','SETTLED','REJECTED')", name="ck_llm_budget_reservations_status_allowed"),
        sa.ForeignKeyConstraint(["batch_job_id"], ["batch_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_llm_budget_reservations"),
        sa.UniqueConstraint("idempotency_key", name="uq_llm_budget_reservation_idempotency"),
    )
    op.create_index(
        "ix_llm_budget_reservations_batch_provider", "llm_budget_reservations",
        ["batch_job_id", "provider"], unique=False,
    )

    op.create_table(
        "llm_request_attempt_claims",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("request_id", sa.String(100), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_llm_request_attempt_claims"),
        sa.UniqueConstraint("idempotency_key", name="uq_llm_request_attempt_claim_key"),
    )
    op.create_index(
        "ix_llm_request_attempt_claim_request", "llm_request_attempt_claims",
        ["request_id", "provider"], unique=False,
    )

    op.create_table(
        "llm_response_cache",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cache_key", sa.String(64), nullable=False),
        sa.Column("payload_enc", sa.LargeBinary(), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("model", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_llm_response_cache"),
        sa.UniqueConstraint("organization_id", "cache_key", name="uq_llm_response_cache_org_key"),
    )
    op.create_index("ix_llm_response_cache_expiry", "llm_response_cache", ["expires_at"])


def downgrade() -> None:
    for table, constraint in STATUS_CONSTRAINTS.items():
        op.drop_constraint(op.f(constraint), table, type_="check")
        op.create_check_constraint(
            "status_allowed", table, f"status IN ({PREVIOUS_STATUS_VALUES})"
        )
    op.drop_index(
        "ix_llm_request_attempt_claim_request", table_name="llm_request_attempt_claims"
    )
    op.drop_table("llm_request_attempt_claims")
    op.drop_index("ix_llm_response_cache_expiry", table_name="llm_response_cache")
    op.drop_table("llm_response_cache")
    op.drop_index(
        "ix_llm_budget_reservations_batch_provider", table_name="llm_budget_reservations"
    )
    op.drop_table("llm_budget_reservations")
    op.drop_column("llm_call_records", "cost_currency")
    op.drop_column("llm_call_records", "cost_amount")
    op.drop_column("llm_call_records", "completion_tokens")
    op.drop_column("llm_call_records", "prompt_tokens")
    op.drop_constraint("fk_processing_tasks_batch_job_id_batch_jobs", "processing_tasks", type_="foreignkey")
    op.drop_index("ix_processing_tasks_batch_job_id", table_name="processing_tasks")
    op.drop_column("processing_tasks", "batch_job_id")
    op.drop_column("batch_jobs", "llm_http_request_count")
    op.drop_column("batch_jobs", "llm_budget_config")
