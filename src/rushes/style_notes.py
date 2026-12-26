"""Style notes to profile values (``rushes profile notes``), with the mapping shown.

A creator describes their house style in plain words ("tight cuts, big bold captions, no music"). The notes are split
into phrases (at sentence ends, commas, semicolons, new lines and "and" / "but"), and each phrase is mapped in two
layers:

1. The phrasebook (``data/style_phrases.toml``) runs first and needs no model: every pattern that matches a phrase
   proposes its key (``set``, ``at_most``, ``at_least``, ``mul``, ``add`` or ``fewer`` on the current value, kept
   inside the schema's bounds).
2. The LLM port (``[llm]``, any provider, local first) maps the phrases the phrasebook missed onto ``MODEL_KEYS``,
   given what each key does and its current value. ``[llm] provider = "none"`` skips it; those phrases stay
   ``unmapped``. The reply is small on purpose (a phrase number, a key, a value) and has ``MODEL_SECONDS`` in all, so a
   slow local model can neither run into its token limit in the middle of the JSON nor keep a person waiting.

Invariants:

- ``propose`` is read-only: it returns rows ``{phrase, key, label, current, proposed, why, source, sure}`` and writes
  nothing. ``sure`` is False for every model row: the person ticks it, it is never taken for granted.
- ``approved`` turns the rows a person approved back into rows to write: the values they saw, never asked for again.
- Every proposed value passes ``profiles.value_errors``; a model value that does not is dropped with a warning.
- A key in ``locks`` is never proposed; the row goes to ``blocked_by_lock``.
- One row per key: the first phrase that moves a key wins; a later phrase moving it elsewhere is a ``conflict``.
- A value equal to the current one is listed under ``unchanged``, not as a row.
- Dislikes keep their lists across "and" and "and also" until a new request starts. Transition exceptions also
  stay together across commas. An unclear exception leaves the whole rule unset.
- A match right after a negation ("don't", "never", "avoid", "I hate") that the pattern does not hold itself is no match: such a
  phrase is ``unmapped``, never guessed the wrong way round. Nor is one right after "almost" ("almost no music").
- Every phrase ends up in a row, ``unchanged``, ``conflicts``, ``blocked_by_lock`` or ``unmapped``: none is dropped.
"""

from __future__ import annotations

import re
import shlex
import time
import tomllib
from collections.abc import Iterable
from functools import cache
from pathlib import Path
from typing import Any

from .contract import RushesError
from .notes import normal, style_value

PHRASEBOOK = Path(__file__).resolve().parent / "data" / "style_phrases.toml"
OPS = ("set", "at_most", "at_least", "mul", "add", "fewer")
MAX_NOTES_CHARS = 8000  # notes are a few sentences; a longer file is refused, not truncated
MAX_ASK = 80  # phrases one model call is asked about; the rest are listed as unmapped, with a warning
MODEL_ROWS = 20  # rows one reply may hold (about 25 tokens each, so MODEL_TOKENS always holds the whole reply)
MODEL_TOKENS = 800
MODEL_SECONDS = 60.0  # for the whole question, every tier included
ABOUT_CHARS = 160
_WRAPPED = 60  # characters: a line this long that goes on in lower case was wrapped, it is not the end of a phrase
_SPLIT = re.compile(r"[;!?\n]+|(?<!\d)\.|\.(?!\d)|\s+(?:but|plus|also)\s+")
_EXCEPT = re.compile(r"(?:\s*[,;:—–-]\s*|\s+)except(?: for)?\s+")
_NEW_WISH = re.compile(
    r"\b(?:(?:^|(?:i|we)(?:'d)? )(?:would )?(?:really )?(?:want|prefer|like|love)|(?:please )?(?:use|add|keep|make|give me))\b"
)
_ALMOST = re.compile(r"\b(?:almost|nearly|practically|hardly|barely)\s+$")
_NEGATION = re.compile(r"\b(?:no|not|don'?t|didn'?t|doesn'?t|shouldn'?t|wouldn'?t|never|without|zero)\b")
# These are about the very next words: "I hate dissolves: hard cuts only" still asks for hard cuts.
_NEXT = (
    r"\s*[:-]?(?:\s+(?:the|any|all|these|those|this|that|my|a|an|of|using|having|adding|really|very|so|such|too|overly))*"
    r"\s+[\"'“]?$"
)
_AVOID = r"\b(?:avoid(?:s|ing)?|skip|stop|get rid of|no more|too(?: many| much)?|instead of|rather than)\b"
_DISLIKE = re.compile(
    r"\b(?:hat(?:e|es|ed|ing)|dislik(?:e|es|ed)|detest|loathe|(?:can'?t|cannot) (?:stand|bear))\b\s*:?"
    r"(?:(?!\b(?:so use|instead use|i want|i prefer|i like|please use)\b)[^:])*$"
    r"|" + _AVOID + _NEXT
)
_FEWER = re.compile(r"\b(?:fewer|less)" + _NEXT)
_BACKGROUND = re.compile(r"\b(?:background|under)\b")  # "less background music" is a wish of its own
NEGATION_REACH = 24  # characters: a negation ending this close before a match negates it ("i don't want big captions")

# What a model may propose from a description of a style: the creative choices of SAFE_SET_KEYS a person would name in
# words (never fades, thresholds or work sizes, which only made the question long and the answers odd).
MODEL_KEYS = (
    *("cut.max_pause", "cut.key_pause", "cut.lead_in", "cut.tail", "retakes.enabled"),
    *("captions.mode", "captions.size", "captions.bold", "captions.lines", "captions.max_chars", "captions.position"),
    *("captions.highlight", "captions.box", "captions.clean_repeats"),
    *("moves.style", "moves.max_per_min", "intro.place", "chapters.strip", "plan.chapters"),
    *("sound.music", "sound.music_mood", "sound.music_under_db", "sound.music_where", "sound.ambience"),
    *("sound.sfx", "sound.sfx_max_per_min", "audio.warmth", "audio.denoise"),
    *("graphics.enabled", "graphics.chapter_cards", "graphics.link_cards", "graphics.subscribe", "graphics.hold"),
    *("bokeh.enabled", "bokeh.strength", "skin.enabled", "skin.strength", "picture.exposure", "picture.denoise"),
    *("transitions.style", "shorts.count", "shorts.min_s", "shorts.max_s", "thumbnails.count"),
)


@cache
def phrasebook() -> tuple[dict, ...]:
    """The phrasebook entries with compiled patterns; a bad entry is an error naming it."""
    raw = tomllib.loads(PHRASEBOOK.read_text(encoding="utf-8"))["phrase"]
    out = []
    for i, e in enumerate(raw):
        if e.get("op") == "none" and "pattern" in e:
            out.append({**e, "key": "", "re": re.compile(e["pattern"])})
            continue
        if e.get("op") not in OPS or not all(k in e for k in ("pattern", "key", "value", "why")):
            raise ValueError(f"{PHRASEBOOK.name}: phrase {i + 1} needs pattern, key, op ({'/'.join(OPS)}), value and why")
        out.append({**e, "re": re.compile(e["pattern"])})
    return tuple(out)


def _wishes(clause: str) -> Iterable[str]:
    """Keep a list with the words that govern it until a new request starts."""
    parts = iter(re.split(r"( and |,\s*)", clause.strip(" ,")))
    first = next(parts)
    for separator in parts:
        item = next(parts)
        if " except " in first:
            hits = _entries(item)
            together = any(e["key"].startswith("transitions.") for e in hits) if hits else not _DISLIKE.search(item)
        else:
            together = separator == " and " and not _NEW_WISH.match(item) and _unwanted(first)
        if together:
            first += " and " + item
        else:
            yield first
            first = item
    yield first


def _unwanted(phrase: str) -> bool:
    lead = phrase.partition(" and ")[0]
    return bool((_DISLIKE.search(lead) or re.search(_AVOID, lead) or _NEGATION.search(lead)) and not _entries(lead))


def phrases(text: str) -> list[str]:
    """The notes split into phrases, lower-cased, in order, without headings, empty ones or repeats. A line end ends a
    phrase, except where a long line was only wrapped."""
    lines: list[str] = []
    wrapped = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#"):  # a heading names a part of the notes, it wishes nothing
            line = ""
        if line and wrapped and line[0].islower():
            lines[-1] += " " + line
        else:
            lines.append(line)
        wrapped = len(line) >= _WRAPPED and line[-1] not in ".;,!?:"

    def clauses_of(line: str) -> list[str]:
        line = re.sub(r",\s*and ", " and ", _EXCEPT.sub(" except ", normal(line)))
        line = re.sub(r"\b(and|would|i|we|i'd|we'd) also ", r"\1 ", line)
        return _SPLIT.split(line)

    clauses = (p for ln in lines for p in clauses_of(ln))
    parts = (wish.strip(" -*\t\"'()") for clause in clauses for wish in _wishes(clause))
    return list(dict.fromkeys(p for p in parts if p))


def about(key: str) -> str:
    """What a key does, for a person: the first sentence of its schema description, without the section's name in front
    ("" for a key the schema does not describe)."""
    from .schema import SPEC  # noqa: PLC0415

    sec, _, name = key.rpartition(".")
    text = str((SPEC.get(sec) or {}).get(name, (None, "", {}))[1] or "")
    text = re.sub(r"^[a-z_ ]{2,24}: ", "", text)
    text = re.sub(r"\s*\([^()]*\)", "", re.sub(r"\([^()]*\)", "", text))  # the asides, nested once
    text = re.sub(r"\s+([;,.:])", r"\1", text)
    text = " ".join(re.split(r"(?<=[^.]{3})(?<!e\.g)(?<!i\.e)\. ", text, maxsplit=1)[0].split()).rstrip(".")
    if len(text) > ABOUT_CHARS:
        text = text[: ABOUT_CHARS - 1].rsplit(" ", 1)[0].rstrip(",;:") + "\u2026"
    return text[:1].upper() + text[1:]


def label(key: str) -> str:
    """The key in plain words: the phrasebook's own name for it, else its section and name ("Captions: max chars")."""
    if key in _labels():
        return _labels()[key]
    sec, _, name = key.rpartition(".")
    words = lambda s: re.sub(
        r" (s|db|ms)$", lambda m: {"db": " (dB)"}.get(m[1], f" ({m[1]})"), s.replace("_", " ").replace(".", " ")
    )  # noqa: E731
    return f"{words(sec).capitalize()}: {words(name)}" if sec else words(name).capitalize()


@cache
def _labels() -> dict[str, str]:
    return dict(tomllib.loads(PHRASEBOOK.read_text(encoding="utf-8"))["labels"])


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
    if " except " in phrase:
        rule, exception = phrase.split(" except ", 1)
        if " except " in exception:
            return []
        general = _entries(rule)
        if not general or not all(e["key"].startswith("transitions.") for e in general):
            return []
        overrides = {}
        for item in exception.split(" and "):
            specific = _entries(item)
            if len(specific) != 1:
                return []
            key = specific[0]["key"]
            if not key.startswith("transitions.") or key == "transitions.cut" or key in overrides:
                return []
            overrides[key] = specific[0]
        return list(({e["key"]: e for e in general} | overrides).values())
    if " and " in phrase and _unwanted(phrase):
        return []
    return _entries(phrase)


def _entries(phrase: str) -> list[dict]:
    phrase = phrase.removesuffix(" please")
    negs = [n.span() for n in _NEGATION.finditer(phrase)]
    seen: dict[str, dict] = {}
    for e in phrasebook():
        if e["op"] == "none" or e["key"] in seen or not (m := e["re"].search(phrase)):
            continue
        before = phrase[: m.start()]
        if _ALMOST.search(before):  # "almost no music" is some music
            continue
        if any(m.start() - NEGATION_REACH <= b <= m.start() for _a, b in negs):  # "not" just before the match
            continue
        if _DISLIKE.search(before) or (_FEWER.search(before) and not _BACKGROUND.search(m[0])):
            continue
        if e["key"].startswith("transitions.") and (avoid := re.search(_AVOID, before)):
            if ":" not in before[avoid.end() :].lstrip(" :") and not _NEW_WISH.search(before, avoid.end()):
                continue
        seen[e["key"]] = e
    return list(seen.values())


def no_setting(phrase: str) -> bool:
    """The phrasebook knows this wish and knows that no setting does it, so no model is asked to guess one."""
    if " except " in phrase or _unwanted(phrase):
        return True
    return any(e["op"] == "none" and e["re"].search(phrase) for e in phrasebook())


def propose(prof: Any, text: str, provider: Any = None) -> dict:
    """Map style notes onto ``prof``. Returns ``{rows, unmapped, unchanged, conflicts, blocked_by_lock, warnings,
    phrases, ai}``; writes nothing. ``ai``: ``{state, message}`` with state ``unused`` (every phrase was known), ``off``,
    ``used`` or ``failed``."""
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
    ai = {"state": "unused", "message": ""}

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
            row = {"phrase": p, "key": e["key"], "current": cur, "proposed": new, "why": e["why"], "source": "phrasebook"}
            add({**row, "label": label(e["key"]), "sure": True})
    if provider is not None and (ask := [p for p in unmapped if not no_setting(p)]):
        got, ai = _ask_model(prof, ask, provider)
        warnings += [ai["message"]] if ai["message"] else []
        for row in got:
            add(row)
        mapped = {r["phrase"] for r in got}
        unmapped = [p for p in unmapped if p not in mapped]
    from .style_rules import conflicts as older  # noqa: PLC0415
    from .style_say import says  # noqa: PLC0415

    open_rows, blocked = locked(prof, list(rows.values()))
    for r in open_rows:  # these words take the place of the notes there are, so the old notes are no conflict
        r["says"] = says(r["key"], r["proposed"], r["current"], prof=prof)
        r["conflicts"] = [c for c in older(prof, r["key"], r["proposed"]) if c["kind"] != "notes"]
    for r in unchanged:
        r["says"] = says(r["key"], r["current"], prof=prof)
    return {
        "phrases": ps,
        "rows": open_rows,
        "unmapped": unmapped,
        "unchanged": unchanged,
        "conflicts": conflicts,
        "blocked_by_lock": blocked,
        "warnings": warnings,
        "ai": ai,
    }


def approved(prof: Any, rows: Any) -> list[dict]:
    """The rows a person approved (``[{key, value, phrase?}]``), as rows to write: exactly those values, with no phrase
    mapped and no model asked again (a second answer can differ from the one they saw). Only keys a proposal can hold."""
    from .profile_proposal import locked, not_an_agent  # noqa: PLC0415

    def usage(what: str) -> RushesError:
        return RushesError("usage", what, fix='send the rows of the proposal: [{"key": "cut.max_pause", "value": 0.5}]')

    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise usage("the approved rows must be a list of {key, value}")
    out = {}
    for r in rows:
        if set(r) - {"key", "value", "phrase"} or "value" not in r or not isinstance(r.get("phrase", ""), str):
            raise usage("an approved row holds key, value and, if known, phrase")
        key = r.get("key")
        if key == "review.level":  # no wish maps to it: a person chose it beside the notes
            not_an_agent()
        elif key not in proposable():
            raise usage(f"{key!r} is not a setting style notes can change")
        if not isinstance(r["value"], (str, int, float)) and not (
            key.startswith("transitions.") and isinstance(r["value"], dict)
        ):
            raise usage(f"{key}: the value must be text, a number, or true or false")
        phrase = " ".join(r.get("phrase", "").split())[:200]
        out[key] = {"phrase": phrase, "key": key, "current": prof.get(key), "proposed": r["value"]}
    _open, blocked = locked(prof, list(out.values()))
    if blocked:
        raise RushesError(
            "usage", f"locked: {', '.join(r['key'] for r in blocked)}", fix="take it out of the profile's locks, or untick it"
        )
    return list(out.values())


@cache
def proposable() -> frozenset[str]:
    """Every key a style-notes row can name: the phrasebook's and the model's."""
    return frozenset({*(e["key"] for e in phrasebook() if e["key"]), *MODEL_KEYS})


def _value_schema(key: str) -> dict:
    from .schema import SPEC  # noqa: PLC0415

    sec, _, name = key.rpartition(".")
    kind, _text, extra = SPEC[sec][name]
    if "enum" in extra:
        return {"enum": extra["enum"]}
    return {"type": kind}  # the bounds are checked by code: not every server's grammar holds them


def _schema(n: int, keys: Iterable[str] = MODEL_KEYS) -> dict:
    """One row: a phrase by its number, and a key with a value of that key's own kind. A server that decodes under the
    schema cannot name a key or an option that does not exist."""

    def row(key: str) -> dict:
        props = {"n": {"type": "integer", "minimum": 1, "maximum": n}, "key": {"const": key}, "value": _value_schema(key)}
        return {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}

    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["rows"],
        "properties": {"rows": {"type": "array", "maxItems": MODEL_ROWS, "items": {"anyOf": [row(k) for k in keys]}}},
    }


SYSTEM = (
    "You match a video creator's wishes to the settings of a video editor. Use only the settings listed. Give a row only "
    "when the setting does what the wish asks, in the direction it asks. Many wishes have no matching setting: leave "
    "those out, and never pick a setting that is only related. Reply with JSON only: "
    '{"rows": [{"n": wish number, "key": "...", "value": ...}]}'
)


def _ask_model(prof: Any, phrases_: list[str], provider: Any) -> tuple[list[dict], dict]:
    """Rows for the phrases the phrasebook missed, from the LLM port, and how it went (``ai``); each value is checked
    against the schema on its own, so one bad row never costs the others."""
    from .feedback import _short, notes_provider  # noqa: PLC0415
    from .llm import LLMError, Provider, TierAnswer, TierBudget, ask_json, ask_tiers, halves, in_parts, log  # noqa: PLC0415
    from .profiles import value_errors  # noqa: PLC0415

    if not getattr(provider, "enabled", False):
        return [], {"state": "off", "message": "no AI service (llm.provider): only the phrases Rushes knows were matched"}
    provider = notes_provider(provider)
    ask = phrases_[:MAX_ASK]

    def line(key: str) -> str:
        options = _value_schema(key).get("enum")
        return f"{key} = {_short(prof.get(key))}: {about(key)}" + (f" (one of {', '.join(options)})" if options else "")

    def question(numbers: list[int], keys: list[str]) -> str:
        user = "Settings (key = current value: what it does):\n" + "\n".join(line(k) for k in keys)
        return user + "\n\nWishes:\n" + "\n".join(f"{n}. {ask[n - 1]}" for n in numbers)

    def smaller(request: tuple[list[int], list[str]]) -> list[tuple[list[int], list[str]]]:
        numbers, keys = request  # first fewer wishes at a time, then fewer settings
        if len(numbers) > 1:
            return [(part, keys) for part in halves(numbers)]
        return [(numbers, part) for part in halves(keys)]

    everything = (list(range(1, len(ask) + 1)), list(MODEL_KEYS))
    start = time.monotonic()
    calls: list[dict] = []
    try:
        if isinstance(provider, Provider):
            cfg = {**provider.cfg, "max_tokens": MODEL_TOKENS}

            def one(request: tuple[list[int], list[str]], splits: bool) -> TierAnswer:
                budget = TierBudget(2, start + MODEL_SECONDS)
                schema = _schema(len(ask), request[1])
                got = ask_tiers(cfg, SYSTEM, question(*request), schema, label="style notes", budget=budget, splits=splits)
                if got.data is not None:
                    calls.append({"job": cfg["job"], "model": got.model, "skills": got.skills})
                return got

            answer = in_parts(one, everything, lambda parts: {"rows": [r for d in parts for r in d["rows"]]}, smaller)
            if answer.data is None:
                raise LLMError(answer.why)
            reply = answer.data
        else:
            reply = ask_json(provider, SYSTEM, question(*everything), _schema(len(ask)), retries=0)
    except LLMError as e:
        log(f"style notes: {e}")
        slow = time.monotonic() - start >= MODEL_SECONDS * 0.95
        what = f"the AI did not finish within {MODEL_SECONDS:g} seconds" if slow else "the AI gave no usable answer"
        return [], {"state": "failed", "message": f"{what}: only the phrases Rushes knows were matched", "calls": calls}
    rows = []
    for x in reply["rows"]:
        key, new, phrase = x["key"], x["value"], ask[x["n"] - 1]
        if errs := value_errors(prof, {key: new}):
            log(f"style notes: dropped {key} = {new!r} for {phrase!r}: {'; '.join(errs)}")
            continue  # the phrase stays unmapped
        row = {
            "phrase": phrase,
            "key": key,
            "current": prof.get(key),
            "proposed": new,
            "why": re.split(r"[:;] ", about(key))[0],
            "source": "model",
        }
        rows.append({**row, "label": label(key), "sure": False})
    message = ""
    if len(phrases_) > len(ask) or len(reply["rows"]) >= MODEL_ROWS:
        message = "the notes are long and not every phrase was looked at: write these settings, then describe the rest"
    return rows, {"state": "used", "message": message, "calls": calls}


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
    lines += [f'No settings changed for "{p}".' for p in d["unmapped"]]
    guessed = [r for r in d["rows"] if not r.get("sure", True)]
    if not lines:
        lines = ["no phrases in the notes"]
    if "written" in d:
        lines.append(f"wrote {len(d['written'])} key(s) into {d['file']}" if d["written"] else "wrote nothing")
    elif guessed:  # asking again may answer differently: write the very rows shown here
        rows = json.dumps([{"key": r["key"], "value": r["proposed"], "phrase": r["phrase"]} for r in d["rows"]])
        lines.append(f"nothing written: the AI suggested {len(guessed)} of these, so check them. To write exactly these rows")
        lines.append(f"(take out the ones you do not want): --write --rows {shlex.quote(rows)}")
    elif d["rows"]:
        lines.append("nothing written: add --write (and --accept key1,key2 to take only some rows)")
    return "\n".join(lines)
