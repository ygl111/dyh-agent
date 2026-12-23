"""Read-only comparison of the running release and PostgreSQL Alembic heads."""
from functools import lru_cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.orm import Session


@lru_cache(maxsize=1)
def release_heads() -> frozenset[str]:
    # Docker runs from /app. Editable installs can run outside backend/.
    ini = Path.cwd() / "alembic.ini"
    if not ini.is_file():
        ini = Path(__file__).resolve().parents[3] / "alembic.ini"
    scripts = ScriptDirectory.from_config(Config(str(ini)))
    heads = frozenset(scripts.get_heads())
    if not heads:
        raise RuntimeError("No Alembic revisions in this release")
    return heads


def schema_ready(session: Session) -> bool:
    # Never invoke Alembic's environment or create/stamp a version table here.
    expected = release_heads()
    actual = frozenset(session.scalars(text("SELECT version_num FROM alembic_version")))
    return actual == expected


if __name__ == "__main__":
    from resumematch.db.session import SessionLocal

    try:
        with SessionLocal() as session:
            ready = schema_ready(session)
    except Exception:
        raise SystemExit("Cannot read the database or release revision") from None
    if not ready:
        raise SystemExit("Database and release revisions differ")
