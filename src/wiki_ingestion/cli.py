"""Command line interface: ``wiki <command>``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from .config import get_settings
from .ingestion import Ingestor, reindex
from .retrieval import RetrievalService
from .store import get_store

app = typer.Typer(help="Namespace-scoped LLM wiki: ingest, index, search, serve.", no_args_is_help=True)
console = Console()


@app.command("init")
def init_cmd(
    namespace: str = typer.Argument(..., help="Namespace code, e.g. FabOps"),
    display_name: Optional[str] = typer.Option(None, "--name"),
    department: Optional[str] = typer.Option(None, "--department"),
    classification: str = typer.Option("internal", "--classification"),
) -> None:
    """Create a namespace and its directory layout."""
    store = get_store()
    ns = store.ensure_namespace(
        namespace,
        display_name=display_name,
        department=department,
        classification=classification,
    )
    store.flush()
    console.print(f"[green]namespace ready[/] {ns.code} -> {ns.storage_route}/")


@app.command("ingest")
def ingest_cmd(
    namespace: str = typer.Argument(..., help="Namespace code"),
    source: Path = typer.Argument(..., help="File or directory of raw documents"),
    force: bool = typer.Option(False, "--force", help="Re-ingest files already seen"),
    department: Optional[str] = typer.Option(None, "--department"),
) -> None:
    """Ingest raw files into a namespace's wiki."""
    report = Ingestor().ingest_path(namespace, source, force=force, department=department)
    console.print_json(json.dumps(report.as_dict(), ensure_ascii=False))
    if report.errors:
        raise typer.Exit(code=1)


@app.command("reindex")
def reindex_cmd(
    namespace: str = typer.Argument(...),
    resummarize: bool = typer.Option(
        False, "--resummarize", help="Regenerate every index description with the LLM"
    ),
) -> None:
    """Rebuild wiki_index rows from the pages on disk."""
    count = reindex(namespace, resummarize=resummarize)
    console.print(f"[green]reindexed[/] {count} pages in {namespace}")


@app.command("index")
def index_cmd(
    namespace: Optional[str] = typer.Option(None, "--namespace", "-n"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show the index table — what retrieval actually sees."""
    svc = RetrievalService()
    rows = svc.load_index([namespace] if namespace else None, principal=None)
    if as_json:
        console.print_json(json.dumps(rows, ensure_ascii=False))
        return
    table = Table(title="wiki_index", show_lines=False)
    table.add_column("namespace", style="cyan")
    table.add_column("page_route", style="bold")
    table.add_column("description")
    table.add_column("src", justify="right")
    for row in sorted(rows, key=lambda r: (r["namespace"], r["page_route"])):
        table.add_row(row["namespace"], row["page_route"], row["description"], str(row["source_count"]))
    console.print(table)


@app.command("search")
def search_cmd(
    query: str = typer.Argument(...),
    namespace: Optional[list[str]] = typer.Option(None, "--namespace", "-n"),
    limit: int = typer.Option(10, "--limit", "-k"),
    no_expand: bool = typer.Option(False, "--no-expand"),
) -> None:
    """Search the index the same way the MCP tool does."""
    svc = RetrievalService()
    items, terms = svc.search(
        query, namespaces=list(namespace) if namespace else None,
        limit=limit, expand=not no_expand,
    )
    console.print(f"[dim]expanded:[/] {', '.join(terms)}\n")
    table = Table(show_lines=False)
    table.add_column("score", justify="right")
    table.add_column("namespace", style="cyan")
    table.add_column("page_route", style="bold")
    table.add_column("description")
    for item in items:
        table.add_row(f"{item.score:.2f}", item.namespace, item.page_route, item.description)
    console.print(table)


@app.command("get")
def get_cmd(
    namespace: str = typer.Argument(...),
    page_route: str = typer.Argument(...),
) -> None:
    """Print one page body."""
    view = RetrievalService().get_page(namespace, page_route)
    if view is None:
        console.print(f"[red]not found[/] {namespace}/{page_route}")
        raise typer.Exit(code=1)
    console.print(view.content)
    console.print(f"\n[dim]sources:[/] {', '.join(view.source_files) or '-'}")


@app.command("retrieve")
def retrieve_cmd(
    query: str = typer.Argument(...),
    namespace: Optional[list[str]] = typer.Option(None, "--namespace", "-n"),
    pages: int = typer.Option(3, "--pages", "-p"),
) -> None:
    """One-shot retrieve, exactly what the MCP tool returns."""
    result = RetrievalService().retrieve(
        query, namespaces=list(namespace) if namespace else None, page_limit=pages
    )
    console.print_json(json.dumps(result, ensure_ascii=False))


@app.command("grant")
def grant_cmd(
    namespace: str = typer.Argument(...),
    principal: str = typer.Argument(..., help="user id, group id, or '*'"),
    permission: str = typer.Option("read", "--permission"),
    principal_type: str = typer.Option("user", "--type"),
) -> None:
    """Grant a principal access to a namespace.

    A namespace with no ACL rows is readable by everyone; adding the first row
    switches it to deny-by-default.
    """
    store = get_store()
    store.grant(namespace, principal, permission, principal_type)
    store.flush()
    console.print(f"[green]granted[/] {permission} on {namespace} to {principal}")


@app.command("migrate")
def migrate_cmd(
    revision: str = typer.Argument("head", help="Target revision"),
    sql: bool = typer.Option(False, "--sql", help="Print the SQL instead of running it"),
) -> None:
    """Run Alembic migrations against the configured ParadeDB instance.

    Equivalent to `uv run alembic upgrade <revision>`; here so that the whole
    workflow is reachable from one command.
    """
    from alembic import command
    from alembic.config import Config

    settings = get_settings()
    cfg = Config(str(_project_root() / "alembic.ini"))
    cfg.set_main_option("script_location", str(_project_root() / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.db_url)
    command.upgrade(cfg, revision, sql=sql)
    if not sql:
        console.print(f"[green]migrated to[/] {revision}")


def _project_root() -> Path:
    """Repo root, so `wiki migrate` works from any working directory."""
    return Path(__file__).resolve().parents[2]


@app.command("serve")
def serve_cmd(
    transport: Optional[str] = typer.Option(None, "--transport", help="stdio|http"),
) -> None:
    """Run the MCP server."""
    from .mcp_server.server import run_server

    settings = get_settings()
    mode = transport or settings.mcp_transport
    if mode == "http":
        console.print(
            f"[green]MCP (streamable-http)[/] on {settings.mcp_host}:{settings.mcp_port}/mcp"
        )
    run_server(mode)


@app.command("status")
def status_cmd() -> None:
    """Show configuration and what is currently in the wiki."""
    settings = get_settings()
    store = get_store()
    console.print(f"backend      : [cyan]{settings.store_backend}[/]")
    console.print(f"data root    : {settings.root}")
    console.print(f"llm          : {settings.llm_provider} / {settings.llm_model}")
    table = Table(title="namespaces")
    table.add_column("code", style="cyan")
    table.add_column("department")
    table.add_column("pages", justify="right")
    table.add_column("raw files", justify="right")
    for ns in store.list_namespaces():
        table.add_row(
            ns.code,
            ns.department or "-",
            str(len(store.list_pages(ns.code))),
            str(len(store.list_raw_files(ns.code))),
        )
    console.print(table)


if __name__ == "__main__":
    app()
