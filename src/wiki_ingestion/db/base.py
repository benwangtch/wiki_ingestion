"""Declarative base + the audit mixin every wiki model inherits.

`WikiBase` carries exactly the columns the schema contract requires:
remark / create_datetime / update_datetime / create_user / update_user,
plus two columns that are cheap now and expensive to retrofit later:

* ``is_deleted``  – soft delete, so a page that disappears from the source
  system keeps its provenance edges instead of cascading them away.
* ``row_version`` – optimistic locking, because ingestion runs several files
  in parallel and two of them can land on the same page.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, MetaData, String, Text, func
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class WikiBase(Base):
    """Abstract base: id + audit columns shared by every table."""

    __abstract__ = True

    id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    create_datetime: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    update_datetime: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    create_user: Mapped[str] = mapped_column(
        String(128), nullable=False, server_default="system"
    )
    update_user: Mapped[str] = mapped_column(
        String(128), nullable=False, server_default="system"
    )
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false", default=False
    )
    row_version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="1", default=1
    )

    def touch(self, actor: str) -> None:
        """Stamp the audit columns for an update performed by ``actor``."""
        self.update_user = actor
        self.update_datetime = datetime.now().astimezone()

    def stamp_new(self, actor: str) -> None:
        self.create_user = actor
        self.update_user = actor
