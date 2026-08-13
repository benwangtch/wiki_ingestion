# Database schema reference

DDL: [`sql/001_schema.sql`](../sql/001_schema.sql) ·
Search indexes: [`sql/002_search_indexes.sql`](../sql/002_search_indexes.sql) ·
ORM: [`src/wiki_ingestion/db/models/`](../src/wiki_ingestion/db/models/)

## Base columns (every table)

| Column | Type | Notes |
|---|---|---|
| `id` | `UUID` PK | `gen_random_uuid()`. Stable across environments; what everything links by. |
| `remark` | `TEXT` | Free-text note. |
| `create_datetime` | `TIMESTAMPTZ` | `now()` |
| `update_datetime` | `TIMESTAMPTZ` | Bumped by the `wiki_touch_row()` trigger. |
| `create_user` | `TEXT` | Actor that inserted the row. |
| `update_user` | `TEXT` | Actor that last changed it. |
| `is_deleted` | `BOOLEAN` | Soft delete — provenance must outlive the source file. |
| `row_version` | `INTEGER` | Incremented by the trigger; optimistic-lock hook. |

Searchable tables (`wiki_index`, `wiki_page`, `wiki_raw_file`) additionally carry
`seq_id BIGINT` — pg_search's `key_field` wants a monotonic integer.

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
| `code` | `TEXT` UNIQUE | Slug used in routes and by the MCP tools (`FabOps`). |
| `display_name` | `TEXT` | |
| `department` | `TEXT` | Owning org unit. |
| `description` | `TEXT` | |
| `parent_namespace_id` | `UUID` FK self | **Unused in phase 1** — the nesting hook. |
| `path` | `TEXT` | Materialised path (`FabOps`, later `Fab/FabOps`). |
| `depth` | `INTEGER` | 0 while flat. |
| `storage_route` | `TEXT` | `namespaces/<code>` |
| `classification` | `TEXT` | `public` / `internal` / `confidential` / `restricted`. Inherited by derived artifacts. |
| `status` | `TEXT` | `active` / `archived` |
| `settings` | `JSONB` | Per-namespace model + prompt overrides. |

## wiki_namespace_acl

| Column | Type | Notes |
|---|---|---|
| `namespace_id` | `UUID` FK | |
| `principal_type` | `TEXT` | `user` / `group` / `role` / `service` |
| `principal_id` | `TEXT` | `ben@corp`, `grp-fabops`, or `*` |
| `permission` | `wiki_acl_level` | `read` / `write` / `admin` |

UNIQUE `(namespace_id, principal_type, principal_id, permission)`.
**A namespace with zero ACL rows is readable by everyone**; the first row makes
it deny-by-default.

## wiki_raw_file

| Column | Type | Notes |
|---|---|---|
| `namespace_id` | `UUID` FK | |
| `file_route` | `TEXT` UNIQUE | `namespaces/FabOps/raw/Weekly_2026-05-23.txt` |
| `file_name` | `TEXT` | |
| `media_type` | `TEXT` | |
| `size_bytes` | `BIGINT` | |
| `content_hash` | `TEXT` | sha256. UNIQUE with `namespace_id` → idempotent re-ingest. |
| `extracted_text` | `TEXT` | Plain text copy, so raw material is BM25-searchable. |
| `doc_date` | `DATE` | Report/occurrence date; drives timeline ordering. |
| `source_system` / `source_uri` / `source_author` | `TEXT` | Where it came from. |
| `classification` | `TEXT` | Can be stricter than the namespace's. |
| `status` | `wiki_file_status` | `registered` → `extracted` → `ingested` / `failed` / `skipped` |
| `error_message` | `TEXT` | |
| `meta` | `JSONB` | |

## wiki_page

| Column | Type | Notes |
|---|---|---|
| `namespace_id` | `UUID` FK | |
| `page_route` | `TEXT` | Slug. UNIQUE with `namespace_id`. The name agents use. |
| `title` | `TEXT` | Human title. |
| `page_kind` | `wiki_page_kind` | `entity` / `concept` / `event` / `procedure` / `other` |
| `status` | `wiki_page_status` | `draft` / `published` / `archived` / `redirected` |
| `content_route` | `TEXT` UNIQUE | Where the markdown body is. |
| `content_hash` / `content_chars` | | |
| `summary` | `TEXT` | One-liner, mirrored into `wiki_index.description`. |
| `parent_page_id` | `UUID` FK self | **Unused in phase 1** — the sub-page hook. |
| `path` / `depth` | | `path == page_route`, `depth == 0` while flat. |
| `redirect_page_id` | `UUID` FK self | Target when two pages are merged. |
| `current_revision_no` | `INTEGER` | |
| `source_count` | `INTEGER` | Denormalised count of references. |
| `meta` | `JSONB` | |

## wiki_page_revision

| Column | Type | Notes |
|---|---|---|
| `page_id` | `UUID` FK | UNIQUE with `revision_no`. |
| `revision_no` | `INTEGER` | |
| `content_route` | `TEXT` | `namespaces/<NS>/archive/<route>__0003.md` |
| `content_hash` | `TEXT` | |
| `change_summary` | `TEXT` | Usually "superseded by \<file\>". |
| `ingest_job_id` | `UUID` FK | Which run wrote it. |
| `produced_by` | `TEXT` | Model id. |

## wiki_page_reference

The provenance edge. **This is the table the permission model rests on.**

| Column | Type | Notes |
|---|---|---|
| `page_id` | `UUID` FK | UNIQUE with `raw_file_id`. |
| `raw_file_id` | `UUID` FK | |
| `citation_no` | `INTEGER` | The `[1]` / `[2]` marker in the markdown. |
| `excerpt` | `TEXT` | The snippet that justified the claim. |
| `confidence` | `REAL` | |
| `first_revision_no` / `last_revision_no` | `INTEGER` | When this source entered/left the page. |

## wiki_page_link

| Column | Type | Notes |
|---|---|---|
| `source_page_id` | `UUID` FK | |
| `target_page_id` | `UUID` FK | NULL for a dangling link. |
| `target_route` | `TEXT` | Kept so dangling links stay visible. |
| `link_kind` | `wiki_link_kind` | `wikilink` / `redirect` / `parent` / `related` |

## wiki_page_alias

| Column | Type | Notes |
|---|---|---|
| `page_id` | `UUID` FK | |
| `alias` | `TEXT` | `Shin-Etsu` |
| `alias_norm` | `TEXT` | Lowercased, punctuation stripped. UNIQUE with `page_id`. |
| `source` | `TEXT` | `llm` / `manual` / `merge` |

## wiki_index

**The index table.** One row per retrievable page; everything needed to rank a
candidate and then fetch it, without a join.

| Column | Type | Notes |
|---|---|---|
| `namespace_id` / `page_id` | `UUID` FK | `page_id` UNIQUE. |
| `namespace_code` | `TEXT` | Denormalised — search filters on it. |
| `page_route` | `TEXT` | UNIQUE with `namespace_id`. |
| `title` | `TEXT` | |
| `description` | `TEXT` | The one sentence retrieval ranks on. |
| `section` | `TEXT` | `Entities` / `Concepts` — mirrors nano_wiki's index.md sections. |
| `keywords` | `TEXT[]` | Synonyms, abbreviations, Chinese terms. |
| `aliases` | `TEXT[]` | |
| `content_route` | `TEXT` | So retrieval never joins to read the file. |
| `search_text` | `TEXT` | title + description + keywords + aliases. The BM25 field. |
| `embedding` | `vector(1024)` | NULL until an embedder is wired in. |
| `embedding_model` | `TEXT` | So you can re-embed selectively. |
| `source_count` / `backlink_count` / `quality_score` | | Ranking signals. |
| `page_updated_at` | `TIMESTAMPTZ` | |
| `is_stale` | `BOOLEAN` | Description needs regenerating. |

## wiki_page_chunk

| Column | Type | Notes |
|---|---|---|
| `page_id` / `namespace_id` | `UUID` FK | |
| `chunk_no` | `INTEGER` | UNIQUE with `page_id`. |
| `heading` | `TEXT` | `## Equipment Status` |
| `content` | `TEXT` | |
| `char_start` / `char_end` | `INTEGER` | Offsets into the page body. |
| `embedding` | `vector(1024)` | |
| `embedding_model` | `TEXT` | |

## wiki_ingest_job / wiki_ingest_job_item

| Column | Type | Notes |
|---|---|---|
| `namespace_id` | `UUID` FK | |
| `job_type` | `TEXT` | `ingest` / `reindex` / `resummarize` |
| `status` | `wiki_job_status` | `pending` / `running` / `succeeded` / `failed` / `cancelled` |
| `started_at` / `finished_at` | `TIMESTAMPTZ` | |
| `model` | `TEXT` | |
| `stats` | `JSONB` | Counts, token usage. |

Items add `job_id`, `raw_file_id`, `pages_created`, `pages_updated`,
`error_message`.

## wiki_derived_artifact / wiki_derived_artifact_source

Provenance for anything produced *from* the wiki.

| Column | Type | Notes |
|---|---|---|
| `name` | `TEXT` | |
| `artifact_type` | `TEXT` | `report` / `slide` / `answer` / `dataset` / `model_input` |
| `artifact_route` | `TEXT` | Where the output landed. |
| `produced_by` | `TEXT` | Model / pipeline / user. |
| `effective_classification` | `TEXT` | Strongest classification among the sources. |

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
| `principal_id` | `TEXT` | |
| `query_text` | `TEXT` | |
| `expanded_terms` | `TEXT[]` | What the expander produced. |
| `namespaces` | `TEXT[]` | Scope actually searched after ACL filtering. |
| `hit_page_ids` | `UUID[]` | |
| `latency_ms` | `INTEGER` | |
| `backend` | `TEXT` | `local` / `paradedb` |

Two queries this exists for: pages that never appear in `hit_page_ids` (dead
weight in the index), and queries with an empty `hit_page_ids` (gaps in the wiki,
or descriptions that do not match how people ask).
