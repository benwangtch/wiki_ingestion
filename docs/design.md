# Design

## 重點摘要 (TL;DR)

- **不建議套用現成的 LLM wiki 框架。** 這個場景的難點不在「LLM 寫 wiki」，而在
  **namespace 隔離 + 來源可追溯 + 權限控管**，那正是現成框架不做的部分。建議沿用
  nano_wiki 的架構（index → route → page），把檔案系統的 `index.md` 換成 ParadeDB 的
  `wiki_index` 表。詳見 [框架評估](#framework-survey)。
- **檔案放本地，DB 只存 route。** page / raw file 的內容都在
  `data/namespaces/<NS>/{raw,pages,archive}/` 底下，DB 存的是相對路徑（route）加上
  metadata。這樣 POC 不需要資料庫也能跑，之後接 ParadeDB 不用改介面。
- **15 張表**，每張都繼承 `CommonColumnModel`（`remark` / `create_datetime` /
  `update_datetime` / `create_user` / `update_user` + `is_deleted` / `row_version`），
  照你們 team 的 model 寫法（`Column(...)`、`VARCHAR(50)` PK、`__table_args__` 裡
  宣告 Index/UniqueConstraint）。你列的四張是核心，我另外補了 11 張，
  理由見 [缺什麼](#what-was-missing)。
- **PK 是 `VARCHAR(50)` 存 UUID 字串**，跟你們 `news_id` 的作法一致。附帶好處是
  pg_search 的 `key_field` 可以直接指向 PK，不需要額外的 surrogate integer。
- **BM25 index 用 `chinese_lindera` tokenizer**，並且每個欄位再開一組 `*_en`
  用 default tokenizer + English stemmer，中英混雜的 query 兩邊都能命中。
- **schema 由 Alembic 管**，model 是 single source of truth，沒有手寫 DDL 會漂移。
- **MCP tool 四個**：`list_wiki_namespaces` / `search_wiki` / `get_wiki_page` /
  `retrieve_wiki_context`。搜尋只回 index 一行描述，agent 自己挑，再去讀 page ——
  這是 token 成本差一個數量級的關鍵。

---

## 1. What this system is

Raw documents arrive per department. Each department is a **namespace**. Within a
namespace, an LLM turns those documents into wiki pages, and every page keeps a
pointer back to the documents that produced it. An agent later asks a question,
the retrieval layer picks pages out of an index, and whatever the agent builds
carries the provenance of the namespaces it drew on.

```
 raw/*.txt ──┐
             │  ingest: extract → merge → write
             ▼
   pages/*.md  (content on disk)
             │
             │  upsert: route + metadata only
             ▼
   ┌───────────────────────────────────────────┐
   │  wiki_page ── wiki_page_reference ── wiki_raw_file
   │      │                                     │
   │      └── wiki_index  ◄── retrieval ranks here
   └───────────────────────────────────────────┘
             │
             ▼
   MCP tools ──► agent ──► wiki_derived_artifact (+ sources)
```

Two design commitments run through everything:

1. **Content lives on disk; the database stores routes.** A route is a path
   relative to `WIKI_DATA_ROOT`. The DB never holds a page body, so the wiki
   stays greppable, diffable and git-friendly, and the POC runs with no database
   at all. Every route is resolved through `routes.resolve()`, which rejects
   anything escaping the data root.
2. **The index is a projection, not a source of truth.** `wiki_index` can always
   be rebuilt from `wiki_page` plus the files (`wiki reindex`). That makes it
   safe to change the ranking strategy, the description prompt, or the embedding
   model without risking the wiki itself.

---

## 2. Framework survey {#framework-survey}

You asked whether there is an existing framework to use. There are three
categories, and the honest answer is that none of them covers the middle of your
problem.

### Category A — "LLM writes a wiki" projects

| Project | What it does | Fit |
|---|---|---|
| **Stanford STORM / Co-STORM** | Researches a topic and writes a Wikipedia-style article, outline-first | Good *page-writing* technique. No namespaces, no incremental re-ingest, no provenance store. Worth borrowing the outline-then-write idea for long pages. |
| **DeepWiki / DeepWiki-Open** | Auto-generates a wiki from a **code repository** | Wrong input domain — it is built around code structure, not meeting minutes. |
| **nano_wiki (your own)** | index.md + pages/ + archive/, entity resolution, cascade updates, citations | **The closest fit, and it is already yours.** Its shape is right; what it lacks is a queryable index, permissions, and provenance as data rather than as markdown links. |

### Category B — RAG / knowledge-graph frameworks

| Project | What it does | Fit |
|---|---|---|
| **Microsoft GraphRAG** | Entity/community graph over a corpus, hierarchical summaries | Heavy indexing cost, and it produces a graph, not a maintainable wiki humans can read and edit. |
| **LlamaIndex** (`DocumentSummaryIndex`, `PropertyGraphIndex`) | Building blocks for exactly this pipeline | Useful as a library if you want its loaders. But you would still write the namespace/provenance/ACL layer yourself, which is most of the work here. |
| **R2R, Cognee, RAGFlow, Dify** | Batteries-included RAG services | They own the storage layer, which conflicts with "we use ParadeDB" and with keeping pages as files. |
| **PageIndex** | Reasoning-based retrieval: build a tree index, let the model navigate it | Same mental model you described — load index, pick page, read page. Good validation of the approach; small enough to reimplement in the retrieval layer, which is what this repo does. |

### Category C — Actual wiki platforms

**Outline**, **Wiki.js**, **BookStack**: real editing UI, revisions, ACLs,
collections (≈ namespaces), full-text search, decent APIs. If humans will edit
these pages, one of these is a serious option as the *front end* — you would keep
this ingestion pipeline and write pages into Outline via its API instead of to
disk. The catch is that the provenance and index tables would still live on your
side, and you would then have two sources of truth to reconcile.

**Enterprise search with permissions** — **Onyx** (ex-Danswer) is the one project
that takes document-level ACL sync seriously, which is the hard part of your
requirement. Worth reading its permission-sync model even if you do not adopt it.

### Recommendation

Do not adopt a framework for the core. The valuable, non-generic part of this
system is the schema — namespace isolation, provenance, ACL, index-as-a-table —
and that is exactly the part no framework provides. Keep the nano_wiki approach,
put the index in ParadeDB, and borrow selectively:

- **STORM's outline-first writing** if pages get long enough that single-shot
  generation degrades.
- **LlamaIndex loaders** if you need to ingest formats beyond txt/pdf/docx.
- **Outline** later, if humans need to edit.
- **ParadeDB's BM25** instead of a vector database as the primary retrieval
  mechanism. For a wiki of one-line descriptions full of part numbers, tool IDs
  and process node names (`Kiyo-18-04`, `N3E`, `EHS-26-0312`), lexical search
  beats embeddings and is far easier to debug. Vectors are a second-stage
  addition, and the schema already has the columns for them.

---

## 3. Storage model

```
data/
  namespaces/
    FabOps/
      raw/      Weekly_Meeting_2026-05-23_Fab18_Ops.txt   ← source, copied in
      pages/    Fab_18.md                                  ← current page body
      archive/  Fab_18__0001.md                            ← previous revisions
    YieldEng/
      ...
  _index/
    store.json    ← local backend only: the same tables, as JSON
```

Route conventions live in `routes.py` and nowhere else, so the layout can change
without touching the schema:

| Kind | Route |
|---|---|
| namespace | `namespaces/<CODE>` |
| raw file | `namespaces/<CODE>/raw/<file_name>` |
| page | `namespaces/<CODE>/pages/<page_route>.md` |
| revision | `namespaces/<CODE>/archive/<page_route>__<0000>.md` |

`page_route` is the slug (`Fab_18`); it is unique per namespace and is the name
an agent uses. `content_route` is where the bytes are. Keeping them separate is
what lets you reorganise storage — or move page bodies into object storage —
without invalidating anything an agent has cached.

---

## 4. The tables

Models: [`src/wiki_ingestion/db/models/`](../src/wiki_ingestion/db/models/).
Migrations: [`alembic/versions/`](../alembic/versions/). Column-by-column
reference: [`db_schema.md`](db_schema.md).

Every table inherits `CommonColumnModel`:

```
<table>_id VARCHAR(50) PK · remark · create_datetime · update_datetime
                          · create_user · update_user · is_deleted · row_version
```

`is_deleted` and `row_version` are additions to what you specified. Soft delete
matters because a raw file that disappears from the source system must not
cascade away the provenance of pages already built from it; `row_version` matters
because ingestion processes files concurrently and two of them will eventually
land on the same page.

### The four you asked for

| Table | Role |
|---|---|
| `wiki_index` | One row per retrievable page: route, namespace, page_id, description, keywords, aliases, content_route. This is what retrieval loads and ranks. |
| `wiki_page` | The page itself: route, title, kind, status, content_route, summary, revision counter, and the hierarchy hooks. |
| `wiki_raw_file` | One row per source file: route, sha256, doc_date, extracted text, classification, status. |
| `wiki_page_reference` | page ↔ raw_file provenance, with the citation number and the excerpt. |

### What I added, and why {#what-was-missing}

| Table | The problem it solves |
|---|---|
| `wiki_namespace` | You need a real row per namespace: an id to link against, a classification to inherit, a place for per-namespace prompt overrides. |
| `wiki_namespace_acl` | Permission control needs a subject, not just a classification string. Retrieval filters on this. |
| `wiki_page_revision` | nano_wiki keeps an `archive/` directory; without rows you cannot answer "what did this page say before that merge?" and cannot roll back a bad LLM merge. |
| `wiki_page_link` | The backlink graph. nano_wiki reconstructs it by rewriting markdown; as a table it is queryable, and dangling links stay visible instead of silently vanishing. |
| `wiki_page_alias` | Entity resolution produces aliases ("Shin-Etsu" → `Shin_Etsu`). Without storing them, the next ingest re-resolves from scratch and retrieval cannot match on them. |
| `wiki_page_chunk` | Page-level embeddings are too coarse for a 400-line page. Chunk rows are where vectors belong when you add them. |
| `wiki_ingest_job` / `_item` | Observability and replay: which run produced this, what failed, what to retry. Ingestion is expensive and non-deterministic; running it blind is not viable. |
| `wiki_derived_artifact` / `_source` | **Your explicit requirement.** A deck built from FabOps + YieldEng records one row per source; the artifact's classification is the strongest among them, and its readers are the intersection of those namespaces' readers. |
| `wiki_query_log` | Tells you which pages are never retrieved (dead weight) and which queries return nothing (gaps, or descriptions that do not match how people ask). Retrieval cannot be tuned without it. |

### Flexibility that is deliberately unused

Phase 1 is flat, as you specified. Three hooks make hierarchy a data change
rather than a migration:

- `wiki_namespace.parent_namespace_id` + `path` + `depth`
- `wiki_page.parent_page_id` + `path` + `depth`
- `wiki_page.redirect_page_id` + `status = 'redirected'` for page merges

Today `path == page_route` and `depth == 0`. When you want sub-pages, set the
parent and the materialised path; retrieval keeps working because it addresses
pages by `(namespace, page_route)`, which does not change.

### Conventions worth explaining

- **Primary keys are `VARCHAR(50)` holding a UUID string**, following the team
  convention. Beyond consistency it has a concrete payoff here: pg_search's
  `key_field` points straight at the primary key, so the BM25 indexes need no
  surrogate integer column.
- **Status/kind columns are `VARCHAR`, not PostgreSQL `ENUM`.** Adding a value to
  an ENUM needs a migration, and these sets grow (a new page kind, a new artifact
  type). The allowed values live in `db/enums.py`.
- **List-valued columns are delimited `TEXT`, not `TEXT[]`** — `keywords`,
  `aliases`, and the query-log columns. That is what lets them sit inside the
  BM25 index alongside the free-text columns, the same way `company_tags` and
  `keyword_tags` do in the team's `news` table.
- `wiki_raw_file.extracted_text` duplicates what is on disk. It is there so
  ParadeDB can BM25 the raw material — "which meeting mentioned the RF matching
  network?" — without opening every file. The file stays the source of truth.

### BM25 indexing and CJK

The BM25 indexes are declared on the models (`__table_args__`) and created by
Alembic, so they are versioned with everything else:

```python
Index(
    f"{__tablename__}_bm25_fulltext",
    "index_id", "title", "description", "keywords", "aliases",
    "page_route", "namespace_code",
    postgresql_using="bm25",
    postgresql_with=bm25_with(
        "index_id", "title", "description", "keywords", "aliases", "page_route"
    ),
)
```

`bm25_with()` generates two fields per column: the column's own name tokenized
with **`chinese_lindera`** (proper CJK segmentation), and a `<column>_en` twin
over the same column using the default tokenizer with an English stemmer. Search
queries both sets, so a mixed zh/en question matches whichever fits — this is
what makes "冰水機 chiller 更換" work against an English index, on the database
side rather than in application code.

> **One deviation from the sample this was modelled on.** SQLAlchemy renders
> `postgresql_with` values **verbatim** into the `WITH (...)` clause, and
> PostgreSQL's storage-parameter grammar only accepts an identifier, a number,
> or a quoted string — so an unquoted `text_fields = {"title": ...}` is a syntax
> error at the `{`. `bm25_with()` therefore emits the JSON already wrapped in
> single quotes, producing ParadeDB's documented form
> `text_fields='{...}'`. Worth checking whether the original model ever actually
> created its index through SQLAlchemy, or whether that index was applied by
> hand. `tests/test_db_schema.py` pins the quoting so it cannot regress.

---

## 5. Ingestion

```
register (sha256, dedupe)  →  extract candidate pages  →  per page:
    archive previous revision  →  merge  →  write file  →  upsert page
    →  add reference  →  parse links  →  refresh index row
```

Points that matter:

- **Idempotency** is by content hash, unique per `(namespace_id, content_hash)`.
  Re-running an ingest over the same directory is a no-op, so the pipeline is
  safe to schedule.
- **Archive before merge.** The previous body is written to `archive/` and
  recorded in `wiki_page_revision` *before* the LLM merge runs, because merges
  are the operation most likely to lose information.
- **Chronology.** `doc_date` is extracted from the filename first, then the
  document head. Documents arrive out of order and the merge prompt inserts new
  facts into the `## Timeline` section by date rather than appending.
- **Descriptions are regenerated on every merge.** A stale one-line description
  is the most common reason retrieval stops finding a page that has grown.
- **Failure is per-file.** One bad document records an error and the batch
  continues.

Ingestion runs without an LLM (`WIKI_LLM_PROVIDER=null`), splitting documents on
section headers. That path exists for tests and offline demos, not production —
its pages are document sections, not entities.

---

## 6. Retrieval and the MCP tool

The lookup an agent performs:

```
query ──► expand ──► search wiki_index ──► read the winning page files
          (synonyms,   (BM25 in ParadeDB,   (routes → disk)
           zh↔en,       weighted lexical
           abbrevs)     locally)
```

**Query expansion matters more than the ranking function here.** Index
descriptions are English; queries arrive in Chinese, in English, or mixed, and
often use an abbreviation where the index spells the term out. Expanding first —
translating, adding synonyms, expanding `OEE` ↔ `Overall Equipment Effectiveness`
— is cheap, explainable, and needs no embedding model.

**Search returns index rows, not page bodies.** Thirty one-line descriptions cost
a few hundred tokens; thirty pages cost tens of thousands. The agent scans, picks,
then fetches. This is the whole reason `wiki_index` is a separate, narrow table.

**A second-stage body scan** runs when the index comes back thin. The index
description is a summary, so a term that appears only deep in a page body is
invisible to it — scanning the bodies for those cases is what keeps "I know that
document mentions chillers" from returning nothing. Body hits are scored below
index hits so they never outrank a genuine match. At POC scale this reads local
files; on ParadeDB it should become a BM25 query over `wiki_page_chunk` or
`wiki_raw_file.extracted_text`.

### The tools

| Tool | Returns |
|---|---|
| `list_wiki_namespaces` | Namespaces this principal can read, with page counts |
| `search_wiki` | Ranked index rows: namespace, page_route, title, description, score |
| `get_wiki_page` | One page body, plus its source files and backlinks |
| `retrieve_wiki_context` | One-shot: expand → search → read top N pages, plus `other_candidates` and a `provenance` block |

`retrieve_wiki_context` is the one an agent should reach for by default. It
returns the runner-up index rows too, so going deeper does not require a second
search, and a `provenance` block naming the namespaces, pages and source files
behind the content — which is what the caller records in
`wiki_derived_artifact_source` for whatever it produces.

### Access control

Every tool takes a `principal`. `readable_namespaces()` resolves it against
`wiki_namespace_acl`; search is scoped to that list and `get_wiki_page` raises on
a namespace outside it. A namespace with **no** ACL rows is readable by everyone —
that keeps the POC usable, and adding the first row switches it to
deny-by-default. Before this reaches real data, the principal must come from the
transport (an authenticated header), not from a tool argument an agent can set.

### Migrating the MCP tool to your team repo

The server imports only `retrieval` and `config`. Two options:

**A. Copy the library.** Move `retrieval/`, `store/`, `routes.py`, `config.py`
and `db/` into the MCP repo and point `WIKI_DB_URL` at the shared ParadeDB. The
MCP repo then talks to the database directly. Simplest, but it couples the two
repos to one schema version.

**B. Put a service in front.** Keep this repo as a small HTTP service exposing
search/get/retrieve, and reduce the MCP tool to an HTTP client. Preferred once
more than one consumer exists: schema changes stay on this side, and the ACL
check has a single enforcement point.

Either way the tool signatures do not change, so agents built against the POC
keep working.

---

## 7. Known gaps

Honest list of what this POC does not do yet.

- **Embeddings are not populated.** Columns and HNSW indexes exist; nothing
  writes vectors. Anthropic serves no embeddings endpoint, so the model belongs
  on your LiteLLM gateway (bge-m3 or similar). Until then retrieval is lexical —
  which for this content is a reasonable place to stop, not a stopgap.
- **Entity resolution is not wired in.** `wiki_page_alias` exists, and nano_wiki's
  vector+LLM resolver is the right thing to port; today two spellings of the same
  entity produce two pages.
- **No cascade updates.** nano_wiki pushes context into linked pages when a page
  changes. Deliberately left out — it multiplies LLM cost and is easier to add
  once merge quality is trusted.
- **The principal is a tool argument**, not an authenticated identity. Fine for a
  POC, not for real ACLs.
- **Concurrency.** `row_version` is on every row but nothing checks it yet;
  parallel ingestion of two documents touching the same page can interleave.
- **The migration has not been run against a live ParadeDB.** It renders to valid
  PostgreSQL (`alembic upgrade head --sql`) and the BM25 clause matches
  ParadeDB's documented syntax, but this environment has no Docker daemon, so
  `chinese_lindera` acceptance is unverified. Run
  `docker compose up -d paradedb && uv run alembic upgrade head` once before
  trusting it.
