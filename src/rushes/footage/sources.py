"""Where a picture is from, written in a file beside it (#1100): ``<name>.source.json`` (``rushes.footage_source/1``).

Found files live in ``<take>/found``, a folder of their own, so that none is ever taken for a recording. The file beside
each one keeps its address, maker, terms, the day it came and its checksum. A file of the person's own can have one too:
what counts is that it names a maker and terms and that the checksum fits.

Invariants:
- A file whose content is not the one written down has no known source. Test: tests/test_footage_sources.py::test_another_file_under_the_name_is_unknown
- Found files are never recordings of the take. Test: tests/test_footage_sources.py::test_a_found_file_is_no_recording
- Terms that ask for credit give a line for the description by themselves. Test: tests/test_footage_sources.py::test_the_credit_line
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ..cache import atomic_write, read_text_shared
from . import terms as T
from .terms import plain

FOLDER = "found"
SCHEMA = "rushes.footage_source/1"
END = ".source.json"
VIDEO_END, STILL_END = ".mkv", ".jpg"


def folder(take: Path) -> Path:
    return Path(take) / FOLDER


def files(take: Path) -> list[Path]:
    """The found videos and photos of a take, by name. A link is none of them."""
    root = folder(take)
    if root.is_symlink() or not root.is_dir():
        return []
    ends = (VIDEO_END, STILL_END)
    return sorted(
        p for p in root.iterdir() if p.suffix in ends and not p.name.startswith(".") and p.is_file() and not p.is_symlink()
    )


def beside(path: Path) -> Path:
    return path.with_name(path.name + END)


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path: Path) -> dict[str, Any] | None:
    """What is written beside a picture, when it is a whole source: an address, a maker and terms that are allowed."""
    try:
        note = beside(path)
        if note.is_symlink() or note.stat().st_size > 1 << 20:
            return None
        doc = json.loads(read_text_shared(note))
    except (OSError, ValueError):
        return None
    texts = ("title", "maker", "page", "sha256")
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or not all(isinstance(doc.get(k), str) for k in texts):
        return None
    return doc if doc["maker"] and doc["page"].startswith("https://") and T.allowed(doc.get("licence")) else None


def known(path: Path) -> dict[str, Any] | None:
    """The source of a picture, checked against the file itself; None: nobody knows where it is from."""
    doc = read(path)
    try:
        return doc if doc is not None and sha256(path) == doc["sha256"] else None
    except OSError:
        return None


def write(path: Path, doc: dict[str, Any]) -> None:
    with atomic_write(beside(path)) as tmp:
        tmp.write_text(json.dumps({"schema": SCHEMA, **doc}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


# ------------------------------------------------------------------------------------------------------------- the credit
def wants_credit(doc: dict[str, Any] | None) -> bool:
    return bool(doc and (doc.get("licence") or {}).get("credit"))


def line(doc: dict[str, Any]) -> str:
    """The credit for the description: title, maker, terms with their address, where it is, and that it was changed."""
    terms = doc["licence"]
    label = plain(terms["label"], 40)
    by = f"“{plain(doc['title'], 120)}” by {plain(doc['maker'], 120)}, {label}"
    by += f" ({terms['url']})" if terms.get("url") else ""
    note = plain(terms.get("note"), 200)
    return f"{by}, shortened. {note + ' ' if note else ''}{doc['page']}"


def short(doc: dict[str, Any]) -> str:
    """The credit on the picture itself: the maker and the terms."""
    return f"{plain(doc['maker'], 60)}, {plain(doc['licence']['label'], 40)}"


def shown(files: dict[str, Path]) -> dict[str, dict[str, Any] | None]:
    """Name -> source of the pictures a video shows: every found file (None: unknown) and any other with a source."""
    out: dict[str, dict[str, Any] | None] = {}
    for name, path in files.items():
        doc = known(path)
        if doc is not None:
            out[name] = {k: doc[k] for k in ("title", "maker", "page", "licence", "sha256")}
        elif path.parent.name == FOLDER or beside(path).exists():
            out[name] = None
    return out


def credits(shown: dict[str, Any]) -> list[str]:
    """The lines for the pictures a video shows (``sources`` of work/broll.json), each once, in the order given."""
    return list(dict.fromkeys(line(d) for d in shown.values() if wants_credit(d)))
