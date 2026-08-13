"""Enums shared by the ORM models and the raw DDL."""

from __future__ import annotations

import enum


class PageKind(str, enum.Enum):
    entity = "entity"
    concept = "concept"
    event = "event"
    procedure = "procedure"
    other = "other"


class PageStatus(str, enum.Enum):
    draft = "draft"
    published = "published"
    archived = "archived"
    redirected = "redirected"


class FileStatus(str, enum.Enum):
    registered = "registered"
    extracted = "extracted"
    ingested = "ingested"
    failed = "failed"
    skipped = "skipped"


class JobStatus(str, enum.Enum):
    pending = "pending"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"


class AclLevel(str, enum.Enum):
    read = "read"
    write = "write"
    admin = "admin"


class LinkKind(str, enum.Enum):
    wikilink = "wikilink"
    redirect = "redirect"
    parent = "parent"
    related = "related"


# Ordered weakest -> strongest. A derived artifact inherits the *strongest*
# classification among its sources.
CLASSIFICATION_ORDER = ["public", "internal", "confidential", "restricted"]


def strongest_classification(values: list[str]) -> str:
    ranked = [v for v in values if v in CLASSIFICATION_ORDER]
    if not ranked:
        return "internal"
    return max(ranked, key=CLASSIFICATION_ORDER.index)
