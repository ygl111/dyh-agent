"""Add append-only job requirement change audit events.

Revision ID: b63a2f1e9c44
Revises: c14e7a6b2f90
Create Date: 2026-11-27 00:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "b63a2f1e9c44"
down_revision: Union[str, Sequence[str], None] = "c14e7a6b2f90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "match_evidences",
        sa.Column("source_content_hash", sa.String(length=64), nullable=True),
    )
    op.create_table(
        "job_requirement_audits",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("previous_job_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("requirement_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("related_requirement_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("operation_type", sa.String(length=20), nullable=False),
        sa.Column("before_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_state", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "changed_at", sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False,
        ),
        sa.CheckConstraint(
            "operation_type IN ('CREATE','MODIFY','DELETE','RESTORE')",
            name=op.f("ck_job_requirement_audits_operation_type_allowed"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"],
            name=op.f("fk_job_requirement_audits_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["job_version_id"], ["job_versions.id"],
            name=op.f("fk_job_requirement_audits_job_version_id_job_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"], ["organizations.id"],
            name=op.f("fk_job_requirement_audits_organization_id_organizations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["previous_job_version_id"], ["job_versions.id"],
            name=op.f("fk_job_requirement_audits_previous_job_version_id_job_versions"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_requirement_audits")),
    )
    op.create_index(
        "ix_job_requirement_audits_org_version_time",
        "job_requirement_audits",
        ["organization_id", "job_version_id", "changed_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_job_requirement_audits_org_version_time",
        table_name="job_requirement_audits",
    )
    op.drop_table("job_requirement_audits")
    op.drop_column("match_evidences", "source_content_hash")
