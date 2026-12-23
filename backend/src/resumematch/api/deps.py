from typing import Annotated

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from resumematch.core.config import Settings, get_settings
from resumematch.core.errors import AppError
from resumematch.core.security import decode_access_token
from resumematch.db.session import get_db
from resumematch.models.enums import OrganizationStatus, UserStatus
from resumematch.repositories.users import get_user_by_id
from resumematch.schemas.auth import AuthenticatedUser


bearer_scheme = HTTPBearer(auto_error=False)
DbSession = Annotated[Session, Depends(get_db)]
AppSettings = Annotated[Settings, Depends(get_settings)]


def get_current_user(
    session: DbSession,
    settings: AppSettings,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> AuthenticatedUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AppError("NOT_AUTHENTICATED", "Authentication is required", 401)
    try:
        user_id = decode_access_token(credentials.credentials, settings)
    except (jwt.InvalidTokenError, ValueError):
        raise AppError("INVALID_TOKEN", "The access token is invalid or expired", 401) from None
    user = get_user_by_id(session, user_id)
    if user is None or user.status != UserStatus.ACTIVE.value:
        raise AppError("INVALID_TOKEN", "The access token is invalid or expired", 401)
    active_memberships = [
        membership
        for membership in user.memberships
        if membership.organization.status == OrganizationStatus.ACTIVE.value
    ]
    if not active_memberships:
        raise AppError("NO_ACTIVE_ORGANIZATION", "The user has no active organization", 403)
    membership = sorted(active_memberships, key=lambda item: str(item.organization_id))[0]
    return AuthenticatedUser(
        id=user.id,
        email=user.email_normalized,
        display_name=user.display_name,
        organization_id=membership.organization_id,
        organization_name=membership.organization.name,
        role=membership.role,
    )


CurrentUser = Annotated[AuthenticatedUser, Depends(get_current_user)]

