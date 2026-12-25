"""What the thumbnail step keeps between runs, so new words take seconds (#1075). All of it lies in ``work/thumbs``.

- **Measurements** (`Measured`): which frames the picker chose and what it measured, and which frames are clean. They
  depend on the recording, the cut and the settings of the search, never on the words of a thumbnail.
- **The set** (`save_set`, `load_set`): the thumbnails as Rushes made them, before a person changed one of them, each with
  what it was made of. A change to one thumbnail is made on top of the set; the others are the same files again.

Invariants:
- New words on an unchanged recording measure no frame. Test: tests/test_thumbs_change.py::test_new_words_on_the_second_leave_the_others_and_measure_nothing
- A changed cut or recording is measured again. Test: tests/test_thumbs_change.py::test_a_new_recording_or_a_forced_run_makes_them_again
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from ..cache import code_fingerprint

KEPT = 8  # answers of one kind: a few cuts back and forth
SET = "set"


def _plain(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


def key_of(*parts: Any) -> str:
    """The same key for the same values, in this version of the code that measures."""
    code = code_fingerprint("rushes.thumbs.pick"), code_fingerprint("rushes.thumbs.clean")
    return hashlib.sha256(json.dumps([code, *parts], sort_keys=True, default=_plain).encode()).hexdigest()[:24]


def file_id(path: Path | str) -> list:
    """A recording by its name, size and time: reading gigabytes for a hash would take longer than the search."""
    path = Path(path)
    stat = path.stat() if path.exists() else None
    return [path.name, stat.st_size, stat.st_mtime_ns] if stat else [path.name]


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(json.dumps(value, default=_plain), encoding="utf-8")
    part.replace(path)


class Measured:
    """Answers kept as small JSON files, one per question."""

    def __init__(self, work: Path):
        self.folder = work / "measured"

    def ask(self, name: str, key: str, make: Callable[[], Any]) -> Any:
        """The kept answer to ``name`` for ``key``, else ``make()``, which is then kept."""
        path = self.folder / f"{name}-{key}.json"
        found = _read(path)
        if found is not None:
            return found["answer"]
        answer = make()
        self.keep(name, key, answer)
        return answer

    def known(self, name: str, key: str) -> Any:
        found = _read(self.folder / f"{name}-{key}.json")
        return None if found is None else found["answer"]

    def keep(self, name: str, key: str, answer: Any) -> None:
        _write(self.folder / f"{name}-{key}.json", {"answer": answer})
        old = sorted(self.folder.glob(f"{name}-*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for path in old[KEPT:]:
            path.unlink(missing_ok=True)


def save_set(work: Path, key: str, doc: dict, parts: dict) -> None:
    """Keep the finished set: its document, its files and ``parts``, what a later change to one thumbnail needs."""
    folder = work / SET
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for card in doc["items"]:
        for name in (card["file"], card["brief"]):
            shutil.copy2(name, folder / Path(name).name)
    _write(folder / "set.json", {**parts, "key": key, "doc": doc})


def load_set(work: Path, key: str) -> dict | None:
    """The kept set for ``key`` (``doc`` and its parts), or None when there is none or a file of it is gone."""
    found = _read(work / SET / "set.json")
    if found is None or found["key"] != key:
        return None
    names = [Path(card[field]).name for card in found["doc"]["items"] for field in ("file", "brief")]
    return found if all((work / SET / name).is_file() for name in names) else None


def put_back(work: Path, card: dict) -> None:
    """The kept files of one thumbnail, where the run puts them."""
    for name in (card["file"], card["brief"]):
        kept, place = work / SET / Path(name).name, Path(name)
        if not place.is_file() or place.read_bytes() != kept.read_bytes():
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(kept, place)
