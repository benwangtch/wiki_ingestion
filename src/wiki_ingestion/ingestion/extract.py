"""Document -> candidate wiki pages.

The LLM path is the real one. The heuristic path exists so the pipeline is
runnable and testable with ``WIKI_LLM_PROVIDER=null`` — it splits a document on
its section headers, which is enough to demonstrate index + retrieval end to
end without a model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .. import routes as R
from ..llm import LLMClient, parse_json
from ..llm.prompts import (
    DESCRIBE_PROMPT,
    DESCRIBE_SYSTEM,
    EXTRACT_PROMPT,
    EXTRACT_SYSTEM,
)

# "1. WEEKLY PRODUCTION SUMMARY (Brian Wu)"  /  "## Equipment Status"
_SECTION = re.compile(
    r"^(?:#{1,3}\s+(?P<md>.+?)|(?P<num>\d{1,2})[.)]\s+(?P<title>[A-Z][^\n]{3,80}))\s*$",
    re.MULTILINE,
)
_LINK = re.compile(r"\[[^\]]*\]\((?:pages/)?([^)/#]+?)\.md\)")


@dataclass(slots=True)
class ExtractedPage:
    page_route: str
    title: str
    description: str
    body_markdown: str
    kind: str = "entity"
    keywords: list[str] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)


def extract_pages(
    llm: LLMClient,
    *,
    content: str,
    file_route: str,
    doc_date: str | None,
) -> list[ExtractedPage]:
    raw = llm.complete(
        EXTRACT_PROMPT.format(
            file_route=file_route,
            doc_date=doc_date or "unknown",
            content=content,
        ),
        system=EXTRACT_SYSTEM,
    )
    if not raw:
        return heuristic_pages(content=content, file_route=file_route, doc_date=doc_date)

    try:
        payload = parse_json(raw)
    except Exception:
        return heuristic_pages(content=content, file_route=file_route, doc_date=doc_date)

    pages: list[ExtractedPage] = []
    for item in payload.get("pages", []):
        title = (item.get("title") or "").strip()
        body = (item.get("body_markdown") or "").strip()
        if not title or not body:
            continue
        route = R.slugify(item.get("page_route") or title)
        pages.append(
            ExtractedPage(
                page_route=route,
                title=title,
                description=(item.get("description") or "").strip(),
                body_markdown=_ensure_references(body, file_route),
                kind=(item.get("kind") or "entity").lower(),
                keywords=[str(k) for k in item.get("keywords") or []],
                aliases=[str(a) for a in item.get("aliases") or []],
            )
        )
    return pages or heuristic_pages(
        content=content, file_route=file_route, doc_date=doc_date
    )


def heuristic_pages(
    *, content: str, file_route: str, doc_date: str | None
) -> list[ExtractedPage]:
    """No-LLM fallback: one page per section header, or one page per document."""
    matches = list(_SECTION.finditer(content))
    sections: list[tuple[str, str]] = []
    for i, match in enumerate(matches):
        title = (match.group("md") or match.group("title") or "").strip()
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        body = content[start:end].strip()
        if title and len(body) > 40:
            sections.append((title.title(), body))

    if not sections:
        stem = file_route.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        sections = [(stem.replace("_", " "), content.strip())]

    pages: list[ExtractedPage] = []
    for title, body in sections:
        first_line = next(
            (line.strip(" -*\t") for line in body.splitlines() if line.strip()), ""
        )
        pages.append(
            ExtractedPage(
                page_route=R.slugify(title),
                title=title,
                description=first_line[:240],
                body_markdown=_ensure_references(
                    f"# {title}\n\n**Type**: Entity\n\n"
                    f"**Date**: {doc_date or 'unknown'}\n\n## Overview\n\n{body}\n",
                    file_route,
                ),
            )
        )
    return pages


def describe(llm: LLMClient, content: str, fallback: str) -> str:
    """One-line index description. Falls back to the page's own first paragraph."""
    text = llm.complete(DESCRIBE_PROMPT.format(content=content[:8000]), system=DESCRIBE_SYSTEM)
    line = (text or "").strip().split("\n")[0].strip()
    return line or fallback


def find_links(markdown: str) -> list[str]:
    return sorted(set(_LINK.findall(markdown)))


def _ensure_references(body: str, file_route: str) -> str:
    """Guarantee every page carries its source route, even if the model forgot."""
    if "## References" in body:
        return body
    return f"{body.rstrip()}\n\n## References\n[1] {file_route}\n"
