"""Query expansion.

The index is written in English one-liners; queries arrive in Chinese, English
or a mix, and often use an abbreviation where the index spells the term out.
Expanding before searching is what makes a lexical index behave well here —
it is cheap, explainable, and does not need an embedding model.
"""

from __future__ import annotations

from ..llm import LLMClient, parse_json
from ..llm.prompts import EXPAND_PROMPT, EXPAND_SYSTEM
from ..store.scoring import tokenize

_STOPWORDS = {
    "the", "a", "an", "of", "for", "and", "or", "to", "in", "on", "is", "are",
    "what", "which", "how", "why", "when", "who", "please", "tell", "me",
    "about", "show", "give", "find", "any", "does", "do", "did", "with",
    "有", "的", "是", "嗎", "呢", "什麼", "怎麼", "哪些", "為何", "請問", "我",
}


def expand_query(llm: LLMClient, query: str, limit: int = 8) -> list[str]:
    """Return the original query plus expansion terms, original always first."""
    terms: list[str] = [query.strip()]

    raw = llm.complete(EXPAND_PROMPT.format(query=query, limit=limit), system=EXPAND_SYSTEM)
    if raw:
        try:
            payload = parse_json(raw)
            for term in payload.get("terms", [])[:limit]:
                text = str(term).strip()
                if text and text.lower() not in {t.lower() for t in terms}:
                    terms.append(text)
        except Exception:
            pass

    if len(terms) == 1:
        terms.extend(_lexical_expand(query, limit))
    return terms


def _lexical_expand(query: str, limit: int) -> list[str]:
    """No-LLM fallback: the query's own content words."""
    seen: list[str] = []
    for token in tokenize(query):
        if token in _STOPWORDS or len(token) < 2:
            continue
        if token not in seen:
            seen.append(token)
        if len(seen) >= limit:
            break
    return seen
