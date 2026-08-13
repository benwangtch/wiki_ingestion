from __future__ import annotations

import uuid

from sqlalchemy import BigInteger, Enum as SAEnum
from sqlalchemy import Float, ForeignKey, Identity, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import WikiBase
from ..enums import LinkKind, PageKind, PageStatus


class WikiPage(WikiBase):
    """A wiki page. The markdown body lives on disk at ``content_route``."""

    __tablename__ = "wiki_page"
    __table_args__ = (
        UniqueConstraint("namespace_id", "page_route", name="uq_wiki_page_route"),
        UniqueConstraint("content_route", name="uq_wiki_page_content"),
    )

    seq_id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=False), unique=True, nullable=False
    )
    namespace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_namespace.id", ondelete="CASCADE"),
        nullable=False,
    )

    page_route: Mapped[str] = mapped_column(String(512), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    page_kind: Mapped[PageKind] = mapped_column(
        SAEnum(PageKind, name="wiki_page_kind"), nullable=False, default=PageKind.entity
    )
    status: Mapped[PageStatus] = mapped_column(
        SAEnum(PageStatus, name="wiki_page_status"),
        nullable=False,
        default=PageStatus.published,
    )

    content_route: Mapped[str] = mapped_column(String(1024), nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    content_chars: Mapped[int | None] = mapped_column(Integer)
    summary: Mapped[str | None] = mapped_column(Text)

    # Hierarchy hooks. Phase 1 leaves parent_page_id NULL and path == page_route.
    parent_page_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_page.id")
    )
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    redirect_page_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_page.id")
    )
    current_revision_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    source_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    meta: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    references: Mapped[list["WikiPageReference"]] = relationship(
        back_populates="page",
        cascade="all, delete-orphan",
        foreign_keys="WikiPageReference.page_id",
    )


class WikiPageRevision(WikiBase):
    """Immutable snapshot of a page body — replaces nano_wiki's archive/ dir."""

    __tablename__ = "wiki_page_revision"
    __table_args__ = (
        UniqueConstraint("page_id", "revision_no", name="uq_wiki_page_revision"),
    )

    page_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_page.id", ondelete="CASCADE"),
        nullable=False,
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False)
    content_route: Mapped[str] = mapped_column(String(1024), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    change_summary: Mapped[str | None] = mapped_column(Text)
    ingest_job_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_ingest_job.id", ondelete="SET NULL")
    )
    produced_by: Mapped[str | None] = mapped_column(String(128))


class WikiPageReference(WikiBase):
    """Provenance edge: this page was produced from this raw file.

    Every fact in a page should be traceable to a row here. It is what lets you
    answer "if I take this page, which source documents am I effectively
    exposing?" — the question the whole permission model rests on.
    """

    __tablename__ = "wiki_page_reference"
    __table_args__ = (
        UniqueConstraint("page_id", "raw_file_id", name="uq_wiki_page_reference"),
    )

    page_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_page.id", ondelete="CASCADE"),
        nullable=False,
    )
    raw_file_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_raw_file.id", ondelete="CASCADE"),
        nullable=False,
    )
    citation_no: Mapped[int | None] = mapped_column(Integer)
    excerpt: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None] = mapped_column(Float)
    first_revision_no: Mapped[int | None] = mapped_column(Integer)
    last_revision_no: Mapped[int | None] = mapped_column(Integer)

    page: Mapped[WikiPage] = relationship(
        back_populates="references", foreign_keys=[page_id]
    )


class WikiPageLink(WikiBase):
    """page -> page edge. ``target_page_id`` is NULL for a dangling wikilink."""

    __tablename__ = "wiki_page_link"
    __table_args__ = (
        UniqueConstraint(
            "source_page_id", "target_route", "link_kind", name="uq_wiki_page_link"
        ),
    )

    source_page_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_page.id", ondelete="CASCADE"),
        nullable=False,
    )
    target_page_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_page.id", ondelete="CASCADE")
    )
    target_route: Mapped[str] = mapped_column(String(512), nullable=False)
    link_kind: Mapped[LinkKind] = mapped_column(
        SAEnum(LinkKind, name="wiki_link_kind"), nullable=False, default=LinkKind.wikilink
    )


class WikiPageAlias(WikiBase):
    """Alternate names for a page, so entity resolution is queryable, not lossy."""

    __tablename__ = "wiki_page_alias"
    __table_args__ = (
        UniqueConstraint("page_id", "alias_norm", name="uq_wiki_page_alias"),
    )

    page_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_page.id", ondelete="CASCADE"),
        nullable=False,
    )
    alias: Mapped[str] = mapped_column(String(512), nullable=False)
    alias_norm: Mapped[str] = mapped_column(String(512), nullable=False)
    source: Mapped[str] = mapped_column(
        String(32), nullable=False, default="llm", server_default="llm"
    )


class WikiPageChunk(WikiBase):
    """Chunk-level embeddings — page-level vectors are too coarse for long pages."""

    __tablename__ = "wiki_page_chunk"
    __table_args__ = (
        UniqueConstraint("page_id", "chunk_no", name="uq_wiki_page_chunk"),
    )

    page_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_page.id", ondelete="CASCADE"),
        nullable=False,
    )
    namespace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_namespace.id", ondelete="CASCADE"),
        nullable=False,
    )
    chunk_no: Mapped[int] = mapped_column(Integer, nullable=False)
    heading: Mapped[str | None] = mapped_column(String(512))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    embedding_model: Mapped[str | None] = mapped_column(String(128))
    # `embedding vector(N)` is created by the raw DDL; pgvector's SQLAlchemy type
    # is attached at runtime in db/session.py when the extra is installed.
