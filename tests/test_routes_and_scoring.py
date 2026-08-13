from pathlib import Path

import pytest

from wiki_ingestion import routes as R
from wiki_ingestion.store.base import IndexEntry
from wiki_ingestion.store.scoring import rank, tokenize


def test_slugify_is_filesystem_safe_and_stable():
    assert R.slugify("Lam Research Kiyo (18-04)") == "Lam_Research_Kiyo_18_04"
    assert R.slugify("  N3E  Process ") == "N3E_Process"
    assert R.slugify("") == "Untitled"
    # Same input must always produce the same route — page identity depends on it.
    assert R.slugify("Fab 18") == R.slugify("Fab-18")


def test_slugify_keeps_cjk():
    assert R.slugify("良率 工程") == "良率_工程"


def test_resolve_rejects_traversal():
    root = Path("/tmp/wiki-root")
    with pytest.raises(ValueError):
        R.resolve(root, "../../etc/passwd")
    assert R.resolve(root, "namespaces/A/pages/B.md").name == "B.md"


def test_tokenize_emits_cjk_bigrams():
    tokens = tokenize("冰水機 chiller")
    assert "chiller" in tokens
    assert "冰水" in tokens and "水機" in tokens


def _entry(route: str, title: str, description: str, **kw) -> IndexEntry:
    return IndexEntry(
        id=route, namespace_id="ns", namespace_code="FabOps", page_id=route,
        page_route=route, title=title, description=description,
        content_route=f"namespaces/FabOps/pages/{route}.md", **kw
    )


def test_rank_prefers_title_over_description():
    entries = [
        _entry("Chiller_CH_18_03", "Chiller CH-18-03", "A cooling unit."),
        _entry("Other", "Other", "Mentions a chiller in passing."),
    ]
    hits = rank(entries, ["chiller"], limit=5)
    assert hits[0].entry.page_route == "Chiller_CH_18_03"


def test_rank_rewards_query_coverage():
    both = _entry("Both", "OEE and MTBF", "Equipment effectiveness and reliability.")
    one = _entry("One", "OEE", "Overall equipment effectiveness only.")
    hits = rank([one, both], ["oee", "mtbf"], limit=5)
    assert hits[0].entry.page_route == "Both"


def test_rank_returns_nothing_when_no_term_matches():
    assert rank([_entry("A", "A", "b")], ["zzzz"], limit=5) == []
