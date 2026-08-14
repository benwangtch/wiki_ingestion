from sqlalchemy import TEXT, Column, ForeignKey, Index, Integer, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, VARCHAR
from sqlalchemy.orm import relationship

from ..base import ID, CommonColumnModel, new_id


class WikiNamespace(CommonColumnModel):
    """A department / data domain. Everything else hangs off this."""

    __tablename__ = "wiki_namespace"

    namespace_id = Column(ID, primary_key=True, default=new_id)
    code = Column(VARCHAR(64), nullable=False)
    display_name = Column(VARCHAR(256), nullable=False)
    department = Column(VARCHAR(128), nullable=True)
    description = Column(TEXT, nullable=True)

    # Hierarchy is unused in phase 1. These three columns are the flexibility
    # hook: nesting a namespace later becomes a data change, not a migration.
    parent_namespace_id = Column(ID, ForeignKey("wiki_namespace.namespace_id"), nullable=True)
    path = Column(VARCHAR(512), nullable=False)
    depth = Column(Integer, nullable=False, default=0)

    # Route of this namespace's directory, relative to WIKI_DATA_ROOT.
    storage_route = Column(VARCHAR(512), nullable=False)
    # public | internal | confidential | restricted — inherited by derived artifacts.
    classification = Column(VARCHAR(32), nullable=False, default="internal")
    status = Column(VARCHAR(32), nullable=False, default="active")
    # Per-namespace model / prompt overrides.
    settings = Column(JSONB, nullable=False, default=dict)

    acls = relationship(
        "WikiNamespaceAcl", back_populates="namespace", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("code", name=f"{__tablename__}_code_unique"),
        Index(f"{__tablename__}_parent_namespace_id", "parent_namespace_id"),
    )


class WikiNamespaceAcl(CommonColumnModel):
    """Which principals may read/write a namespace.

    Retrieval filters on this, and a derived artifact's effective audience is
    the intersection of the ACLs of every namespace that fed it.
    """

    __tablename__ = "wiki_namespace_acl"

    namespace_acl_id = Column(ID, primary_key=True, default=new_id)
    namespace_id = Column(
        ID, ForeignKey("wiki_namespace.namespace_id", ondelete="CASCADE"), nullable=False
    )
    principal_type = Column(VARCHAR(32), nullable=False)  # user | group | role | service
    principal_id = Column(VARCHAR(256), nullable=False)   # 'ben@corp', 'grp-fabops', '*'
    permission = Column(VARCHAR(16), nullable=False, default="read")  # read | write | admin

    namespace = relationship("WikiNamespace", back_populates="acls")

    __table_args__ = (
        UniqueConstraint(
            "namespace_id",
            "principal_type",
            "principal_id",
            "permission",
            name=f"{__tablename__}_principal_unique",
        ),
        Index(f"{__tablename__}_principal_id", "principal_id"),
    )
