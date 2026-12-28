"""Set one key in a profile file by editing its text, so the creator's comments and layout stay as they were.

``set_key(path, "captions.size", 0.05, provenance="...")`` replaces the key's line in its table (or adds it at the end
of the table, or adds the table), records ``"captions.size" = "<provenance>"`` in ``[provenance]`` and, with
``lock``, adds the key to the top-level ``locks`` list. The result is parsed back: every other value must be
unchanged and the three written ones must read back exactly, or nothing is written (a profile laid out in a way
this line editor cannot follow, such as the key inside an inline table, is a usage error with the fix). Before the
file is replaced, the old one goes into the profile's history (``rushes.profile_history``).
"""

from __future__ import annotations

import json
import re
import tomllib
import unicodedata
from pathlib import Path
from typing import Any

from . import subtitles
from .cache import read_text_shared
from .contract import RushesError

_HEADER = re.compile(r"^\s*\[\s*([^\[\]]+?)\s*\]\s*(#.*)?$")


def toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):  # as JSON, but TOML has no surrogate pairs: an emoji is one \U escape
        return '"' + "".join(_char(c) for c in v) + '"'
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    raise RushesError("usage", f"cannot write {v!r} into a profile", fix="set the value by hand")


def _char(c: str) -> str:
    if c == "\x7f":  # JSON leaves it as it is, TOML does not take it
        return "\\u007f"
    return json.dumps(c)[1:-1] if ord(c) < 0x10000 else f"\\U{ord(c):08x}"


def _one_line(text: str) -> bool:
    """No line break, no control character, and nothing that cannot be written as UTF-8."""
    return not any(unicodedata.category(c) in ("Cc", "Cs", "Zl", "Zp") for c in text)


def one_line(name: str) -> str:
    """The name of a profile, which also stands in a comment of its file: refused when it could end that line."""
    if not _one_line(name):
        raise RushesError("usage", f"{name!r} cannot be the name of a profile", fix="use letters, digits, - and _")
    return name


def comment(text: str) -> str:
    """``text`` as part of a comment: what could end the line is escaped."""
    return text if _one_line(text) else toml_value(text)


def _flat(d: dict, pre: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        if not pre and k == "provenance":
            continue  # checked on its own
        if isinstance(v, dict):
            out |= _flat(v, f"{pre}{k}.")
        else:
            out[f"{pre}{k}"] = v
    return out


def _name_re(name: str) -> re.Pattern:
    q = re.escape(name)
    return re.compile(rf'^\s*(?:{q}|"{q}"|\'{q}\')\s*=')


def _set_in_table(lines: list[str], table: str | None, name: str, value: str) -> list[str]:
    """``lines`` with ``name = value`` in ``table`` (None: the top level, before the first header)."""
    start, end = 0, len(lines)
    if table is not None:
        hdr = next((i for i, ln in enumerate(lines) if (m := _HEADER.match(ln)) and m.group(1).strip() == table), None)
        if hdr is None:
            tail = [""] if lines and lines[-1].strip() else []
            return [*lines, *tail, f"[{table}]", f"{name} = {value}"]
        start = hdr + 1
    end = next((i for i in range(start, len(lines)) if _HEADER.match(lines[i])), len(lines))
    pat = _name_re(name)
    for i in range(start, end):
        if pat.match(lines[i]):
            return [*lines[:i], f"{name} = {value}", *lines[i + 1 :]]
    at = end
    while at > start and not lines[at - 1].strip():
        at -= 1  # after the table's last line, before its trailing blank lines
    return [*lines[:at], f"{name} = {value}", *lines[at:]]


def set_key(path: Path, key: str, value: Any, *, provenance: str, lock: bool = True) -> None:
    """Write ``key = value`` into the profile file ``path`` with its provenance (and lock). Verified before it is
    written; atomic."""
    set_keys(path, [(key, value, provenance)], lock=lock)


def set_keys(
    path: Path,
    changes: list[tuple[str, Any, str]],
    *,
    lock: bool = True,
    effective_locks: tuple[str, ...] = (),
    reason: str = "a Rushes edit",
    keep_choice: bool = False,
) -> None:
    """Verify the entire batch in memory before replacing the profile once; the old file goes into the profile's
    history first (``rushes.profile_history``, with ``reason``). ``keep_choice``: a caption setting does not also turn the
    subtitles on (``subtitles.to_keep``)."""
    from .cache import atomic_write  # noqa: PLC0415
    from .profile_history import snapshot  # noqa: PLC0415
    from .profiles import hub_ref, shared_file  # noqa: PLC0415

    path = Path(path)
    if ref := hub_ref(path):
        raise RushesError(
            "usage",
            f"{ref} is a shared style, and its versions never change",
            fix=f"make your own: rushes profile new my-style --extends hub:{ref}, then change that",
        )
    if shared_file(path):
        raise RushesError("usage", f"{path.name} is a shared style", fix="import it (rushes profile import), then change yours")
    text = read_text_shared(path)
    keys = [k for k, _, _ in changes]
    gone = subtitles.replaces(keys)
    said = subtitles.to_keep(path, keys) if keep_choice else ""
    if removed := gone & _flat(tomllib.loads(text)).keys():
        text = _without(path, text, sorted(removed))
    for key, value, provenance in changes:
        if key in gone:
            continue
        text = _edit(path, text, key, value, provenance, lock, effective_locks)
    if said:  # not locked: nobody asked for it
        text = _edit(path, text, subtitles.KEY, said, subtitles.PRESERVED, False, ())
    snapshot(path, reason)
    with atomic_write(path) as tmp:
        Path(tmp).write_text(text, encoding="utf-8")


def unset_keys(path: Path, keys: list[str], *, reason: str) -> None:
    """Take ``keys`` and their provenance out of the profile file, so that what it builds on holds again. Verified before
    it is written; the old file goes into the profile's history."""
    from .cache import atomic_write  # noqa: PLC0415
    from .profile_history import snapshot  # noqa: PLC0415

    path = Path(path)
    new = _without(path, read_text_shared(path), keys)
    snapshot(path, f"{reason}: {', '.join(keys)}")
    with atomic_write(path) as tmp:
        Path(tmp).write_text(new, encoding="utf-8")


def _without(path: Path, text: str, keys: list[str]) -> str:
    before, lines, table = tomllib.loads(text), [], ""
    gone = {("provenance", json.dumps(k)) for k in keys} | {tuple(k.rpartition(".")[::2]) for k in keys}
    for line in text.splitlines():
        if m := _HEADER.match(line):
            table = m[1]
        name = line.partition("=")[0].strip()
        if (table, name) not in gone:
            lines.append(line)
    new = "\n".join(lines) + "\n"
    try:
        after = tomllib.loads(new)
    except tomllib.TOMLDecodeError:
        after = {}
    told = {k: v for k, v in (before.get("provenance") or {}).items() if k not in keys}
    if _flat(after) != {k: v for k, v in _flat(before).items() if k not in keys} or (after.get("provenance") or {}) != told:
        raise RushesError(
            "usage", f"{path.name}: cannot take {', '.join(keys)} out by line edits", fix="take them out by hand", file=str(path)
        )
    return new


def _edit(path: Path, text: str, key: str, value: Any, provenance: str, lock: bool, effective_locks: tuple[str, ...]) -> str:
    before = tomllib.loads(text)
    table, _, name = key.rpartition(".")
    lines = text.splitlines()
    lines = _set_in_table(lines, table or None, name, toml_value(value))
    lines = _set_in_table(lines, "provenance", json.dumps(key), json.dumps(provenance))
    locks = sorted({*effective_locks, *before.get("locks", []), key}) if lock else before.get("locks")
    if lock:
        lines = _set_in_table(lines, None, "locks", toml_value(locks))
    new = "\n".join(lines) + "\n"
    fix = f"set {key} in {path.name} by hand, and add it to locks and [provenance]"
    try:
        after = tomllib.loads(new)
    except tomllib.TOMLDecodeError as e:
        raise RushesError("usage", f"{path.name}: cannot add {key} by line edits ({e})", fix=fix, file=str(path)) from None
    want = _flat(before) | {key: value} | ({"locks": locks} if lock else {})
    got = _flat(after)
    if got != want or (after.get("provenance") or {}) != (before.get("provenance") or {}) | {key: provenance}:
        raise RushesError("usage", f"{path.name}: {key} did not read back as written", fix=fix, file=str(path))
    return new
