from __future__ import annotations

import uuid

from sqlalchemy import Integer, String, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from ..base import WikiBase


class WikiQueryLog(WikiBase):
    """Retrieval telemetry.

    Two things you cannot tune without it: which pages are never retrieved
    (dead weight in the index) and which queries return nothing (gaps in the
    wiki, or descriptions that do not match how people actually ask).
    """

    __tablename__ = "wiki_query_log"

    principal_id: Mapped[str | None] = mapped_column(String(256))
    query_text: Mapped[str] = mapped_column(Text, nullable=False)
    expanded_terms: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default="{}"
    )
    namespaces: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, default=list, server_default="{}"
    )
    hit_page_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(PGUUID(as_uuid=True)), nullable=False, default=list, server_default="{}"
    )
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    backend: Mapped[str | None] = mapped_column(String(32))
