from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from resumematch.models import OrganizationMembership, User


def get_user_by_email(session: Session, email: str) -> User | None:
    statement = (
        select(User)
        .options(joinedload(User.memberships).joinedload(OrganizationMembership.organization))
        .where(User.email_normalized == email.strip().lower(), User.deleted_at.is_(None))
    )
    return session.execute(statement).unique().scalar_one_or_none()


def get_user_by_id(session: Session, user_id: object) -> User | None:
    statement = (
        select(User)
        .options(joinedload(User.memberships).joinedload(OrganizationMembership.organization))
        .where(User.id == user_id, User.deleted_at.is_(None))
    )
    return session.execute(statement).unique().scalar_one_or_none()

