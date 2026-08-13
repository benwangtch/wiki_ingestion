"""Prompt templates for extraction, merging, summarising and query expansion.

Kept in one module so they are reviewable as a set — prompts are the part of
this system most likely to need per-namespace tuning, and
``wiki_namespace.settings`` is where those overrides belong.
"""

from __future__ import annotations

EXTRACT_SYSTEM = (
    "You extract encyclopedia entries from source documents. "
    "You only use facts present in the document. Output valid JSON."
)

EXTRACT_PROMPT = """\
Read the source document below and identify the distinct entities and concepts \
worth their own wiki page.

Rules:
- A page must be a globally meaningful thing: a person, an organisation, a tool, \
a process, a named event, a metric. Never a document section ("Agenda", "Page 2") \
and never a bare identifier.
- Use only facts stated in the document. Do not add background knowledge.
- Every fact gets an inline citation marker [1] referring to this source document.
- `page_route` is a filesystem-safe slug: letters, digits and underscores only.
- `description` is ONE sentence (max 40 words) that would let a reader decide \
whether this page answers their question. This is what the retrieval index ranks on, \
so make it specific: include the distinguishing numbers, names or dates.
- `keywords` are alternative words a colleague might search with, including \
abbreviations and, where natural, the Chinese term.

Source document: {file_route}
Document date: {doc_date}

=== DOCUMENT ===
{content}
=== END DOCUMENT ===

Return ONLY JSON of this shape:
{{
  "pages": [
    {{
      "page_route": "Fab_18",
      "title": "Fab 18",
      "kind": "entity",
      "description": "One specific sentence.",
      "keywords": ["OEE", "Tainan"],
      "aliases": ["Fab18"],
      "body_markdown": "# Fab 18\\n\\n**Type**: Entity\\n\\n## Overview\\nFacts [1].\\n"
    }}
  ]
}}
"""

MERGE_SYSTEM = "You are a wiki editor merging new source material into an existing page."

MERGE_PROMPT = """\
An existing wiki page must absorb new information.

Rules:
- Keep every existing fact. Weave the new facts in; do not append a raw block at the end.
- Maintain a `## Timeline` section in chronological order. Documents arrive out of \
order, so insert new dated facts in the right position rather than at the bottom.
- Keep inline citations [n] consistent and maintain the `## References` section \
mapping each number to a source route.
- Use only facts from the two inputs. Add nothing from your own knowledge.
- Link other known pages as `[Name](Name.md)`. Known pages in this namespace:
{taxonomy}

New source document: {file_route} (date: {doc_date})

=== EXISTING PAGE ===
{existing}

=== NEW MATERIAL ===
{new_material}

Return ONLY the merged markdown for the whole page.
"""

DESCRIBE_SYSTEM = "You write one-sentence index entries."

DESCRIBE_PROMPT = """\
Write ONE sentence (max 40 words) describing this wiki page for a search index.

It must be specific enough that an agent scanning a list of 200 such sentences can \
tell whether this page answers a given question. Include the distinguishing facts \
(numbers, names, dates). Do not start with the page title. Do not use "This page".

=== PAGE ===
{content}
=== END PAGE ===

Return only the sentence.
"""

EXPAND_SYSTEM = "You expand search queries into retrieval terms. Output JSON only."

EXPAND_PROMPT = """\
Expand this search query into terms for a keyword index over an internal engineering wiki.

The index entries are written in English. The query may be in Chinese, English, or a \
mix — always include English terms, translating where needed.

Include: the key nouns from the query, their synonyms, common abbreviations and \
expansions (both directions: "OEE" <-> "Overall Equipment Effectiveness"), plausible \
page titles, and closely related concepts a good answer would need.

Exclude: stopwords, and anything so generic it would match every page.

Query: {query}

Return ONLY JSON: {{"terms": ["term one", "term two", ...]}} with at most {limit} terms.
"""
