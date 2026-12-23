from datetime import UTC, datetime

from fastapi import APIRouter

from resumematch.api.deps import AppSettings, CurrentUser, DbSession
from resumematch.core.errors import AppError
from resumematch.core.security import create_access_token, verify_password
from resumematch.models.enums import UserStatus
from resumematch.repositories.users import get_user_by_email
from resumematch.schemas.auth import CurrentUserResponse, LoginRequest, TokenResponse


router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, session: DbSession, settings: AppSettings) -> TokenResponse:
    user = get_user_by_email(session, str(payload.email))
    if (
        user is None
        or user.status != UserStatus.ACTIVE.value
        or not verify_password(payload.password, user.password_hash)
    ):
        raise AppError("INVALID_CREDENTIALS", "The email or password is incorrect", 401)
    user.last_login_at = datetime.now(UTC)
    session.commit()
    token, expires_at = create_access_token(user.id, settings)
    return TokenResponse(access_token=token, expires_at=expires_at)


@router.get("/me", response_model=CurrentUserResponse)
def current_user(user: CurrentUser) -> CurrentUserResponse:
    return CurrentUserResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        organization_id=user.organization_id,
        organization_name=user.organization_name,
        role=user.role,
    )

