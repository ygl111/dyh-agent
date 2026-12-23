from datetime import datetime
from uuid import UUID

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


AliasName = Annotated[str, Field(min_length=1, max_length=200)]


class SkillCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    canonical_name: str = Field(min_length=1, max_length=200)
    category: str = Field(min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    aliases: list[AliasName] = Field(default_factory=list, max_length=50)


class SkillUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    canonical_name: str | None = Field(default=None, min_length=1, max_length=200)
    category: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    is_active: bool | None = None


class SkillAliasCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    alias: str = Field(min_length=1, max_length=200)


class SkillResponse(BaseModel):
    id: UUID
    canonical_name: str
    normalized_key: str
    category: str
    description: str | None
    aliases: list[str]
    is_active: bool
    created_at: datetime


class SkillListResponse(BaseModel):
    items: list[SkillResponse]
    total: int
    offset: int
    limit: int

