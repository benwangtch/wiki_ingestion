"""Alembic environment.

The database URL comes from ``WIKI_DB_URL`` (via the app settings) rather than
alembic.ini, so migrations and the application can never disagree about which
database they are pointed at.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from wiki_ingestion.config import get_settings
from wiki_ingestion.db.base import Base

# Importing the models package registers every table on Base.metadata.
import wiki_ingestion.db.models  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_settings().db_url)

target_metadata = Base.metadata


def include_object(obj, name, type_, reflected, compare_to):
    """Keep autogenerate from dropping the BM25 indexes.

    pg_search indexes reflect back in a shape SQLAlchemy does not fully
    understand, so a naive autogenerate run emits a spurious drop for them.
    Excluding reflected indexes whose name ends in ``_bm25_fulltext`` keeps
    them under the migrations' control instead of autogenerate's.
    """
    if type_ == "index" and reflected and name and name.endswith("_bm25_fulltext"):
        return False
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
