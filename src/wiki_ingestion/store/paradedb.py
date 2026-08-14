"""ParadeDB backend — same interface as LocalStore, real tables underneath.

Search goes through the pg_search BM25 index on ``wiki_index``, which is
declared on the model (``WikiIndex.__table_args__``) and created by Alembic.
Because the index is built with the ``chinese_lindera`` tokenizer plus
English-stemmed twin fields, a mixed zh/en query is segmented properly on the
database side — no client-side CJK handling needed on this path.

If pg_search is not installed (plain Postgres), search falls back to pulling the
index and scoring it in Python. That is a convenience for dev boxes, not a
production path.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from .. import routes as R
from ..db.enums import join_list, split_list
from ..db.models import (
    WikiIndex,
    WikiNamespace,
    WikiNamespaceAcl,
    WikiPage,
    WikiPageLink,
    WikiPageReference,
    WikiPageRevision,
    WikiQueryLog,
    WikiRawFile,
)
from .base import (
    IndexEntry,
    NamespaceRecord,
    PageRecord,
    RawFileRecord,
    SearchHit,
)
from .scoring import rank

# Fields carried by the BM25 index on wiki_index. Both the CJK-tokenized field
# and its English-stemmed twin are searched, so a mixed query matches either.
_BM25_FIELDS = (
    "title",
    "description",
    "keywords",
    "aliases",
    "page_route",
    "title_en",
    "description_en",
    "keywords_en",
    "aliases_en",
    "page_route_en",
)


class ParadeDBStore:
    backend = "paradedb"

    def __init__(self, db_url: str, actor: str = "system") -> None:
        self.engine = create_engine(db_url, future=True, pool_pre_ping=True)
        self._sessionmaker = sessionmaker(self.engine, future=True, expire_on_commit=False)
        self.actor = actor
        self._bm25_available: bool | None = None

    def session(self) -> Session:
        return self._sessionmaker()

    def flush(self) -> None:  # parity with LocalStore; commits happen per call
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
        with self.session() as s:
            row = s.scalar(select(WikiNamespace).where(WikiNamespace.code == code))
            if row is None:
                row = WikiNamespace(
                    code=code,
                    display_name=display_name or code,
                    department=department,
                    description=description,
                    path=code,
                    depth=0,
                    storage_route=R.namespace_route(code),
                    classification=classification,
                )
                row.stamp_new(self.actor)
                s.add(row)
            else:
                if display_name:
                    row.display_name = display_name
                if department:
                    row.department = department
                if description:
                    row.description = description
                row.touch(self.actor)
            s.commit()
            return _ns(row)

    def get_namespace(self, code: str) -> NamespaceRecord | None:
        with self.session() as s:
            row = s.scalar(select(WikiNamespace).where(WikiNamespace.code == code))
            return _ns(row) if row else None

    def list_namespaces(self) -> list[NamespaceRecord]:
        with self.session() as s:
            rows = s.scalars(
                select(WikiNamespace).where(WikiNamespace.is_deleted.is_(False))
            ).all()
            return [_ns(r) for r in rows]

    def grant(self, code: str, principal_id: str, permission: str = "read",
              principal_type: str = "user") -> None:
        with self.session() as s:
            ns = s.scalar(select(WikiNamespace).where(WikiNamespace.code == code))
            if ns is None:
                raise KeyError(f"unknown namespace {code!r}")
            exists = s.scalar(
                select(WikiNamespaceAcl).where(
                    WikiNamespaceAcl.namespace_id == ns.namespace_id,
                    WikiNamespaceAcl.principal_id == principal_id,
                    WikiNamespaceAcl.permission == permission,
                )
            )
            if exists:
                return
            acl = WikiNamespaceAcl(
                namespace_id=ns.namespace_id,
                principal_type=principal_type,
                principal_id=principal_id,
                permission=permission,
            )
            acl.stamp_new(self.actor)
            s.add(acl)
            s.commit()

    def readable_namespaces(self, principal_id: str | None) -> list[str]:
        with self.session() as s:
            codes: list[str] = []
            for ns in s.scalars(
                select(WikiNamespace).where(WikiNamespace.is_deleted.is_(False))
            ).all():
                acls = s.scalars(
                    select(WikiNamespaceAcl).where(
                        WikiNamespaceAcl.namespace_id == ns.namespace_id,
                        WikiNamespaceAcl.is_deleted.is_(False),
                    )
                ).all()
                if not acls:
                    codes.append(ns.code)  # unrestricted until someone restricts it
                elif principal_id and any(
                    a.principal_id in (principal_id, "*") for a in acls
                ):
                    codes.append(ns.code)
            return codes

    # -- raw files ----------------------------------------------------------
    def upsert_raw_file(self, record: RawFileRecord) -> RawFileRecord:
        with self.session() as s:
            row = s.scalar(
                select(WikiRawFile).where(
                    WikiRawFile.namespace_id == record.namespace_id,
                    WikiRawFile.content_hash == record.content_hash,
                )
            )
            if row is None:
                row = WikiRawFile(
                    namespace_id=record.namespace_id,
                    file_route=record.file_route,
                    file_name=record.file_name,
                    media_type=record.media_type,
                    size_bytes=record.size_bytes,
                    content_hash=record.content_hash,
                    doc_date=_as_date(record.doc_date),
                    classification=record.classification,
                    status=record.status,
                    source_uri=record.file_route,
                )
                row.stamp_new(self.actor)
                s.add(row)
            else:
                row.file_route = record.file_route
                row.doc_date = _as_date(record.doc_date)
                row.touch(self.actor)
            s.commit()
            return _raw(row, record.namespace_code)

    def set_extracted_text(self, raw_file_id: str, content: str) -> None:
        """Keep the plain text in the DB so raw files are BM25-searchable."""
        with self.session() as s:
            row = s.get(WikiRawFile, raw_file_id)
            if row is not None:
                row.extracted_text = content
                row.status = "extracted"
                row.touch(self.actor)
                s.commit()

    def find_raw_file_by_hash(
        self, namespace_code: str, content_hash: str
    ) -> RawFileRecord | None:
        with self.session() as s:
            row = s.scalar(
                select(WikiRawFile)
                .join(WikiNamespace, WikiNamespace.namespace_id == WikiRawFile.namespace_id)
                .where(
                    WikiNamespace.code == namespace_code,
                    WikiRawFile.content_hash == content_hash,
                )
            )
            return _raw(row, namespace_code) if row else None

    def list_raw_files(self, namespace_code: str) -> list[RawFileRecord]:
        with self.session() as s:
            rows = s.scalars(
                select(WikiRawFile)
                .join(WikiNamespace, WikiNamespace.namespace_id == WikiRawFile.namespace_id)
                .where(
                    WikiNamespace.code == namespace_code,
                    WikiRawFile.is_deleted.is_(False),
                )
            ).all()
            return [_raw(r, namespace_code) for r in rows]

    # -- pages --------------------------------------------------------------
    def upsert_page(self, record: PageRecord) -> PageRecord:
        with self.session() as s:
            row = s.scalar(
                select(WikiPage).where(
                    WikiPage.namespace_id == record.namespace_id,
                    WikiPage.page_route == record.page_route,
                )
            )
            if row is None:
                row = WikiPage(
                    namespace_id=record.namespace_id,
                    page_route=record.page_route,
                    title=record.title,
                    content_route=record.content_route,
                    path=record.path or record.page_route,
                )
                row.stamp_new(self.actor)
                s.add(row)
            row.title = record.title
            row.page_kind = record.page_kind
            row.status = record.status
            row.summary = record.summary
            row.content_hash = record.content_hash
            row.content_chars = record.content_chars
            row.current_revision_no = record.current_revision_no
            row.source_count = record.source_count
            row.touch(self.actor)
            s.commit()
            return _page(row, record.namespace_code)

    def get_page(self, namespace_code: str, page_route: str) -> PageRecord | None:
        with self.session() as s:
            row = s.scalar(
                select(WikiPage)
                .join(WikiNamespace, WikiNamespace.namespace_id == WikiPage.namespace_id)
                .where(
                    WikiNamespace.code == namespace_code, WikiPage.page_route == page_route
                )
            )
            return _page(row, namespace_code) if row else None

    def get_page_by_id(self, page_id: str) -> PageRecord | None:
        with self.session() as s:
            row = s.get(WikiPage, page_id)
            if row is None:
                return None
            ns = s.get(WikiNamespace, row.namespace_id)
            return _page(row, ns.code if ns else "")

    def list_pages(self, namespace_code: str) -> list[PageRecord]:
        with self.session() as s:
            rows = s.scalars(
                select(WikiPage)
                .join(WikiNamespace, WikiNamespace.namespace_id == WikiPage.namespace_id)
                .where(
                    WikiNamespace.code == namespace_code, WikiPage.is_deleted.is_(False)
                )
            ).all()
            return [_page(r, namespace_code) for r in rows]

    def add_reference(self, page_id: str, raw_file_id: str, citation_no: int | None = None,
                      excerpt: str | None = None) -> None:
        with self.session() as s:
            row = s.scalar(
                select(WikiPageReference).where(
                    WikiPageReference.page_id == page_id,
                    WikiPageReference.raw_file_id == raw_file_id,
                )
            )
            if row is None:
                row = WikiPageReference(
                    page_id=page_id,
                    raw_file_id=raw_file_id,
                    citation_no=citation_no,
                    excerpt=excerpt,
                )
                row.stamp_new(self.actor)
                s.add(row)
            else:
                if citation_no is not None:
                    row.citation_no = citation_no
                row.touch(self.actor)
            s.commit()

    def list_references(self, page_id: str) -> list[RawFileRecord]:
        with self.session() as s:
            rows = s.execute(
                select(WikiRawFile, WikiNamespace.code)
                .join(
                    WikiPageReference,
                    WikiPageReference.raw_file_id == WikiRawFile.raw_file_id,
                )
                .join(WikiNamespace, WikiNamespace.namespace_id == WikiRawFile.namespace_id)
                .where(WikiPageReference.page_id == page_id)
            ).all()
            return [_raw(r, code) for r, code in rows]

    def add_revision(self, page_id: str, revision_no: int, content_route: str,
                     content_hash: str, change_summary: str | None,
                     produced_by: str | None) -> None:
        with self.session() as s:
            exists = s.scalar(
                select(WikiPageRevision).where(
                    WikiPageRevision.page_id == page_id,
                    WikiPageRevision.revision_no == revision_no,
                )
            )
            if exists:
                return
            rev = WikiPageRevision(
                page_id=page_id,
                revision_no=revision_no,
                content_route=content_route,
                content_hash=content_hash,
                change_summary=change_summary,
                produced_by=produced_by,
            )
            rev.stamp_new(self.actor)
            s.add(rev)
            s.commit()

    def replace_links(self, page_id: str, namespace_code: str, targets: list[str]) -> None:
        with self.session() as s:
            s.query(WikiPageLink).filter(WikiPageLink.source_page_id == page_id).delete()
            for target in sorted(set(targets)):
                target_page = s.scalar(
                    select(WikiPage)
                    .join(WikiNamespace, WikiNamespace.namespace_id == WikiPage.namespace_id)
                    .where(
                        WikiNamespace.code == namespace_code, WikiPage.page_route == target
                    )
                )
                link = WikiPageLink(
                    source_page_id=page_id,
                    target_page_id=target_page.page_id if target_page else None,
                    target_route=target,
                )
                link.stamp_new(self.actor)
                s.add(link)
            s.commit()

    def backlinks(self, namespace_code: str, page_route: str) -> list[str]:
        with self.session() as s:
            src = s.scalars(
                select(WikiPage.page_route)
                .join(WikiPageLink, WikiPageLink.source_page_id == WikiPage.page_id)
                .join(WikiNamespace, WikiNamespace.namespace_id == WikiPage.namespace_id)
                .where(
                    WikiNamespace.code == namespace_code,
                    WikiPageLink.target_route == page_route,
                )
            ).all()
            return sorted({r for r in src if r != page_route})

    # -- index --------------------------------------------------------------
    def upsert_index(self, entry: IndexEntry) -> IndexEntry:
        with self.session() as s:
            row = s.scalar(select(WikiIndex).where(WikiIndex.page_id == entry.page_id))
            if row is None:
                row = WikiIndex(
                    namespace_id=entry.namespace_id,
                    page_id=entry.page_id,
                    namespace_code=entry.namespace_code,
                    page_route=entry.page_route,
                    title=entry.title,
                    description=entry.description,
                    content_route=entry.content_route,
                )
                row.stamp_new(self.actor)
                s.add(row)
            row.title = entry.title
            row.description = entry.description
            row.section = entry.section
            row.keywords = join_list(entry.keywords)
            row.aliases = join_list(entry.aliases)
            row.content_route = entry.content_route
            row.source_count = entry.source_count
            row.backlink_count = entry.backlink_count
            row.page_updated_at = dt.datetime.now()
            row.is_stale = False
            row.touch(self.actor)
            s.commit()
            return _index(row)

    def list_index(self, namespace_codes: list[str] | None = None) -> list[IndexEntry]:
        with self.session() as s:
            stmt = select(WikiIndex).where(WikiIndex.is_deleted.is_(False))
            if namespace_codes is not None:
                stmt = stmt.where(WikiIndex.namespace_code.in_(namespace_codes))
            return [_index(r) for r in s.scalars(stmt).all()]

    def get_index(self, namespace_code: str, page_route: str) -> IndexEntry | None:
        with self.session() as s:
            row = s.scalar(
                select(WikiIndex).where(
                    WikiIndex.namespace_code == namespace_code,
                    WikiIndex.page_route == page_route,
                )
            )
            return _index(row) if row else None

    def _has_bm25(self) -> bool:
        if self._bm25_available is None:
            with self.session() as s:
                self._bm25_available = bool(
                    s.execute(
                        text("SELECT 1 FROM pg_extension WHERE extname = 'pg_search'")
                    ).first()
                )
        return self._bm25_available

    @staticmethod
    def build_bm25_query(terms: list[str]) -> str:
        """Build a pg_search query string.

        Each expanded term is searched across every BM25 field, quoted so that a
        multi-word term stays a phrase. Terms are OR'd; BM25 handles the weighting.
        """
        clauses: list[str] = []
        for term in terms:
            cleaned = term.strip().replace('"', " ").replace(":", " ").strip()
            if not cleaned:
                continue
            for field in _BM25_FIELDS:
                clauses.append(f'{field}:"{cleaned}"')
        return " OR ".join(clauses)

    def search_index(self, terms: list[str], namespace_codes: list[str] | None = None,
                     limit: int = 10) -> list[SearchHit]:
        if not terms:
            return []
        if not self._has_bm25():
            # Plain Postgres: pull the (small) index and score in Python.
            return rank(self.list_index(namespace_codes), terms, limit)

        query = self.build_bm25_query(terms)
        if not query:
            return []

        sql = text(
            """
            SELECT i.index_id, i.namespace_id, i.namespace_code, i.page_id,
                   i.page_route, i.title, i.description, i.content_route,
                   i.section, i.keywords, i.aliases, i.source_count,
                   i.backlink_count, i.page_updated_at,
                   paradedb.score(i.index_id) AS score
            FROM   wiki_index i
            WHERE  i.index_id @@@ :query
              AND  i.is_deleted = false
              AND  (:ns_filter = false OR i.namespace_code = ANY(:codes))
            ORDER  BY score DESC
            LIMIT  :limit
            """
        )
        with self.session() as s:
            rows = s.execute(
                sql,
                {
                    "query": query,
                    "ns_filter": namespace_codes is not None,
                    "codes": namespace_codes or [],
                    "limit": limit,
                },
            ).mappings().all()

        return [
            SearchHit(
                entry=IndexEntry(
                    id=r["index_id"],
                    namespace_id=r["namespace_id"],
                    namespace_code=r["namespace_code"],
                    page_id=r["page_id"],
                    page_route=r["page_route"],
                    title=r["title"],
                    description=r["description"],
                    content_route=r["content_route"],
                    section=r["section"],
                    keywords=split_list(r["keywords"]),
                    aliases=split_list(r["aliases"]),
                    source_count=r["source_count"],
                    backlink_count=r["backlink_count"],
                    page_updated_at=(
                        r["page_updated_at"].isoformat() if r["page_updated_at"] else None
                    ),
                ),
                score=float(r["score"]),
                matched_terms=terms,
            )
            for r in rows
        ]

    def search_raw_files(self, terms: list[str], namespace_codes: list[str] | None = None,
                         limit: int = 10) -> list[dict[str, Any]]:
        """BM25 over the source documents themselves.

        This is the ParadeDB replacement for the local backend's body scan:
        "which meeting minutes mention the RF matching network?".
        """
        if not terms or not self._has_bm25():
            return []
        clauses = []
        for term in terms:
            cleaned = term.strip().replace('"', " ").replace(":", " ").strip()
            if cleaned:
                for field in ("file_name", "extracted_text", "file_name_en", "extracted_text_en"):
                    clauses.append(f'{field}:"{cleaned}"')
        if not clauses:
            return []

        sql = text(
            """
            SELECT f.raw_file_id, f.file_route, f.file_name, f.doc_date,
                   n.code AS namespace_code,
                   paradedb.score(f.raw_file_id) AS score
            FROM   wiki_raw_file f
            JOIN   wiki_namespace n ON n.namespace_id = f.namespace_id
            WHERE  f.raw_file_id @@@ :query
              AND  f.is_deleted = false
              AND  (:ns_filter = false OR n.code = ANY(:codes))
            ORDER  BY score DESC
            LIMIT  :limit
            """
        )
        with self.session() as s:
            rows = s.execute(
                sql,
                {
                    "query": " OR ".join(clauses),
                    "ns_filter": namespace_codes is not None,
                    "codes": namespace_codes or [],
                    "limit": limit,
                },
            ).mappings().all()
        return [dict(r) for r in rows]

    # -- telemetry ----------------------------------------------------------
    def log_query(self, principal_id: str | None, query_text: str, expanded: list[str],
                  namespaces: list[str], hit_page_ids: list[str], latency_ms: int) -> None:
        with self.session() as s:
            row = WikiQueryLog(
                principal_id=principal_id,
                query_text=query_text,
                expanded_terms=join_list(expanded),
                namespaces=join_list(namespaces),
                hit_page_ids=join_list(hit_page_ids),
                latency_ms=latency_ms,
                backend=self.backend,
            )
            row.stamp_new(self.actor)
            s.add(row)
            s.commit()


# --- ORM -> dataclass helpers ----------------------------------------------
def _as_date(value: Any) -> dt.date | None:
    if not value:
        return None
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _ns(row: WikiNamespace) -> NamespaceRecord:
    return NamespaceRecord(
        id=row.namespace_id,
        code=row.code,
        display_name=row.display_name,
        department=row.department,
        description=row.description,
        storage_route=row.storage_route,
        classification=row.classification,
        parent_namespace_id=row.parent_namespace_id,
        path=row.path,
        depth=row.depth,
    )


def _raw(row: WikiRawFile, namespace_code: str) -> RawFileRecord:
    return RawFileRecord(
        id=row.raw_file_id,
        namespace_id=row.namespace_id,
        namespace_code=namespace_code,
        file_route=row.file_route,
        file_name=row.file_name,
        content_hash=row.content_hash,
        size_bytes=row.size_bytes or 0,
        media_type=row.media_type,
        doc_date=row.doc_date.isoformat() if row.doc_date else None,
        status=row.status,
        classification=row.classification,
    )


def _page(row: WikiPage, namespace_code: str) -> PageRecord:
    return PageRecord(
        id=row.page_id,
        namespace_id=row.namespace_id,
        namespace_code=namespace_code,
        page_route=row.page_route,
        title=row.title,
        content_route=row.content_route,
        page_kind=row.page_kind,
        status=row.status,
        summary=row.summary,
        content_hash=row.content_hash,
        content_chars=row.content_chars or 0,
        current_revision_no=row.current_revision_no,
        parent_page_id=row.parent_page_id,
        path=row.path,
        depth=row.depth,
        source_count=row.source_count,
    )


def _index(row: WikiIndex) -> IndexEntry:
    return IndexEntry(
        id=row.index_id,
        namespace_id=row.namespace_id,
        namespace_code=row.namespace_code,
        page_id=row.page_id,
        page_route=row.page_route,
        title=row.title,
        description=row.description,
        content_route=row.content_route,
        section=row.section,
        keywords=split_list(row.keywords),
        aliases=split_list(row.aliases),
        source_count=row.source_count,
        backlink_count=row.backlink_count,
        page_updated_at=row.page_updated_at.isoformat() if row.page_updated_at else None,
    )
