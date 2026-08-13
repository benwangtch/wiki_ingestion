"""End-to-end pipeline test against the local store, with no LLM.

Covers the invariants that matter regardless of which model writes the prose:
routes point at real files, re-ingesting is idempotent, merging archives the
previous revision, and provenance survives.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from wiki_ingestion.config import Settings
from wiki_ingestion.ingestion import Ingestor, reindex
from wiki_ingestion.llm import NullLLM
from wiki_ingestion.retrieval import RetrievalService
from wiki_ingestion.store import LocalStore

DOC_V1 = """\
Weekly Ops Meeting 2026-05-16

1. PRODUCTION SUMMARY
   - N3E wafer starts: 25,400 against a 26,000 target.
   - Capacity utilization 94.3 percent for the week.

2. EQUIPMENT STATUS
   - OEE week average 87.3 percent against an 88 percent target. Miss.
   - Kiyo-18-04 etch tool in extended preventive maintenance.
"""

DOC_V2 = """\
Weekly Ops Meeting 2026-05-23

1. PRODUCTION SUMMARY
   - N3E wafer starts: 25,900 against a 26,000 target.
   - Capacity utilization 96.2 percent, improved after the bottleneck cleared.

2. EQUIPMENT STATUS
   - OEE week average 89.1 percent. Pass.
   - Kiyo-18-04 returned to production on 2026-05-19.
"""


@pytest.fixture()
def env(tmp_path: Path):
    settings = Settings(
        store_backend="local",
        data_root=tmp_path / "data",
        llm_provider="null",
        actor="pytest",
    )
    store = LocalStore(settings.data_root, actor="pytest")
    ingestor = Ingestor(store=store, llm=NullLLM(), settings=settings)
    return settings, store, ingestor


def test_ingest_creates_pages_index_and_provenance(env, tmp_path):
    settings, store, ingestor = env
    src = tmp_path / "src"
    src.mkdir()
    (src / "Weekly_2026-05-16.txt").write_text(DOC_V1, encoding="utf-8")

    report = ingestor.ingest_path("FabOps", src)
    assert report.files_ingested == 1
    assert report.pages_created > 0
    assert report.errors == []

    # Every index row's content_route must resolve to a file that exists —
    # a route pointing at nothing is the failure mode this design must not have.
    entries = store.list_index(["FabOps"])
    assert entries
    for entry in entries:
        assert (settings.root / entry.content_route).exists()

    # The raw file was copied under the namespace, so the wiki is self-contained.
    raw = store.list_raw_files("FabOps")
    assert len(raw) == 1
    assert (settings.root / raw[0].file_route).exists()

    # Provenance: each page points back at the raw file it came from.
    for page in store.list_pages("FabOps"):
        assert [r.id for r in store.list_references(page.id)] == [raw[0].id]


def test_reingesting_identical_file_is_a_noop(env, tmp_path):
    _, store, ingestor = env
    src = tmp_path / "src"
    src.mkdir()
    (src / "Weekly_2026-05-16.txt").write_text(DOC_V1, encoding="utf-8")

    ingestor.ingest_path("FabOps", src)
    pages_before = {p.page_route: p.current_revision_no for p in store.list_pages("FabOps")}

    second = ingestor.ingest_path("FabOps", src)
    assert second.files_skipped == 1
    assert second.files_ingested == 0

    pages_after = {p.page_route: p.current_revision_no for p in store.list_pages("FabOps")}
    assert pages_before == pages_after


def test_second_document_merges_and_archives_previous_revision(env, tmp_path):
    settings, store, ingestor = env
    src = tmp_path / "src"
    src.mkdir()
    (src / "Weekly_2026-05-16.txt").write_text(DOC_V1, encoding="utf-8")
    ingestor.ingest_path("FabOps", src)

    (src / "Weekly_2026-05-23.txt").write_text(DOC_V2, encoding="utf-8")
    report = ingestor.ingest_path("FabOps", src)
    assert report.pages_updated > 0

    page = store.get_page("FabOps", "Production_Summary")
    assert page is not None
    assert page.current_revision_no == 2

    # The pre-merge body must survive somewhere retrievable.
    revisions = [
        r for r in store.tables["wiki_page_revision"] if r["page_id"] == page.id
    ]
    assert revisions
    archived = settings.root / revisions[0]["content_route"]
    assert archived.exists()
    assert "25,400" in archived.read_text(encoding="utf-8")

    # And both weeks' facts are in the live page.
    body = (settings.root / page.content_route).read_text(encoding="utf-8")
    assert "25,400" in body and "25,900" in body

    # Two sources now back this page.
    assert len(store.list_references(page.id)) == 2


def test_search_and_retrieve_round_trip(env, tmp_path):
    settings, store, ingestor = env
    src = tmp_path / "src"
    src.mkdir()
    (src / "Weekly_2026-05-16.txt").write_text(DOC_V1, encoding="utf-8")
    ingestor.ingest_path("FabOps", src)

    svc = RetrievalService(store=store, llm=NullLLM(), settings=settings)
    items, terms = svc.search("OEE target miss")
    assert terms[0] == "OEE target miss"
    assert items, "expected at least one candidate"

    top = items[0]
    view = svc.get_page(top.namespace, top.page_route)
    assert view is not None and view.content
    assert view.source_files, "a retrieved page must know where it came from"

    bundle = svc.retrieve("OEE target miss", page_limit=1)
    assert bundle["pages"]
    assert bundle["provenance"]["namespaces"] == ["FabOps"]
    assert bundle["provenance"]["source_files"]


def test_acl_hides_namespace_from_other_principals(env, tmp_path):
    settings, store, ingestor = env
    src = tmp_path / "src"
    src.mkdir()
    (src / "Weekly_2026-05-16.txt").write_text(DOC_V1, encoding="utf-8")
    ingestor.ingest_path("FabOps", src)

    svc = RetrievalService(store=store, llm=NullLLM(), settings=settings)
    # No ACL rows yet -> readable by anyone.
    assert svc.search("OEE", principal="outsider")[0]

    store.grant("FabOps", "insider", "read")
    assert svc.allowed_namespaces("insider") == ["FabOps"]
    assert svc.allowed_namespaces("outsider") == []
    assert svc.search("OEE", principal="outsider")[0] == []

    with pytest.raises(PermissionError):
        svc.get_page("FabOps", "Production_Summary", principal="outsider")


def test_reindex_rebuilds_index_from_pages(env, tmp_path):
    settings, store, ingestor = env
    src = tmp_path / "src"
    src.mkdir()
    (src / "Weekly_2026-05-16.txt").write_text(DOC_V1, encoding="utf-8")
    ingestor.ingest_path("FabOps", src)

    store.tables["wiki_index"].clear()
    assert store.list_index(["FabOps"]) == []

    count = reindex("FabOps", store=store, llm=NullLLM(), settings=settings)
    assert count == len(store.list_pages("FabOps"))
    assert len(store.list_index(["FabOps"])) == count
