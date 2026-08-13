"""Route conventions.

A *route* is a POSIX-style path relative to ``settings.data_root``. It is the
only thing the database stores about file content, and it is what the MCP tool
hands back to an agent. Keeping route construction in one module means the
on-disk layout can change without touching the schema or the retrieval layer.

Layout::

    <data_root>/
      namespaces/
        <NAMESPACE_CODE>/
          raw/       <- source .txt/.pdf/... exactly as received
          pages/     <- generated wiki pages, one .md per page_route
          archive/   <- previous revisions, <page_route>__<revision_no>.md
      _index/
        index.jsonl  <- the local-backend mirror of the wiki_index table
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path

_SLUG_STRIP = re.compile(r"[^\w\s-]", re.UNICODE)
_SLUG_SPACE = re.compile(r"[\s_-]+", re.UNICODE)


def slugify(name: str) -> str:
    """Turn a human title into a stable, filesystem-safe page route.

    ``"Lam Research Kiyo (18-04)"`` -> ``"Lam_Research_Kiyo_18_04"``.
    Non-ASCII characters are preserved, so Chinese page titles keep their
    meaning instead of collapsing to an opaque hash.
    """
    text = unicodedata.normalize("NFKC", name).strip()
    text = text.replace("-", " ")
    text = _SLUG_STRIP.sub("", text)
    text = _SLUG_SPACE.sub("_", text).strip("_")
    return text or "Untitled"


def namespace_route(code: str) -> str:
    return f"namespaces/{code}"


def raw_route(code: str, file_name: str) -> str:
    return f"namespaces/{code}/raw/{file_name}"


def page_route_to_content_route(code: str, page_route: str) -> str:
    return f"namespaces/{code}/pages/{page_route}.md"


def archive_route(code: str, page_route: str, revision_no: int) -> str:
    return f"namespaces/{code}/archive/{page_route}__{revision_no:04d}.md"


def resolve(data_root: Path, route: str) -> Path:
    """Resolve a route to an absolute path, refusing anything that escapes root.

    Routes come out of the database and, via the MCP tool, out of an agent's
    arguments. Both are untrusted enough to be worth this check.
    """
    root = data_root.expanduser().resolve()
    candidate = (root / route).resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError(f"route {route!r} escapes data root")
    return candidate


def content_hash(data: str | bytes) -> str:
    payload = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(payload).hexdigest()
