"""Schema-level tests.

These run without a database: they compile the models with the PostgreSQL
dialect and assert on the DDL text. That covers the parts most likely to break
silently — the BM25 storage parameters and the audit columns.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from wiki_ingestion.db.base import Base, bm25_text_fields, bm25_with
from wiki_ingestion.db.enums import join_list, split_list, strongest_classification
from wiki_ingestion.db.models import WikiIndex, WikiPage, WikiRawFile

AUDIT_COLUMNS = {
    "remark",
    "create_datetime",
    "update_datetime",
    "create_user",
    "update_user",
    "is_deleted",
    "row_version",
}

BM25_TABLES = {"wiki_index": "index_id", "wiki_raw_file": "raw_file_id"}


def ddl(element) -> str:
    return str(element.compile(dialect=postgresql.dialect()))


def test_every_table_carries_the_audit_columns():
    for name, table in Base.metadata.tables.items():
        missing = AUDIT_COLUMNS - set(table.columns.keys())
        assert not missing, f"{name} is missing audit columns: {sorted(missing)}"


def test_every_table_has_a_single_varchar_primary_key():
    for name, table in Base.metadata.tables.items():
        pk = list(table.primary_key.columns)
        assert len(pk) == 1, f"{name} should have a single-column PK"
        assert pk[0].type.length == 50, f"{name} PK should be VARCHAR(50)"


def test_bm25_text_fields_is_quoted_and_valid_json():
    raw = bm25_text_fields("title", "description")
    # The quoting is load-bearing: SQLAlchemy renders postgresql_with verbatim,
    # and an unquoted '{' is a Postgres syntax error.
    assert raw.startswith("'") and raw.endswith("'")
    parsed = json.loads(raw[1:-1])
    # Each column gets a CJK field and an English-stemmed twin.
    assert parsed["title"]["tokenizer"]["type"] == "chinese_lindera"
    assert parsed["title_en"]["tokenizer"]["type"] == "default"
    assert parsed["title_en"]["column"] == "title"
    assert set(parsed) == {"title", "description", "title_en", "description_en"}


def test_bm25_with_quotes_the_key_field():
    payload = bm25_with("index_id", "title")
    assert payload["key_field"] == "'index_id'"


@pytest.mark.parametrize("table_name,key_field", BM25_TABLES.items())
def test_bm25_index_ddl_is_syntactically_quoted(table_name, key_field):
    table = Base.metadata.tables[table_name]
    index = next(
        i for i in table.indexes
        if i.dialect_options.get("postgresql", {}).get("using") == "bm25"
    )
    sql = ddl(CreateIndex(index))
    assert "USING bm25" in sql
    assert f"key_field = '{key_field}'" in sql
    # The JSON payload must be a quoted string literal, not a bare object.
    assert "text_fields = '{" in sql
    assert "text_fields = {" not in sql
    assert "chinese_lindera" in sql


def test_bm25_index_key_field_is_the_primary_key():
    """pg_search requires key_field to be a unique, non-null column."""
    for table_name, key_field in BM25_TABLES.items():
        table = Base.metadata.tables[table_name]
        assert [c.name for c in table.primary_key.columns] == [key_field]


def test_page_and_index_ddl_uses_expected_types():
    page_sql = ddl(CreateTable(WikiPage.__table__))
    assert "page_route VARCHAR(512) NOT NULL" in page_sql
    assert "TIMESTAMP(0) WITHOUT TIME ZONE" in page_sql

    index_sql = ddl(CreateTable(WikiIndex.__table__))
    assert "embedding VECTOR(4096)" in index_sql
    # keywords/aliases are delimited TEXT so they can sit in the BM25 index.
    assert "keywords TEXT" in index_sql

    raw_sql = ddl(CreateTable(WikiRawFile.__table__))
    assert "extracted_text TEXT" in raw_sql


def test_provenance_edge_is_unique_per_page_and_file():
    table = Base.metadata.tables["wiki_page_reference"]
    uniques = [
        tuple(sorted(c.name for c in con.columns))
        for con in table.constraints
        if con.__class__.__name__ == "UniqueConstraint"
    ]
    assert ("page_id", "raw_file_id") in uniques


def test_raw_file_dedupes_on_namespace_and_hash():
    table = Base.metadata.tables["wiki_raw_file"]
    uniques = [
        tuple(sorted(c.name for c in con.columns))
        for con in table.constraints
        if con.__class__.__name__ == "UniqueConstraint"
    ]
    assert ("content_hash", "namespace_id") in uniques


def test_list_columns_round_trip():
    assert join_list(["a", "b"]) == "a, b"
    assert join_list([]) is None
    assert split_list("a, b") == ["a", "b"]
    assert split_list(None) == []


def test_strongest_classification_wins():
    assert strongest_classification(["internal", "restricted", "public"]) == "restricted"
    assert strongest_classification([]) == "internal"


def test_bm25_query_builder_searches_both_tokenizer_variants():
    """A query term must hit the CJK field and its English-stemmed twin."""
    from wiki_ingestion.store.paradedb import ParadeDBStore

    query = ParadeDBStore.build_bm25_query(["chiller", "冰水機"])
    assert 'title:"chiller"' in query
    assert 'title_en:"chiller"' in query
    assert 'description:"冰水機"' in query
    assert " OR " in query


def test_bm25_query_builder_strips_query_syntax_characters():
    """Quotes and colons would otherwise break the pg_search query grammar."""
    from wiki_ingestion.store.paradedb import ParadeDBStore

    query = ParadeDBStore.build_bm25_query(['he said "OEE": 87%'])
    clauses = query.split(" OR ")

    # Every clause is exactly `field:"term"` — one colon, two quotes — so a
    # quote or colon smuggled in via the query cannot terminate the phrase early.
    for clause in clauses:
        field, _, term = clause.partition(":")
        assert term.startswith('"') and term.endswith('"')
        assert '"' not in term[1:-1]
        assert ":" not in term[1:-1]
        assert field.isidentifier()


def test_bm25_query_builder_handles_empty_input():
    from wiki_ingestion.store.paradedb import ParadeDBStore

    assert ParadeDBStore.build_bm25_query([]) == ""
    assert ParadeDBStore.build_bm25_query(["   "]) == ""
