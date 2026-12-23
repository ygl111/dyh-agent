"""Persist provider attempts before HTTP and track uncertain worker loss.

Revision ID: f7a3c4d91e20
Revises: d01c7a9e4b62
"""
from typing import Sequence, Union

from alembic import op


revision: str = "f7a3c4d91e20"
down_revision: Union[str, Sequence[str], None] = "d01c7a9e4b62"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        op.f("ck_llm_call_records_status_allowed"), "llm_call_records", type_="check"
    )
    op.create_check_constraint(
        "status_allowed",
        "llm_call_records",
        "status IN ('IN_FLIGHT','SUCCEEDED','FAILED','UNKNOWN')",
    )


def downgrade() -> None:
    # Preserve historical meaning when rolling back the schema constraint.
    op.execute(
        "UPDATE llm_call_records SET status='FAILED', "
        "error_category=COALESCE(error_category, 'LEGACY_UNKNOWN_ON_DOWNGRADE') "
        "WHERE status IN ('IN_FLIGHT','UNKNOWN')"
    )
    op.drop_constraint(
        op.f("ck_llm_call_records_status_allowed"), "llm_call_records", type_="check"
    )
    op.create_check_constraint(
        "status_allowed",
        "llm_call_records",
        "status IN ('SUCCEEDED','FAILED')",
    )
