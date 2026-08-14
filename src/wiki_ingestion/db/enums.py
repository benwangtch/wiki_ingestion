"""Allowed values for the schema's VARCHAR status/kind columns.

These are plain string constants rather than PostgreSQL ENUM types on purpose:
an ENUM needs a migration to add a value, and these sets grow (a new page kind,
a new artifact type). Validation lives in the application, which is where the
churn is.
"""

from __future__ import annotations

PAGE_KINDS = ("entity", "concept", "event", "procedure", "other")
PAGE_STATUSES = ("draft", "published", "archived", "redirected")
FILE_STATUSES = ("registered", "extracted", "ingested", "failed", "skipped")
JOB_STATUSES = ("pending", "running", "succeeded", "failed", "cancelled")
ACL_LEVELS = ("read", "write", "admin")
LINK_KINDS = ("wikilink", "redirect", "parent", "related")
ARTIFACT_TYPES = ("report", "slide", "answer", "dataset", "model_input")

# Ordered weakest -> strongest. A derived artifact inherits the *strongest*
# classification among its sources.
CLASSIFICATION_ORDER = ("public", "internal", "confidential", "restricted")

# Delimiter for the columns that hold a list as TEXT (keywords, aliases, ...).
LIST_DELIMITER = ", "


def strongest_classification(values: list[str]) -> str:
    ranked = [v for v in values if v in CLASSIFICATION_ORDER]
    if not ranked:
        return "internal"
    return max(ranked, key=CLASSIFICATION_ORDER.index)


def join_list(values: list[str] | None) -> str | None:
    """Serialise a list into a delimited TEXT column."""
    if not values:
        return None
    return LIST_DELIMITER.join(str(v).strip() for v in values if str(v).strip())


def split_list(value: str | None) -> list[str]:
    """Parse a delimited TEXT column back into a list."""
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]
