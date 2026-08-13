from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import BigInteger, Date, Enum as SAEnum
from sqlalchemy import ForeignKey, Identity, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import WikiBase
from ..enums import FileStatus


class WikiRawFile(WikiBase):
    """One row per source file.

    The bytes stay on disk at ``file_route``; ``extracted_text`` is a copy of
    the plain text so raw material is BM25-searchable without opening files.
    ``content_hash`` makes re-ingesting the same file a no-op.
    """

    __tablename__ = "wiki_raw_file"
    __table_args__ = (
        UniqueConstraint("namespace_id", "content_hash", name="uq_wiki_raw_file_hash"),
        UniqueConstraint("file_route", name="uq_wiki_raw_file_route"),
    )

    # pg_search key_field — see sql/002_search_indexes.sql
    seq_id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=False), unique=True, nullable=False
    )
    namespace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_namespace.id", ondelete="CASCADE"),
        nullable=False,
    )

    file_route: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_name: Mapped[str] = mapped_column(String(512), nullable=False)
    media_type: Mapped[str] = mapped_column(
        String(128), nullable=False, default="text/plain", server_default="text/plain"
    )
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    extracted_text: Mapped[str | None] = mapped_column(Text)
    doc_date: Mapped[dt.date | None] = mapped_column(Date)

    source_system: Mapped[str | None] = mapped_column(String(128))
    source_uri: Mapped[str | None] = mapped_column(String(2048))
    source_author: Mapped[str | None] = mapped_column(String(256))
    classification: Mapped[str] = mapped_column(
        String(32), nullable=False, default="internal", server_default="internal"
    )
    status: Mapped[FileStatus] = mapped_column(
        SAEnum(FileStatus, name="wiki_file_status"),
        nullable=False,
        default=FileStatus.registered,
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
