from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import DateTime, Enum as SAEnum
from sqlalchemy import ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import WikiBase
from ..enums import JobStatus


class WikiIngestJob(WikiBase):
    """One ingestion / reindex run. Gives you 'why does this page say that?'."""

    __tablename__ = "wiki_ingest_job"

    namespace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_namespace.id", ondelete="CASCADE"),
        nullable=False,
    )
    job_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ingest", server_default="ingest"
    )
    status: Mapped[JobStatus] = mapped_column(
        SAEnum(JobStatus, name="wiki_job_status"), nullable=False, default=JobStatus.pending
    )
    started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    model: Mapped[str | None] = mapped_column(String(128))
    stats: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    error_message: Mapped[str | None] = mapped_column(Text)


class WikiIngestJobItem(WikiBase):
    __tablename__ = "wiki_ingest_job_item"

    job_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_ingest_job.id", ondelete="CASCADE"),
        nullable=False,
    )
    raw_file_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_raw_file.id", ondelete="SET NULL")
    )
    status: Mapped[JobStatus] = mapped_column(
        SAEnum(JobStatus, name="wiki_job_status"), nullable=False, default=JobStatus.pending
    )
    pages_created: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
