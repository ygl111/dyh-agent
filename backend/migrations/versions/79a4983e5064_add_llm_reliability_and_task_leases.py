"""add llm reliability and task leases

Revision ID: 79a4983e5064
Revises: e8e29e96e3aa
Create Date: 2026-11-26 12:50:58.852482
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '79a4983e5064'
down_revision: Union[str, Sequence[str], None] = 'e8e29e96e3aa'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # New non-null audit fields are added with temporary defaults so upgrades also
    # work on databases containing phase 1/2 call records.
    op.add_column('llm_call_records', sa.Column(
        'purpose', sa.String(length=50), nullable=False, server_default='resume_extraction'
    ))
    op.add_column('llm_call_records', sa.Column('request_id', sa.String(length=100), nullable=True))
    op.add_column('llm_call_records', sa.Column(
        'attempt_no', sa.Integer(), nullable=False, server_default='1'
    ))
    op.add_column('llm_call_records', sa.Column(
        'is_fallback', sa.Boolean(), nullable=False, server_default=sa.false()
    ))
    op.add_column('llm_call_records', sa.Column('fallback_reason', sa.String(length=100), nullable=True))
    op.add_column('llm_call_records', sa.Column('retry_delay_ms', sa.Integer(), nullable=True))
    op.alter_column('llm_call_records', 'resume_document_id',
               existing_type=sa.UUID(),
               nullable=True)
    op.execute("UPDATE llm_call_records SET request_id = 'legacy:' || id::text")
    op.alter_column('llm_call_records', 'request_id', nullable=False)
    op.alter_column('llm_call_records', 'purpose', server_default=None)
    op.alter_column('llm_call_records', 'attempt_no', server_default=None)
    op.alter_column('llm_call_records', 'is_fallback', server_default=None)
    op.create_index('ix_llm_calls_request_attempt', 'llm_call_records', ['request_id', 'attempt_no'], unique=False)
    op.add_column('processing_tasks', sa.Column('idempotency_key', sa.String(length=200), nullable=True))
    op.add_column('processing_tasks', sa.Column(
        'recovered_count', sa.Integer(), nullable=False, server_default='0'
    ))
    op.add_column('processing_tasks', sa.Column(
        'degraded', sa.Boolean(), nullable=False, server_default=sa.false()
    ))
    op.add_column('processing_tasks', sa.Column('duration_ms', sa.Integer(), nullable=True))
    op.add_column('processing_tasks', sa.Column('heartbeat_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('processing_tasks', sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "UPDATE processing_tasks SET idempotency_key = "
        "'resume:' || resume_document_id::text || ':generation:' || generation::text"
    )
    op.alter_column('processing_tasks', 'idempotency_key', nullable=False)
    op.alter_column('processing_tasks', 'recovered_count', server_default=None)
    op.alter_column('processing_tasks', 'degraded', server_default=None)
    op.create_index('ix_processing_tasks_status_lease', 'processing_tasks', ['status', 'lease_expires_at'], unique=False)
    op.create_unique_constraint('uq_processing_task_idempotency_key', 'processing_tasks', ['idempotency_key'])
    op.drop_constraint(
        op.f('ck_resume_profiles_source_type_allowed'), 'resume_profiles', type_='check'
    )
    op.create_check_constraint(
        'source_type_allowed', 'resume_profiles',
        "source_type IN ('LLM','HUMAN','MERGED','RULE')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM resume_profiles WHERE source_type = 'RULE'")
    op.drop_constraint(
        op.f('ck_resume_profiles_source_type_allowed'), 'resume_profiles', type_='check'
    )
    op.create_check_constraint(
        'source_type_allowed', 'resume_profiles',
        "source_type IN ('LLM','HUMAN','MERGED')",
    )
    op.drop_constraint('uq_processing_task_idempotency_key', 'processing_tasks', type_='unique')
    op.drop_index('ix_processing_tasks_status_lease', table_name='processing_tasks')
    op.drop_column('processing_tasks', 'lease_expires_at')
    op.drop_column('processing_tasks', 'heartbeat_at')
    op.drop_column('processing_tasks', 'duration_ms')
    op.drop_column('processing_tasks', 'degraded')
    op.drop_column('processing_tasks', 'recovered_count')
    op.drop_column('processing_tasks', 'idempotency_key')
    op.drop_index('ix_llm_calls_request_attempt', table_name='llm_call_records')
    # Phase 2 required a resume FK; job/match audit rows cannot be represented there.
    op.execute("DELETE FROM llm_call_records WHERE resume_document_id IS NULL")
    op.alter_column('llm_call_records', 'resume_document_id',
               existing_type=sa.UUID(),
               nullable=False)
    op.drop_column('llm_call_records', 'retry_delay_ms')
    op.drop_column('llm_call_records', 'fallback_reason')
    op.drop_column('llm_call_records', 'is_fallback')
    op.drop_column('llm_call_records', 'attempt_no')
    op.drop_column('llm_call_records', 'request_id')
    op.drop_column('llm_call_records', 'purpose')

