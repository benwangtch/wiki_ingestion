from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    TEXT,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, VARCHAR
from sqlalchemy.orm import relationship

from ..base import ID, CommonColumnModel, new_id


class WikiPage(CommonColumnModel):
    """A wiki page. The markdown body lives on disk at ``content_route``."""

    __tablename__ = "wiki_page"

    page_id = Column(ID, primary_key=True, default=new_id)
    namespace_id = Column(
        ID, ForeignKey("wiki_namespace.namespace_id", ondelete="CASCADE"), nullable=False
    )

    page_route = Column(VARCHAR(512), nullable=False)   # slug: 'Fab_18'
    title = Column(VARCHAR(512), nullable=False)        # 'Fab 18'
    page_kind = Column(VARCHAR(32), nullable=False, default="entity")
    status = Column(VARCHAR(32), nullable=False, default="published")

    content_route = Column(VARCHAR(1024), nullable=False)
    content_hash = Column(VARCHAR(64), nullable=True)
    content_chars = Column(Integer, nullable=True)
    summary = Column(TEXT, nullable=True)  # one-liner, mirrored into wiki_index

    # Phase 1 is flat: parent_page_id is NULL and path == page_route. Setting
    # these turns the wiki into a tree without a schema change.
    parent_page_id = Column(ID, ForeignKey("wiki_page.page_id"), nullable=True)
    path = Column(VARCHAR(1024), nullable=False)
    depth = Column(Integer, nullable=False, default=0)

    # Target when two pages are merged (status = 'redirected').
    redirect_page_id = Column(ID, ForeignKey("wiki_page.page_id"), nullable=True)
    current_revision_no = Column(Integer, nullable=False, default=1)
    source_count = Column(Integer, nullable=False, default=0)
    meta = Column(JSONB, nullable=False, default=dict)

    references = relationship(
        "WikiPageReference",
        back_populates="page",
        cascade="all, delete-orphan",
        foreign_keys="WikiPageReference.page_id",
    )

    __table_args__ = (
        UniqueConstraint("namespace_id", "page_route", name=f"{__tablename__}_route_unique"),
        UniqueConstraint("content_route", name=f"{__tablename__}_content_route_unique"),
        Index(f"{__tablename__}_namespace_id_status", "namespace_id", "status"),
        Index(f"{__tablename__}_parent_page_id", "parent_page_id"),
    )


class WikiPageRevision(CommonColumnModel):
    """Immutable snapshot of a page body — replaces nano_wiki's archive/ dir."""

    __tablename__ = "wiki_page_revision"

    page_revision_id = Column(ID, primary_key=True, default=new_id)
    page_id = Column(
        ID, ForeignKey("wiki_page.page_id", ondelete="CASCADE"), nullable=False
    )
    revision_no = Column(Integer, nullable=False)
    content_route = Column(VARCHAR(1024), nullable=False)
    content_hash = Column(VARCHAR(64), nullable=False)
    change_summary = Column(TEXT, nullable=True)
    ingest_job_id = Column(
        ID, ForeignKey("wiki_ingest_job.ingest_job_id", ondelete="SET NULL"), nullable=True
    )
    produced_by = Column(VARCHAR(128), nullable=True)  # model id that wrote it

    __table_args__ = (
        UniqueConstraint("page_id", "revision_no", name=f"{__tablename__}_revision_unique"),
    )


class WikiPageReference(CommonColumnModel):
    """Provenance edge: this page was produced from this raw file.

    It answers "if I expose this page, which source documents am I effectively
    exposing?" — the question the whole permission model rests on.
    """

    __tablename__ = "wiki_page_reference"

    page_reference_id = Column(ID, primary_key=True, default=new_id)
    page_id = Column(
        ID, ForeignKey("wiki_page.page_id", ondelete="CASCADE"), nullable=False
    )
    raw_file_id = Column(
        ID, ForeignKey("wiki_raw_file.raw_file_id", ondelete="CASCADE"), nullable=False
    )
    citation_no = Column(Integer, nullable=True)   # the [1] / [2] marker
    excerpt = Column(TEXT, nullable=True)          # snippet that justified the claim
    confidence = Column(Float, nullable=True)
    first_revision_no = Column(Integer, nullable=True)
    last_revision_no = Column(Integer, nullable=True)

    page = relationship("WikiPage", back_populates="references", foreign_keys=[page_id])

    __table_args__ = (
        UniqueConstraint("page_id", "raw_file_id", name=f"{__tablename__}_edge_unique"),
        Index(f"{__tablename__}_raw_file_id", "raw_file_id"),
    )


class WikiPageLink(CommonColumnModel):
    """page -> page edge. ``target_page_id`` is NULL for a dangling wikilink."""

    __tablename__ = "wiki_page_link"

    page_link_id = Column(ID, primary_key=True, default=new_id)
    source_page_id = Column(
        ID, ForeignKey("wiki_page.page_id", ondelete="CASCADE"), nullable=False
    )
    target_page_id = Column(
        ID, ForeignKey("wiki_page.page_id", ondelete="CASCADE"), nullable=True
    )
    # Kept as text so dangling links stay visible instead of silently vanishing.
    target_route = Column(VARCHAR(512), nullable=False)
    link_kind = Column(VARCHAR(32), nullable=False, default="wikilink")

    __table_args__ = (
        UniqueConstraint(
            "source_page_id", "target_route", "link_kind", name=f"{__tablename__}_edge_unique"
        ),
        Index(f"{__tablename__}_target_page_id", "target_page_id"),
        Index(f"{__tablename__}_target_route", "target_route"),
    )


class WikiPageAlias(CommonColumnModel):
    """Alternate names for a page, so entity resolution is queryable, not lossy."""

    __tablename__ = "wiki_page_alias"

    page_alias_id = Column(ID, primary_key=True, default=new_id)
    page_id = Column(
        ID, ForeignKey("wiki_page.page_id", ondelete="CASCADE"), nullable=False
    )
    alias = Column(VARCHAR(512), nullable=False)
    alias_norm = Column(VARCHAR(512), nullable=False)  # lowercased, punctuation stripped
    source = Column(VARCHAR(32), nullable=False, default="llm")  # llm | manual | merge

    __table_args__ = (
        UniqueConstraint("page_id", "alias_norm", name=f"{__tablename__}_alias_unique"),
        Index(f"{__tablename__}_alias_norm", "alias_norm"),
    )


class WikiPageChunk(CommonColumnModel):
    """Chunk-level embeddings — page-level vectors are too coarse for long pages."""

    __tablename__ = "wiki_page_chunk"

    page_chunk_id = Column(ID, primary_key=True, default=new_id)
    page_id = Column(
        ID, ForeignKey("wiki_page.page_id", ondelete="CASCADE"), nullable=False
    )
    namespace_id = Column(
        ID, ForeignKey("wiki_namespace.namespace_id", ondelete="CASCADE"), nullable=False
    )
    chunk_no = Column(Integer, nullable=False)
    heading = Column(VARCHAR(512), nullable=True)  # '## Equipment Status'
    content = Column(TEXT, nullable=False)
    char_start = Column(Integer, nullable=True)
    char_end = Column(Integer, nullable=True)
    embedding_llm_model = Column(VARCHAR(100), nullable=True)
    embedding = Column(Vector(4096), nullable=True)

    __table_args__ = (
        UniqueConstraint("page_id", "chunk_no", name=f"{__tablename__}_chunk_unique"),
        Index(f"{__tablename__}_namespace_id", "namespace_id"),
    )
