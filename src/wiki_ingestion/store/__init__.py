"""Store factory."""

from __future__ import annotations

from ..config import Settings, get_settings
from .base import (
    IndexEntry,
    NamespaceRecord,
    PageRecord,
    RawFileRecord,
    SearchHit,
    WikiStore,
)
from .local import LocalStore

__all__ = [
    "WikiStore",
    "LocalStore",
    "IndexEntry",
    "NamespaceRecord",
    "PageRecord",
    "RawFileRecord",
    "SearchHit",
    "get_store",
]


def get_store(settings: Settings | None = None) -> WikiStore:
    settings = settings or get_settings()
    if settings.store_backend == "paradedb":
        from .paradedb import ParadeDBStore  # imported lazily: needs the [db] extra

        return ParadeDBStore(settings.db_url, actor=settings.actor)
    return LocalStore(settings.data_root, actor=settings.actor)
