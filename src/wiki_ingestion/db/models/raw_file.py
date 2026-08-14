from pgvector.sqlalchemy import Vector
from sqlalchemy import TEXT, BigInteger, Column, Date, ForeignKey, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, VARCHAR

from ..base import ID, CommonColumnModel, bm25_with, new_id


class WikiRawFile(CommonColumnModel):
    """One row per source file.

    The bytes stay on disk at ``file_route``; ``extracted_text`` is a copy of the
    plain text so raw material is BM25-searchable without opening every file.
    ``content_hash`` makes re-ingesting the same file a no-op.
    """

    __tablename__ = "wiki_raw_file"

    raw_file_id = Column(ID, primary_key=True, default=new_id)
    namespace_id = Column(
        ID, ForeignKey("wiki_namespace.namespace_id", ondelete="CASCADE"), nullable=False
    )

    file_route = Column(VARCHAR(1024), nullable=False)
    file_name = Column(VARCHAR(512), nullable=False)
    media_type = Column(VARCHAR(128), nullable=False, default="text/plain")
    size_bytes = Column(BigInteger, nullable=True)
    content_hash = Column(VARCHAR(64), nullable=False)
    extracted_text = Column(TEXT, nullable=True)
    # Report / occurrence date; drives chronological merging.
    doc_date = Column(Date, index=True, nullable=True)

    source_system = Column(VARCHAR(128), nullable=True)
    source_uri = Column(VARCHAR(2048), nullable=True)
    source_author = Column(VARCHAR(256), nullable=True)
    classification = Column(VARCHAR(32), nullable=False, default="internal")
    # registered | extracted | ingested | failed | skipped
    status = Column(VARCHAR(32), nullable=False, default="registered")
    error_message = Column(TEXT, nullable=True)
    meta = Column(JSONB, nullable=False, default=dict)

    embedding_llm_model = Column(VARCHAR(100), nullable=True)
    embedding = Column(Vector(4096), nullable=True)

    __table_args__ = (
        # Same bytes twice in one namespace = the same file. Re-ingest is a no-op.
        UniqueConstraint(
            "namespace_id", "content_hash", name=f"{__tablename__}_content_hash_unique"
        ),
        UniqueConstraint("file_route", name=f"{__tablename__}_file_route_unique"),
        Index(f"{__tablename__}_namespace_id", "namespace_id"),
        Index(
            f"{__tablename__}_bm25_fulltext",
            "raw_file_id",
            "file_name",
            "extracted_text",
            postgresql_using="bm25",
            postgresql_with=bm25_with("raw_file_id", "file_name", "extracted_text"),
        ),
    )
