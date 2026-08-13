"""Local file-backed store — the POC backend.

Everything lives in ``<data_root>/_index/store.json``, whose top-level keys are
exactly the table names from ``sql/001_schema.sql``. That is deliberate: you can
diff the JSON against the DDL and see that nothing is being smuggled in, and
``wiki export-sql`` can turn it into INSERTs when you move to ParadeDB.

Page and raw-file *content* is never in here — only routes.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .. import routes as R
from .base import (
    IndexEntry,
    NamespaceRecord,
    PageRecord,
    RawFileRecord,
    SearchHit,
    new_id,
    now,
)
from .scoring import rank

TABLES = (
    "wiki_namespace",
    "wiki_namespace_acl",
    "wiki_raw_file",
    "wiki_page",
    "wiki_page_revision",
    "wiki_page_reference",
    "wiki_page_link",
    "wiki_page_alias",
    "wiki_index",
    "wiki_ingest_job",
    "wiki_ingest_job_item",
    "wiki_derived_artifact",
    "wiki_derived_artifact_source",
    "wiki_query_log",
)

AUDIT_DEFAULTS = {
    "remark": None,
    "is_deleted": False,
    "row_version": 1,
}


class LocalStore:
    backend = "local"

    def __init__(self, data_root: Path, actor: str = "system") -> None:
        self.data_root = Path(data_root).expanduser().resolve()
        self.actor = actor
        self.path = self.data_root / "_index" / "store.json"
        self.tables: dict[str, list[dict[str, Any]]] = {t: [] for t in TABLES}
        self._load()

    # -- persistence --------------------------------------------------------
    def _load(self) -> None:
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for table in TABLES:
                self.tables[table] = data.get(table, [])

    def flush(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.tables, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _audit(self, row: dict[str, Any], creating: bool) -> dict[str, Any]:
        stamp = now()
        if creating:
            row.setdefault("id", new_id())
            row.update(AUDIT_DEFAULTS)
            row["create_datetime"] = stamp
            row["create_user"] = self.actor
        else:
            row["row_version"] = row.get("row_version", 1) + 1
        row["update_datetime"] = stamp
        row["update_user"] = self.actor
        return row

    def _find(self, table: str, **match: Any) -> dict[str, Any] | None:
        for row in self.tables[table]:
            if all(row.get(k) == v for k, v in match.items()) and not row.get("is_deleted"):
                return row
        return None

    # -- namespaces ---------------------------------------------------------
    def ensure_namespace(
        self,
        code: str,
        display_name: str | None = None,
        department: str | None = None,
        description: str | None = None,
        classification: str = "internal",
    ) -> NamespaceRecord:
        row = self._find("wiki_namespace", code=code)
        if row is None:
            row = self._audit(
                {
                    "code": code,
                    "display_name": display_name or code,
                    "department": department,
                    "description": description,
                    "parent_namespace_id": None,
                    "path": code,
                    "depth": 0,
                    "storage_route": R.namespace_route(code),
                    "classification": classification,
                    "status": "active",
                    "settings": {},
                },
                creating=True,
            )
            self.tables["wiki_namespace"].append(row)
            for sub in ("raw", "pages", "archive"):
                (self.data_root / R.namespace_route(code) / sub).mkdir(
                    parents=True, exist_ok=True
                )
        else:
            changed = False
            for key, value in (
                ("display_name", display_name),
                ("department", department),
                ("description", description),
            ):
                if value and row.get(key) != value:
                    row[key] = value
                    changed = True
            if changed:
                self._audit(row, creating=False)
        return _ns(row)

    def get_namespace(self, code: str) -> NamespaceRecord | None:
        row = self._find("wiki_namespace", code=code)
        return _ns(row) if row else None

    def list_namespaces(self) -> list[NamespaceRecord]:
        return [_ns(r) for r in self.tables["wiki_namespace"] if not r.get("is_deleted")]

    def grant(self, code: str, principal_id: str, permission: str = "read",
              principal_type: str = "user") -> None:
        ns = self.get_namespace(code)
        if ns is None:
            raise KeyError(f"unknown namespace {code!r}")
        existing = self._find(
            "wiki_namespace_acl",
            namespace_id=ns.id,
            principal_id=principal_id,
            permission=permission,
        )
        if existing:
            return
        self.tables["wiki_namespace_acl"].append(
            self._audit(
                {
                    "namespace_id": ns.id,
                    "principal_type": principal_type,
                    "principal_id": principal_id,
                    "permission": permission,
                },
                creating=True,
            )
        )

    def readable_namespaces(self, principal_id: str | None) -> list[str]:
        codes: list[str] = []
        for ns in self.list_namespaces():
            acls = [
                a for a in self.tables["wiki_namespace_acl"]
                if a.get("namespace_id") == ns.id and not a.get("is_deleted")
            ]
            if not acls:
                codes.append(ns.code)          # unrestricted until someone restricts it
            elif principal_id and any(
                a["principal_id"] in (principal_id, "*") for a in acls
            ):
                codes.append(ns.code)
        return codes

    # -- raw files ----------------------------------------------------------
    def upsert_raw_file(self, record: RawFileRecord) -> RawFileRecord:
        row = self._find(
            "wiki_raw_file",
            namespace_id=record.namespace_id,
            content_hash=record.content_hash,
        )
        payload = {
            "namespace_id": record.namespace_id,
            "file_route": record.file_route,
            "file_name": record.file_name,
            "media_type": record.media_type,
            "size_bytes": record.size_bytes,
            "content_hash": record.content_hash,
            "doc_date": record.doc_date,
            "status": record.status,
            "classification": record.classification,
            "source_system": None,
            "source_uri": record.file_route,
            "meta": {},
        }
        if row is None:
            row = self._audit(payload, creating=True)
            row["seq_id"] = len(self.tables["wiki_raw_file"]) + 1
            self.tables["wiki_raw_file"].append(row)
        else:
            row.update(payload)
            self._audit(row, creating=False)
        return _raw(row, record.namespace_code)

    def find_raw_file_by_hash(self, namespace_code: str, content_hash: str) -> RawFileRecord | None:
        ns = self.get_namespace(namespace_code)
        if ns is None:
            return None
        row = self._find("wiki_raw_file", namespace_id=ns.id, content_hash=content_hash)
        return _raw(row, namespace_code) if row else None

    def list_raw_files(self, namespace_code: str) -> list[RawFileRecord]:
        ns = self.get_namespace(namespace_code)
        if ns is None:
            return []
        return [
            _raw(r, namespace_code)
            for r in self.tables["wiki_raw_file"]
            if r["namespace_id"] == ns.id and not r.get("is_deleted")
        ]

    # -- pages --------------------------------------------------------------
    def upsert_page(self, record: PageRecord) -> PageRecord:
        row = self._find(
            "wiki_page", namespace_id=record.namespace_id, page_route=record.page_route
        )
        payload = {
            "namespace_id": record.namespace_id,
            "page_route": record.page_route,
            "title": record.title,
            "page_kind": record.page_kind,
            "status": record.status,
            "content_route": record.content_route,
            "content_hash": record.content_hash,
            "content_chars": record.content_chars,
            "summary": record.summary,
            "parent_page_id": record.parent_page_id,
            "path": record.path or record.page_route,
            "depth": record.depth,
            "redirect_page_id": None,
            "current_revision_no": record.current_revision_no,
            "source_count": record.source_count,
            "meta": {},
        }
        if row is None:
            row = self._audit(payload, creating=True)
            row["seq_id"] = len(self.tables["wiki_page"]) + 1
            self.tables["wiki_page"].append(row)
        else:
            row.update(payload)
            self._audit(row, creating=False)
        return _page(row, record.namespace_code)

    def get_page(self, namespace_code: str, page_route: str) -> PageRecord | None:
        ns = self.get_namespace(namespace_code)
        if ns is None:
            return None
        row = self._find("wiki_page", namespace_id=ns.id, page_route=page_route)
        return _page(row, namespace_code) if row else None

    def get_page_by_id(self, page_id: str) -> PageRecord | None:
        row = self._find("wiki_page", id=page_id)
        if row is None:
            return None
        ns_row = self._find("wiki_namespace", id=row["namespace_id"])
        return _page(row, ns_row["code"] if ns_row else "")

    def list_pages(self, namespace_code: str) -> list[PageRecord]:
        ns = self.get_namespace(namespace_code)
        if ns is None:
            return []
        return [
            _page(r, namespace_code)
            for r in self.tables["wiki_page"]
            if r["namespace_id"] == ns.id and not r.get("is_deleted")
        ]

    def add_reference(self, page_id: str, raw_file_id: str, citation_no: int | None = None,
                      excerpt: str | None = None) -> None:
        row = self._find("wiki_page_reference", page_id=page_id, raw_file_id=raw_file_id)
        if row is not None:
            if citation_no is not None:
                row["citation_no"] = citation_no
            self._audit(row, creating=False)
            return
        self.tables["wiki_page_reference"].append(
            self._audit(
                {
                    "page_id": page_id,
                    "raw_file_id": raw_file_id,
                    "citation_no": citation_no,
                    "excerpt": excerpt,
                    "confidence": None,
                    "first_revision_no": None,
                    "last_revision_no": None,
                },
                creating=True,
            )
        )

    def list_references(self, page_id: str) -> list[RawFileRecord]:
        ids = [
            r["raw_file_id"]
            for r in self.tables["wiki_page_reference"]
            if r["page_id"] == page_id and not r.get("is_deleted")
        ]
        out: list[RawFileRecord] = []
        for rid in ids:
            row = self._find("wiki_raw_file", id=rid)
            if row:
                ns_row = self._find("wiki_namespace", id=row["namespace_id"])
                out.append(_raw(row, ns_row["code"] if ns_row else ""))
        return out

    def add_revision(self, page_id: str, revision_no: int, content_route: str,
                     content_hash: str, change_summary: str | None,
                     produced_by: str | None) -> None:
        if self._find("wiki_page_revision", page_id=page_id, revision_no=revision_no):
            return
        self.tables["wiki_page_revision"].append(
            self._audit(
                {
                    "page_id": page_id,
                    "revision_no": revision_no,
                    "content_route": content_route,
                    "content_hash": content_hash,
                    "change_summary": change_summary,
                    "ingest_job_id": None,
                    "produced_by": produced_by,
                },
                creating=True,
            )
        )

    def replace_links(self, page_id: str, namespace_code: str, targets: list[str]) -> None:
        self.tables["wiki_page_link"] = [
            r for r in self.tables["wiki_page_link"] if r["source_page_id"] != page_id
        ]
        for target in sorted(set(targets)):
            target_page = self.get_page(namespace_code, target)
            self.tables["wiki_page_link"].append(
                self._audit(
                    {
                        "source_page_id": page_id,
                        "target_page_id": target_page.id if target_page else None,
                        "target_route": target,
                        "link_kind": "wikilink",
                    },
                    creating=True,
                )
            )

    def backlinks(self, namespace_code: str, page_route: str) -> list[str]:
        page = self.get_page(namespace_code, page_route)
        if page is None:
            return []
        sources = {
            r["source_page_id"]
            for r in self.tables["wiki_page_link"]
            if (r.get("target_page_id") == page.id or r["target_route"] == page_route)
            and not r.get("is_deleted")
        }
        out = []
        for sid in sources:
            src = self.get_page_by_id(sid)
            if src and src.page_route != page_route:
                out.append(src.page_route)
        return sorted(out)

    # -- index --------------------------------------------------------------
    def upsert_index(self, entry: IndexEntry) -> IndexEntry:
        row = self._find("wiki_index", page_id=entry.page_id)
        payload = {
            "namespace_id": entry.namespace_id,
            "page_id": entry.page_id,
            "namespace_code": entry.namespace_code,
            "page_route": entry.page_route,
            "title": entry.title,
            "description": entry.description,
            "section": entry.section,
            "keywords": entry.keywords,
            "aliases": entry.aliases,
            "content_route": entry.content_route,
            "search_text": entry.search_text,
            "embedding_model": None,
            "source_count": entry.source_count,
            "backlink_count": entry.backlink_count,
            "quality_score": 0.0,
            "page_updated_at": entry.page_updated_at or now(),
            "is_stale": False,
        }
        if row is None:
            row = self._audit(payload, creating=True)
            row["seq_id"] = len(self.tables["wiki_index"]) + 1
            self.tables["wiki_index"].append(row)
        else:
            row.update(payload)
            self._audit(row, creating=False)
        return _index(row)

    def list_index(self, namespace_codes: list[str] | None = None) -> list[IndexEntry]:
        rows = [r for r in self.tables["wiki_index"] if not r.get("is_deleted")]
        if namespace_codes is not None:
            allowed = set(namespace_codes)
            rows = [r for r in rows if r["namespace_code"] in allowed]
        return [_index(r) for r in rows]

    def get_index(self, namespace_code: str, page_route: str) -> IndexEntry | None:
        row = self._find("wiki_index", namespace_code=namespace_code, page_route=page_route)
        return _index(row) if row else None

    def search_index(self, terms: list[str], namespace_codes: list[str] | None = None,
                     limit: int = 10) -> list[SearchHit]:
        return rank(self.list_index(namespace_codes), terms, limit)

    # -- telemetry ----------------------------------------------------------
    def log_query(self, principal_id: str | None, query_text: str, expanded: list[str],
                  namespaces: list[str], hit_page_ids: list[str], latency_ms: int) -> None:
        self.tables["wiki_query_log"].append(
            self._audit(
                {
                    "principal_id": principal_id,
                    "query_text": query_text,
                    "expanded_terms": expanded,
                    "namespaces": namespaces,
                    "hit_page_ids": hit_page_ids,
                    "latency_ms": latency_ms,
                    "backend": self.backend,
                },
                creating=True,
            )
        )


# --- row -> dataclass helpers ----------------------------------------------
def _ns(row: dict[str, Any]) -> NamespaceRecord:
    return NamespaceRecord(
        id=row["id"],
        code=row["code"],
        display_name=row["display_name"],
        department=row.get("department"),
        description=row.get("description"),
        storage_route=row.get("storage_route", ""),
        classification=row.get("classification", "internal"),
        parent_namespace_id=row.get("parent_namespace_id"),
        path=row.get("path", row["code"]),
        depth=row.get("depth", 0),
    )


def _raw(row: dict[str, Any], namespace_code: str) -> RawFileRecord:
    return RawFileRecord(
        id=row["id"],
        namespace_id=row["namespace_id"],
        namespace_code=namespace_code,
        file_route=row["file_route"],
        file_name=row["file_name"],
        content_hash=row["content_hash"],
        size_bytes=row.get("size_bytes") or 0,
        media_type=row.get("media_type", "text/plain"),
        doc_date=row.get("doc_date"),
        status=row.get("status", "registered"),
        classification=row.get("classification", "internal"),
    )


def _page(row: dict[str, Any], namespace_code: str) -> PageRecord:
    return PageRecord(
        id=row["id"],
        namespace_id=row["namespace_id"],
        namespace_code=namespace_code,
        page_route=row["page_route"],
        title=row["title"],
        content_route=row["content_route"],
        page_kind=row.get("page_kind", "entity"),
        status=row.get("status", "published"),
        summary=row.get("summary"),
        content_hash=row.get("content_hash"),
        content_chars=row.get("content_chars") or 0,
        current_revision_no=row.get("current_revision_no", 1),
        parent_page_id=row.get("parent_page_id"),
        path=row.get("path", row["page_route"]),
        depth=row.get("depth", 0),
        source_count=row.get("source_count", 0),
    )


def _index(row: dict[str, Any]) -> IndexEntry:
    return IndexEntry(
        id=row["id"],
        namespace_id=row["namespace_id"],
        namespace_code=row["namespace_code"],
        page_id=row["page_id"],
        page_route=row["page_route"],
        title=row["title"],
        description=row["description"],
        content_route=row["content_route"],
        section=row.get("section", "Entities"),
        keywords=list(row.get("keywords") or []),
        aliases=list(row.get("aliases") or []),
        source_count=row.get("source_count", 0),
        backlink_count=row.get("backlink_count", 0),
        page_updated_at=row.get("page_updated_at"),
    )


def dump_row(obj: Any) -> dict[str, Any]:
    return asdict(obj)
