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
    ("PostgreSQL", "DATABASE", ["Postgres", "PgSQL"]),
    ("Kubernetes", "CLOUD_NATIVE", ["K8s"]),
    ("Go", "PROGRAMMING_LANGUAGE", ["Golang", "Go语言"]),
    ("JavaScript", "PROGRAMMING_LANGUAGE", ["JS", "ECMAScript"]),
    ("TypeScript", "PROGRAMMING_LANGUAGE", ["TS"]),
    ("Spring Boot", "BACKEND_FRAMEWORK", ["SpringBoot"]),
    ("Next.js", "FRONTEND_FRAMEWORK", ["NextJS"]),
)

# Ecosystem implication rules: target_normalized_key -> implying candidate normalized keys
SKILL_IMPLICATIONS: dict[str, frozenset[str]] = {
    "python": frozenset({"fastapi", "fast api", "django", "flask", "pytorch", "sqlalchemy", "celery", "pandas"}),
    "java": frozenset({"spring boot", "springboot", "spring cloud", "mybatis", "netty", "jvm"}),
    "javascript": frozenset({"react", "reactjs", "vue", "vue.js", "next.js", "nextjs", "angular", "node.js", "nodejs", "typescript", "ts"}),
    "react": frozenset({"next.js", "nextjs"}),
}

# Mutually exclusive skill groups within a domain family to prevent bi-encoder negative transfer
DISJOINT_SKILL_FAMILIES: tuple[tuple[frozenset[str], ...], ...] = (
    # C / C++ / C# language family
    (frozenset({"c"}), frozenset({"c++", "cpp"}), frozenset({"c#", "csharp"})),
    # Java vs JavaScript / TypeScript
    (frozenset({"java", "spring boot", "springboot", "mybatis"}), frozenset({"javascript", "js", "typescript", "ts"})),
    # React Web vs React Native Mobile
    (frozenset({"react", "reactjs", "next.js", "nextjs"}), frozenset({"react native"})),
    # Substring / Ecosystem false-neighbor pairs
    (frozenset({"go", "golang"}), frozenset({"mongodb", "mongo"})),
    (frozenset({"git"}), frozenset({"github actions", "gitlab ci"})),
    # Database paradigms: Relational vs Vector vs KV Cache vs Document NoSQL
    (
        frozenset({"postgresql", "postgres", "pgsql", "mysql", "mariadb", "sqlite", "oracle database", "sql server", "microsoft sql server"}),
        frozenset({"向量数据库", "vector database", "vector databases", "milvus", "qdrant", "pinecone", "weaviate", "pgvector", "chroma"}),
        frozenset({"redis", "memcached"}),
        frozenset({"mongodb", "mongo", "couchdb", "dynamodb"}),
    ),
)


def are_skills_disjoint(left_name: str, right_name: str) -> bool:
    """Return True when two skills belong to distinct, non-interchangeable slots of a domain family."""
    left = normalize_skill_key(left_name)
    right = normalize_skill_key(right_name)
    if left == right:
        return False
    for family in DISJOINT_SKILL_FAMILIES:
        left_group = next((idx for idx, group in enumerate(family) if left in group), None)
        right_group = next((idx for idx, group in enumerate(family) if right in group), None)
        if left_group is not None and right_group is not None and left_group != right_group:
            return True
    return False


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
