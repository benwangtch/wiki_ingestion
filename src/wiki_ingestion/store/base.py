"""Storage interface shared by the local (POC) and ParadeDB backends.

Both backends persist the *same records* — the local one writes them to
``data/_index/store.json`` with one key per DB table, the ParadeDB one writes
them to the real tables. Ingestion and retrieval only ever talk to this
interface, so moving from POC to ParadeDB is a config change.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from typing import Protocol


def new_id() -> str:
    return str(uuid.uuid4())


def now() -> str:
    return dt.datetime.now().astimezone().isoformat()


@dataclass(slots=True)
class NamespaceRecord:
    id: str
    code: str
    display_name: str
    department: str | None = None
    description: str | None = None
    storage_route: str = ""
    classification: str = "internal"
    parent_namespace_id: str | None = None
    path: str = ""
    depth: int = 0


@dataclass(slots=True)
class RawFileRecord:
    id: str
    namespace_id: str
    namespace_code: str
    file_route: str
    file_name: str
    content_hash: str
    size_bytes: int
    media_type: str = "text/plain"
    doc_date: str | None = None
    status: str = "registered"
    classification: str = "internal"


@dataclass(slots=True)
class PageRecord:
    id: str
    namespace_id: str
    namespace_code: str
    page_route: str
    title: str
    content_route: str
    page_kind: str = "entity"
    status: str = "published"
    summary: str | None = None
    content_hash: str | None = None
    content_chars: int = 0
    current_revision_no: int = 1
    parent_page_id: str | None = None
    path: str = ""
    depth: int = 0
    source_count: int = 0


@dataclass(slots=True)
class IndexEntry:
    """One row of the wiki_index table — what retrieval ranks on."""

    id: str
    namespace_id: str
    namespace_code: str
    page_id: str
    page_route: str
    title: str
    description: str
    content_route: str
    section: str = "Entities"
    keywords: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    source_count: int = 0
    backlink_count: int = 0
    page_updated_at: str | None = None

    @property
    def search_text(self) -> str:
        parts = [self.title, self.page_route.replace("_", " "), self.description]
        parts.extend(self.keywords)
        parts.extend(self.aliases)
        return "\n".join(p for p in parts if p)


@dataclass(slots=True)
class SearchHit:
    entry: IndexEntry
    score: float
    matched_terms: list[str] = field(default_factory=list)


class WikiStore(Protocol):
    """Everything ingestion and retrieval need from persistence."""

    backend: str

    # -- namespaces ---------------------------------------------------------
    def ensure_namespace(
        self,
        code: str,
        display_name: str | None = None,
        department: str | None = None,
        description: str | None = None,
        classification: str = "internal",
    ) -> NamespaceRecord: ...

    def get_namespace(self, code: str) -> NamespaceRecord | None: ...

    def list_namespaces(self) -> list[NamespaceRecord]: ...

    def grant(self, code: str, principal_id: str, permission: str = "read",
              principal_type: str = "user") -> None: ...

    def readable_namespaces(self, principal_id: str | None) -> list[str]:
        """Namespace codes ``principal_id`` may read.

        A namespace with no ACL rows is readable by everyone — that keeps the
        POC usable while making it obvious where to tighten later.
        """
        ...

    # -- raw files ----------------------------------------------------------
    def upsert_raw_file(self, record: RawFileRecord) -> RawFileRecord: ...

    def find_raw_file_by_hash(self, namespace_code: str, content_hash: str) -> RawFileRecord | None: ...

    def list_raw_files(self, namespace_code: str) -> list[RawFileRecord]: ...

    # -- pages --------------------------------------------------------------
    def upsert_page(self, record: PageRecord) -> PageRecord: ...

    def get_page(self, namespace_code: str, page_route: str) -> PageRecord | None: ...

    def get_page_by_id(self, page_id: str) -> PageRecord | None: ...

    def list_pages(self, namespace_code: str) -> list[PageRecord]: ...

    def add_reference(self, page_id: str, raw_file_id: str, citation_no: int | None = None,
                      excerpt: str | None = None) -> None: ...

    def list_references(self, page_id: str) -> list[RawFileRecord]: ...

    def add_revision(self, page_id: str, revision_no: int, content_route: str,
                     content_hash: str, change_summary: str | None,
                     produced_by: str | None) -> None: ...

    def replace_links(self, page_id: str, namespace_code: str, targets: list[str]) -> None: ...

    def backlinks(self, namespace_code: str, page_route: str) -> list[str]: ...

    # -- index --------------------------------------------------------------
    def upsert_index(self, entry: IndexEntry) -> IndexEntry: ...

    def list_index(self, namespace_codes: list[str] | None = None) -> list[IndexEntry]: ...

    def get_index(self, namespace_code: str, page_route: str) -> IndexEntry | None: ...

    def search_index(self, terms: list[str], namespace_codes: list[str] | None = None,
                     limit: int = 10) -> list[SearchHit]: ...

    # -- telemetry ----------------------------------------------------------
    def log_query(self, principal_id: str | None, query_text: str, expanded: list[str],
                  namespaces: list[str], hit_page_ids: list[str], latency_ms: int) -> None: ...

    def flush(self) -> None: ...
