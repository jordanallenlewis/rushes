"""Write a look as a new profile, and beside it what was read, so that an edit can be held against it later.

``<name>.toml`` is a normal profile. ``<name>.look.json`` holds the reading's numbers and the differences wanted, never the
video's name, a picture or a sound. It stays on this computer: a shared style is the profile alone. Both carry one number made
for this look, so a new profile of an old name does not inherit it.

Invariants:
- A profile that exists is never replaced. Test: tests/test_look_propose.py::test_an_existing_profile_is_never_replaced
- A question nobody answered is unknown, never a difference wanted. Test: tests/test_look_match.py::test_an_open_question_is_unknown_and_not_wanted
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
    """Write the profile and its look file; ``{name, path, open, kept, settings}``. ``paths``: where ``extends`` is looked for too."""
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
        path = publish_text(text, slug, directory=folder)
    except ProfileExistsError as e:
        raise RushesError("locked", f"you have a profile {slug} already", fix="choose another name") from e
    except ProfileBuilderError as e:
        raise RushesError("usage", str(e), fix="choose another folder") from e
    kept = kept_on_purpose(doc, info)
    held = {"schema": SCHEMA, "id": key, "reading": reading, "kept": kept, "set": info["rows"]}
    with atomic_write(look_file(path)) as tmp:
        Path(tmp).write_text(json.dumps(held, indent=1), encoding="utf-8")
    return {"name": slug, "path": str(path), "open": info["open"], "kept": kept, "settings": info["keys"]}


def look_file(profile: Path) -> Path:
    return profile.with_name(f"{profile.stem}.look.json")


def load(profile: Path, now: Callable[[str], Any] | None = None) -> dict | None:
    """What was read for this profile: ``{reading, kept}``, or None when it was not made from a video. ``now`` gives the
    profile's settings as they are today: what was changed since is a difference wanted."""
    profile = Path(profile)
    try:
        doc = json.loads(look_file(profile).read_text(encoding="utf-8"))
        ours = str(doc["id"]) in " ".join(map(str, tomllib.loads(profile.read_text(encoding="utf-8")).get("changelog") or []))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not ours or doc.get("schema") != SCHEMA or not isinstance((doc.get("reading") or {}).get("values"), dict):
        return None
    if now is not None:
        doc["kept"] = [*doc["kept"], *_changed(doc, now)]
    return doc


def _changed(doc: dict, now: Callable[[str], Any]) -> list[dict]:
    named = {k["part"] for k in doc["kept"]}
    out = []
    for row, one in (doc.get("set") or {}).items():
        other = [(k, v) for k, was in one["keys"].items() if (v := propose.value_of(now, k)) != was]
        if other and row not in named:
            k, v = other[0]
            out.append({"part": row, "what": one["title"], "why": f"You changed it in the profile: {k} is now {json.dumps(v)}."})
    return out
