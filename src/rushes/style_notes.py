"""Style notes to profile values (``rushes profile notes``), with the mapping shown.

A creator describes their house style in plain words ("tight cuts, big bold captions, no music"). The notes are split
into phrases (at sentence ends, commas, semicolons, new lines and "and" / "but"), and each phrase is mapped in two
layers:

1. The phrasebook (``data/style_phrases.toml``) runs first and needs no model: every pattern that matches a phrase
   proposes its key (``set``, ``at_most``, ``at_least``, ``mul``, ``add`` or ``fewer`` on the current value, kept
   inside the schema's bounds).
2. The LLM port (``[llm]``, any provider, local first) maps the phrases the phrasebook missed, given the keys a take
   may set and their current values. ``[llm] provider = "none"`` skips it; those phrases stay ``unmapped``.

Invariants:

- ``propose`` is read-only: it returns rows ``{phrase, key, current, proposed, why, source}`` and writes nothing.
- Every proposed value passes ``profiles.value_errors``; a model value that does not is dropped with a warning.
- A key in ``locks`` is never proposed; the row goes to ``blocked_by_lock``.
- One row per key: the first phrase that moves a key wins; a later phrase moving it elsewhere is a ``conflict``.
- A value equal to the current one is listed under ``unchanged``, not as a row.
- A match right after a negation ("don't", "not", "never") that the pattern does not hold itself is no match: such a
  phrase is ``unmapped``, never guessed the wrong way round.
"""

from __future__ import annotations

import re
import tomllib
from functools import cache
from pathlib import Path
from typing import Any

from .notes import normal, style_value

PHRASEBOOK = Path(__file__).resolve().parent / "data" / "style_phrases.toml"
OPS = ("set", "at_most", "at_least", "mul", "add", "fewer")
MAX_NOTES_CHARS = 8000  # notes are a few sentences; a longer file is refused, not truncated
_SPLIT = re.compile(r"[.;,!?\n]+|\s+(?:and|but|plus|also)\s+")
_NEGATION = re.compile(r"\b(?:no|not|don'?t|never|without|zero)\b")
NEGATION_REACH = 24  # characters: a negation ending this close before a match negates it ("i don't want big captions")


@cache
def phrasebook() -> tuple[dict, ...]:
    """The phrasebook entries with compiled patterns; a bad entry is an error naming it."""
    raw = tomllib.loads(PHRASEBOOK.read_text())["phrase"]
    out = []
    for i, e in enumerate(raw):
        if e.get("op") not in OPS or not all(k in e for k in ("pattern", "key", "value", "why")):
            raise ValueError(f"{PHRASEBOOK.name}: phrase {i + 1} needs pattern, key, op ({'/'.join(OPS)}), value and why")
        out.append({**e, "re": re.compile(e["pattern"])})
    return tuple(out)


def phrases(text: str) -> list[str]:
    """The notes split into phrases, lower-cased, in order, without empty ones or repeats."""
    parts = (p.strip(" -*\t\"'()") for p in _SPLIT.split(normal(text)))
    return list(dict.fromkeys(p for p in parts if p))


def _bounds(key: str) -> tuple[float | None, float | None]:
    from .feedback import _bounds as bounds  # noqa: PLC0415

    return bounds(key)


def value(entry: dict, current: Any) -> Any:
    """The proposed value of a phrasebook entry, from the profile's ``current`` value."""
    op, v = entry["op"], entry["value"]
    if op == "at_most":
        return v if not isinstance(current, (int, float)) or isinstance(current, bool) or current > v else current
    if op == "at_least":
        return v if not isinstance(current, (int, float)) or isinstance(current, bool) or current < v else current
    if op in ("mul", "add", "fewer") and (isinstance(current, bool) or not isinstance(current, (int, float))):
        raise ValueError(f"{entry['key']}: {op} needs a number, the profile has {current!r}")
    return style_value(entry["key"], op, v, current, _bounds(entry["key"]))


def map_phrase(phrase: str) -> list[dict]:
    """Every phrasebook entry that matches ``phrase``, at most one per key (the first in the file). A match right after
    a negation ("not big captions") is no match: only a pattern that holds the negation itself counts."""
    negs = [n.span() for n in _NEGATION.finditer(phrase)]
    seen: dict[str, dict] = {}
    for e in phrasebook():
        if e["key"] in seen or not (m := e["re"].search(phrase)):
            continue
        if any(m.start() - NEGATION_REACH <= b <= m.start() for _a, b in negs):  # "not" just before the match
            continue
        seen[e["key"]] = e
    return list(seen.values())


def propose(prof: Any, text: str, provider: Any = None) -> dict:
    """Map style notes onto ``prof``. Returns ``{rows, unmapped, unchanged, conflicts, blocked_by_lock, warnings,
    phrases}``; writes nothing."""
    from .profile_proposal import locked  # noqa: PLC0415
    from .profiles import value_errors  # noqa: PLC0415

    if len(text) > MAX_NOTES_CHARS:
        raise ValueError(f"style notes hold at most {MAX_NOTES_CHARS} characters, got {len(text)}")
    ps = phrases(text)
    rows: dict[str, dict] = {}
    unchanged: list[dict] = []
    conflicts: list[dict] = []
    unmapped: list[str] = []
    warnings: list[str] = []

    def add(row: dict) -> None:
        key = row["key"]
        if key in rows:
            if rows[key]["proposed"] != row["proposed"]:
                conflicts.append({**row, "kept": rows[key]["phrase"]})
            return
        if row["proposed"] == row["current"]:
            unchanged.append(row)
            return
        rows[key] = row

    for p in ps:
        hits = map_phrase(p)
        if not hits:
            unmapped.append(p)
            continue
        for e in hits:
            cur = prof.get(e["key"])
            try:
                new = value(e, cur)
            except ValueError as err:
                warnings.append(f'"{p}": {err}')
                continue
            if errs := value_errors(prof, {e["key"]: new}):
                warnings.append(f'"{p}": {e["key"]} = {new!r} does not validate ({"; ".join(errs)})')
                continue
            add({"phrase": p, "key": e["key"], "current": cur, "proposed": new, "why": e["why"], "source": "phrasebook"})
    if unmapped and provider is not None:
        got, warn = _ask_model(prof, unmapped, provider)
        warnings += warn
        for row in got:
            add(row)
        mapped = {r["phrase"] for r in got}
        unmapped = [p for p in unmapped if p not in mapped]
    open_rows, blocked = locked(prof, list(rows.values()))
    return {
        "phrases": ps,
        "rows": open_rows,
        "unmapped": unmapped,
        "unchanged": unchanged,
        "conflicts": conflicts,
        "blocked_by_lock": blocked,
        "warnings": warnings,
    }


def _schema(phrases_: list[str]) -> dict:
    return {
        "type": "object",
        "required": ["rows"],
        "properties": {
            "rows": {
                "type": "array",
                "maxItems": 40,
                "items": {
                    "type": "object",
                    "required": ["phrase", "key", "value", "why"],
                    "properties": {
                        "phrase": {"type": "string", "enum": phrases_},
                        "key": {"type": "string"},
                        "value": {},
                        "why": {"type": "string", "maxLength": 200},
                    },
                },
            }
        },
    }


def _ask_model(prof: Any, unmapped: list[str], provider: Any) -> tuple[list[dict], list[str]]:
    """Rows for the phrases the phrasebook missed, from the LLM port; each value checked against the schema."""
    from .feedback import _short  # noqa: PLC0415
    from .llm import LLMError, ask_json  # noqa: PLC0415
    from .profiles import value_errors  # noqa: PLC0415
    from .setkeys import SAFE_SET_KEYS  # noqa: PLC0415

    if not getattr(provider, "enabled", False):
        return [], ['no LLM provider ([llm] provider = "none"): phrases the phrasebook misses stay unmapped']
    system = (
        "You map a video creator's description of their house style onto profile keys of a video editor. Use only "
        "keys from the list, with a value of the same type as the current one. A phrase that names no setting maps to "
        'nothing: leave it out. Reply with JSON only: {"rows": [{"phrase": "...", "key": "...", "value": ..., '
        '"why": "one line"}]}'
    )
    user = "Profile keys (key=current value):\n" + "\n".join(f"{k}={_short(prof.get(k))}" for k in sorted(SAFE_SET_KEYS))
    user += "\n\nPhrases:\n" + "\n".join(f"- {p}" for p in unmapped)

    def check(d: dict) -> list[str]:
        errs = []
        for r in d["rows"]:
            if r["key"] not in SAFE_SET_KEYS:
                errs.append(f"{r['key']}: not in the key list")
            else:
                errs += value_errors(prof, {r["key"]: r["value"]})
        return errs

    try:
        r = ask_json(provider, system, user, _schema(unmapped), check)
    except LLMError as e:
        return [], [f"the model gave no valid mapping ({e}); those phrases stay unmapped"]
    return [
        {"phrase": x["phrase"], "key": x["key"], "current": prof.get(x["key"]), "proposed": x["value"], "why": x["why"]}
        | {"source": "model"}
        for x in r["rows"]
    ], []


def text_report(d: dict) -> str:
    """The mapping for a person: you said X, so key Y goes from A to B."""
    import json  # noqa: PLC0415

    j = lambda v: json.dumps(v)  # noqa: E731
    lines = [
        f'you said "{r["phrase"]}", so {r["key"]} goes from {j(r["current"])} to {j(r["proposed"])}: {r["why"]}'
        for r in d["rows"]
    ]
    lines += [f'already: "{r["phrase"]}": {r["key"]} is {j(r["current"])}' for r in d["unchanged"]]
    lines += [f'conflict: "{r["phrase"]}" would set {r["key"]} to {j(r["proposed"])}; kept "{r["kept"]}"' for r in d["conflicts"]]
    lines += [
        f'blocked_by_lock: "{r["phrase"]}" would set {r["key"]} to {j(r["proposed"])} (locked)' for r in d["blocked_by_lock"]
    ]
    lines += [f'unmapped: "{p}"' for p in d["unmapped"]]
    if not lines:
        lines = ["no phrases in the notes"]
    if "written" in d:
        lines.append(f"wrote {len(d['written'])} key(s) into {d['file']}" if d["written"] else "wrote nothing")
    elif d["rows"]:
        lines.append("nothing written: add --write (and --accept key1,key2 to take only some rows)")
    return "\n".join(lines)
