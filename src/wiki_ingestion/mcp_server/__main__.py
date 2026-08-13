"""Entry point: ``wiki-mcp`` (or ``python -m wiki_ingestion.mcp_server``)."""

from __future__ import annotations


def main() -> None:
    from .server import run_server

    run_server()


if __name__ == "__main__":
    main()
