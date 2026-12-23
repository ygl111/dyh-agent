"""Persist safe structural Pydantic validation diagnostics per provider call.

Revision ID: 7b1r8a901234
Revises: f7a3c4d91e20
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "7b1r8a901234"
down_revision: Union[str, Sequence[str], None] = "f7a3c4d91e20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "llm_call_records",
        sa.Column("validation_issues", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("llm_call_records", "validation_issues")
