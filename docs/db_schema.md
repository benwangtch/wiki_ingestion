# Database schema reference

Models: [`src/wiki_ingestion/db/models/`](../src/wiki_ingestion/db/models/) ·
Migrations: [`alembic/versions/`](../alembic/versions/) ·
Base: [`db/base.py`](../src/wiki_ingestion/db/base.py)

The models are the source of truth; there is no hand-maintained DDL. To read the
schema as SQL: `uv run alembic upgrade head --sql`.

## Common columns (every table, via `CommonColumnModel`)

| Column | Type | Notes |
|---|---|---|
| `<table>_id` | `VARCHAR(50)` PK | UUID string, generated application-side. Doubles as the pg_search `key_field` on searchable tables. |
| `remark` | `TEXT` | Free-text note. |
| `create_datetime` | `TIMESTAMP(0) WITHOUT TIME ZONE` | Naive, second precision. |
| `update_datetime` | `TIMESTAMP(0) WITHOUT TIME ZONE` | `onupdate=datetime.now`. |
| `create_user` | `VARCHAR(128)` | Actor that inserted the row. |
| `update_user` | `VARCHAR(128)` | Actor that last changed it. |
| `is_deleted` | `BOOLEAN` | Soft delete — provenance must outlive the source file. |
| `row_version` | `INTEGER` | Bumped by `touch()`; optimistic-lock hook. |

Naming follows the team convention: indexes are `f"{__tablename__}_<suffix>"` and
unique constraints `f"{__tablename__}_<name>_unique"`, both declared in
`__table_args__`.

## BM25 indexes

`wiki_index` and `wiki_raw_file` carry a `<table>_bm25_fulltext` index built by
`bm25_with()` in `db/base.py`. Each indexed column produces two BM25 fields:

| Field | Tokenizer | Purpose |
|---|---|---|
| `<column>` | `chinese_lindera` + English stemmer | CJK segmentation |
| `<column>_en` | `default` + English stemmer | English stemming over the same column |

Both are searched, so a mixed zh/en query matches whichever fits. `key_field` is
the table's primary key.

> `bm25_with()` emits the `text_fields` JSON **already single-quoted**.
> SQLAlchemy renders `postgresql_with` values verbatim, and PostgreSQL's
> storage-parameter grammar rejects a bare `{`. See `tests/test_db_schema.py`.

## Entity relationships

```mermaid
erDiagram
    wiki_namespace   ||--o{ wiki_namespace_acl : "who can read"
    wiki_namespace   ||--o{ wiki_raw_file      : contains
    wiki_namespace   ||--o{ wiki_page          : contains
    wiki_namespace   ||--o{ wiki_index         : scopes
    wiki_namespace   ||--o{ wiki_ingest_job    : runs

    wiki_page        ||--|| wiki_index         : "projected into"
    wiki_page        ||--o{ wiki_page_revision : history
    wiki_page        ||--o{ wiki_page_alias    : "known as"
    wiki_page        ||--o{ wiki_page_chunk    : "embedded as"
    wiki_page        ||--o{ wiki_page_link     : "links to"
    wiki_page        ||--o{ wiki_page_reference : "built from"
    wiki_raw_file    ||--o{ wiki_page_reference : "feeds"

    wiki_ingest_job  ||--o{ wiki_ingest_job_item : "per file"
    wiki_raw_file    ||--o{ wiki_ingest_job_item : processed

    wiki_derived_artifact ||--o{ wiki_derived_artifact_source : "made from"
    wiki_namespace        ||--o{ wiki_derived_artifact_source : "contributed"
    wiki_page             ||--o{ wiki_derived_artifact_source : "contributed"
```

---

## wiki_namespace

One per department / data domain.

| Column | Type | Notes |
|---|---|---|
| `code` | `VARCHAR(64)` UNIQUE | Slug used in routes and by the MCP tools (`FabOps`). |
| `display_name` | `VARCHAR(256)` | |
| `department` | `VARCHAR(128)` | Owning org unit. |
| `description` | `TEXT` | |
| `parent_namespace_id` | `VARCHAR(50)` FK self | **Unused in phase 1** — the nesting hook. |
| `path` | `VARCHAR(512)` | Materialised path (`FabOps`, later `Fab/FabOps`). |
| `depth` | `INTEGER` | 0 while flat. |
| `storage_route` | `VARCHAR(512)` | `namespaces/<code>` |
| `classification` | `VARCHAR(32)` | `public` / `internal` / `confidential` / `restricted`. Inherited by derived artifacts. |
| `status` | `VARCHAR(32)` | `active` / `archived` |
| `settings` | `JSONB` | Per-namespace model + prompt overrides. |

## wiki_namespace_acl

| Column | Type | Notes |
|---|---|---|
| `namespace_id` | `VARCHAR(50)` FK | |
| `principal_type` | `VARCHAR(32)` | `user` / `group` / `role` / `service` |
| `principal_id` | `VARCHAR(256)` | `ben@corp`, `grp-fabops`, or `*` |
| `permission` | `VARCHAR(16)` | `read` / `write` / `admin` |

UNIQUE `(namespace_id, principal_type, principal_id, permission)`.
**A namespace with zero ACL rows is readable by everyone**; the first row makes
it deny-by-default.

## wiki_raw_file

| Column | Type | Notes |
|---|---|---|
| `namespace_id` | `VARCHAR(50)` FK | |
| `file_route` | `VARCHAR(1024)` UNIQUE | `namespaces/FabOps/raw/Weekly_2026-05-23.txt` |
| `file_name` | `VARCHAR(512)` | |
| `media_type` | `VARCHAR(128)` | |
| `size_bytes` | `BIGINT` | |
| `content_hash` | `VARCHAR(64)` | sha256. UNIQUE with `namespace_id` → idempotent re-ingest. |
| `extracted_text` | `TEXT` | Plain text copy, so raw material is BM25-searchable. |
| `doc_date` | `DATE` | Report/occurrence date; drives timeline ordering. |
| `source_system` / `source_uri` / `source_author` | `TEXT` | Where it came from. |
| `classification` | `VARCHAR(32)` | Can be stricter than the namespace's. |
| `status` | `VARCHAR(32)` | `registered` → `extracted` → `ingested` / `failed` / `skipped` |
| `error_message` | `TEXT` | |
| `meta` | `JSONB` | |

## wiki_page

| Column | Type | Notes |
|---|---|---|
| `namespace_id` | `VARCHAR(50)` FK | |
| `page_route` | `VARCHAR(512)` | Slug. UNIQUE with `namespace_id`. The name agents use. |
| `title` | `VARCHAR(512)` | Human title. |
| `page_kind` | `VARCHAR(32)` | `entity` / `concept` / `event` / `procedure` / `other` |
| `status` | `VARCHAR(32)` | `draft` / `published` / `archived` / `redirected` |
| `content_route` | `VARCHAR(1024)` UNIQUE | Where the markdown body is. |
| `content_hash` / `content_chars` | | |
| `summary` | `TEXT` | One-liner, mirrored into `wiki_index.description`. |
| `parent_page_id` | `VARCHAR(50)` FK self | **Unused in phase 1** — the sub-page hook. |
| `path` / `depth` | | `path == page_route`, `depth == 0` while flat. |
| `redirect_page_id` | `VARCHAR(50)` FK self | Target when two pages are merged. |
| `current_revision_no` | `INTEGER` | |
| `source_count` | `INTEGER` | Denormalised count of references. |
| `meta` | `JSONB` | |

## wiki_page_revision

| Column | Type | Notes |
|---|---|---|
| `page_id` | `VARCHAR(50)` FK | UNIQUE with `revision_no`. |
| `revision_no` | `INTEGER` | |
| `content_route` | `VARCHAR(1024)` | `namespaces/<NS>/archive/<route>__0003.md` |
| `content_hash` | `VARCHAR(64)` | |
| `change_summary` | `TEXT` | Usually "superseded by \<file\>". |
| `ingest_job_id` | `VARCHAR(50)` FK | Which run wrote it. |
| `produced_by` | `VARCHAR(256)` | Model id. |

## wiki_page_reference

The provenance edge. **This is the table the permission model rests on.**

| Column | Type | Notes |
|---|---|---|
| `page_id` | `VARCHAR(50)` FK | UNIQUE with `raw_file_id`. |
| `raw_file_id` | `VARCHAR(50)` FK | |
| `citation_no` | `INTEGER` | The `[1]` / `[2]` marker in the markdown. |
| `excerpt` | `TEXT` | The snippet that justified the claim. |
| `confidence` | `FLOAT` | |
| `first_revision_no` / `last_revision_no` | `INTEGER` | When this source entered/left the page. |

## wiki_page_link

| Column | Type | Notes |
|---|---|---|
| `source_page_id` | `VARCHAR(50)` FK | |
| `target_page_id` | `VARCHAR(50)` FK | NULL for a dangling link. |
| `target_route` | `VARCHAR(512)` | Kept so dangling links stay visible. |
| `link_kind` | `VARCHAR(32)` | `wikilink` / `redirect` / `parent` / `related` |

## wiki_page_alias

| Column | Type | Notes |
|---|---|---|
| `page_id` | `VARCHAR(50)` FK | |
| `alias` | `VARCHAR(512)` | `Shin-Etsu` |
| `alias_norm` | `VARCHAR(512)` | Lowercased, punctuation stripped. UNIQUE with `page_id`. |
| `source` | `VARCHAR(32)` | `llm` / `manual` / `merge` |

## wiki_index

**The index table.** One row per retrievable page; everything needed to rank a
candidate and then fetch it, without a join.

| Column | Type | Notes |
|---|---|---|
| `namespace_id` / `page_id` | `VARCHAR(50)` FK | `page_id` UNIQUE. |
| `namespace_code` | `VARCHAR(64)` | Denormalised — search filters on it. |
| `page_route` | `VARCHAR(512)` | UNIQUE with `namespace_id`. |
| `title` | `VARCHAR(512)` | |
| `description` | `TEXT` | The one sentence retrieval ranks on. |
| `section` | `VARCHAR(64)` | `Entities` / `Concepts` — mirrors nano_wiki's index.md sections. |
| `keywords` | `TEXT` | Comma-delimited. Synonyms, abbreviations, Chinese terms. |
| `aliases` | `TEXT` | Comma-delimited. |
| `content_route` | `VARCHAR(1024)` | So retrieval never joins to read the file. |
| `embedding` | `VECTOR(4096)` | NULL until an embedder is wired in. |
| `embedding_llm_model` | `VARCHAR(100)` | So you can re-embed selectively. |
| `source_count` / `backlink_count` / `quality_score` | | Ranking signals. |
| `page_updated_at` | `TIMESTAMP(0) WITHOUT TIME ZONE` | |
| `is_stale` | `BOOLEAN` | Description needs regenerating. |

## wiki_page_chunk

| Column | Type | Notes |
|---|---|---|
| `page_id` / `namespace_id` | `VARCHAR(50)` FK | |
| `chunk_no` | `INTEGER` | UNIQUE with `page_id`. |
| `heading` | `VARCHAR(512)` | `## Equipment Status` |
| `content` | `TEXT` | |
| `char_start` / `char_end` | `INTEGER` | Offsets into the page body. |
| `embedding` | `VECTOR(4096)` | |
| `embedding_llm_model` | `VARCHAR(100)` | |

## wiki_ingest_job / wiki_ingest_job_item

| Column | Type | Notes |
|---|---|---|
| `namespace_id` | `VARCHAR(50)` FK | |
| `job_type` | `VARCHAR(32)` | `ingest` / `reindex` / `resummarize` |
| `status` | `VARCHAR(32)` | `pending` / `running` / `succeeded` / `failed` / `cancelled` |
| `started_at` / `finished_at` | `TIMESTAMP(0)` | |
| `model` | `VARCHAR(128)` | |
| `stats` | `JSONB` | Counts, token usage. |

Items add `job_id`, `raw_file_id`, `pages_created`, `pages_updated`,
`error_message`.

## wiki_derived_artifact / wiki_derived_artifact_source

Provenance for anything produced *from* the wiki.

| Column | Type | Notes |
|---|---|---|
| `name` | `VARCHAR(512)` | |
| `artifact_type` | `VARCHAR(64)` | `report` / `slide` / `answer` / `dataset` / `model_input` |
| `artifact_route` | `VARCHAR(1024)` | Where the output landed. |
| `produced_by` | `VARCHAR(256)` | Model / pipeline / user. |
| `effective_classification` | `VARCHAR(32)` | Strongest classification among the sources. |

Source rows carry `artifact_id`, `namespace_id`, optional `page_id` /
`raw_file_id`, and `contribution` (`cited` / `context` / `training`).

The permission question — *"who may see this artifact?"* — is:

```sql
SELECT DISTINCT n.code, n.classification
FROM   wiki_derived_artifact_source s
JOIN   wiki_namespace n ON n.id = s.namespace_id
WHERE  s.artifact_id = $1;
```

Readers = the intersection of those namespaces' readers.
Classification = the strongest of theirs (`db/enums.py::strongest_classification`).

## wiki_query_log

| Column | Type | Notes |
|---|---|---|
| `principal_id` | `VARCHAR(256)` | |
| `query_text` | `TEXT` | |
| `expanded_terms` | `TEXT` | Comma-delimited. What the expander produced. |
| `namespaces` | `TEXT` | Comma-delimited. Scope actually searched after ACL filtering. |
| `hit_page_ids` | `TEXT` | Comma-delimited. |
| `latency_ms` | `INTEGER` | |
| `backend` | `VARCHAR(32)` | `local` / `paradedb` |

Two queries this exists for: pages that never appear in `hit_page_ids` (dead
weight in the index), and queries with an empty `hit_page_ids` (gaps in the wiki,
or descriptions that do not match how people ask).
