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
from collections.abc import Callable, Generator
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any

from .cache import read_text_shared
from .contract import RushesError

# A [[list of tables]] ends the table before it too. Its name is read as "[name]", so it is never taken for a table.
_HEADER = re.compile(r"^\s*\[\s*([^\[\]]+?|\[[^\[\]]+\])\s*\]\s*(#.*)?$")


@contextmanager
def alone(path: Path) -> Generator[None]:
    """One change of a profile at a time: two at once (two pages, a page and a command) both end up in the file."""
    from .cache import file_lock  # noqa: PLC0415
    from .profile_history import history_dir  # noqa: PLC0415

    folder = history_dir(path)
    folder.mkdir(parents=True, exist_ok=True)
    with file_lock(folder / ".lock"):
        yield


def toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):  # as JSON, but TOML has no surrogate pairs: an emoji is one \U escape
        return '"' + "".join(_char(c) for c in v) + '"'
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):  # an entry of [transitions]: one line, as people write it
        return "{ " + ", ".join(f"{toml_key(k)} = {toml_value(x)}" for k, x in v.items()) + " }" if v else "{}"
    raise RushesError("usage", f"cannot write {v!r} into a profile", fix="set the value by hand")


def toml_key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else toml_value(k)


_WORDS = re.compile(
    r'''"""(?:\\.|[^\\])*?"""+|'{3}.*?'{3,}|"(?:\\.|[^"\\\n])*"|'[^'\n]*'|(#[^\n]*)''', re.DOTALL
)  # a text of any kind, or a comment


def _comment(*lines: str) -> str:
    """The comments behind a value on its line (or lines), with the space before them. A # inside a text is none."""
    return "".join(f"  {m[1].rstrip()}" for m in _WORDS.finditer("\n".join(lines)) if m[1])


def _until(lines: list[str], i: int) -> int:
    """The line after the value that starts on line ``i``: a list, or a text, can stand on several."""
    for end in range(i + 1, len(lines) + 1):
        try:
            tomllib.loads("\n".join(lines[i:end]))
        except tomllib.TOMLDecodeError:
            continue
        return end
    return i + 1


def _save(path: Path, text: str, seen: str) -> None:
    """Write the file whole, with the line ends it had. ``seen``: what it said when it was read; a file that was replaced
    since (a whole new profile under its name, which waits for nobody) is left alone."""
    from .cache import atomic_write  # noqa: PLC0415

    if read_text_shared(path) != seen:
        raise RushesError("usage", f"{path.name} was replaced at the same moment", fix="look at it, then change it again")
    crlf = path.is_file() and b"\r\n" in path.read_bytes()
    with atomic_write(path) as tmp:
        Path(tmp).write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))


def _ours(path: Path) -> None:
    """Refuse a file that came from somebody else: its versions never change."""
    from .profiles import hub_ref, shared_file  # noqa: PLC0415

    if ref := hub_ref(path):
        raise RushesError(
            "usage",
            f"{ref} is a shared style, and its versions never change",
            fix=f"make your own: rushes profile new my-style --extends hub:{ref}, then change that",
        )
    if shared_file(path):
        raise RushesError("usage", f"{path.name} is a shared style", fix="import it (rushes profile import), then change yours")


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


def _headers(lines: list[str]) -> dict[int, str]:
    """Line -> the name of the table that starts there. A line of a list, or of a text, that only looks like one is none."""
    text = "\n".join(lines)
    bare = _WORDS.sub(lambda m: re.sub(r"[^\n]", "x", m[0]), text).split("\n")  # no bracket of a text or a comment counts
    inside = {text.count("\n", 0, m.end()) for m in _WORDS.finditer(text) if "\n" in m[0]}  # a text ends there
    out, depth = {}, 0
    for i, line in enumerate(lines):
        if not depth and i not in inside and bare[i].lstrip().startswith("[") and (m := _HEADER.match(line)):
            out[i] = m.group(1).strip()
        depth += bare[i].count("[") - bare[i].count("]")
    return out


def _set_in_table(lines: list[str], table: str | None, name: str, value: str) -> list[str]:
    """``lines`` with ``name = value`` in ``table`` (None: the top level, before the first header)."""
    start, heads = 0, _headers(lines)
    if table is not None:
        hdr = next((i for i, name_ in heads.items() if name_ == table), None)
        if hdr is None:
            tail = [""] if lines and lines[-1].strip() else []
            return [*lines, *tail, f"[{table}]", f"{name} = {value}"]
        start = hdr + 1
    end = next((i for i in heads if i >= start), len(lines))
    pat = _name_re(name)
    for i in range(start, end):
        if pat.match(lines[i]):
            to = _until(lines, i)
            return [*lines[:i], f"{name} = {value}{_comment(*lines[i:to])}", *lines[to:]]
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
) -> None:
    """Verify the entire batch in memory before replacing the profile once; the old file goes into the profile's
    history first (``rushes.profile_history``, with ``reason``)."""
    from .profile_history import snapshot  # noqa: PLC0415

    path = Path(path)
    _ours(path)
    with alone(path):
        text = read_text_shared(path)
        seen = text
        for key, value, provenance in changes:
            text = _edit(path, text, key, value, provenance, lock, effective_locks)
        snapshot(path, reason)
        _save(path, text, seen)


def unset_keys(path: Path, keys: list[str], *, reason: str) -> None:
    """Take ``keys`` and their provenance out of the profile file, so that what it builds on holds again. Verified before
    it is written; the old file goes into the profile's history."""
    from .profile_history import snapshot  # noqa: PLC0415

    path = Path(path)
    _ours(path)
    with alone(path):
        text = read_text_shared(path)
        before, lines = tomllib.loads(text), text.splitlines()
        for k in keys:
            table, _, name = k.rpartition(".")
            lines = _drop(_drop(lines, table or None, name), "provenance", json.dumps(k))
        new = "\n".join(lines) + "\n"
        try:
            after = tomllib.loads(new)
        except tomllib.TOMLDecodeError:
            after = {}
        told = {k: v for k, v in (before.get("provenance") or {}).items() if k not in keys}
        left = {k: v for k, v in _flat(before).items() if not any(k == x or k.startswith(f"{x}.") for x in keys)}
        if _flat(after) != left or (after.get("provenance") or {}) != told:
            raise RushesError(
                "usage",
                f"{path.name}: cannot take {', '.join(keys)} out by line edits",
                fix="take them out by hand",
                file=str(path),
            )
        snapshot(path, f"{reason}: {', '.join(keys)}")
        _save(path, new, text)


def _edit(path: Path, text: str, key: str, value: Any, provenance: str, lock: bool, effective_locks: tuple[str, ...]) -> str:
    before = tomllib.loads(text)
    table, _, name = key.rpartition(".")
    lines = _put_line(text.splitlines(), table or None, name, toml_value(value))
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
    want = {k: v for k, v in _flat(before).items() if not k.startswith(f"{key}.")}  # a table is replaced whole
    want |= (_flat(value, f"{key}.") if isinstance(value, dict) else {key: value}) | ({"locks": locks} if lock else {})
    got = _flat(after)
    if got != want or (after.get("provenance") or {}) != (before.get("provenance") or {}) | {key: provenance}:
        raise RushesError("usage", f"{path.name}: {key} did not read back as written", fix=fix, file=str(path))
    return new


# ------------------------------------------------------------------------------------------------ the rules of a style
OFF = "style.off"  # a rule that is switched off: its key with its value, so it can come back


def _drop(lines: list[str], table: str | None, name: str) -> list[str]:
    """``lines`` without ``name`` in ``table``, also where it stands as a table of its own (``[transitions.cut]``). The
    comments on lines of their own stay."""
    now, pat, out, skip, heads = None, _name_re(name), [], 0, _headers(lines)
    own = f"{table}.{name}" if table else name
    for i, line in enumerate(lines):
        if i < skip:
            continue
        if i in heads:
            now = heads[i]
        elif now == table and pat.match(line):
            skip = _until(lines, i)
            continue
        if now == own and line.strip() and not line.lstrip().startswith("#"):
            continue
        out.append(line)
    return out


def _own_table(lines: list[str], key: str) -> bool:
    return key in _headers(lines).values()


def _put_line(lines: list[str], table: str | None, name: str, value: str) -> list[str]:
    """``_set_in_table``, also where ``name`` stood as a table of its own: the one line takes its place."""
    if _own_table(lines, f"{table}.{name}" if table else name):
        value += _said(lines, table, name)
        lines = _drop(lines, table, name)
    return _set_in_table(lines, table, name, value)


def _said(lines: list[str], table: str | None, name: str) -> str:
    """The comment behind ``name`` in ``table``: it goes with a rule that is switched off, and comes back with it. Of a
    table of its own, the comments behind its header and its values; those on lines of their own stay where they are."""
    now, pat, own, words, heads = None, _name_re(name), f"{table}.{name}" if table else name, "", _headers(lines)
    for i, line in enumerate(lines):
        if i in heads:
            now = heads[i]
        elif now == table and pat.match(line):
            return _comment(*lines[i : _until(lines, i)])
        if now == own and not line.lstrip().startswith("#"):
            words += _comment(line)
    return words


def _put(doc: dict, key: str, value: Any) -> None:
    """``key`` = ``value`` in a parsed profile (None: gone)."""
    *path, name = key.split(".")
    for part in path:
        doc = doc.setdefault(part, {})
    if value is None:
        doc.pop(name, None)
    else:
        doc[name] = value


def _full(d: dict) -> dict:
    """``d`` without the tables that hold nothing."""
    return {k: x for k, v in d.items() if (x := _full(v) if isinstance(v, dict) else v) != {}}


def set_rules(
    path: Path,
    rules: dict[str, tuple[str, Any, str] | None],
    *,
    lists: dict[str, Callable[[list[str]], list[str]]] | None = None,
    inside: bool = False,
    reason: str,
) -> None:
    """Write whole rules in one go: key -> ``("on", value, provenance)``, ``("off", value, provenance)`` (kept under
    ``[style.off]``, so what the profile builds on holds meanwhile) or None (gone). ``lists``: what becomes of the file's
    own ``locks`` and ``style.choose``. ``inside``: the caller is ``alone`` already. The result is parsed back and must
    hold exactly that and everything else as it was, or nothing is written; the old file goes into the history first."""
    from .profile_history import snapshot  # noqa: PLC0415

    path = Path(path)
    _ours(path)
    with nullcontext() if inside else alone(path):
        text = read_text_shared(path)
        lines, want = text.splitlines(), tomllib.loads(text)
        for key, rule in rules.items():
            table, _, name = key.rpartition(".")
            state, value, why = rule or ("", None, "")
            held, home = json.dumps(key), table or None
            words = _said(lines, OFF, held) or _said(lines, home, name)
            if state == "on":
                fresh = "" if _said(lines, home, name) else words
                lines = _put_line(lines, home, name, toml_value(value) + fresh)
            else:
                lines = _drop(lines, home, name)
            off = _drop(lines, OFF, held)
            if state == "off":
                off = _set_in_table(off, OFF, held, toml_value(value) + words)
            lines = _set_in_table(off, "provenance", held, toml_value(why)) if rule and why else _drop(off, "provenance", held)
            _put(want, key, value if state == "on" else None)
            want.setdefault("style", {}).setdefault("off", {}).pop(key, None)
            want.setdefault("provenance", {}).pop(key, None)
            if state == "off":
                want["style"]["off"][key] = value
            if rule and why:
                want["provenance"][key] = why
        for key, change in (lists or {}).items():
            table, _, name = key.rpartition(".")
            now = want.get(table, {}).get(name) if table else want.get(name)
            _put(want, key, items := change(list(now or [])))
            lines = _set_in_table(lines, table or None, name, toml_value(items))
        new = "\n".join(lines) + "\n"
        try:
            got = tomllib.loads(new)
        except tomllib.TOMLDecodeError:
            got = None
        if got is None or _full(got) != _full(want):
            named = ", ".join([*rules, *(lists or {})])
            raise RushesError(
                "usage", f"{path.name}: cannot change {named} by line edits", fix="change it in the file", file=str(path)
            )
        snapshot(path, reason)
        _save(path, new, text)
