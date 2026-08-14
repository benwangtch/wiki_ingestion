from sqlalchemy import TEXT, Column, ForeignKey, Index
from sqlalchemy.dialects.postgresql import JSONB, VARCHAR
from sqlalchemy.orm import relationship

from ..base import ID, CommonColumnModel, new_id


class WikiDerivedArtifact(CommonColumnModel):
    """Something produced *from* wiki content: a report, a deck, a dataset.

    This answers the permission question directly — "which namespaces produced
    this file, so who may see it?". ``effective_classification`` is the cached
    answer; the authoritative one is always recomputable from ``sources``.
    """

    __tablename__ = "wiki_derived_artifact"

    derived_artifact_id = Column(ID, primary_key=True, default=new_id)
    name = Column(VARCHAR(512), nullable=False)
    # report | slide | answer | dataset | model_input
    artifact_type = Column(VARCHAR(64), nullable=False)
    artifact_route = Column(VARCHAR(1024), nullable=True)
    produced_by = Column(VARCHAR(256), nullable=True)  # model / pipeline / user
    # Strongest classification among the source namespaces; recompute on write.
    effective_classification = Column(VARCHAR(32), nullable=False, default="internal")
    meta = Column(JSONB, nullable=False, default=dict)

    sources = relationship(
        "WikiDerivedArtifactSource",
        back_populates="artifact",
        cascade="all, delete-orphan",
    )


class WikiDerivedArtifactSource(CommonColumnModel):
    """One provenance edge from an artifact back to a namespace/page/raw file."""

    __tablename__ = "wiki_derived_artifact_source"

    derived_artifact_source_id = Column(ID, primary_key=True, default=new_id)
    derived_artifact_id = Column(
        ID,
        ForeignKey("wiki_derived_artifact.derived_artifact_id", ondelete="CASCADE"),
        nullable=False,
    )
    namespace_id = Column(
        ID, ForeignKey("wiki_namespace.namespace_id"), nullable=False
    )
    page_id = Column(
        ID, ForeignKey("wiki_page.page_id", ondelete="SET NULL"), nullable=True
    )
    raw_file_id = Column(
        ID, ForeignKey("wiki_raw_file.raw_file_id", ondelete="SET NULL"), nullable=True
    )
    contribution = Column(TEXT, nullable=True)  # cited | context | training

    artifact = relationship("WikiDerivedArtifact", back_populates="sources")

    __table_args__ = (
        Index(f"{__tablename__}_namespace_id", "namespace_id"),
        Index(f"{__tablename__}_derived_artifact_id", "derived_artifact_id"),
    )
