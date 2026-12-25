"""The rules of a style (``rushes profile rules``): what a person's own profile says, one plain sentence each.

A rule is a setting the profile file itself holds, whoever put it there: the person, their style notes, a correction they
repeated, a choice kept from a finished video. ``rules`` lists them with the sentence, where each came from and when;
``change`` sets one, switches it off (what the profile builds on holds meanwhile) or on again, takes it out, puts back
what it was before its last change, and locks it. ``conflicts`` says which older rule a proposal would go against, before
anybody accepts it.

Invariants:

- Listing writes nothing; ``change`` writes the keys it was asked for and nothing else, and the old file goes into the
  profile's history. Test: tests/test_style_rules.py::test_a_change_touches_only_its_own_rule
- A rule that is switched off keeps its value and where it came from. Test: tests/test_style_rules.py::test_off_and_on
- Undo is about one rule: what changed in others since then stays. Test: tests/test_style_rules.py::test_undo_is_about_one_rule
- A built-in profile and a style somebody else shared are never written, and an agent session changes no rule.
  Test: tests/test_style_rules.py::test_who_may_change_a_rule
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

from . import origin, profile_history, profile_proposal, style_say
from .cache import read_text_shared
from .contract import RushesError

NOTES = "style.notes"
BY_HAND = "you changed this rule"
# What is no rule of a look: who and where the profile is, this computer, what runs, what one recording is.
_NOT_A_RULE = frozenset({"rushes", "ingest", "llm", "hardware", "generate", "publish", "platforms", "models", "cache", "engines",
                         "stages", "provenance", "style", "share", "brand_values", "transcribe", "analyze", "qa", "redact"})  # fmt: skip
MOST_VERSIONS = 300  # how far back a rule's date and its value before are looked for


LEARNED = frozenset({"moves.flow", "moves.cover_screen_cuts"})  # what a correction can switch off besides the reviewed keys


def is_rule(key: str) -> bool:
    return "." in key and key.partition(".")[0] not in _NOT_A_RULE


def settable(key: str) -> bool:
    """Whether a page may give this rule a value: the reviewed keys, never one that names a file or an address."""
    from .setkeys import is_safe_set_key  # noqa: PLC0415
    from .style_notes import proposable  # noqa: PLC0415

    return is_rule(key) and (is_safe_set_key(key) or key in proposable() or key in LEARNED)


# ------------------------------------------------------------------------------------------------ what the file says
def _states(path: Path) -> dict[str, tuple[str, Any, str]] | None:
    """key -> ``(on | off, value, where from)`` of one version of the file; None for one that cannot be read. The style
    notes are among them, so that a change of the words can be undone like a rule."""
    from .profiles import flatten  # noqa: PLC0415

    try:
        doc = tomllib.loads(read_text_shared(path))
    except (OSError, ValueError):
        return None
    why = doc.get("provenance") or {}
    flat = flatten({k: v for k, v in doc.items() if k != "provenance"})
    off = flat.get("style.off")
    out = {k: ("off", v, str(why.get(k, ""))) for k, v in (off if isinstance(off, dict) else {}).items() if is_rule(k)}
    return out | {k: ("on", v, str(why.get(k, ""))) for k, v in flat.items() if is_rule(k) or k == NOTES}


_MISSING = ("", None, "")


def _before(path: Path, now: dict[str, tuple], keys: set[str]) -> dict[str, tuple[str, tuple]]:
    """key -> ``(when it last changed, what it was before that)``, read from the profile's history, newest first."""
    out: dict[str, tuple[str, tuple]] = {}
    for v in reversed(profile_history.versions(path)[-MOST_VERSIONS:]):
        left = keys - out.keys()
        if not left:
            break
        then = _states(Path(v["path"]))
        if then is None:
            continue  # broken by hand once: it says nothing about any rule
        for k in left:
            old = then.get(k, _MISSING)
            if old[:2] != now.get(k, _MISSING)[:2]:
                out[k] = (v["at"], old)
    return out


def _source(why: str) -> str:
    """Where a rule came from, in words a person knows. ``why``: its provenance."""
    if why.startswith("style note "):
        return f"from your style notes: “{why.removeprefix('style note ').strip(chr(34))}”"
    if why.startswith("learned from corrections"):
        return "learned from your corrections"
    if why.startswith("you kept this"):
        return "kept from a finished video"
    if why.startswith("you answered"):
        return "from your answers"
    if why.startswith("note at "):
        return "from a note of yours"
    return "changed by you" if why == BY_HAND else "written in the profile"


def _day(at: str) -> str:
    return f"{at[:4]}-{at[4:6]}-{at[6:8]}" if len(at) >= 8 else ""


def _shown_in(key: str, extra: dict, height: int) -> dict:
    """How a number is shown and typed: ``offset + scale * value`` in ``unit``, a size in the pixels of the video."""
    if key == "captions.size":
        return {"unit": "px", "scale": height, "offset": 0, "step": 1}
    if key == "captions.position":  # the file counts from the top, a person from the bottom edge
        return {"unit": "px", "scale": -height, "offset": height, "step": 1}
    unit = style_say.value(key, float(extra.get("minimum") or 0) + 1.0).partition(" ")[2]
    if unit == "%" or (key.endswith(("strength", "share")) and 0 < (extra.get("maximum") or 0) <= 1.5):
        return {"unit": "%", "scale": 100, "offset": 0, "step": 1}
    return {"unit": unit, "scale": 1, "offset": 0, "step": 0.05 if unit == "s" else 1}


def _edit(key: str, v: Any, prof: Any) -> dict | None:
    """How a person can set this value: ``{kind, ...}``, or None for one only the file can hold."""
    from .schema import SPEC  # noqa: PLC0415

    sec, _, name = key.partition(".")
    kind, _text, extra = SPEC.get(sec, {}).get(name, (None, "", {})) if settable(key) else (None, "", {})
    kinds = kind if isinstance(kind, list) else [kind]
    if sec == "transitions" and isinstance(v, dict):
        props = extra["properties"]
        unset = style_say.join_words(key, {}, prof)
        unset = "as at cuts" if name == "chapter" else unset if name == "cut" else f"default ({unset.removeprefix('a ')})"
        words = {"": unset, "none": "a straight cut"}
        words |= {x: f"a {style_say.JOIN_WORDS.get(x, x)}" for x in props["style"]["enum"] if x != "none"}
        choices = [{"value": x, "label": _capital(words[x])} for x in ("", *props["style"]["enum"])]
        return {"kind": "join", "choices": choices, "max": props["duration_s"]["maximum"]}
    if "enum" in extra and isinstance(v, str):
        said = style_say.CHOICES.get(key, {})
        choices = [{"value": x, "label": said.get(x) or _capital(style_say.value(key, x))} for x in extra["enum"]]
        return {"kind": "choice", "choices": choices}
    if key == "sound.music" and isinstance(v, str):  # on, off, or the track the file names
        said = style_say.CHOICES[key] | ({} if v in style_say.CHOICES[key] else {v: style_say.says(key, v)})
        return {"kind": "choice", "choices": [{"value": x, "label": label} for x, label in said.items()]}
    if isinstance(v, bool) and "boolean" in kinds:
        return {"kind": "switch"}
    if isinstance(v, (int, float)) and {"number", "integer"} & set(kinds):
        height = style_say.lines(prof) or 1080
        out = {"kind": "number", "min": extra.get("minimum"), "max": extra.get("maximum"), "whole": "number" not in kinds}
        stands = style_say.preset(key, v, prof)
        return out | _shown_in(key, extra, height) | ({} if stands is None else {"stands": stands})
    return {"kind": "text", "max": extra.get("maxLength") or 200} if isinstance(v, str) and "string" in kinds else None


def _capital(text: str) -> str:
    text = text.removeprefix("a ")
    return text[:1].upper() + text[1:]


def settings(prof: Any, keys: list[str]) -> list[dict]:
    """How each of these settings can be changed, and who may change it: ``{key, label, value, says, edit, state}``."""
    from .feedback import model_keys  # noqa: PLC0415

    free, held = set(model_keys(prof)), prof.get("locks") or []
    out = []
    for k in keys:
        if k not in prof.values:
            continue
        v = prof.get(k)
        out.append({"key": k, "value": v, "label": style_say.name(k), "says": style_say.says(k, v, prof=prof), "edit": _edit(k, v, prof),
                    "state": "locked" if _held(k, held) else "ai" if k in free else "fixed"})  # fmt: skip
    return out


def _unknown(prof: Any, keys: list[str]) -> None:
    """Refuse a lock on what is no setting: a misspelled one would hold nothing, and nobody would see it."""
    import difflib  # noqa: PLC0415

    from .profiles import known_keys  # noqa: PLC0415

    known = known_keys() | set(prof.values)
    there = known | {k.rpartition(".")[0] for k in known if "." in k}
    for k in keys:
        if k in there or any(k.startswith(f"{x}.") and isinstance(v, dict) for x, v in prof.values.items()):
            continue
        near = difflib.get_close_matches(k, sorted(there), n=1)
        raise _usage(f"{k} is not a setting", f"did you mean {near[0]}?" if near else "docs/profile-reference.md lists them")


def _held(key: str, locks: list[str]) -> bool:
    from .profiles import _locked  # noqa: PLC0415

    return bool(_locked({key: None}, locks))


def own_file(prof: Any) -> Path | None:
    from .profiles import shared_file  # noqa: PLC0415

    try:
        path = profile_proposal.target(prof)
    except RushesError:
        return None
    return None if shared_file(path) else path


def without(prof: Any, keys: set[str]) -> Any:
    """What the profile builds on, for these keys: the profile without what its own file says about them."""
    from . import profiles as P  # noqa: PLC0415

    try:
        below = P.load(str(prof.chain[1]), prof.extra, validate_it=False) if len(prof.chain) > 1 else None
    except (P.ProfileError, RushesError):
        below = None
    values = {k: (below.get(k) if below is not None else None) for k in keys}
    return P.Profile(
        name=prof.name,
        path=prof.path,
        values={**prof.values, **values},
        source=prof.source,
        chain=prof.chain,
        extra=prof.extra,
    )


def rules(prof: Any) -> dict:
    """``{profile, own, notes, rules}``: every rule of the profile's own file, the newest first. ``own`` False: a built-in
    or a shared style, which has no rules of the person."""
    path = own_file(prof)
    if path is None:
        return {"profile": prof.name, "own": False, "notes": "", "rules": []}
    now = {k: v for k, v in (_states(path) or {}).items() if k != NOTES}
    past = _before(path, now, set(now))
    under = without(prof, set(now))
    free = {r["key"]: r["state"] for r in settings(prof, list(now))}
    out = []
    for key, (state, v, why) in now.items():
        at, old = past.get(key, ("", None))
        base = under.get(key)
        row = {
            "key": key,
            "label": style_say.name(key),
            "says": style_say.says(key, v, prof=prof),
            "value": v,
            "on": state == "on",
            "else": style_say.says(key, base, prof=under) if base is not None else "",
            "from": _source(why),
            "at": _day(at),
            "state": free.get(key, "fixed"),
            "edit": _edit(key, v, prof),
            "undo": None if old is None else _was(key, old, prof),
        }
        out.append((at, row))
    order = sorted(enumerate(out), key=lambda x: (x[1][0], x[0]), reverse=True)
    return {"profile": prof.name, "own": True, "notes": str(prof.get(NOTES) or ""), "rules": [r for _n, (_at, r) in order]}


def _was(key: str, old: tuple[str, Any, str], prof: Any) -> str:
    """What undoing brings back, in words."""
    state, v, _why = old
    if not state:
        return "This rule goes away"
    return style_say.says(key, v, prof=prof) + (" (switched off)" if state == "off" else "")


# ------------------------------------------------------------------------------------------------ an older rule in the way
def conflicts(prof: Any, key: str, proposed: Any, *, height: int | None = None) -> list[dict]:
    """The older rules ``key = proposed`` goes against: ``[{kind, says}]``, nothing when there is none. ``rule``: the
    profile's own value it replaces; ``off``: a rule for it that was switched off; ``notes``: a wish in the style notes
    that asks for something else; ``target``: a number the style is scored on that it keeps out of reach; ``lock``."""
    path = own_file(prof)
    if path is None:
        return []
    out = []
    now = _states(path) or {}
    if (held := now.get(key)) and held[1] != proposed:
        at = _before(path, now, {key}).get(key, ("",))[0]
        when = f", {_day(at)}" if at else ""
        said = f"“{style_say.says(key, held[1], prof=prof, height=height)}” ({_source(held[2])}{when})"
        off = held[0] == "off"
        out.append(
            {
                "kind": "off" if off else "rule",
                "says": f"You switched this rule off: {said}." if off else f"Replaces your rule {said}.",
            }
        )
    out += [{"kind": "notes", "says": f"Your style notes ask for “{p}”."} for p in _against_notes(prof, key, proposed)]
    if (target := _against_target(prof, key, proposed)) is not None:
        out.append({"kind": "target", "says": target})
    if _held(key, prof.get("locks") or []):
        out.append({"kind": "lock", "says": f"{style_say.name(key)} is locked. Unlock it to change it."})
    return out


def _numbers(*values: Any) -> bool:
    return all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in values)


def _means(key: str, v: Any, prof: Any) -> Any:
    """The number a value stands for: a 0 can be the preset of the style, or no limit at all."""
    if key in style_say.NO_LIMIT and v == 0:
        return float("inf")
    stands = style_say.preset(key, v, prof)
    return v if stands is None else stands


def _bounds(key: str) -> bool:
    """More of it than asked for is still what was asked for ("few zooms": fewer). A count such as two lines is exact."""
    from .schema import SPEC  # noqa: PLC0415

    sec, _, name = key.partition(".")
    kind = (SPEC.get(sec, {}).get(name) or (None,))[0]
    return kind != "integer" or name.startswith(("max_", "min_")) or "_max_" in name or "_min_" in name


def _against_notes(prof: Any, key: str, proposed: Any) -> list[str]:
    """The wishes in the style notes that would move ``key`` away from ``proposed`` again."""
    from . import style_notes  # noqa: PLC0415

    out = []
    for phrase in style_notes.phrases(str(prof.get(NOTES) or "")):
        for e in style_notes.map_phrase(phrase):
            if e["key"] != key:
                continue
            means = lambda v: _means(key, v, prof)  # noqa: B023, E731
            was, goal = means(prof.get(key)), e["value"]
            if e["op"] == "set" and _bounds(key) and _numbers(goal, proposed):
                # "few zooms" set 3: 2 is fewer still, 6 goes back towards where the style started
                start = means(without(prof, {key}).get(key))
                way = (goal > start) - (goal < start) if _numbers(start) else 0
                against = (means(proposed) - goal) * way < 0 if way else proposed != goal
            elif e["op"] in ("at_most", "at_least") and _numbers(goal, proposed):
                against = means(proposed) > goal if e["op"] == "at_most" else means(proposed) < goal
            elif e["op"] in ("set", "at_most", "at_least"):
                try:
                    against = style_notes.value(e, proposed) != proposed
                except ValueError:
                    against = False
            else:  # bigger, fewer: against it when the proposal goes the other way from where the profile stands
                up = e["op"] != "fewer" and (e["value"] > 1 if e["op"] == "mul" else e["value"] > 0)
                against = _numbers(was, proposed) and (means(proposed) < was if up else means(proposed) > was)
            if against:
                out.append(phrase)
    return list(dict.fromkeys(out))


# a setting that keeps a number of ``style.targets`` out of reach: key -> (metric, what the setting allows at most)
_CAPS = {"moves.max_per_min": "zooms_per_min", "broll.max_per_min": "broll_per_min", "sound.sfx_max_per_min": "sfx_per_min"}
_NONE = {
    "moves.style": ("off", "zooms_per_min"), "sound.sfx": ("off", "sfx_per_min"), "sound.music": ("none", "music_share"),
    "broll.enabled": (False, "broll_per_min"), "graphics.enabled": (False, "graphics_per_min"),
}  # fmt: skip
_METRIC = {"zooms_per_min": "camera moves a minute", "broll_per_min": "extra clips a minute", "sfx_per_min": "sound effects a minute",
           "music_share": "of the video with music", "graphics_per_min": "cards a minute"}  # fmt: skip


def _against_target(prof: Any, key: str, proposed: Any) -> str | None:
    from .style_match import DEFAULT_TOLERANCE  # noqa: PLC0415

    most, metric = None, None
    if key in _CAPS and isinstance(proposed, (int, float)) and proposed > 0:
        most, metric = float(proposed), _CAPS[key]
    elif key in _NONE and proposed == _NONE[key][0]:
        most, metric = 0.0, _NONE[key][1]
    target = (prof.get("style.targets") or {}).get(metric) if metric else None
    if not target or most is None or metric is None:
        return None
    value = float(target["value"])
    slack = float(target.get("tolerance", value * DEFAULT_TOLERANCE))
    if most >= value - slack:
        return None
    shown = f"{value * 100:g} %" if metric == "music_share" else f"{value:g}"
    return f"Your style aims at {shown} {_METRIC[metric]}."


def explained(prof: Any, rows: list[dict], *, height: int | None = None) -> list[dict]:
    """Proposal rows with what a person reads: ``label``, ``says`` and ``conflicts``."""
    for r in rows:
        r["label"] = style_say.name(r["key"])
        r["says"] = style_say.says(r["key"], r["proposed"], r["current"], prof=prof, height=height)
        r["conflicts"] = conflicts(prof, r["key"], r["proposed"], height=height)
    return rows


# ------------------------------------------------------------------------------------------------ changing one
def _usage(what: str, fix: str) -> RushesError:
    return RushesError("usage", what, fix=fix)


def change(
    prof: Any,
    *,
    set_: dict[str, Any] | None = None,
    off: list[str] | None = None,
    on: list[str] | None = None,
    undo: list[str] | None = None,
    remove: list[str] | None = None,
    lock: list[str] | None = None,
    unlock: list[str] | None = None,
) -> dict:
    """Change rules of the person's own profile, all in one step of its history. Returns ``{changed, reason}``."""
    from . import profile_edit  # noqa: PLC0415

    if origin.guarded():
        raise _usage("an agent session cannot change the rules of a style", "change them yourself: rushes profile rules")
    path = profile_proposal.target(prof)
    profile_edit._ours(path)
    with profile_edit.alone(path):  # what a rule is now is read where no other change can come in between
        return _change(prof, path, set_, off, on, undo, remove, list(lock or []), list(unlock or []))


def _now(prof: Any, path: Path, key: str) -> Any:
    """What holds for ``key`` after the file as it is at this moment, else what it builds on."""
    from .profiles import flatten  # noqa: PLC0415

    own = flatten(tomllib.loads(read_text_shared(path)))
    return own[key] if key in own else without(prof, {key}).get(key)


def _change(prof: Any, path: Path, set_, off, on, undo, remove, lock: list[str], unlock: list[str]) -> dict:  # noqa: ANN001, PLR0913
    from . import profile_edit  # noqa: PLC0415
    from .profiles import value_errors  # noqa: PLC0415
    from .setkeys import SAFE_SET_KEYS  # noqa: PLC0415

    given = {"set": set_ or {}, "off": off or [], "on": on or [], "undo": undo or [], "remove": remove or []}
    keys = [k for part in given.values() for k in part]
    if twice := sorted({k for k in keys if keys.count(k) > 1}):
        raise _usage(f"{', '.join(twice)}: named twice", "one change for each rule")
    now, out = _states(path) or {}, {}
    if missing := [k for part in ("off", "on", "remove") for k in given[part] if k not in now or k == NOTES]:
        raise _usage(f"no rule for {', '.join(missing)} in {prof.name}", f"rushes profile rules {prof.name} lists them")
    for k, v in given["set"].items():
        if k != NOTES and not settable(k):
            raise _usage(f"{k} is not a rule that can be set here", "set it in the profile file")
        why = BY_HAND if k != NOTES else "style notes"
        out[k] = ("on", v, why)
    for k in given["off"]:
        out[k] = ("off", *now[k][1:])
    for k in given["on"]:
        out[k] = ("on", *now[k][1:])
    out |= dict.fromkeys(given["remove"])
    if given["undo"]:
        past = _before(path, now, set(given["undo"]))
        for k in given["undo"]:
            if k not in past:
                raise _usage(f"nothing to undo for {k}", f"its history starts here: rushes profile history {prof.name}")
            old = past[k][1]
            out[k] = old if old[0] else None
    live = {k: r[1] for k, r in out.items() if r is not None and r[0] == "on"}
    if errs := value_errors(prof, live):
        raise _usage("; ".join(errs), "docs/profile-reference.md lists what each setting takes")
    lists: dict[str, Any] = {}
    if lock or unlock:
        held = list(_now(prof, path, "locks") or [])  # as the file says it now: another page may have changed it
        _unknown(prof, [*lock, *(k for k in unlock if k not in held)])  # one misspelled by hand can be taken out
        whole = [x for k in unlock for x in held if k != x and k.startswith(f"{x}.")]
        if whole:
            raise _usage(f"{', '.join(whole)} is locked as a whole", "change locks in the profile file")
        lists["locks"] = lambda _mine: sorted(({*held, *_mine} | set(lock)) - set(unlock))
        choose = _now(prof, path, "style.choose") or []
        if more := [k for k in unlock if choose and k in SAFE_SET_KEYS and k not in choose]:
            lists["style.choose"] = lambda mine: sorted({*choose, *mine, *more})
    if not out and not lists:
        raise _usage("nothing to change", "name a rule")
    done = [f"{name} {', '.join(part)}" for name, part in ({**given, "lock": lock, "unlock": unlock}).items() if part]
    reason = "rules: " + "; ".join(done)
    profile_edit.set_rules(path, out, lists=lists, reason=reason, inside=True)
    return {"changed": [*out, *lock, *unlock], "reason": reason}


def text_report(d: dict) -> str:
    if not d["own"]:
        return (
            f"{d['profile']} is not a profile of yours: make your own with rushes profile new my-style --extends {d['profile']}"
        )
    lines = [f"your notes: {d['notes']}"] if d["notes"] else []
    for r in d["rules"]:
        lines.append(f"{'on ' if r['on'] else 'OFF'} {r['says']}  [{r['key']} = {json.dumps(r['value'])}]")
        about = [r["from"], *([r["at"]] if r["at"] else []), *(["locked"] if r["state"] == "locked" else [])]
        lines.append(f"      {', '.join(about)}" + (f"; undo brings back: {r['undo']}" if r["undo"] else ""))
    return "\n".join(lines) or f"{d['profile']} has no rules of its own yet"
