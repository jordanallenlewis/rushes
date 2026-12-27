"""Where a picture is from, written in a file beside it (#1100): ``<name>.source.json`` (``rushes.footage_source/1``).

Found files live in ``<take>/found``, a folder of their own, so that none is ever taken for a recording. The file beside
each one keeps its address, maker, terms, the day it came and its checksum. A file of the person's own can have one too:
what counts is that it names a maker and terms and that the checksum fits. What the terms ask for is read from their id
(``terms.whole``), never from what the file says about itself.

Invariants:
- A file whose content is not the one written down has no known source. Test: tests/test_footage_sources.py::test_another_file_under_the_name_is_unknown
- Found files are never recordings of the take. Test: tests/test_footage_sources.py::test_a_found_file_is_no_recording
- A source file somebody edited keeps the credit, or is no source. Test: tests/test_footage_sources.py::test_an_edited_source_file_keeps_the_credit
- Terms that ask for credit give a line for the description by themselves. Test: tests/test_footage_sources.py::test_the_credit_line
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from ..cache import atomic_write, read_text_shared
from ..contract import RushesError
from . import terms as T
from .terms import plain

FOLDER = "found"
SETTLED_S, SUMS_MOST = 5.0, 1000
_sums: dict[tuple, str] = {}
AMOUNT_MOST = 10**13  # no length, size or weight of a file is as large
SCHEMA = "rushes.footage_source/1"
END = ".source.json"
VIDEO_END, STILL_END = ".mkv", ".jpg"
STILLS = (STILL_END, ".jpeg", ".png", ".webp")
KEPT = ("title", "maker", "page", "licence", "sha256", "kind")  # what goes along with a video that shows the picture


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


def _sum(path: Path) -> str:
    """The checksum of a file, counted once while the file stays as it is: a recording has many gigabytes, and a run asks
    for it at every step. A file changed a moment ago is counted again: its time could be the same after a change."""
    s = path.stat()
    mark = (str(path), s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
    if mark in _sums:
        return _sums[mark]
    got = sha256(path)
    if time.time() - max(s.st_mtime, s.st_ctime) > SETTLED_S:
        if len(_sums) >= SUMS_MOST:
            _sums.clear()
        _sums[mark] = got
    return got


def amount(value: Any) -> Any:
    """``value`` when it is a length or a size there can be, else None."""
    fits = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < AMOUNT_MOST
    return value if fits else None


def _home(doc: dict[str, Any]) -> Any:
    """The library a source is from: the one it names, or the one its page is at. None: another place."""
    from .libraries import LIBRARIES  # noqa: PLC0415

    page = str(doc.get("page"))
    return next((x for x in LIBRARIES if doc.get("library") == x.id or page.startswith(x.pages)), None)


def sound(doc: Any) -> dict[str, Any] | None:
    """A source, from its file or from the list of a video that shows it, when it is a whole one: a title, a maker, an
    address and terms that are allowed. None: nobody can say from it whom to credit."""
    if not isinstance(doc, dict) or not all(isinstance(doc.get(k), str) for k in ("title", "maker", "page")):
        return None
    home, terms = _home(doc), T.whole(doc.get("licence"))
    if terms is None or not plain(doc["maker"]) or not T.address(doc["page"]):
        return None
    if home is not None:
        if not doc["page"].startswith(home.pages):
            return None
        if home.asks and terms["id"] in (T.PUBLIC, T.NAMED):
            terms = T.named(home.asks)
    return {k: v for k, v in doc.items() if k != "sha256" or isinstance(v, str)} | {"licence": terms}


def read(path: Path) -> dict[str, Any] | None:
    """What is written beside a picture, when it is a whole source. What kind of picture it is, its file says; a length or
    size that is none is None."""
    try:
        note = beside(path)
        if note.is_symlink() or note.stat().st_size > 1 << 20:
            return None
        doc = json.loads(read_text_shared(note))
    except (OSError, ValueError, RecursionError):
        return None
    if (whole := sound(doc)) is None or doc.get("schema") != SCHEMA or not isinstance(doc.get("sha256"), str):
        return None
    sizes = {k: amount(doc.get(k)) for k in ("seconds", "width", "height")}
    return {**whole, **sizes, "kind": "photo" if path.suffix.lower() in STILLS else "video"}


def seconds(path: Path, doc: dict[str, Any]) -> float:
    """How long a found video is: as its source says, else measured; 0 where it does not open."""
    from ..media import format_duration, probe  # noqa: PLC0415

    try:
        return float(doc["seconds"] or format_duration(probe(path), path))
    except (RushesError, subprocess.CalledProcessError, OSError, ValueError):
        return 0.0


def known(path: Path) -> dict[str, Any] | None:
    """The source of a picture, checked against the file itself; None: nobody knows where it is from."""
    doc = read(path)
    try:
        return doc if doc is not None and _sum(path) == doc["sha256"] else None
    except OSError:
        return None


def write(path: Path, doc: dict[str, Any]) -> None:
    with atomic_write(beside(path)) as tmp:
        tmp.write_text(json.dumps({"schema": SCHEMA, **doc}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


# ------------------------------------------------------------------------------------------------------------- the credit
def wants_credit(doc: dict[str, Any] | None) -> bool:
    return bool(doc and (T.whole(doc.get("licence")) or {}).get("credit"))


def line(doc: dict[str, Any], short: bool = False) -> str:
    """The credit for the description: title, maker, terms with their address, where it is, and that it was changed.
    ``short``: without what is said once for all lines (`credits`) and with less of the title."""
    terms = T.whole(doc["licence"]) or {}
    by = f"“{plain(doc['title'], 40 if short else 120)}” by {name(doc)}, {terms['label']}"
    if short:
        return f"{by}. {doc['page']}"
    by += f" ({terms['url']})" if terms["url"] else ""
    done = "changed" if doc.get("kind") == "photo" else "shortened"
    return f"{by}, {done}. {terms['note'] + ' ' if terms['note'] else ''}{doc['page']}"


def name(doc: dict[str, Any]) -> str:
    """Whom to credit, whole: a name is never cut."""
    return plain(doc["maker"], 1000)


def short(doc: dict[str, Any]) -> str:
    """The credit on the picture itself: the maker and the terms."""
    return f"{name(doc)}, {(T.whole(doc['licence']) or {})['label']}"


def ours(path: Path) -> bool:
    """Whether Rushes brought this file: it lies in a folder ``found`` under a name Rushes gives (``fetch.name_of``). A
    folder of the person's own may be called "found" too, and their own clips may lie in it."""
    from .libraries import LIBRARIES  # noqa: PLC0415

    known = "|".join(x.id for x in LIBRARIES)
    return path.parent.name == FOLDER and bool(re.fullmatch(rf"(?:{known})-.+-[0-9a-f]{{8}}\.(?:mkv|jpg)", path.name))


def shown(files: dict[str, Path]) -> dict[str, dict[str, Any] | None]:
    """Name -> source of the pictures a video shows: every found file (None: unknown) and any other with a source."""
    out: dict[str, dict[str, Any] | None] = {}
    for name, path in files.items():
        doc = known(path)
        if doc is not None:
            out[name] = {k: doc[k] for k in KEPT}
        elif ours(path) or beside(path).exists():
            out[name] = None
    return out


def owing(shown: dict[str, Any]) -> list[dict[str, Any]]:
    """The pictures (``sources`` of work/broll.json) whose terms ask for credit, each once, in the order given."""
    return list({line(d): d for d in shown.values() if wants_credit(d)}.values())


def credits(shown: dict[str, Any]) -> list[str]:
    """The lines for the pictures a video shows, each once, in the order given."""
    return [line(d) for d in owing(shown)]
