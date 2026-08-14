from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    TEXT,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import TIMESTAMP, VARCHAR

from ..base import ID, CommonColumnModel, bm25_with, new_id


class WikiIndex(CommonColumnModel):
    """The index table — one row per retrievable page.

    Retrieval reads *only* this table to decide what to open. Everything needed
    to rank a candidate (title, one-line description, keywords, aliases) is
    denormalised here alongside the ``content_route`` used to fetch the body, so
    "load index, pick pages, read pages" is two round trips and the whole index
    of a namespace fits in one context window.

    It is a projection: rebuilding it from wiki_page + wiki_page_reference is
    always safe (``wiki reindex``).

    ``keywords`` and ``aliases`` are delimited TEXT rather than TEXT[] so they
    can be BM25-indexed the same way as the free-text columns.
    """

    __tablename__ = "wiki_index"

    index_id = Column(ID, primary_key=True, default=new_id)
    namespace_id = Column(
        ID, ForeignKey("wiki_namespace.namespace_id", ondelete="CASCADE"), nullable=False
    )
    page_id = Column(
        ID, ForeignKey("wiki_page.page_id", ondelete="CASCADE"), nullable=False
    )

    # Denormalised from wiki_namespace / wiki_page so a search is one table scan.
    namespace_code = Column(VARCHAR(64), nullable=False)
    page_route = Column(VARCHAR(512), nullable=False)
    title = Column(VARCHAR(512), nullable=False)
    description = Column(TEXT, nullable=False)  # the one-liner an agent ranks on
    section = Column(VARCHAR(64), nullable=False, default="Entities")
    keywords = Column(TEXT, nullable=True)  # comma-delimited
    aliases = Column(TEXT, nullable=True)   # comma-delimited
    content_route = Column(VARCHAR(1024), nullable=False)

    embedding_llm_model = Column(VARCHAR(100), nullable=True)
    embedding = Column(Vector(4096), nullable=True)

    source_count = Column(Integer, nullable=False, default=0)
    backlink_count = Column(Integer, nullable=False, default=0)
    quality_score = Column(Float, nullable=False, default=0.0)
    page_updated_at = Column(TIMESTAMP(timezone=False, precision=0), nullable=True)
    is_stale = Column(Boolean, nullable=False, default=False)  # description needs regenerating

    __table_args__ = (
        UniqueConstraint("page_id", name=f"{__tablename__}_page_id_unique"),
        UniqueConstraint("namespace_id", "page_route", name=f"{__tablename__}_route_unique"),
        Index(f"{__tablename__}_namespace_code", "namespace_code"),
        Index(
            f"{__tablename__}_bm25_fulltext",
            "index_id",
            "title",
            "description",
            "keywords",
            "aliases",
            "page_route",
            "namespace_code",
            postgresql_using="bm25",
            postgresql_with=bm25_with(
                "index_id", "title", "description", "keywords", "aliases", "page_route"
            ),
        ),
    )
