"""The ingestion pipeline.

    raw .txt  ->  register (hash, dedupe)
              ->  extract candidate pages
              ->  merge into existing pages (archiving the previous revision)
              ->  write markdown to <data_root>/namespaces/<NS>/pages/<route>.md
              ->  upsert wiki_page + wiki_page_reference + wiki_page_link
              ->  refresh the wiki_index row

Content is written to disk; the store only ever holds routes and metadata.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .. import routes as R
from ..config import Settings, get_settings
from ..llm import LLMClient, get_llm
from ..llm.prompts import MERGE_PROMPT, MERGE_SYSTEM
from ..llm.client import strip_fences
from ..store import RawFileRecord, WikiStore, get_store
from ..store.base import IndexEntry, PageRecord
from . import extract as X
from .loader import load


@dataclass
class IngestReport:
    namespace: str
    files_ingested: int = 0
    files_skipped: int = 0
    pages_created: int = 0
    pages_updated: int = 0
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "namespace": self.namespace,
            "files_ingested": self.files_ingested,
            "files_skipped": self.files_skipped,
            "pages_created": self.pages_created,
            "pages_updated": self.pages_updated,
            "errors": self.errors,
        }


class Ingestor:
    def __init__(
        self,
        store: WikiStore | None = None,
        llm: LLMClient | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.store = store or get_store(self.settings)
        self.llm = llm or get_llm(self.settings)
        self.root = self.settings.root

    # -- file helpers -------------------------------------------------------
    def _abs(self, route: str) -> Path:
        return R.resolve(self.root, route)

    def _write(self, route: str, content: str) -> None:
        path = self._abs(route)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def _read(self, route: str) -> str:
        path = self._abs(route)
        return path.read_text(encoding="utf-8") if path.exists() else ""

    # -- public API ---------------------------------------------------------
    def ingest_path(
        self,
        namespace_code: str,
        source: Path,
        *,
        force: bool = False,
        display_name: str | None = None,
        department: str | None = None,
    ) -> IngestReport:
        """Ingest a file, or every supported file in a directory."""
        ns = self.store.ensure_namespace(
            namespace_code, display_name=display_name, department=department
        )
        report = IngestReport(namespace=ns.code)

        source = Path(source).expanduser()
        if source.is_dir():
            files = sorted(
                p for p in source.rglob("*")
                if p.is_file() and not p.name.startswith(".")
            )
        else:
            files = [source]

        for path in files:
            try:
                self._ingest_file(ns.code, ns.id, path, report, force=force)
            except Exception as exc:  # one bad file must not kill the batch
                report.errors.append(f"{path.name}: {exc}")

        self.store.flush()
        return report

    def _ingest_file(
        self,
        namespace_code: str,
        namespace_id: str,
        path: Path,
        report: IngestReport,
        *,
        force: bool,
    ) -> None:
        loaded = load(path)

        # Files live under the namespace's raw/ directory. Copy anything that
        # came from outside so the wiki is self-contained and reproducible.
        raw_route = R.raw_route(namespace_code, loaded.file_name)
        target = self._abs(raw_route)
        if path.resolve() != target:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)

        existing = self.store.find_raw_file_by_hash(namespace_code, loaded.content_hash)
        if existing is not None and not force:
            report.files_skipped += 1
            return

        raw_file = self.store.upsert_raw_file(
            RawFileRecord(
                id="",
                namespace_id=namespace_id,
                namespace_code=namespace_code,
                file_route=raw_route,
                file_name=loaded.file_name,
                content_hash=loaded.content_hash,
                size_bytes=loaded.size_bytes,
                media_type=loaded.media_type,
                doc_date=loaded.doc_date,
                status="extracted",
            )
        )
        # ParadeDB keeps the plain text so raw material is BM25-searchable.
        setter = getattr(self.store, "set_extracted_text", None)
        if setter is not None:
            setter(raw_file.id, loaded.text)

        pages = X.extract_pages(
            self.llm,
            content=loaded.text,
            file_route=raw_route,
            doc_date=loaded.doc_date,
        )

        for candidate in pages:
            created = self._save_page(
                namespace_code, namespace_id, candidate, raw_file, loaded.doc_date
            )
            if created:
                report.pages_created += 1
            else:
                report.pages_updated += 1

        report.files_ingested += 1

    def _save_page(
        self,
        namespace_code: str,
        namespace_id: str,
        candidate: X.ExtractedPage,
        raw_file: RawFileRecord,
        doc_date: str | None,
    ) -> bool:
        content_route = R.page_route_to_content_route(namespace_code, candidate.page_route)
        existing_page = self.store.get_page(namespace_code, candidate.page_route)
        is_new = existing_page is None

        if is_new:
            body = candidate.body_markdown
            revision_no = 1
        else:
            previous = self._read(existing_page.content_route)
            revision_no = existing_page.current_revision_no + 1
            # Archive first: the old body must survive a bad merge.
            archive = R.archive_route(
                namespace_code, candidate.page_route, existing_page.current_revision_no
            )
            self._write(archive, previous)
            self.store.add_revision(
                page_id=existing_page.id,
                revision_no=existing_page.current_revision_no,
                content_route=archive,
                content_hash=R.content_hash(previous),
                change_summary=f"superseded by {raw_file.file_name}",
                produced_by=self.llm.model,
            )
            body = self._merge(
                namespace_code=namespace_code,
                existing=previous,
                new_material=candidate.body_markdown,
                file_route=raw_file.file_route,
                doc_date=doc_date,
            )

        self._write(content_route, body)

        references = self.store.list_references(existing_page.id) if existing_page else []
        source_ids = {r.id for r in references} | {raw_file.id}

        description = candidate.description or ""
        if not description or not is_new:
            # A merged page needs a fresh one-liner; a stale description is the
            # most common reason retrieval stops finding a page that grew.
            description = X.describe(self.llm, body, fallback=description or candidate.title)

        page = self.store.upsert_page(
            PageRecord(
                id=existing_page.id if existing_page else "",
                namespace_id=namespace_id,
                namespace_code=namespace_code,
                page_route=candidate.page_route,
                title=candidate.title,
                content_route=content_route,
                page_kind=candidate.kind,
                summary=description,
                content_hash=R.content_hash(body),
                content_chars=len(body),
                current_revision_no=revision_no,
                path=candidate.page_route,
                source_count=len(source_ids),
            )
        )

        self.store.add_reference(page.id, raw_file.id)
        links = X.find_links(body)
        self.store.replace_links(page.id, namespace_code, links)

        self.store.upsert_index(
            IndexEntry(
                id="",
                namespace_id=namespace_id,
                namespace_code=namespace_code,
                page_id=page.id,
                page_route=page.page_route,
                title=page.title,
                description=description,
                content_route=content_route,
                section="Concepts" if candidate.kind == "concept" else "Entities",
                keywords=candidate.keywords,
                aliases=candidate.aliases,
                source_count=len(source_ids),
                backlink_count=len(self.store.backlinks(namespace_code, page.page_route)),
            )
        )
        return is_new

    def _merge(
        self,
        *,
        namespace_code: str,
        existing: str,
        new_material: str,
        file_route: str,
        doc_date: str | None,
    ) -> str:
        taxonomy = ", ".join(p.page_route for p in self.store.list_pages(namespace_code)[:200])
        merged = self.llm.complete(
            MERGE_PROMPT.format(
                taxonomy=taxonomy or "(none yet)",
                file_route=file_route,
                doc_date=doc_date or "unknown",
                existing=existing,
                new_material=new_material,
            ),
            system=MERGE_SYSTEM,
        )
        if merged:
            return strip_fences(merged)
        # No model available: keep both, clearly separated, rather than losing
        # either. A human (or a later LLM pass) can consolidate.
        return (
            f"{existing.rstrip()}\n\n"
            f"<!-- appended from {file_route} ({doc_date or 'unknown'}) -->\n\n"
            f"{new_material.strip()}\n"
        )


def reindex(
    namespace_code: str,
    store: WikiStore | None = None,
    llm: LLMClient | None = None,
    settings: Settings | None = None,
    *, resummarize: bool = False,
) -> int:
    """Rebuild wiki_index rows from wiki_page + the files on disk.

    The index is a projection, so this is always safe to run — it is the repair
    path when a description drifts or an index row is lost.
    """
    settings = settings or get_settings()
    store = store or get_store(settings)
    llm = llm or get_llm(settings)
    ns = store.get_namespace(namespace_code)
    if ns is None:
        raise KeyError(f"unknown namespace {namespace_code!r}")

    count = 0
    for page in store.list_pages(namespace_code):
        body = R.resolve(settings.root, page.content_route)
        content = body.read_text(encoding="utf-8") if body.exists() else ""
        description = page.summary or ""
        if resummarize or not description:
            description = X.describe(llm, content, fallback=page.title)
        store.upsert_index(
            IndexEntry(
                id="",
                namespace_id=ns.id,
                namespace_code=ns.code,
                page_id=page.id,
                page_route=page.page_route,
                title=page.title,
                description=description,
                content_route=page.content_route,
                section="Concepts" if page.page_kind == "concept" else "Entities",
                source_count=len(store.list_references(page.id)),
                backlink_count=len(store.backlinks(ns.code, page.page_route)),
            )
        )
        count += 1
    store.flush()
    return count
