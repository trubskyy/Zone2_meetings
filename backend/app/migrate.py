"""Bring the database to the current schema: `python -m app.migrate` (Fly's release command).

Databases created before Alembic (by `create_all`) already have the tables of revision 0001 but no
version stamp. They are marked as being at 0001 first, so only the later migrations run.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from app.config import get_settings
from app.db import make_engine

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
BASELINE = "0001"


def alembic_config(database_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.attributes["database_url"] = database_url
    return cfg


def migrate(database_url: str) -> None:
    engine = make_engine(database_url)
    try:
        tables = set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
    cfg = alembic_config(database_url)
    if "users" in tables and "alembic_version" not in tables:
        command.stamp(cfg, BASELINE)
    command.upgrade(cfg, "head")


if __name__ == "__main__":
    migrate(get_settings().database_url)
