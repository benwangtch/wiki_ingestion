-- ===========================================================================
-- ParadeDB search indexes.
--
-- Split out from 001 so a deployment without pg_search / pgvector can still
-- create the core schema and fall back to LIKE/trigram search.
--
-- pg_search BM25 syntax note: `key_field` must be a unique, non-null column.
-- We use the BIGINT `seq_id` rather than the UUID `id` because integer key
-- fields are supported on every pg_search version we care about.
-- ===========================================================================

-- --------------------------------------------------------------------------
-- 1. The index table: this is what `search_wiki` hits first.
-- --------------------------------------------------------------------------
DROP INDEX IF EXISTS idx_wiki_index_bm25;
CREATE INDEX idx_wiki_index_bm25 ON wiki_index
USING bm25 (seq_id, title, description, search_text, page_route, namespace_code)
WITH (key_field = 'seq_id');

-- Vector search over the index one-liners (cheap coarse routing).
-- Only useful once `embedding` is populated; harmless while it is NULL.
DROP INDEX IF EXISTS idx_wiki_index_embedding;
CREATE INDEX idx_wiki_index_embedding ON wiki_index
USING hnsw (embedding vector_cosine_ops);

-- --------------------------------------------------------------------------
-- 2. Chunk-level vectors: used when the agent needs the passage, not the page.
-- --------------------------------------------------------------------------
DROP INDEX IF EXISTS idx_wiki_page_chunk_embedding;
CREATE INDEX idx_wiki_page_chunk_embedding ON wiki_page_chunk
USING hnsw (embedding vector_cosine_ops);

-- --------------------------------------------------------------------------
-- 3. Raw files: "which meeting minutes mention the RF matching network?"
-- --------------------------------------------------------------------------
DROP INDEX IF EXISTS idx_wiki_raw_file_bm25;
CREATE INDEX idx_wiki_raw_file_bm25 ON wiki_raw_file
USING bm25 (seq_id, file_name, extracted_text)
WITH (key_field = 'seq_id');

-- --------------------------------------------------------------------------
-- Reference queries (kept here so the retrieval layer and a DBA agree on shape)
-- --------------------------------------------------------------------------
--
-- BM25 over the index, scoped to the namespaces a principal may read:
--
--   SELECT i.page_id, i.namespace_code, i.page_route, i.title, i.description,
--          i.content_route, paradedb.score(i.seq_id) AS score
--   FROM   wiki_index i
--   WHERE  i.search_text @@@ $1
--     AND  i.is_deleted = false
--     AND  i.namespace_code = ANY($2)
--   ORDER  BY score DESC
--   LIMIT  $3;
--
-- Hybrid (BM25 + cosine) with reciprocal-rank fusion, k = 60:
--
--   WITH bm25 AS (
--     SELECT seq_id, ROW_NUMBER() OVER (ORDER BY paradedb.score(seq_id) DESC) AS rnk
--     FROM wiki_index WHERE search_text @@@ $1 LIMIT 50),
--   vec AS (
--     SELECT seq_id, ROW_NUMBER() OVER (ORDER BY embedding <=> $2::vector) AS rnk
--     FROM wiki_index WHERE embedding IS NOT NULL LIMIT 50)
--   SELECT COALESCE(b.seq_id, v.seq_id) AS seq_id,
--          COALESCE(1.0/(60 + b.rnk), 0) + COALESCE(1.0/(60 + v.rnk), 0) AS rrf
--   FROM bm25 b FULL OUTER JOIN vec v USING (seq_id)
--   ORDER BY rrf DESC LIMIT $3;
--
-- Provenance / permission check for a derived artifact:
--
--   SELECT DISTINCT n.code, n.classification
--   FROM   wiki_derived_artifact_source s
--   JOIN   wiki_namespace n ON n.id = s.namespace_id
--   WHERE  s.artifact_id = $1;
