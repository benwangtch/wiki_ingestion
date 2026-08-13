from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import WikiBase


class WikiDerivedArtifact(WikiBase):
    """Something produced *from* wiki content: a report, a deck, a dataset.

    This is the table that answers the question you asked for directly —
    "which namespaces produced this file, so what should its permissions be?"
    ``effective_classification`` is the cached answer; the authoritative one is
    always recomputable from ``sources``.
    """

    __tablename__ = "wiki_derived_artifact"

    name: Mapped[str] = mapped_column(String(512), nullable=False)
    artifact_type: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_route: Mapped[str | None] = mapped_column(String(1024))
    produced_by: Mapped[str | None] = mapped_column(String(256))
    effective_classification: Mapped[str] = mapped_column(
        String(32), nullable=False, default="internal", server_default="internal"
    )
    meta: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    sources: Mapped[list["WikiDerivedArtifactSource"]] = relationship(
        back_populates="artifact", cascade="all, delete-orphan"
    )


class WikiDerivedArtifactSource(WikiBase):
    """One provenance edge from an artifact back to a namespace/page/raw file."""

    __tablename__ = "wiki_derived_artifact_source"

    artifact_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_derived_artifact.id", ondelete="CASCADE"),
        nullable=False,
    )
    namespace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_namespace.id"), nullable=False
    )
    page_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_page.id", ondelete="SET NULL")
    )
    raw_file_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_raw_file.id", ondelete="SET NULL")
    )
    contribution: Mapped[str | None] = mapped_column(Text)

    artifact: Mapped[WikiDerivedArtifact] = relationship(back_populates="sources")
