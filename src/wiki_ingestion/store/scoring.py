"""Lexical scoring for the local backend.

This is the "grep the index" step, done properly enough to be useful: field
weighting plus CJK bigrams, so a Chinese query still matches an English index.
The ParadeDB backend replaces this with a real BM25 index; the ranking shape
(title > route/alias > description) is deliberately the same in both.
"""

from __future__ import annotations

import re

from .base import IndexEntry, SearchHit

_WORD = re.compile(r"[0-9A-Za-z_]+|[一-鿿぀-ヿ]", re.UNICODE)
_CJK = re.compile(r"[一-鿿぀-ヿ]")

FIELD_WEIGHTS = {
    "title": 3.0,
    "route": 2.5,
    "alias": 2.5,
    "keyword": 2.0,
    "description": 1.0,
}


def tokenize(text: str) -> list[str]:
    """Lowercase word tokens, plus CJK character bigrams.

    CJK has no spaces, so single characters are too noisy and whole strings are
    too strict; bigrams are the usual middle ground.
    """
    if not text:
        return []
    raw = [t.lower() for t in _WORD.findall(text)]
    tokens = list(raw)
    cjk_run: list[str] = []
    for tok in raw:
        if _CJK.fullmatch(tok):
            cjk_run.append(tok)
        else:
            cjk_run.clear()
        if len(cjk_run) >= 2:
            tokens.append(cjk_run[-2] + cjk_run[-1])
    return tokens


def _field_tokens(entry: IndexEntry) -> dict[str, set[str]]:
    return {
        "title": set(tokenize(entry.title)),
        "route": set(tokenize(entry.page_route.replace("_", " "))),
        "alias": set(tokenize(" ".join(entry.aliases))),
        "keyword": set(tokenize(" ".join(entry.keywords))),
        "description": set(tokenize(entry.description)),
    }


def score_entry(entry: IndexEntry, query_tokens: list[str]) -> tuple[float, list[str]]:
    """Score one index row against pre-tokenised query terms."""
    fields = _field_tokens(entry)
    score = 0.0
    matched: list[str] = []
    for token in set(query_tokens):
        hit = False
        for field, weight in FIELD_WEIGHTS.items():
            if token in fields[field]:
                # Longer tokens are more discriminating than 2-char ones.
                score += weight * (1.0 + min(len(token), 12) / 12.0)
                hit = True
        if hit:
            matched.append(token)

    if matched:
        # Reward covering more of the query rather than hammering one term.
        coverage = len(matched) / max(len(set(query_tokens)), 1)
        score *= 0.5 + coverage
        # A well-sourced page is a better answer than a one-source stub.
        score *= 1.0 + min(entry.source_count, 5) * 0.04
    return score, matched


def rank(entries: list[IndexEntry], terms: list[str], limit: int) -> list[SearchHit]:
    query_tokens: list[str] = []
    for term in terms:
        query_tokens.extend(tokenize(term))

    hits: list[SearchHit] = []
    for entry in entries:
        score, matched = score_entry(entry, query_tokens)
        if score > 0:
            hits.append(SearchHit(entry=entry, score=round(score, 4), matched_terms=matched))

    hits.sort(key=lambda h: (-h.score, h.entry.page_route))
    return hits[:limit]
