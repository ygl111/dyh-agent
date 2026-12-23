from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from resumematch.api.deps import CurrentUser, DbSession
from resumematch.core.errors import AppError
from resumematch.models import Skill
from resumematch.schemas.skills import (
    SkillAliasCreate, SkillCreate, SkillListResponse, SkillResponse, SkillUpdate,
)
from resumematch.services.skills import add_alias, create_skill, mark_skill_corrected


router = APIRouter(prefix="/skills", tags=["skills"])


def _response(skill: Skill) -> SkillResponse:
    return SkillResponse(id=skill.id, canonical_name=skill.canonical_name,
                         normalized_key=skill.normalized_key, category=skill.category,
                         description=skill.description, aliases=[x.alias for x in skill.aliases],
                         is_active=skill.is_active, created_at=skill.created_at)


def _get(session: DbSession, organization_id: UUID, skill_id: UUID) -> Skill:
    skill = session.scalar(select(Skill).options(selectinload(Skill.aliases)).where(
        Skill.id == skill_id, Skill.organization_id == organization_id))
    if skill is None:
        raise AppError("SKILL_NOT_FOUND", "Skill was not found", 404)
    return skill


@router.get("", response_model=SkillListResponse)
def list_skills(session: DbSession, user: CurrentUser,
                offset: Annotated[int, Query(ge=0)] = 0,
                limit: Annotated[int, Query(ge=1, le=200)] = 50) -> SkillListResponse:
    where = (Skill.organization_id == user.organization_id, Skill.is_active.is_(True))
    total = session.scalar(select(func.count()).select_from(Skill).where(*where)) or 0
    rows = session.scalars(select(Skill).options(selectinload(Skill.aliases)).where(*where)
                           .order_by(Skill.canonical_name).offset(offset).limit(limit))
    return SkillListResponse(items=[_response(x) for x in rows], total=total,
                             offset=offset, limit=limit)


@router.post("", response_model=SkillResponse, status_code=status.HTTP_201_CREATED)
def add_skill(payload: SkillCreate, session: DbSession, user: CurrentUser) -> SkillResponse:
    skill = create_skill(session, user.organization_id, user.id, payload.canonical_name,
                         payload.category, payload.description, payload.aliases)
    session.commit()
    return _response(_get(session, user.organization_id, skill.id))


@router.patch("/{skill_id}", response_model=SkillResponse)
def update_skill(skill_id: UUID, payload: SkillUpdate, session: DbSession,
                 user: CurrentUser) -> SkillResponse:
    skill = _get(session, user.organization_id, skill_id)
    if payload.canonical_name is not None:
        from resumematch.services.skills import normalize_skill_key, resolve_skill
        existing = resolve_skill(session, user.organization_id, payload.canonical_name)
        if existing and existing.id != skill.id:
            raise AppError("SKILL_NAME_CONFLICT", "The name resolves to another skill", 409)
        skill.canonical_name = payload.canonical_name
        skill.normalized_key = normalize_skill_key(payload.canonical_name)
    if payload.category is not None:
        skill.category = payload.category
    if payload.description is not None:
        skill.description = payload.description
    if payload.is_active is not None:
        skill.is_active = payload.is_active
    mark_skill_corrected(skill, user.id)
    session.commit()
    return _response(_get(session, user.organization_id, skill_id))


@router.post("/{skill_id}/aliases", response_model=SkillResponse, status_code=201)
def create_alias(skill_id: UUID, payload: SkillAliasCreate, session: DbSession,
                 user: CurrentUser) -> SkillResponse:
    skill = _get(session, user.organization_id, skill_id)
    add_alias(session, user.organization_id, user.id, skill, payload.alias)
    mark_skill_corrected(skill, user.id)
    session.commit()
    return _response(_get(session, user.organization_id, skill_id))
