"""Write a look as a new profile, and beside it what was read, so that an edit can be held against it later.

``<name>.toml`` is a normal profile. ``<name>.look.json`` holds the reading's numbers and the differences wanted, never the
video's name, a picture or a sound. It stays on this computer: a shared style is the profile alone. Both carry one number made
for this look, so a new profile of an old name does not inherit it.

Invariants:
- A profile that exists is never replaced. Test: tests/test_look_propose.py::test_an_existing_profile_is_never_replaced
- A question nobody answered is unknown, never a difference wanted. Test: tests/test_look_match.py::test_an_open_question_is_unknown_and_not_wanted
- Hex colours compare without case. Test: tests/test_look_propose.py::test_capitals_do_not_change_a_brand_colour
"""

from __future__ import annotations

import json
import secrets
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .. import profiles
from ..cache import atomic_write
from ..contract import RushesError
from . import propose
from .match import FROM
from .read import SCHEMA


def kept_on_purpose(doc: dict, info: dict) -> list[dict]:
    """What differs from the video because the person wants it or because Rushes has no setting, and with ``unknown`` what was
    asked and not answered."""
    titles = {x["id"]: x["title"] for x in doc["rows"]}
    return (
        [{"part": o["id"], "what": o["title"], "why": f"You chose: {o['chose']}."} for o in info["own"]]
        + [
            {"part": i, "what": titles[i], "why": "It could not be read well and nobody answered.", "unknown": True}
            for i in info["open"]
        ]
        + [{"part": c.get("part"), "what": c["what"], "why": c["instead"]} for c in doc["cannot"]]
    )


def save(  # noqa: PLR0913
    reading: dict,
    name: str,
    extends: str = "talking-head",
    answers: dict[str, Any] | None = None,
    directory: Path | None = None,
    paths: list[str] | None = None,
) -> dict:
    """Write the profile and its look file; ``{name, path, open, kept, settings, brand}``. ``paths``: where ``extends`` is
    looked for too. ``brand``: the parts that a brand file of ``extends`` decides, whatever this profile says."""
    from ..profile_builder import ProfileBuilderError, ProfileExistsError, profile_slug, publish_text, user_profiles_dir  # noqa: PLC0415

    try:
        slug = profile_slug(name)
    except ProfileBuilderError as e:
        raise RushesError("usage", str(e), fix="give a name such as my-look") from e
    if (profiles.BUILTIN / f"{slug}.toml").exists():
        raise RushesError("locked", f"{slug} is a built-in profile", fix="choose another name")
    doc = propose.propose(reading)
    folder = (directory or user_profiles_dir()).expanduser()
    key = secrets.token_hex(4)
    text, info = propose.profile_text(doc, slug, extends, answers, [*(paths or []), str(folder)], key)
    try:
        path = publish_text(text, slug, directory=folder, search=paths)
    except ProfileExistsError as e:
        raise RushesError("locked", f"you have a profile {slug} already", fix="choose another name") from e
    except ProfileBuilderError as e:
        raise RushesError("usage", str(e), fix="choose another folder") from e
    now = profiles.load(str(path), [*(paths or []), str(folder)]).get
    lost = {k for k, v in info["keys"].items() if k.startswith("brand_values.") and not _same(now(k), v)}
    decided = [x["title"] for x in doc["rows"] if lost & {*x.get("sets", []), *(k for c in x["choices"] for k in c["keys"])}]
    kept = kept_on_purpose(doc, info)
    asked = {x["id"]: x["guess"] for x in doc["rows"] if x["ask"]}
    seen = {n for row, a in (answers or {}).items() if asked.get(row) == a for n in FROM.get(row, [])}
    if seen:  # the person has seen that it is so
        values = {k: {**v, "sure": 1.0} if k in seen else v for k, v in reading["values"].items()}
        reading = {**reading, "values": values}
    held = {"schema": SCHEMA, "id": key, "reading": reading, "kept": kept, "set": info["rows"]}
    with atomic_write(look_file(path)) as tmp:
        Path(tmp).write_text(json.dumps(held, indent=1), encoding="utf-8")
    return {"name": slug, "path": str(path), "open": info["open"], "kept": kept, "settings": info["keys"], "brand": decided}


def look_file(profile: Path) -> Path:
    return profile.with_name(f"{profile.stem}.look.json")


def problem(profile: Path) -> str:
    """When load returned None, distinguish an unreadable look from a profile without one."""
    file = look_file(profile)
    return f"{file.name} is damaged or belongs to another profile" if file.is_file() else ""


def load(profile: Path, now: Callable[[str], Any] | None = None) -> dict | None:
    """What was read for this profile: ``{reading, kept}``, or None when it was not made from a video. ``now`` gives the
    profile's settings as they are today: what was changed since is a difference wanted."""
    profile = Path(profile)
    try:
        doc = json.loads(look_file(profile).read_text(encoding="utf-8"))
        json.dumps(doc, ensure_ascii=False).encode()  # half a character, which nothing can print
        said = " ".join(map(str, tomllib.loads(profile.read_text(encoding="utf-8")).get("changelog") or []))
    except (OSError, ValueError, TypeError, RecursionError):
        return None
    if not _sound(doc) or doc["id"] not in said:
        return None
    if now is not None:
        doc["kept"] = [*doc["kept"], *_changed(doc, now)]
    return doc


def _number(v: Any) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and abs(v) < 1e6  # "not a number" and infinity are none


def _colour(v: Any) -> bool:
    return isinstance(v, str) and bool(propose.COLOUR.fullmatch(v))


def _same(a: Any, b: Any) -> bool:
    return a == b or (_colour(a) and _colour(b) and a.lower() == b.lower())


# what `rushes.look.match` counts with, by what it has to be
KINDS: dict[Callable[[Any], bool], str] = {
    _number: "frame.shape text.size text.y text.pen text.big.pen text.box text.outline text.lines rhythm.cuts_per_min sound.under_db",
    _colour: "colour.ink text.plate text.edge_colour",
    lambda v: v == "" or _colour(v): "colour.accent",
    lambda v: isinstance(v, bool): "text.serif text.narrow text.italic text.big.serif text.big.narrow text.big.italic text.upper text.single sound.music sound.hits",
    lambda v: isinstance(v, str): "text.side text.entrance colour.job change.kind",
    lambda v: v in ("none", "captions", "large"): "text.kind",
}  # fmt: skip


def _values(values: Any) -> bool:
    """Whether the comparison can count with these: every value it uses is of its kind, and none is missing."""
    if not isinstance(values, dict) or not all(
        isinstance(v, dict) and "value" in v and _number(v.get("sure")) for v in values.values()
    ):
        return False
    if not all(ok(values[k]["value"]) for ok, names in KINDS.items() for k in names.split() if k in values):
        return False
    needs = {"text.kind", "frame.shape"}
    if "text.kind" in values and values["text.kind"]["value"] != "none":
        needs |= {"colour.ink", "text.entrance"} | ({"text.y"} if values["text.kind"]["value"] == "captions" else set())
    return needs <= set(values)


def _sound(doc: Any) -> bool:
    """Whether a look file is as `save` wrote it: somebody may have changed or cut it.
    Test: tests/test_look_match.py::test_no_damage_to_a_look_file_stops_the_comparison"""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or not isinstance(doc.get("id"), str) or len(doc["id"]) < 8:
        return False
    kept, was = doc.get("kept"), doc.get("set")
    return (
        isinstance(doc.get("reading"), dict)
        and _values(doc["reading"].get("values"))
        and isinstance(kept, list)
        and all(
            isinstance(k, dict)
            and "part" in k
            and isinstance(k["part"], str | None)
            and isinstance(k.get("what"), str)
            and isinstance(k.get("why"), str)
            for k in kept
        )
        and isinstance(was, dict)
        and all(isinstance(x, dict) and isinstance(x.get("title"), str) and isinstance(x.get("keys"), dict) for x in was.values())
    )


def _changed(doc: dict, now: Callable[[str], Any]) -> list[dict]:
    named = {k["part"] for k in doc["kept"]}
    out = []
    for row, one in (doc.get("set") or {}).items():
        other = [(k, v) for k, was in one["keys"].items() if not _same(v := propose.value_of(now, k), was)]
        if other and row not in named:
            k, v = other[0]
            out.append({"part": row, "what": one["title"], "why": f"You changed it in the profile: {k} is now {json.dumps(v)}."})
    return out
