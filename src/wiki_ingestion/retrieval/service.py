"""Retrieval service — the logic behind the MCP tools.

Shape of a lookup:

    expand query  ->  search wiki_index  ->  read the winning page files

Everything an agent gets back carries its ``namespace`` and ``page_route`` so a
follow-up call is a route lookup, not another search, and so the caller can
record provenance for whatever it produces.

This module has no MCP dependency on purpose: lifting the MCP server into
another repo means copying ``retrieval/`` + ``store/`` and nothing else.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .. import routes as R
from ..config import Settings, get_settings
from ..llm import LLMClient, get_llm
from ..store import WikiStore, get_store
from .expand import expand_query


@dataclass(slots=True)
class SearchResultItem:
    namespace: str
    page_route: str
    title: str
    description: str
    score: float
    section: str
    source_count: int
    content_route: str
    matched_terms: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PageView:
    namespace: str
    page_route: str
    title: str
    content: str
    content_route: str
    summary: str | None = None
    source_files: list[str] = field(default_factory=list)
    backlinks: list[str] = field(default_factory=list)
    truncated: bool = False


class RetrievalService:
    def __init__(
        self,
        store: WikiStore | None = None,
        llm: LLMClient | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.store = store or get_store(self.settings)
        self.llm = llm or get_llm(self.settings)
        self.root: Path = self.settings.root

    # -- access control -----------------------------------------------------
    def allowed_namespaces(
        self, principal: str | None, requested: list[str] | None = None
    ) -> list[str]:
        allowed = self.store.readable_namespaces(principal)
        if requested:
            wanted = {c.strip() for c in requested if c.strip()}
            return [c for c in allowed if c in wanted]
        return allowed

    def list_namespaces(self, principal: str | None = None) -> list[dict]:
        allowed = set(self.store.readable_namespaces(principal))
        out = []
        for ns in self.store.list_namespaces():
            if ns.code not in allowed:
                continue
            entry = asdict(ns)
            entry["page_count"] = len(self.store.list_index([ns.code]))
            out.append(entry)
        return out

    # -- search -------------------------------------------------------------
    def search(
        self,
        query: str,
        *,
        namespaces: list[str] | None = None,
        limit: int | None = None,
        expand: bool = True,
        deep: bool = True,
        principal: str | None = None,
    ) -> tuple[list[SearchResultItem], list[str]]:
        started = time.perf_counter()
        limit = limit or self.settings.search_limit
        scope = self.allowed_namespaces(principal, namespaces)
        if not scope:
            return [], []

        terms = (
            expand_query(self.llm, query, self.settings.expand_terms)
            if expand
            else [query]
        )
        hits = self.store.search_index(terms, scope, limit)

        items = [
            SearchResultItem(
                namespace=h.entry.namespace_code,
                page_route=h.entry.page_route,
                title=h.entry.title,
                description=h.entry.description,
                score=h.score,
                section=h.entry.section,
                source_count=h.entry.source_count,
                content_route=h.entry.content_route,
                matched_terms=h.matched_terms,
            )
            for h in hits
        ]

        # The index one-liner is a summary, so a term that only appears deep in
        # a page body is invisible to it. When the index comes back thin, scan
        # the bodies too rather than reporting "nothing found" for content that
        # is demonstrably there.
        if deep and len(items) < limit:
            seen = {(i.namespace, i.page_route) for i in items}
            for extra in self._scan_bodies(terms, scope, limit - len(items)):
                if (extra.namespace, extra.page_route) not in seen:
                    items.append(extra)

        self.store.log_query(
            principal_id=principal,
            query_text=query,
            expanded=terms,
            namespaces=scope,
            hit_page_ids=[h.entry.page_id for h in hits],
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        self.store.flush()
        return items, terms

    def _scan_bodies(
        self, terms: list[str], scope: list[str], limit: int
    ) -> list[SearchResultItem]:
        """Second-stage full-text scan over the page files themselves.

        Reading every page is fine at POC scale (hundreds of pages, all local).
        On ParadeDB this is where you would instead BM25 ``wiki_page_chunk`` or
        ``wiki_raw_file.extracted_text`` — same role, index-backed.
        """
        if limit <= 0:
            return []

        needles = [t.lower() for t in terms if len(t.strip()) >= 2]
        scored: list[tuple[float, SearchResultItem]] = []

        for entry in self.store.list_index(scope):
            path = R.resolve(self.root, entry.content_route)
            if not path.exists():
                continue
            body = path.read_text(encoding="utf-8", errors="replace").lower()
            score = 0.0
            matched: list[str] = []
            for needle in needles:
                count = body.count(needle)
                if count:
                    # Diminishing returns: presence matters more than frequency.
                    score += min(count, 5) * (1.0 + min(len(needle), 12) / 12.0)
                    matched.append(needle)
            if score > 0:
                scored.append((
                    score,
                    SearchResultItem(
                        namespace=entry.namespace_code,
                        page_route=entry.page_route,
                        title=entry.title,
                        description=entry.description,
                        # Scale down: an index hit is a better signal than a
                        # body hit, so body results should never outrank one.
                        score=round(score * 0.25, 4),
                        section=entry.section,
                        source_count=entry.source_count,
                        content_route=entry.content_route,
                        matched_terms=matched,
                    ),
                ))

        scored.sort(key=lambda pair: -pair[0])
        return [item for _, item in scored[:limit]]

    # -- page fetch ---------------------------------------------------------
    def get_page(
        self,
        namespace: str,
        page_route: str,
        *,
        include_references: bool = True,
        max_chars: int = 40_000,
        principal: str | None = None,
    ) -> PageView | None:
        if namespace not in self.allowed_namespaces(principal, [namespace]):
            raise PermissionError(f"namespace {namespace!r} is not readable by {principal!r}")

        page = self.store.get_page(namespace, page_route)
        if page is None:
            return None

        path = R.resolve(self.root, page.content_route)
        content = path.read_text(encoding="utf-8") if path.exists() else ""
        truncated = len(content) > max_chars
        if truncated:
            content = content[:max_chars] + "\n\n<!-- truncated -->"

        return PageView(
            namespace=namespace,
            page_route=page.page_route,
            title=page.title,
            content=content,
            content_route=page.content_route,
            summary=page.summary,
            source_files=(
                [r.file_route for r in self.store.list_references(page.id)]
                if include_references
                else []
            ),
            backlinks=self.store.backlinks(namespace, page.page_route),
            truncated=truncated,
        )

    # -- one-shot retrieve --------------------------------------------------
    def retrieve(
        self,
        query: str,
        *,
        namespaces: list[str] | None = None,
        page_limit: int | None = None,
        search_limit: int | None = None,
        max_chars_per_page: int = 12_000,
        principal: str | None = None,
    ) -> dict:
        """expand -> search index -> read the top pages, in one call.

        This is the tool an agent actually wants: one round trip instead of
        search-then-N-fetches, with the index rows for the runners-up included
        so it can decide to go deeper without searching again.
        """
        page_limit = page_limit or self.settings.retrieve_page_limit
        items, terms = self.search(
            query,
            namespaces=namespaces,
            limit=search_limit or self.settings.search_limit,
            principal=principal,
        )

        pages: list[PageView] = []
        for item in items[:page_limit]:
            view = self.get_page(
                item.namespace,
                item.page_route,
                max_chars=max_chars_per_page,
                principal=principal,
            )
            if view is not None:
                pages.append(view)

        return {
            "query": query,
            "expanded_terms": terms,
            "namespaces_searched": self.allowed_namespaces(principal, namespaces),
            "pages": [asdict(p) for p in pages],
            "other_candidates": [asdict(i) for i in items[page_limit:]],
            # Provenance for whatever the agent builds out of this.
            "provenance": {
                "namespaces": sorted({p.namespace for p in pages}),
                "pages": [f"{p.namespace}/{p.page_route}" for p in pages],
                "source_files": sorted({f for p in pages for f in p.source_files}),
            },
        }

    # -- index dump ---------------------------------------------------------
    def load_index(
        self, namespaces: list[str] | None = None, principal: str | None = None
    ) -> list[dict]:
        """The raw index, for an agent that would rather scan it itself."""
        scope = self.allowed_namespaces(principal, namespaces)
        return [
            {
                "namespace": e.namespace_code,
                "page_route": e.page_route,
                "title": e.title,
                "description": e.description,
                "section": e.section,
                "keywords": e.keywords,
                "source_count": e.source_count,
            }
            for e in self.store.list_index(scope)
        ]
