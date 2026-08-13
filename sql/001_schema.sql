-- ===========================================================================
-- wiki_ingestion — core schema (ParadeDB / PostgreSQL)
--
-- Conventions
--   * Every table inherits the same audit columns (see wiki_base_columns below):
--       id, remark, create_datetime, update_datetime, create_user, update_user,
--       is_deleted, row_version
--   * `id` is a UUID so that ids are stable across environments (dev / stage /
--     prod dumps) and so a derived artifact can point at a namespace, a page or
--     a raw file without ever colliding.
--   * Tables that are searched with pg_search also carry `seq_id BIGINT` --
--     pg_search's `key_field` is happiest with a monotonic integer key.
--   * POC storage model: the *content* lives on disk. The DB stores the
--     **route** (a path relative to WIKI_DATA_ROOT) plus everything you need to
--     find, rank and permission-check that file.
-- ===========================================================================

CREATE EXTENSION IF NOT EXISTS pgcrypto;   -- gen_random_uuid()
CREATE EXTENSION IF NOT EXISTS vector;     -- pgvector, optional embeddings
CREATE EXTENSION IF NOT EXISTS pg_search;  -- ParadeDB BM25

-- ---------------------------------------------------------------------------
-- Shared audit trigger
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION wiki_touch_row() RETURNS trigger AS $$
BEGIN
    NEW.update_datetime := now();
    NEW.row_version := COALESCE(OLD.row_version, 0) + 1;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ---------------------------------------------------------------------------
-- Enums
-- ---------------------------------------------------------------------------
-- One block per type. Sharing a block would mean that if the first type already
-- exists, the duplicate_object handler swallows the error and the *rest* are
-- never created — which only shows up on a re-run against a partly built DB.
DO $$ BEGIN
    CREATE TYPE wiki_page_kind AS ENUM ('entity', 'concept', 'event', 'procedure', 'other');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE wiki_page_status AS ENUM ('draft', 'published', 'archived', 'redirected');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE wiki_file_status AS ENUM ('registered', 'extracted', 'ingested', 'failed', 'skipped');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE wiki_job_status AS ENUM ('pending', 'running', 'succeeded', 'failed', 'cancelled');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE wiki_acl_level AS ENUM ('read', 'write', 'admin');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE wiki_link_kind AS ENUM ('wikilink', 'redirect', 'parent', 'related');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- ===========================================================================
-- 1. wiki_namespace — one per department / data domain
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_namespace (
    id                  UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    code                TEXT        NOT NULL,          -- URL-safe slug, e.g. 'FabOps'
    display_name        TEXT        NOT NULL,
    department          TEXT,                          -- owning org unit
    description         TEXT,
    -- Hierarchy is NOT used in phase 1, but the column exists so that nesting a
    -- namespace later is a data change, not a migration + backfill.
    parent_namespace_id UUID        REFERENCES wiki_namespace(id),
    path                TEXT        NOT NULL,          -- materialised path, e.g. 'FabOps' or 'Fab/FabOps'
    depth               INTEGER     NOT NULL DEFAULT 0,
    -- Route of this namespace's directory, relative to WIKI_DATA_ROOT.
    storage_route       TEXT        NOT NULL,          -- 'namespaces/FabOps'
    classification      TEXT        NOT NULL DEFAULT 'internal',  -- public|internal|confidential|restricted
    status              TEXT        NOT NULL DEFAULT 'active',
    settings            JSONB       NOT NULL DEFAULT '{}'::jsonb, -- per-namespace model/prompt overrides

    remark              TEXT,
    create_datetime     TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime     TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user         TEXT        NOT NULL DEFAULT 'system',
    update_user         TEXT        NOT NULL DEFAULT 'system',
    is_deleted          BOOLEAN     NOT NULL DEFAULT false,
    row_version         INTEGER     NOT NULL DEFAULT 1,

    CONSTRAINT uq_wiki_namespace_code UNIQUE (code)
);

-- ===========================================================================
-- 2. wiki_namespace_acl — who may read/write a namespace
--    This is what makes "which namespaces produced this artifact?" actionable.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_namespace_acl (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    namespace_id    UUID        NOT NULL REFERENCES wiki_namespace(id) ON DELETE CASCADE,
    principal_type  TEXT        NOT NULL,          -- user|group|role|service
    principal_id    TEXT        NOT NULL,          -- 'ben@corp', 'grp-fabops', 'agent'
    permission      wiki_acl_level NOT NULL DEFAULT 'read',

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1,

    CONSTRAINT uq_wiki_ns_acl UNIQUE (namespace_id, principal_type, principal_id, permission)
);

-- ===========================================================================
-- 3. wiki_raw_file — one row per source file (.txt/.pdf/.docx/...)
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_raw_file (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    seq_id          BIGINT      GENERATED BY DEFAULT AS IDENTITY,
    namespace_id    UUID        NOT NULL REFERENCES wiki_namespace(id) ON DELETE CASCADE,

    file_route      TEXT        NOT NULL,          -- 'namespaces/FabOps/raw/Weekly_2026-05-23.txt'
    file_name       TEXT        NOT NULL,
    media_type      TEXT        NOT NULL DEFAULT 'text/plain',
    size_bytes      BIGINT,
    content_hash    TEXT        NOT NULL,          -- sha256 of the bytes -> idempotent re-ingest
    -- Extracted plain text is kept in the DB so raw material is BM25-searchable
    -- without opening every file. The file on disk stays the source of truth.
    extracted_text  TEXT,
    doc_date        DATE,                          -- report/occurrence date, for chronology
    source_system   TEXT,                          -- 'sharepoint', 'email', 'manual-upload'
    source_uri      TEXT,                          -- where it came from originally
    source_author   TEXT,
    classification  TEXT        NOT NULL DEFAULT 'internal',
    status          wiki_file_status NOT NULL DEFAULT 'registered',
    error_message   TEXT,
    meta            JSONB       NOT NULL DEFAULT '{}'::jsonb,

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1,

    -- Same bytes twice in one namespace = same file. Re-ingest is a no-op.
    CONSTRAINT uq_wiki_raw_file_hash  UNIQUE (namespace_id, content_hash),
    CONSTRAINT uq_wiki_raw_file_route UNIQUE (file_route),
    CONSTRAINT uq_wiki_raw_file_seq   UNIQUE (seq_id)
);
CREATE INDEX IF NOT EXISTS ix_wiki_raw_file_ns   ON wiki_raw_file (namespace_id);
CREATE INDEX IF NOT EXISTS ix_wiki_raw_file_date ON wiki_raw_file (namespace_id, doc_date DESC);

-- ===========================================================================
-- 4. wiki_page — one row per wiki page. Body lives on disk at content_route.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_page (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    seq_id          BIGINT      GENERATED BY DEFAULT AS IDENTITY,
    namespace_id    UUID        NOT NULL REFERENCES wiki_namespace(id) ON DELETE CASCADE,

    page_route      TEXT        NOT NULL,          -- 'Fab_18'  (slug, unique per namespace)
    title           TEXT        NOT NULL,          -- 'Fab 18'
    page_kind       wiki_page_kind   NOT NULL DEFAULT 'entity',
    status          wiki_page_status NOT NULL DEFAULT 'published',

    -- Where the markdown body actually is, relative to WIKI_DATA_ROOT.
    content_route   TEXT        NOT NULL,          -- 'namespaces/FabOps/pages/Fab_18.md'
    content_hash    TEXT,
    content_chars   INTEGER,
    summary         TEXT,                          -- one-liner, mirrored into wiki_index

    -- Phase 1 is flat. These three columns are the flexibility hook: set
    -- parent_page_id and the materialised path and you have a tree, with no
    -- schema change and no reindex of the retrieval layer.
    parent_page_id  UUID        REFERENCES wiki_page(id),
    path            TEXT        NOT NULL,          -- 'Fab_18' or 'Fab_18/BEOL_Etch'
    depth           INTEGER     NOT NULL DEFAULT 0,

    -- Where this page redirects to when status = 'redirected' (page merges).
    redirect_page_id UUID       REFERENCES wiki_page(id),
    current_revision_no INTEGER NOT NULL DEFAULT 1,
    source_count    INTEGER     NOT NULL DEFAULT 0,
    meta            JSONB       NOT NULL DEFAULT '{}'::jsonb,

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1,

    CONSTRAINT uq_wiki_page_route   UNIQUE (namespace_id, page_route),
    CONSTRAINT uq_wiki_page_content UNIQUE (content_route),
    CONSTRAINT uq_wiki_page_seq     UNIQUE (seq_id)
);
CREATE INDEX IF NOT EXISTS ix_wiki_page_ns     ON wiki_page (namespace_id, status);
CREATE INDEX IF NOT EXISTS ix_wiki_page_parent ON wiki_page (parent_page_id);

-- ===========================================================================
-- 5. wiki_page_revision — history. Replaces nano_wiki's archive/ directory.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_page_revision (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    page_id         UUID        NOT NULL REFERENCES wiki_page(id) ON DELETE CASCADE,
    revision_no     INTEGER     NOT NULL,
    content_route   TEXT        NOT NULL,          -- 'namespaces/FabOps/archive/Fab_18__0003.md'
    content_hash    TEXT        NOT NULL,
    change_summary  TEXT,
    ingest_job_id   UUID,                          -- FK added after wiki_ingest_job
    produced_by     TEXT,                          -- model id that wrote this revision

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1,

    CONSTRAINT uq_wiki_page_revision UNIQUE (page_id, revision_no)
);

-- ===========================================================================
-- 6. wiki_page_reference — WHICH RAW FILES PRODUCED THIS PAGE
--    This is the provenance edge the whole permission story hangs off.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_page_reference (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    page_id         UUID        NOT NULL REFERENCES wiki_page(id) ON DELETE CASCADE,
    raw_file_id     UUID        NOT NULL REFERENCES wiki_raw_file(id) ON DELETE CASCADE,
    -- The [1], [2] markers inside the markdown map back to a raw file here.
    citation_no     INTEGER,
    excerpt         TEXT,                          -- the snippet that justified the claim
    confidence      REAL,
    first_revision_no INTEGER,
    last_revision_no  INTEGER,

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1,

    CONSTRAINT uq_wiki_page_reference UNIQUE (page_id, raw_file_id)
);
CREATE INDEX IF NOT EXISTS ix_wiki_page_reference_file ON wiki_page_reference (raw_file_id);

-- ===========================================================================
-- 7. wiki_page_link — page -> page edges (backlink graph)
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_page_link (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    source_page_id  UUID        NOT NULL REFERENCES wiki_page(id) ON DELETE CASCADE,
    target_page_id  UUID        REFERENCES wiki_page(id) ON DELETE CASCADE,  -- NULL = dangling
    target_route    TEXT        NOT NULL,          -- kept so dangling links survive
    link_kind       wiki_link_kind NOT NULL DEFAULT 'wikilink',

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1,

    CONSTRAINT uq_wiki_page_link UNIQUE (source_page_id, target_route, link_kind)
);
CREATE INDEX IF NOT EXISTS ix_wiki_page_link_target ON wiki_page_link (target_page_id);

-- ===========================================================================
-- 8. wiki_page_alias — entity resolution output ("Shin-Etsu" -> "Shin_Etsu")
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_page_alias (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    page_id         UUID        NOT NULL REFERENCES wiki_page(id) ON DELETE CASCADE,
    alias           TEXT        NOT NULL,
    alias_norm      TEXT        NOT NULL,          -- lowercased, punctuation stripped
    source          TEXT        NOT NULL DEFAULT 'llm',  -- llm|manual|merge

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1,

    CONSTRAINT uq_wiki_page_alias UNIQUE (page_id, alias_norm)
);
CREATE INDEX IF NOT EXISTS ix_wiki_page_alias_norm ON wiki_page_alias (alias_norm);

-- ===========================================================================
-- 9. wiki_index — THE INDEX TABLE
--    One row per retrievable page. This is what the MCP tool loads and greps
--    before it ever opens a page file. Deliberately narrow so the whole index
--    of a namespace fits in one query / one LLM context.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_index (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    seq_id          BIGINT      GENERATED BY DEFAULT AS IDENTITY,
    namespace_id    UUID        NOT NULL REFERENCES wiki_namespace(id) ON DELETE CASCADE,
    page_id         UUID        NOT NULL REFERENCES wiki_page(id) ON DELETE CASCADE,

    -- Denormalised from wiki_namespace / wiki_page so a search is one table scan.
    namespace_code  TEXT        NOT NULL,
    page_route      TEXT        NOT NULL,
    title           TEXT        NOT NULL,
    description     TEXT        NOT NULL,          -- the one-liner an agent ranks on
    section         TEXT        NOT NULL DEFAULT 'Entities',  -- Entities|Concepts|...
    keywords        TEXT[]      NOT NULL DEFAULT '{}',
    aliases         TEXT[]      NOT NULL DEFAULT '{}',
    content_route   TEXT        NOT NULL,          -- so retrieval never joins to read the file

    -- Concatenation of title + description + keywords + aliases; the BM25 field.
    search_text     TEXT        NOT NULL,
    embedding       vector(1024),                  -- optional; NULL until embedded
    embedding_model TEXT,                          -- so you can re-embed selectively

    source_count    INTEGER     NOT NULL DEFAULT 0,
    backlink_count  INTEGER     NOT NULL DEFAULT 0,
    quality_score   REAL        NOT NULL DEFAULT 0,
    page_updated_at TIMESTAMPTZ,
    is_stale        BOOLEAN     NOT NULL DEFAULT false,  -- description needs regenerating

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1,

    CONSTRAINT uq_wiki_index_page  UNIQUE (page_id),
    CONSTRAINT uq_wiki_index_route UNIQUE (namespace_id, page_route),
    CONSTRAINT uq_wiki_index_seq   UNIQUE (seq_id)
);
CREATE INDEX IF NOT EXISTS ix_wiki_index_ns ON wiki_index (namespace_code) WHERE is_deleted = false;

-- ===========================================================================
-- 10. wiki_page_chunk — chunk-level embeddings (page-level vectors are too
--     coarse for a 400-line page). Optional; only used by vector/hybrid search.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_page_chunk (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    page_id         UUID        NOT NULL REFERENCES wiki_page(id) ON DELETE CASCADE,
    namespace_id    UUID        NOT NULL REFERENCES wiki_namespace(id) ON DELETE CASCADE,
    chunk_no        INTEGER     NOT NULL,
    heading         TEXT,                          -- '## Equipment Status'
    content         TEXT        NOT NULL,
    char_start      INTEGER,
    char_end        INTEGER,
    embedding       vector(1024),
    embedding_model TEXT,

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1,

    CONSTRAINT uq_wiki_page_chunk UNIQUE (page_id, chunk_no)
);

-- ===========================================================================
-- 11. wiki_ingest_job / wiki_ingest_job_item — observability + replay
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_ingest_job (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    namespace_id    UUID        NOT NULL REFERENCES wiki_namespace(id) ON DELETE CASCADE,
    job_type        TEXT        NOT NULL DEFAULT 'ingest',  -- ingest|reindex|resummarize
    status          wiki_job_status NOT NULL DEFAULT 'pending',
    started_at      TIMESTAMPTZ,
    finished_at     TIMESTAMPTZ,
    model           TEXT,
    stats           JSONB       NOT NULL DEFAULT '{}'::jsonb,
    error_message   TEXT,

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS wiki_ingest_job_item (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id          UUID        NOT NULL REFERENCES wiki_ingest_job(id) ON DELETE CASCADE,
    raw_file_id     UUID        REFERENCES wiki_raw_file(id) ON DELETE SET NULL,
    status          wiki_job_status NOT NULL DEFAULT 'pending',
    pages_created   INTEGER     NOT NULL DEFAULT 0,
    pages_updated   INTEGER     NOT NULL DEFAULT 0,
    error_message   TEXT,

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1
);

ALTER TABLE wiki_page_revision
    DROP CONSTRAINT IF EXISTS fk_wiki_page_revision_job;
ALTER TABLE wiki_page_revision
    ADD CONSTRAINT fk_wiki_page_revision_job
    FOREIGN KEY (ingest_job_id) REFERENCES wiki_ingest_job(id) ON DELETE SET NULL;

-- ===========================================================================
-- 12. wiki_derived_artifact (+ _source) — "this deck was built from FabOps and
--     YieldEng pages" -> its ACL is the union of those namespaces'.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_derived_artifact (
    id                UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    name              TEXT        NOT NULL,
    artifact_type     TEXT        NOT NULL,        -- report|slide|answer|dataset|model_input
    artifact_route    TEXT,                        -- where the output file landed
    produced_by       TEXT,                        -- model / pipeline / user
    -- Cached union of the source namespaces' classification; recompute on write.
    effective_classification TEXT NOT NULL DEFAULT 'internal',
    meta              JSONB       NOT NULL DEFAULT '{}'::jsonb,

    remark            TEXT,
    create_datetime   TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime   TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user       TEXT        NOT NULL DEFAULT 'system',
    update_user       TEXT        NOT NULL DEFAULT 'system',
    is_deleted        BOOLEAN     NOT NULL DEFAULT false,
    row_version       INTEGER     NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS wiki_derived_artifact_source (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    artifact_id     UUID        NOT NULL REFERENCES wiki_derived_artifact(id) ON DELETE CASCADE,
    namespace_id    UUID        NOT NULL REFERENCES wiki_namespace(id),
    page_id         UUID        REFERENCES wiki_page(id) ON DELETE SET NULL,
    raw_file_id     UUID        REFERENCES wiki_raw_file(id) ON DELETE SET NULL,
    contribution    TEXT,                          -- 'cited', 'context', 'training'

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_wiki_artifact_source_ns ON wiki_derived_artifact_source (namespace_id);

-- ===========================================================================
-- 13. wiki_query_log — retrieval telemetry; tells you which pages are dead
--     weight and which queries the index cannot answer.
-- ===========================================================================
CREATE TABLE IF NOT EXISTS wiki_query_log (
    id              UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
    principal_id    TEXT,
    query_text      TEXT        NOT NULL,
    expanded_terms  TEXT[]      NOT NULL DEFAULT '{}',
    namespaces      TEXT[]      NOT NULL DEFAULT '{}',
    hit_page_ids    UUID[]      NOT NULL DEFAULT '{}',
    latency_ms      INTEGER,
    backend         TEXT,

    remark          TEXT,
    create_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    update_datetime TIMESTAMPTZ NOT NULL DEFAULT now(),
    create_user     TEXT        NOT NULL DEFAULT 'system',
    update_user     TEXT        NOT NULL DEFAULT 'system',
    is_deleted      BOOLEAN     NOT NULL DEFAULT false,
    row_version     INTEGER     NOT NULL DEFAULT 1
);

-- ---------------------------------------------------------------------------
-- Audit triggers on every table
-- ---------------------------------------------------------------------------
DO $$
DECLARE t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'wiki_namespace','wiki_namespace_acl','wiki_raw_file','wiki_page',
        'wiki_page_revision','wiki_page_reference','wiki_page_link',
        'wiki_page_alias','wiki_index','wiki_page_chunk','wiki_ingest_job',
        'wiki_ingest_job_item','wiki_derived_artifact',
        'wiki_derived_artifact_source','wiki_query_log'
    ] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_touch_%1$s ON %1$s', t);
        EXECUTE format(
            'CREATE TRIGGER trg_touch_%1$s BEFORE UPDATE ON %1$s
             FOR EACH ROW EXECUTE FUNCTION wiki_touch_row()', t);
    END LOOP;
END $$;
