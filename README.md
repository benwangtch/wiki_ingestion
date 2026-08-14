# wiki_ingestion

Turn per-department raw documents into a namespace-scoped LLM wiki, with an
index table you can query, provenance you can audit, and an MCP tool agents can
search.

- **Files on disk, routes in the database.** Page bodies live under
  `data/namespaces/<NS>/pages/*.md`; the DB stores the route plus the metadata
  needed to find, rank and permission-check it.
- **ParadeDB for the index** (Postgres + pg_search BM25 + pgvector) — with a
  local JSON backend so the POC runs with no database at all.
- **Provenance is a table, not a convention.** Every page knows which raw files
  produced it; every derived artifact knows which namespaces produced it.

Design rationale, framework survey and the gap analysis: **[docs/design.md](docs/design.md)**
Column-by-column schema: **[docs/db_schema.md](docs/db_schema.md)**

---

## Quick start (no database, no API key)

```bash
uv sync --all-extras
cp .env.example .env          # then set WIKI_LLM_PROVIDER=null for an offline run

uv run wiki init FabOps --name "Fab Operations" --department "Fab Ops"
uv run wiki ingest FabOps samples/FabOps
uv run wiki ingest YieldEng samples/YieldEng --department "Yield Engineering"

uv run wiki index                      # what retrieval actually sees
uv run wiki search "why did OEE miss target"
uv run wiki retrieve "BEOL etch bottleneck" -p 2
```

Then look at what it built:

```
data/namespaces/FabOps/raw/      the source documents, copied in
data/namespaces/FabOps/pages/    the generated wiki
data/namespaces/FabOps/archive/  previous revisions of every merged page
data/_index/store.json           the tables, as JSON (one key per DB table)
```

> With `WIKI_LLM_PROVIDER=null` the extractor falls back to splitting documents
> on section headers. That is enough to demonstrate the index and retrieval, but
> the pages are document sections rather than entities — set a real provider to
> see what it actually produces.

## With a model

```bash
# Claude
WIKI_LLM_PROVIDER=anthropic
WIKI_LLM_MODEL=claude-opus-5
ANTHROPIC_API_KEY=sk-ant-...

# or an on-prem gateway (LiteLLM / vLLM / Ollama) for air-gapped networks
WIKI_LLM_PROVIDER=openai_compatible
WIKI_LLM_BASE_URL=http://localhost:4000/v1
WIKI_LLM_MODEL=your-local-model
```

## With ParadeDB

```bash
docker compose up -d paradedb
```

```bash
WIKI_STORE_BACKEND=paradedb
WIKI_DB_URL=postgresql+psycopg://postgres:postgres@localhost:5432/wiki
```

```bash
uv run alembic upgrade head       # or: uv run wiki migrate
```

Nothing else changes — same CLI, same MCP tools.

### Migrations

Alembic owns the schema; the SQLAlchemy models are the source of truth and
there is no hand-maintained DDL to drift from them.

```bash
uv run alembic upgrade head                        # apply
uv run alembic upgrade head --sql                  # review the SQL first
uv run alembic revision --autogenerate -m "..."    # after changing a model
uv run alembic downgrade -1                        # roll back one
```

`alembic/env.py` reads `WIKI_DB_URL`, so the app and the migrations can never
point at different databases. It also excludes reflected `*_bm25_fulltext`
indexes from autogenerate — pg_search indexes reflect back in a shape
SQLAlchemy does not model, and without the exclusion every autogenerate run
emits a spurious drop for them.

## Run the MCP server

```bash
uv run wiki serve                      # stdio
uv run wiki serve --transport http     # streamable-http on :8931/mcp
```

Register with Claude Code:

```bash
claude mcp add wiki -- uv --directory /path/to/wiki_ingestion run wiki-mcp
```

| Tool | What it does |
|---|---|
| `list_wiki_namespaces` | Namespaces this caller can read |
| `search_wiki` | Expand the query, rank the index, return candidates (no bodies) |
| `get_wiki_page` | Fetch one page by `(namespace, page_route)`, with its sources |
| `retrieve_wiki_context` | One-shot: expand → search → read top pages, with provenance |

`search_wiki` returns index rows on purpose. Thirty one-line descriptions cost a
few hundred tokens; thirty page bodies cost tens of thousands. The agent scans,
picks, then fetches.

## CLI

| Command | |
|---|---|
| `wiki init <NS>` | Create a namespace and its directories |
| `wiki ingest <NS> <path>` | Ingest a file or a directory |
| `wiki reindex <NS>` | Rebuild the index from the pages on disk |
| `wiki index` | Show the index table |
| `wiki search <query>` | Search as the MCP tool does |
| `wiki get <NS> <route>` | Print one page |
| `wiki retrieve <query>` | One-shot retrieval, as JSON |
| `wiki grant <NS> <principal>` | Grant namespace access |
| `wiki status` | Config + what is in the wiki |
| `wiki migrate` | Run Alembic migrations against ParadeDB |
| `wiki serve` | Run the MCP server |

## Layout

```
alembic/                migrations — the schema contract
src/wiki_ingestion/
  routes.py             route conventions + traversal-safe resolution
  db/                   SQLAlchemy models (CommonColumnModel = audit columns)
  store/                one interface, two backends (local JSON / ParadeDB)
  llm/                  provider abstraction + prompts
  ingestion/            load → extract → merge → write → index
  retrieval/            expand → search → fetch  (no MCP dependency)
  mcp_server/           the four tools
tests/                  end-to-end pipeline tests, no model required
```

## Tests

```bash
uv run pytest
```

They cover the invariants that hold regardless of which model writes the prose:
routes resolve to real files, re-ingest is idempotent, merges archive the prior
revision, provenance survives, and ACLs actually hide a namespace. The schema
tests compile the models against the PostgreSQL dialect and assert on the DDL,
so the BM25 storage parameters are checked without needing a database.
