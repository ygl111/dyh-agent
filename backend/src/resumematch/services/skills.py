import re
import unicodedata
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from resumematch.core.errors import AppError
from resumematch.models import Skill, SkillAlias


DEFAULT_SKILLS = (
    ("PyTorch", "ML_FRAMEWORK", ["Pytorch"]),
    ("FastAPI", "BACKEND_FRAMEWORK", ["Fast API"]),
    ("LangGraph", "AI_FRAMEWORK", ["Lang Graph"]),
    ("PostgreSQL", "DATABASE", ["Postgres"]),
)


def normalize_skill_key(value: str) -> str:
    """Normalize typography only; punctuation remains significant (C != C++)."""
    value = unicodedata.normalize("NFKC", value).casefold().strip()
    return re.sub(r"\s+", " ", value)


def seed_default_skills(session: Session, organization_id: UUID, user_id: UUID) -> None:
    for canonical, category, aliases in DEFAULT_SKILLS:
        if resolve_skill(session, organization_id, canonical) is not None:
            continue
        skill = Skill(
            organization_id=organization_id,
            canonical_name=canonical,
            normalized_key=normalize_skill_key(canonical),
            category=category,
            created_by=user_id,
        )
        session.add(skill)
        session.flush()
        for alias in aliases:
            session.add(
                SkillAlias(
                    organization_id=organization_id,
                    skill_id=skill.id,
                    alias=alias,
                    normalized_alias=normalize_skill_key(alias),
                    created_by=user_id,
                )
            )


def resolve_skill(session: Session, organization_id: UUID, name: str) -> Skill | None:
    key = normalize_skill_key(name)
    return session.scalar(
        select(Skill)
        .outerjoin(SkillAlias, SkillAlias.skill_id == Skill.id)
        .options(selectinload(Skill.aliases))
        .where(
            Skill.organization_id == organization_id,
            Skill.is_active.is_(True),
            or_(Skill.normalized_key == key, SkillAlias.normalized_alias == key),
        )
        .limit(1)
    )


def create_skill(
    session: Session,
    organization_id: UUID,
    user_id: UUID,
    canonical_name: str,
    category: str,
    description: str | None = None,
    aliases: list[str] | None = None,
) -> Skill:
    if resolve_skill(session, organization_id, canonical_name):
        raise AppError("SKILL_ALREADY_EXISTS", "The skill or alias already exists", 409)
    skill = Skill(
        organization_id=organization_id,
        canonical_name=canonical_name,
        normalized_key=normalize_skill_key(canonical_name),
        category=category,
        description=description,
        created_by=user_id,
    )
    session.add(skill)
    session.flush()
    for alias in aliases or []:
        add_alias(session, organization_id, user_id, skill, alias)
    return skill


def get_or_create_skill(
    session: Session, organization_id: UUID, user_id: UUID, name: str
) -> Skill:
    skill = resolve_skill(session, organization_id, name)
    return skill or create_skill(
        session, organization_id, user_id, name, "UNCLASSIFIED"
    )


def add_alias(
    session: Session, organization_id: UUID, user_id: UUID, skill: Skill, alias: str
) -> SkillAlias:
    existing = resolve_skill(session, organization_id, alias)
    if existing is not None:
        if existing.id == skill.id:
            raise AppError("ALIAS_ALREADY_EXISTS", "The alias already resolves to this skill", 409)
        raise AppError("ALIAS_CONFLICT", "The alias resolves to a different skill", 409)
    item = SkillAlias(
        organization_id=organization_id,
        skill_id=skill.id,
        alias=alias,
        normalized_alias=normalize_skill_key(alias),
        created_by=user_id,
    )
    session.add(item)
    session.flush()
    return item


def mark_skill_corrected(skill: Skill, user_id: UUID) -> None:
    skill.corrected_by = user_id
    skill.corrected_at = datetime.now(UTC)
