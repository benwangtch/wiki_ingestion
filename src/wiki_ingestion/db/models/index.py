from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import WikiBase


class WikiIndex(WikiBase):
    """The index table — one row per retrievable page.

    Retrieval reads *only* this table to decide what to open. Everything an
    agent needs to rank a candidate (title, one-line description, keywords,
    aliases) is denormalised here, along with the ``content_route`` needed to
    fetch the body. That keeps "load index, pick pages, read pages" to two
    round trips and lets the whole index of a namespace fit in one context.

    It is a projection: rebuilding it from wiki_page + wiki_page_reference is
    always safe (`wiki reindex`).
    """

    __tablename__ = "wiki_index"
    __table_args__ = (
        UniqueConstraint("page_id", name="uq_wiki_index_page"),
        UniqueConstraint("namespace_id", "page_route", name="uq_wiki_index_route"),
    )

    seq_id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=False), unique=True, nullable=False
    )
    namespace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_namespace.id", ondelete="CASCADE"),
        nullable=False,
    )
    page_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_page.id", ondelete="CASCADE"),
        nullable=False,
    )

    namespace_code: Mapped[str] = mapped_column(String(64), nullable=False)
    page_route: Mapped[str] = mapped_column(String(512), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    section: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Entities", server_default="Entities"
    )
    keywords: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default="{}"
    )
    aliases: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default="{}"
    )
    content_route: Mapped[str] = mapped_column(String(1024), nullable=False)

    search_text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_model: Mapped[str | None] = mapped_column(String(128))

    source_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    backlink_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    page_updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    is_stale: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
