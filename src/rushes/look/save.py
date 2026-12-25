"""Write a look as a new profile, and beside it what was read, so that an edit can be held against it later.

``<name>.toml`` is a normal profile. ``<name>.look.json`` holds the reading's numbers and the differences wanted, never the
video's name, a picture or a sound. It stays on this computer: a shared style is the profile alone.

Invariants:
- A profile that exists is never replaced. Test: tests/test_look_propose.py::test_an_existing_profile_is_never_replaced
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .. import profiles
from ..cache import atomic_write
from ..contract import RushesError
from . import propose
from .read import SCHEMA


def kept_on_purpose(doc: dict, info: dict) -> list[dict]:
    """What differs from the video because the person wants it, was not asked, or because Rushes has no setting."""
    titles = {x["id"]: x["title"] for x in doc["rows"]}
    return (
        [{"part": o["id"], "what": o["title"], "why": f"You chose: {o['chose']}."} for o in info["own"]]
        + [{"part": i, "what": titles[i], "why": "It could not be read well, so it was left as it was."} for i in info["open"]]
        + [{"part": c.get("part"), "what": c["what"], "why": c["instead"]} for c in doc["cannot"]]
    )


def save(
    reading: dict, name: str, extends: str = "talking-head", answers: dict[str, Any] | None = None, directory: Path | None = None
) -> dict:
    """Write the profile and its look file; ``{name, path, open, kept, settings}``."""
    from ..profile_builder import ProfileBuilderError, ProfileExistsError, profile_slug, publish_text, user_profiles_dir  # noqa: PLC0415

    try:
        slug = profile_slug(name)
    except ProfileBuilderError as e:
        raise RushesError("usage", str(e), fix="give a name such as my-look") from e
    if (profiles.BUILTIN / f"{slug}.toml").exists():
        raise RushesError("locked", f"{slug} is a built-in profile", fix="choose another name")
    doc = propose.propose(reading)
    text, info = propose.profile_text(doc, slug, extends, answers)
    folder = (directory or user_profiles_dir()).expanduser()
    try:
        path = publish_text(text, slug, directory=folder)
    except ProfileExistsError as e:
        raise RushesError("locked", f"you have a profile {slug} already", fix="choose another name") from e
    except ProfileBuilderError as e:
        raise RushesError("usage", str(e), fix="choose another folder") from e
    kept = kept_on_purpose(doc, info)
    with atomic_write(look_file(path)) as tmp:
        Path(tmp).write_text(json.dumps({"schema": SCHEMA, "reading": reading, "kept": kept}, indent=1), encoding="utf-8")
    return {"name": slug, "path": str(path), "open": info["open"], "kept": kept, "settings": info["keys"]}


def look_file(profile: Path) -> Path:
    return profile.with_name(f"{profile.stem}.look.json")


def load(profile: Path) -> dict | None:
    """What was read for this profile: ``{reading, kept}``, or None when it was not made from a video."""
    try:
        doc = json.loads(look_file(Path(profile)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    ok = isinstance(doc, dict) and doc.get("schema") == SCHEMA and isinstance((doc.get("reading") or {}).get("values"), dict)
    return doc if ok else None
