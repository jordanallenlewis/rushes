"""Hidden takes: a take whose card the user removed from the project list, without touching the take.

The index is Rushes' own file (``hidden-takes.json`` in ``$RUSHES_CONFIG_DIR``, else ``$XDG_CONFIG_HOME/rushes``, else
``~/.config/rushes``), never a file in the take folder: hiding writes nothing next to the footage, so the take's media,
``_rushes`` folder and every run in it stay exactly as they were, and unhiding restores the card as it was. A take is
keyed by its resolved folder path, so one index serves every ``--root``.
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

from .cache import file_lock, read_doc, replace_shared

INDEX_NAME = "hidden-takes.json"
INDEX_SCHEMA = "rushes.hidden-takes/1"


def index_path() -> Path:
    base = os.environ.get("RUSHES_CONFIG_DIR")
    if base:
        return Path(base) / INDEX_NAME
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg) if xdg else Path.home() / ".config") / "rushes" / INDEX_NAME


def _key(take: Path) -> str:
    return str(Path(take).resolve())


def _read() -> dict[str, dict]:
    """The index. OSError when it cannot be read now: who changes it must not take that for an empty one."""
    takes = read_doc(index_path()).get("takes")
    return {k: v for k, v in takes.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(takes, dict) else {}


def _load() -> dict[str, dict]:
    """The index, for listing: nothing is hidden when it cannot be read."""
    try:
        return _read()
    except OSError:
        return {}


@contextlib.contextmanager
def _changing() -> Iterator[dict[str, dict]]:
    """The index, to change and `_save`: one program at a time, or two clicks in the studio would lose one of them."""
    p = index_path()
    with file_lock(p.with_name(f".{p.name}.lock")):
        yield _read()


def _save(takes: dict[str, dict]) -> None:
    p = index_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=".hidden-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"schema": INDEX_SCHEMA, "takes": takes}, f, indent=2, sort_keys=True)
            f.write("\n")
        replace_shared(Path(tmp), p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def hidden_set() -> set[str]:
    """The resolved paths of every hidden take (one read, for listing many takes)."""
    return set(_load())


def is_hidden(take: Path) -> bool:
    return _key(take) in _load()


def hide(take: Path, now: float | None = None) -> dict:
    """Record the take as hidden (idempotent). ``{take, hidden: True, changed}``."""
    k = _key(take)
    if k in _load():
        return {"take": Path(take).name, "hidden": True, "changed": False}
    with _changing() as takes:
        changed = k not in takes
        if changed:
            takes[k] = {"hidden_at": round(time.time() if now is None else now, 3)}
            _save(takes)
    return {"take": Path(take).name, "hidden": True, "changed": changed}


def unhide(take: Path) -> dict:
    """Bring the card back (idempotent). ``{take, hidden: False, changed}``."""
    if _key(take) not in _read():
        return {"take": Path(take).name, "hidden": False, "changed": False}
    with _changing() as takes:
        changed = takes.pop(_key(take), None) is not None
        if changed:
            _save(takes)
    return {"take": Path(take).name, "hidden": False, "changed": changed}


def list_hidden(under: Path | None = None) -> list[str]:
    """Hidden take paths, only those under ``under`` when given."""
    keys = sorted(_load())
    if under is None:
        return keys
    root = _key(under)
    return [k for k in keys if k == root or k.startswith(root + os.sep)]
