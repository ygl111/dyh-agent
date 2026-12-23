from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from resumematch.schemas.profile import ResumeProfileSchema


class ResumeUploadResponse(BaseModel):
    id: UUID
    batch_id: UUID
    status: str
    duplicate: bool
    filename: str
    size_bytes: int
    sha256: str


class BatchUploadItemResponse(BaseModel):
    filename: str
    accepted: bool
    resume_id: UUID | None = None
    status: str
    duplicate: bool = False
    error_code: str | None = None
    message: str | None = None


class BatchUploadResponse(BaseModel):
    batch_id: UUID
    total_count: int
    accepted_count: int
    failed_count: int
    items: list[BatchUploadItemResponse]


class ResumeListItem(BaseModel):
    id: UUID
    filename: str
    media_type: str
    size_bytes: int
    status: str
    scan_suspected: bool
    error_code: str | None = None
    error_detail: str | None = None
    created_at: datetime


class ResumeListResponse(BaseModel):
    items: list[ResumeListItem]
    total: int
    offset: int
    limit: int


class ResumeStatusResponse(BaseModel):
    id: UUID
    status: str
    current_step: str | None
    attempt_count: int
    error_code: str | None
    error_detail: str | None
    updated_at: datetime


class TextBlockResponse(BaseModel):
    id: UUID
    sequence_no: int
    location: str
    page_no: int | None
    block_type: str


class ResumeDetailResponse(ResumeListItem):
    quality_flags: dict
    latest_parse_run_id: UUID | None = None
    page_count: int | None = None
    text_char_count: int | None = None
    text_blocks: list[TextBlockResponse] = Field(default_factory=list)
    profile: ResumeProfileSchema | None = None
    profile_version: int | None = None


class MessageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str

