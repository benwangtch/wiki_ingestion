"""MCP server exposing the wiki to agents.

Four tools, in the order an agent uses them:

    list_wiki_namespaces   what exists, and what am I allowed to see
    search_wiki            expand + rank the index, return candidates only
    get_wiki_page          fetch one page body by (namespace, page_route)
    retrieve_wiki_context  one-shot: expand -> search -> read top pages

``search_wiki`` deliberately returns index rows, not page bodies. Scanning
thirty one-line descriptions costs a few hundred tokens; pulling thirty pages
costs tens of thousands. The agent picks, then fetches.

Portability: this module only imports ``retrieval`` and ``config``. To move it
into the team MCP repo, copy ``retrieval/`` + ``store/`` + ``routes.py`` and
point ``WIKI_DATA_ROOT`` / ``WIKI_DB_URL`` at the shared wiki — or replace
``RetrievalService`` with an HTTP client against a wiki service. See
docs/design.md, "Migrating the MCP tool".
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

from ..config import get_settings
from ..retrieval import RetrievalService

# The SDK renamed FastMCP -> MCPServer in 2.0. The decorator API is the same,
# so support both rather than pinning the team to one SDK generation.
try:  # mcp >= 2.0
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # pragma: no cover - depends on installed version
    try:  # mcp 1.x
        from mcp.server.fastmcp import FastMCP as _Server
    except ImportError as exc:
        raise SystemExit(
            "MCP server needs the mcp package — pip install 'wiki-ingestion[mcp]'"
        ) from exc


def build_server(service: RetrievalService | None = None) -> Any:
    settings = get_settings()
    svc = service or RetrievalService(settings=settings)
    mcp = _Server(
        "wiki",
        instructions=(
            "Department wiki built from raw source documents. "
            "Start with search_wiki (or retrieve_wiki_context for a one-shot "
            "lookup); use get_wiki_page to read a specific page you already "
            "know the route of. Every result carries the namespace and the "
            "source files it came from — cite those, and respect them when "
            "deciding who may see anything you produce."
        ),
    )

    def _principal(value: str | None) -> str:
        return value or settings.mcp_default_principal

    @mcp.tool()
    def list_wiki_namespaces(
        principal: Annotated[
            str | None, Field(description="Identity to check ACLs against.")
        ] = None,
    ) -> list[dict[str, Any]]:
        """List the wiki namespaces (departments) this caller can read.

        Use this first when you do not know which namespace holds the answer.
        """
        return svc.list_namespaces(principal=_principal(principal))

    @mcp.tool()
    def search_wiki(
        query: Annotated[str, Field(description="Natural-language question or keywords.")],
        namespaces: Annotated[
            list[str] | None,
            Field(description="Restrict to these namespace codes. Omit to search all."),
        ] = None,
        limit: Annotated[int, Field(description="Max results.", ge=1, le=50)] = 10,
        principal: Annotated[str | None, Field(description="Identity for ACLs.")] = None,
    ) -> dict[str, Any]:
        """Search the wiki index and return ranked page candidates (no bodies).

        The query is expanded first (synonyms, abbreviations, zh<->en), then
        matched against every page's one-line description. Read the
        descriptions, pick what you need, then call get_wiki_page.
        """
        items, terms = svc.search(
            query, namespaces=namespaces, limit=limit, principal=_principal(principal)
        )
        return {
            "query": query,
            "expanded_terms": terms,
            "results": [
                {
                    "namespace": i.namespace,
                    "page_route": i.page_route,
                    "title": i.title,
                    "description": i.description,
                    "section": i.section,
                    "score": i.score,
                    "source_count": i.source_count,
                }
                for i in items
            ],
        }

    @mcp.tool()
    def get_wiki_page(
        namespace: Annotated[str, Field(description="Namespace code, e.g. 'FabOps'.")],
        page_route: Annotated[str, Field(description="Page route from a search result.")],
        include_references: Annotated[
            bool, Field(description="Include the source files this page was built from.")
        ] = True,
        principal: Annotated[str | None, Field(description="Identity for ACLs.")] = None,
    ) -> dict[str, Any]:
        """Fetch one wiki page body by namespace + page route."""
        view = svc.get_page(
            namespace,
            page_route,
            include_references=include_references,
            principal=_principal(principal),
        )
        if view is None:
            return {
                "found": False,
                "namespace": namespace,
                "page_route": page_route,
                "hint": "Route not found — run search_wiki to get a valid page_route.",
            }
        return {
            "found": True,
            "namespace": view.namespace,
            "page_route": view.page_route,
            "title": view.title,
            "summary": view.summary,
            "content": view.content,
            "content_route": view.content_route,
            "source_files": view.source_files,
            "backlinks": view.backlinks,
            "truncated": view.truncated,
        }

    @mcp.tool()
    def retrieve_wiki_context(
        query: Annotated[str, Field(description="Natural-language question.")],
        namespaces: Annotated[
            list[str] | None, Field(description="Restrict to these namespace codes.")
        ] = None,
        page_limit: Annotated[
            int, Field(description="How many full pages to return.", ge=1, le=10)
        ] = 4,
        principal: Annotated[str | None, Field(description="Identity for ACLs.")] = None,
    ) -> dict[str, Any]:
        """One-shot lookup: expand the query, search the index, return the top pages.

        Prefer this when you just want the answer material. It also returns
        `other_candidates` (index rows that did not make the cut) so you can go
        deeper without searching again, and `provenance` listing the namespaces
        and source files behind the content — carry that into anything you build.
        """
        return svc.retrieve(
            query,
            namespaces=namespaces,
            page_limit=page_limit,
            principal=_principal(principal),
        )

    return mcp


def run_server(transport: str | None = None) -> None:
    """Run the server, handling the host/port difference between SDK versions."""
    settings = get_settings()
    server = build_server()
    mode = transport or settings.mcp_transport
    if mode not in ("http", "streamable-http"):
        server.run(transport="stdio")
        return

    try:  # mcp >= 2.0 takes host/port as run kwargs
        server.run(
            transport="streamable-http", host=settings.mcp_host, port=settings.mcp_port
        )
    except TypeError:  # mcp 1.x reads them off .settings
        server.settings.host = settings.mcp_host
        server.settings.port = settings.mcp_port
        server.run(transport="streamable-http")
