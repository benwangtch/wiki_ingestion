from sqlalchemy import TEXT, Column, ForeignKey, Index, Integer
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, VARCHAR

from ..base import ID, CommonColumnModel, new_id


class WikiIngestJob(CommonColumnModel):
    """One ingestion / reindex run.

    Ingestion is expensive and non-deterministic; without a job record you
    cannot answer "which run produced this page, and what failed?".
    """

    __tablename__ = "wiki_ingest_job"

    ingest_job_id = Column(ID, primary_key=True, default=new_id)
    namespace_id = Column(
        ID, ForeignKey("wiki_namespace.namespace_id", ondelete="CASCADE"), nullable=False
    )
    job_type = Column(VARCHAR(32), nullable=False, default="ingest")  # ingest|reindex|resummarize
    # pending | running | succeeded | failed | cancelled
    status = Column(VARCHAR(32), nullable=False, default="pending")
    started_at = Column(TIMESTAMP(timezone=False, precision=0), nullable=True)
    finished_at = Column(TIMESTAMP(timezone=False, precision=0), nullable=True)
    model = Column(VARCHAR(128), nullable=True)
    stats = Column(JSONB, nullable=False, default=dict)
    error_message = Column(TEXT, nullable=True)

    __table_args__ = (Index(f"{__tablename__}_namespace_id", "namespace_id"),)


class WikiIngestJobItem(CommonColumnModel):
    """Per-file outcome inside a job."""

    __tablename__ = "wiki_ingest_job_item"

    ingest_job_item_id = Column(ID, primary_key=True, default=new_id)
    ingest_job_id = Column(
        ID, ForeignKey("wiki_ingest_job.ingest_job_id", ondelete="CASCADE"), nullable=False
    )
    raw_file_id = Column(
        ID, ForeignKey("wiki_raw_file.raw_file_id", ondelete="SET NULL"), nullable=True
    )
    status = Column(VARCHAR(32), nullable=False, default="pending")
    pages_created = Column(Integer, nullable=False, default=0)
    pages_updated = Column(Integer, nullable=False, default=0)
    error_message = Column(TEXT, nullable=True)

    __table_args__ = (Index(f"{__tablename__}_ingest_job_id", "ingest_job_id"),)
