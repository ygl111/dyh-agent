"""Add task linkage and schema validation to existing LLM call records.

Revision ID: c14e7a6b2f90
Revises: 79a4983e5064
Create Date: 2026-11-27 00:00:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c14e7a6b2f90"
down_revision: Union[str, Sequence[str], None] = "79a4983e5064"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("llm_call_records", sa.Column("task_id", sa.String(length=100), nullable=True))
    op.add_column("llm_call_records", sa.Column("pydantic_valid", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_call_records", "pydantic_valid")
    op.drop_column("llm_call_records", "task_id")
