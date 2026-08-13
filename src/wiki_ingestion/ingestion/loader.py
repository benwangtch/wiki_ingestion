"""Turn a file on disk into text + the metadata the raw-file row needs."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path

from .. import routes as R

_DATE_PATTERNS = (
    re.compile(r"(20\d{2})[-_/](\d{1,2})[-_/](\d{1,2})"),
    re.compile(r"(20\d{2})(\d{2})(\d{2})"),
)

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".log", ".csv"}


@dataclass(slots=True)
class LoadedFile:
    path: Path
    file_name: str
    text: str
    content_hash: str
    size_bytes: int
    media_type: str
    doc_date: str | None


def guess_doc_date(file_name: str, text: str) -> str | None:
    """Best-effort report date: filename first, then the head of the document.

    Chronology matters — pages are merged in time order, and a meeting minute
    named ``Weekly_2026-05-23.txt`` tells you more than its mtime does.
    """
    for source in (file_name, text[:2000]):
        for pattern in _DATE_PATTERNS:
            m = pattern.search(source)
            if m:
                try:
                    return dt.date(int(m[1]), int(m[2]), int(m[3])).isoformat()
                except ValueError:
                    continue
    return None


def extract_text(path: Path) -> tuple[str, str]:
    """Return ``(text, media_type)``.

    Only plain text is handled inline. PDF/DOCX need extra libraries; rather
    than fail silently the loader raises so the file is recorded as ``failed``
    with a message instead of being ingested as garbage.
    """
    suffix = path.suffix.lower()
    if suffix in TEXT_SUFFIXES or suffix == "":
        return path.read_text(encoding="utf-8", errors="replace"), "text/plain"
    if suffix == ".pdf":
        try:
            import pypdf
        except ImportError as exc:
            raise RuntimeError("PDF support needs `pip install pypdf`") from exc
        reader = pypdf.PdfReader(str(path))
        pages = [p.extract_text() or "" for p in reader.pages]
        return "\n".join(pages), "application/pdf"
    if suffix == ".docx":
        try:
            import docx
        except ImportError as exc:
            raise RuntimeError("DOCX support needs `pip install python-docx`") from exc
        document = docx.Document(str(path))
        return "\n".join(p.text for p in document.paragraphs), (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
    raise RuntimeError(f"unsupported file type: {suffix}")


def load(path: Path) -> LoadedFile:
    text, media_type = extract_text(path)
    data = path.read_bytes()
    return LoadedFile(
        path=path,
        file_name=path.name,
        text=text,
        content_hash=R.content_hash(data),
        size_bytes=len(data),
        media_type=media_type,
        doc_date=guess_doc_date(path.name, text),
    )
