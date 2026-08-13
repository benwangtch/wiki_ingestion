from __future__ import annotations

import uuid

from sqlalchemy import Enum as SAEnum
from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..base import WikiBase
from ..enums import AclLevel


class WikiNamespace(WikiBase):
    """A department / data domain. Everything else hangs off this."""

    __tablename__ = "wiki_namespace"

    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    department: Mapped[str | None] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)

    # Flat today; the columns exist so nesting later is a data change only.
    parent_namespace_id: Mapped[uuid.UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_namespace.id")
    )
    path: Mapped[str] = mapped_column(String(512), nullable=False)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    storage_route: Mapped[str] = mapped_column(String(512), nullable=False)
    classification: Mapped[str] = mapped_column(
        String(32), nullable=False, default="internal", server_default="internal"
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active", server_default="active"
    )
    settings: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )

    acls: Mapped[list["WikiNamespaceAcl"]] = relationship(
        back_populates="namespace", cascade="all, delete-orphan"
    )


class WikiNamespaceAcl(WikiBase):
    """Which principals may read/write a namespace.

    Retrieval filters on this, and a derived artifact's effective ACL is the
    intersection of the ACLs of every namespace that fed it.
    """

    __tablename__ = "wiki_namespace_acl"
    __table_args__ = (
        UniqueConstraint(
            "namespace_id", "principal_type", "principal_id", "permission",
            name="uq_wiki_ns_acl",
        ),
    )

    namespace_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("wiki_namespace.id", ondelete="CASCADE"),
        nullable=False,
    )
    principal_type: Mapped[str] = mapped_column(String(32), nullable=False)
    principal_id: Mapped[str] = mapped_column(String(256), nullable=False)
    permission: Mapped[AclLevel] = mapped_column(
        SAEnum(AclLevel, name="wiki_acl_level"), nullable=False, default=AclLevel.read
    )

    namespace: Mapped[WikiNamespace] = relationship(back_populates="acls")
