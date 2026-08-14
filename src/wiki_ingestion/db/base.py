"""Declarative base and the common column model every wiki table inherits.

`CommonColumnModel` carries the audit columns shared across the schema:
remark / create_datetime / update_datetime / create_user / update_user, plus two
that are cheap now and expensive to retrofit:

* ``is_deleted``  – soft delete, so a page keeps its provenance edges when the
  source file disappears from the upstream system.
* ``row_version`` – optimistic locking, because ingestion processes files
  concurrently and two of them eventually land on the same page.

Primary keys are ``VARCHAR(50)`` holding a UUID string. That matches the team
convention and has a practical benefit here: ParadeDB's ``key_field`` can point
straight at the primary key, so the BM25 indexes need no surrogate integer.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import TEXT, Boolean, Column, Integer
from sqlalchemy.dialects.postgresql import TIMESTAMP, VARCHAR
from sqlalchemy.orm import declarative_base

Base = declarative_base()

# Reusable column type for a primary key / foreign key holding a UUID string.
ID = VARCHAR(50)


def new_id() -> str:
    return str(uuid.uuid4())


class CommonColumnModel(Base):
    """Abstract base: audit columns shared by every table in the wiki schema."""

    __abstract__ = True

    remark = Column(TEXT, nullable=True)
    create_datetime = Column(
        TIMESTAMP(timezone=False, precision=0),
        nullable=False,
        default=datetime.now,
    )
    update_datetime = Column(
        TIMESTAMP(timezone=False, precision=0),
        nullable=False,
        default=datetime.now,
        onupdate=datetime.now,
    )
    create_user = Column(VARCHAR(128), nullable=False, default="system")
    update_user = Column(VARCHAR(128), nullable=False, default="system")
    is_deleted = Column(Boolean, nullable=False, default=False)
    row_version = Column(Integer, nullable=False, default=1)

    def stamp_new(self, actor: str) -> None:
        self.create_user = actor
        self.update_user = actor

    def touch(self, actor: str) -> None:
        """Stamp an update. ``row_version`` is the optimistic-lock counter."""
        self.update_user = actor
        self.update_datetime = datetime.now()
        self.row_version = (self.row_version or 0) + 1


# ---------------------------------------------------------------------------
# BM25 tokenizer configuration
#
# Source documents and queries are a mix of Chinese and English, often in the
# same sentence. `chinese_lindera` segments CJK properly; the parallel `*_en`
# fields re-index the same columns with the default tokenizer + English stemmer
# so that "utilisation"/"utilization" and plurals still match. Both sets are
# searchable, so a mixed query hits whichever field fits.
# ---------------------------------------------------------------------------
def bm25_text_fields(*columns: str) -> str:
    """Build the ``text_fields`` JSON for a pg_search BM25 index.

    Each column gets a CJK-tokenized field under its own name and an
    English-stemmed twin named ``<column>_en`` pointing at the same column.

    The result is wrapped in single quotes. That is load-bearing: SQLAlchemy
    renders ``postgresql_with`` values **verbatim** into the WITH clause, and an
    unquoted ``{`` is a Postgres syntax error — the storage-parameter grammar
    only accepts an identifier, a number, or a quoted string. ParadeDB's own
    documented form is ``text_fields='{...}'``, which is what this produces.
    """
    parts: list[str] = []
    for column in columns:
        parts.append(
            f'"{column}": {{'
            f'"tokenizer": {{"type": "chinese_lindera", "stemmer": "English"}}'
            f"}}"
        )
    for column in columns:
        parts.append(
            f'"{column}_en": {{'
            f'"tokenizer": {{"type": "default", "stemmer": "English"}}, '
            f'"column": "{column}"'
            f"}}"
        )
    json_body = "{" + ", ".join(parts) + "}"
    # No single quotes can occur inside the generated JSON (column names are
    # identifiers), so a plain wrap is safe.
    return f"'{json_body}'"


def bm25_with(key_field: str, *columns: str) -> dict[str, str]:
    """Full ``postgresql_with`` payload for a BM25 index.

    Both values are quoted for the same reason as above.
    """
    return {
        "key_field": f"'{key_field}'",
        "text_fields": bm25_text_fields(*columns),
    }
