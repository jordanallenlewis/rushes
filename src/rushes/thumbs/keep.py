"""What the thumbnail step keeps between runs, so new words take seconds (#1075). All of it lies in ``work/thumbs``.

- **Measurements** (`Measured`): which frames the picker chose and what it measured, and which frames are clean. They
  depend on the recording, the cut and the settings of the search, never on the words of a thumbnail.
- **The sets** (`save_set`, `load_set`): the thumbnails as Rushes made them, before a person changed one of them, each with
  a copy of every picture it was made of. A change to one thumbnail is made on top of the set; the others are the same files
  again. The last ``SETS`` are kept, so words for all of them that are taken back bring the earlier set back.

A set stands for what the person controls: the recording, the edit, the settings and what is asked of all thumbnails
(``key``). Which models and programs are here now (``machine``) is no part of that. A set made on another machine state is
used all the same for a change to one thumbnail, and when a change to all of them is taken back. Only a run that no such
change started makes it again.

Invariants:
- A set needs no file outside its own folder. Test: tests/test_thumbs_own.py::test_a_rebuild_stopped_half_way_never_takes_a_file_a_later_change_needs
- A file that is damaged or of another kind counts as missing. Test: tests/test_thumbs_own.py::test_a_kept_file_that_is_not_one_counts_as_missing
- Words for all of them that are taken back bring the earlier set back. Test: tests/test_thumbs_own.py::test_words_for_all_that_are_taken_back_bring_the_earlier_set_back
- An undone change finds every thumbnail again. Test: tests/test_thumbs_own.py::test_undo_through_the_run_brings_every_thumbnail_back
- Undo also restores the screen measurements kept with a set. Test: tests/test_thumbs_change.py::test_a_new_text_reader_leaves_a_chosen_screen_alone_when_another_card_changes
- New words on an unchanged recording measure no frame. Test: tests/test_thumbs_change.py::test_new_words_on_the_second_leave_the_others_and_measure_nothing
- A changed cut or recording is measured again. Test: tests/test_thumbs_change.py::test_a_new_recording_or_a_forced_run_makes_them_again
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from ..cache import code_fingerprint
from ..util import log

KEPT = 8  # answers of one kind: a few cuts back and forth
SET, SETS = "set", 5
FILE = "$file"  # in a kept set: the name of a copied file


def _plain(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


def digest(*parts: Any) -> str:
    """The same name for the same values."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=_plain).encode()).hexdigest()[:24]


def key_of(*parts: Any) -> str:
    """The same key for the same values, in this version of the code that measures."""
    return digest(code_fingerprint("rushes.thumbs.pick"), code_fingerprint("rushes.thumbs.clean"), *parts)


SAMPLE, SAMPLES = 65536, 16


def file_id(path: Path | str) -> list:
    """A recording by its name, its size and parts of its content: reading gigabytes for a hash would take longer than the
    search. Its time is no part of it: a copied or restored recording is the same one."""
    path = Path(path)
    if not path.is_file():
        return [path.name]
    size, found = path.stat().st_size, hashlib.sha256()
    with path.open("rb") as file:
        for part in range(SAMPLES):
            file.seek(max(0, size - SAMPLE) * part // (SAMPLES - 1))
            found.update(file.read(SAMPLE))
    return [path.name, size, found.hexdigest()[:16]]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def drop(path: Path) -> None:
    """Remove a file or a folder. One that another program holds open (Windows) stays, and is written over later."""
    try:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    except OSError as error:
        log(f"INFO: thumbnails: {path.name} stays for now: {error.strerror or error}")


def _read(path: Path) -> dict | None:
    """The JSON object in ``path``; None when there is none."""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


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
        found = _read(self.folder / f"{name}-{key}.json")
        if found is not None and "answer" in found:
            return found["answer"]
        answer = make()
        self.keep(name, key, answer)
        return answer

    def known(self, name: str, key: str) -> Any:
        return (_read(self.folder / f"{name}-{key}.json") or {}).get("answer")

    def keep(self, name: str, key: str, answer: Any) -> None:
        _write(self.folder / f"{name}-{key}.json", {"answer": answer})
        old = sorted(self.folder.glob(f"{name}-*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for path in old[KEPT:]:
            drop(path)


def _packed(value: Any, work: Path, folder: Path, names: dict[Path, str]) -> Any:
    """``value`` with every file of ``work`` in it copied into ``folder`` and named by ``FILE``."""
    if isinstance(value, dict):
        return {key: _packed(item, work, folder, names) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_packed(item, work, folder, names) for item in value]
    if isinstance(value, (Path, str)) and str(value).startswith(str(work)) and Path(value).is_file():
        path = Path(value)
        if path not in names:
            names[path] = f"{len(names)}-{path.name}"
            shutil.copyfile(path, folder / names[path])
        return {FILE: names[path]}
    return value


def _unpacked(value: Any, folder: Path) -> Any:
    if isinstance(value, dict):
        return str(folder / value[FILE]) if value.keys() == {FILE} else {k: _unpacked(v, folder) for k, v in value.items()}
    return [_unpacked(item, folder) for item in value] if isinstance(value, list) else value


def shown(doc: dict) -> list[str]:
    """The small pictures the document offers to choose from, as paths in the run folder."""
    return [row["picture"] for row in [*doc.get("frames", []), *([doc["outside"]] if doc.get("outside") else [])]]


def save_set(work: Path, run: Path, key: str, machine: str, doc: dict, parts: dict) -> None:
    """Keep the finished set: its document, its files, and ``parts``, what a later change to one thumbnail needs. It is
    written beside the others and takes its name when it is whole, so a stop leaves no half of one."""
    folder, new = work / SET / key, work / SET / f"{key}.part"
    for left in (work / SET).glob("*.part"):  # of a stopped run
        drop(left)
    new.mkdir(parents=True, exist_ok=True)
    for card in doc["items"]:
        for name in (card["file"], card["brief"]):
            shutil.copyfile(name, new / Path(name).name)
    for name in shown(doc):
        shutil.copyfile(run / name, new / f"shown-{Path(name).name}")
    # as it will be read again, so that its sum can be compared
    kept = json.loads(json.dumps({**_packed(parts, work, new, {}), "machines": [machine], "doc": doc}, default=_plain))
    files = {path.name: _sha(path) for path in new.iterdir()}
    _write(new / "set.json", {"key": key, "sum": digest(kept, files), "files": files, "kept": kept})
    drop(folder)
    if folder.exists():  # a file of it is held open: written over in place
        (folder / "set.json").unlink(missing_ok=True)
        for path in sorted(new.iterdir(), key=lambda p: p.name == "set.json"):
            path.replace(folder / path.name)
        drop(new)
    else:
        new.replace(folder)
    old = sorted((p for p in (work / SET).iterdir() if p != folder), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    for path in old[SETS - 1 :]:
        drop(path)


def load_set(work: Path, key: str) -> dict | None:
    """The kept set for ``key`` (``doc`` and its parts), or None when there is none, or anything of it is not as it was
    written: a damaged picture must never go over a good one."""
    folder = work / SET / key
    found = _read(folder / "set.json") or {}
    kept, files = found.get("kept"), found.get("files")
    if found.get("key") != key or not isinstance(kept, dict) or not isinstance(files, dict):
        return None
    try:
        if found.get("sum") != digest(kept, files) or any(_sha(folder / name) != value for name, value in files.items()):
            return None
    except OSError:
        return None
    return {**kept, "recipes": _unpacked(kept["recipes"], folder)}


def places(work: Path, found: list[Path]) -> list[Path]:
    """The folders this project was seen in, with ``found``. The note goes along when the project is copied or renamed, so
    the copy knows where it comes from, whatever becomes of the first one."""
    note = work / "places.json"
    known = (_read(note) or {}).get("places")
    every = list(dict.fromkeys([*map(str, found), *(str(place) for place in (known if isinstance(known, list) else []))]))
    _write(note, {"places": every})
    return [Path(place) for place in every]


def shown_last(work: Path, key: str) -> None:
    """Note which set was asked for last."""
    _write(work / "last.json", {"key": key})


def still_stands(work: Path, key: str, machines: list[str], machine: str, changes: Any) -> bool:
    """Whether the set of ``key`` may be used although this ``machine`` did not make it: when a change to single thumbnails
    asks for it, or one to all of them was taken back, so that another set was shown until now. What it was used for is
    kept with it, and beside the sets which one was used last."""
    path, last = work / SET / key / "used.json", work / "last.json"
    used = _read(path) or {}
    more = used.get("machines")
    seen = {*machines, *(str(name) for name in (more if isinstance(more, list) else []))}
    now = digest(changes)
    back = (_read(last) or {}).get("key", key) != key
    if machine not in seen and not back and used.get("changes", digest([])) == now:
        return False
    _write(path, {"machines": sorted({*seen, machine}), "changes": now})
    shown_last(work, key)
    return True


def put_back(work: Path, key: str, card: dict) -> None:
    """The kept files of one thumbnail, where the run puts them."""
    for name in (card["file"], card["brief"]):
        _copy_back(work / SET / key / Path(name).name, Path(name))


def put_shown_back(work: Path, run: Path, key: str, doc: dict) -> None:
    """The small pictures to choose from."""
    for name in shown(doc):
        _copy_back(work / SET / key / f"shown-{Path(name).name}", run / name)


def _copy_back(kept: Path, place: Path) -> None:
    if not place.is_file() or place.read_bytes() != kept.read_bytes():
        place.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(kept, place)


def claim(work: Path, key: str, more: list[Path]) -> None:
    """Mark the files of this result as written by this run: the run keeps and brings back a result by the files that
    changed while it was made (`rushes.kept`), and the ones that only stay in place belong to it too."""
    for path in [work / SET / key, *(work / SET / key).rglob("*"), *(work / "measured").glob("*.json"), *more]:
        try:
            os.utime(path)
        except OSError:  # gone, or held open: then only that file is made again after an undo
            continue
