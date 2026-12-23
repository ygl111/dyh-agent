from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class DashboardSummaryResponse(BaseModel):
    resume_total: int
    resume_parsed: int
    resume_failed: int
    job_total: int
    match_completed: int
    needs_review: int


class TaskSummary(BaseModel):
    total: int
    pending: int
    processing: int
    succeeded: int
    partial: int
    failed: int
    needs_review: int
    ocr_required: int


class ProcessingTaskItem(BaseModel):
    id: UUID
    resume_id: UUID
    filename: str
    generation: int
    status: str
    current_step: str
    attempt_count: int
    recovered_count: int
    degraded: bool
    duration_ms: int | None
    error_code: str | None
    error_detail: str | None
    created_at: datetime
    updated_at: datetime


class ProcessingTaskListResponse(BaseModel):
    summary: TaskSummary
    items: list[ProcessingTaskItem]
    total: int
    offset: int
    limit: int


class ModelSwitchRecord(BaseModel):
    request_id: str
    purpose: str
    provider: str
    model: str
    reason: str | None
    status: str
    occurred_at: datetime
    latency_ms: int | None
    http_status: int | None
    pydantic_valid: bool | None


class ProviderStatus(BaseModel):
    provider: str
    model: str | None
    is_fallback: bool
    key_configured: bool
    enabled: bool
    max_attempts: int
    budget_mode: str | None
    budget_currency: str | None
    batch_limit: str | None
    latest_status: str | None
    latest_latency_ms: int | None
    latest_at: datetime | None
    latest_error: str | None
    latest_http: int | None
    latest_valid: bool | None
    takeover_count: int | None
    valid_takeovers: int | None


class ModelServiceStatusResponse(BaseModel):
    providers: list[ProviderStatus]
    max_http_requests: int | None
    unknown_count: int
    encrypted_unexpired: int
    primary_provider: str = "deepseek"
    primary_model: str
    fallback_configured: bool
    fallback_provider: str | None
    fallback_model: str | None
    latest_call_succeeded: bool | None
    latest_call_at: datetime | None
    recent_timeout_count: int
    recent_retry_count: int
    recent_failure_code: str | None
    recent_failure_at: datetime | None
    switches: list[ModelSwitchRecord] = Field(default_factory=list)
