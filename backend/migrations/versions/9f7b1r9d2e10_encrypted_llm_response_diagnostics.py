"""Store short-lived encrypted raw Provider responses for offline diagnostics.

Revision ID: 9f7b1r9d2e10
Revises: 7b1r8a901234
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "9f7b1r9d2e10"
down_revision: Union[str, Sequence[str], None] = "7b1r8a901234"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("llm_call_records", sa.Column("json_valid", sa.Boolean(), nullable=True))
    op.create_table(
        "llm_call_responses",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("llm_call_record_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("nonce", sa.LargeBinary(), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("response_sha256", sa.String(64), nullable=False),
        sa.Column("storage_location", sa.String(120), nullable=False),
        sa.Column("json_valid", sa.Boolean(), nullable=True),
        sa.Column("pydantic_valid", sa.Boolean(), nullable=True),
        sa.Column("validation_issues", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["llm_call_record_id"], ["llm_call_records.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("llm_call_record_id", name="uq_llm_call_responses_call"),
    )
    op.create_index("ix_llm_call_responses_expiry", "llm_call_responses", ["expires_at"])
    op.create_table(
        "llm_response_replay_audits",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("task_id", sa.String(100), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("outcome", sa.String(50), nullable=False),
        sa.Column("details_safe", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index("ix_llm_response_replay_audits_created", "llm_response_replay_audits", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_llm_response_replay_audits_created", table_name="llm_response_replay_audits")
    op.drop_table("llm_response_replay_audits")
    op.drop_index("ix_llm_call_responses_expiry", table_name="llm_call_responses")
    op.drop_table("llm_call_responses")
    op.drop_column("llm_call_records", "json_valid")
