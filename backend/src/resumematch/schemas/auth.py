from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime


class CurrentUserResponse(BaseModel):
    id: UUID
    email: EmailStr
    display_name: str
    organization_id: UUID
    organization_name: str
    role: str


class AuthenticatedUser(BaseModel):
    id: UUID
    email: str
    display_name: str
    organization_id: UUID
    organization_name: str
    role: str

