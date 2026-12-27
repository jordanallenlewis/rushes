"""The edit history over HTTP (#850): the list, one step (undo, redo, back, name, forget), and two versions side by side.

A step runs inside this process and never starts a run. It is taken while a run is working as well: the history has it
at once, edits.json follows when the run has let go of it (``written`` is false until then).

Invariants:
- A step is taken while a run holds the take. Test: tests/test_serve_edits.py::test_undo_while_a_run_is_working
- An undo never leaves a storyboard nobody can play. Test: tests/test_undo_storyboard.py::test_an_undo_never_leaves_a_storyboard_nobody_can_play
- Two pages at once: a step names its change, so the second page never undoes another one. Test: tests/test_serve_edits.py::test_two_pages_at_once
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

from .. import edit_effects, edit_history, edit_log, origin, shorts_view
from ..contract import RushesError
from ..pipeline import Ctx
from ..profiles import Profile, load
from . import storyboard

OP = re.compile(r"[A-Za-z0-9_-]{1,64}")
AGREED_MOST = 5000
SHORTS_MOST = 50


def context(take: Path, run: Path, prof: str, dirs: list[str]) -> tuple[Ctx, Profile]:
    """The run, and the style without this video's own values."""
    base = load(prof, dirs)
    return Ctx(take=take, outdir=run, profile=base), base


def _ctx(take: Path, run: Path, prof: str, dirs: list[str]) -> Ctx:
    return context(take, run, prof, dirs)[0]


def _op(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not OP.fullmatch(value):
        raise RushesError("usage", "This change is not in the history.", fix="Reload the page.")
    return value


def show(take: Path, run: Path, prof: str, dirs: list[str]) -> dict:
    """The answer of ``GET /edits``: ``edit_history.view`` with ``written`` and ``waiting``, what the next run makes
    (None: the video shows every change, or it is not known because no run of this version finished yet)."""
    if not (take / edit_log.LOG).exists() and not (take / "edits.json").exists():
        return edit_history.view({"start": {}, "operations": []}) | {"written": True, "waiting": None}
    written = edit_log.settle(take)
    seen = edit_history.view(edit_log.load(take))
    ready = (run / "state.json").is_file()
    now = edit_log.snapshot(take)
    return seen | {
        "written": written,
        "waiting": edit_effects.waiting(_ctx(take, run, prof, dirs), now) if ready else None,
        "export": {**now.get("export", {}), **now.get("thumbnail", {})},
    }


def _export(take: Path, run: Path, prof: str, dirs: list[str], body: dict) -> dict:
    """A choice in Export. A headline can carry the moment of the thumbnail it was edited on."""
    field, value = body.get("field"), body.get("value")

    def moment(t: Any) -> bool:
        return type(t) in (float, int) and 0 <= t < 10**6 and math.isfinite(t)

    if body.keys() - {"action", "profile", "field", "value", "frame"} or not isinstance(field, str):
        raise RushesError("usage", "Unknown export change.", fix="Choose a field in Export.")
    limits = {"title": 100, "description": 5000, "text": 100}
    if field in limits:
        valid = isinstance(value, str) and len(value) <= limits[field] and "\0" not in value
        if valid and field != "description":
            value = " ".join(value.split())
            valid = bool(value)
    elif field == "thumbnail":
        valid = type(value) is int and 1 <= value <= 12 and (run / "out" / f"thumbnail_{value}.jpg").is_file()
    elif field == "frame":
        valid = moment(value)
    else:
        valid = False
    if not valid or ("frame" in body and (field != "text" or not moment(body["frame"]))):
        raise RushesError("usage", "Invalid export choice.", fix="Check the text or choose an available picture.")
    _ctx(take, run, prof, dirs)  # a missing profile is read-only
    section = "thumbnail" if field in ("frame", "text") else "export"
    label = {"frame": "thumbnail moment", "text": "thumbnail words"}.get(field, field)
    say = f"Chose thumbnail {value}" if field == "thumbnail" else f"Changed the {label}"
    before = edit_log.snapshot(take)
    after = {**before.get(section, {}), field: value}
    if "frame" in body:
        after["frame"] = body["frame"]
    edits = [{"entry": section, "to": after}]
    # The thumbnail renderer puts a manual moment or headline first.
    if section == "thumbnail" and before.get("export", {}).get("thumbnail", 1) != 1:
        edits.append({"entry": "export", "to": {**before["export"], "thumbnail": 1}})
    changed = any(before.get(e["entry"]) != e["to"] for e in edits)
    ops = []
    if changed:

        def unmoved(_: dict, history: dict) -> None:
            previous = edit_log.add_up(history["start"], history["operations"][:-1])["entries"]
            if any(previous.get(e["entry"]) != before.get(e["entry"]) for e in edits):
                raise RushesError("usage", "The export changed.", fix="Reload and try again.")

        row = edit_history.row(origin.who(), say=say, set=edits)
        edit_log.write(take, [row], unmoved)
        ops.append(row["op"])
    seen = show(take, run, prof, dirs)
    return {
        "changed": changed,
        "say": say,
        "ops": ops,
        "written": seen["written"],
        "effect": seen["waiting"],
        "ask": [],
        "edits": seen,
    }


def step(take: Path, run: Path, prof: str, dirs: list[str], body: dict, boards: storyboard.Boards | None = None) -> dict:
    """The answer of ``POST /edits``: what was done or has to be agreed to first, what it makes again, and the list."""
    if body.get("action") == "export":
        return _export(take, run, prof, dirs, body)
    agreed, dry = body.get("agreed", []), body.get("dry", False)
    if body.keys() - {"action", "op", "name", "agreed", "dry", "profile"} or not isinstance(dry, bool):
        raise RushesError("usage", "This step is not one the history knows.", fix='{"action": "undo", "op": "id"}')
    if not isinstance(agreed, list) or len(agreed) > AGREED_MOST or not all(isinstance(x, str) for x in agreed):
        raise RushesError("usage", "agreed is a list of changes", fix='"agreed": ["id"]')
    name = body.get("name")
    if name is not None and not isinstance(name, str):
        raise RushesError("usage", "A name is text.", fix='"name": "First version"')
    check = storyboard.playable(boards or storyboard.Boards(), take, run, prof)
    done = edit_history.act(
        take,
        str(body.get("action") or ""),
        by=origin.who(),
        op=_op(body.get("op")),
        name=name,
        agreed=agreed,
        check=check,
        dry=dry,
    )
    before, after = done.pop("before"), done.pop("after")
    effect = edit_effects.step(_ctx(take, run, prof, dirs), before, after) if (run / "state.json").is_file() else None
    return done | {"effect": effect, "edits": show(take, run, prof, dirs)}


def shorts(take: Path, run: Path, prof: str, dirs: list[str], body: dict | None = None) -> dict:
    """The answer of ``GET`` and ``POST /shorts`` (`shorts_view.overview`); ``body`` ``{"shorts": [{"from", "to"}]}``
    chooses them, an empty list lets Rushes pick again. Written like a step of the history, also while a run works."""
    ctx, written = Ctx(take=take, outdir=run, profile=load(prof, dirs)), True  # first: a style that is gone saves nothing
    if body is not None:
        rows = body.get("shorts")
        if body.keys() - {"shorts", "profile"} or not isinstance(rows, list) or len(rows) > SHORTS_MOST:
            raise RushesError("usage", "shorts is a list of passages", fix='"shorts": [{"from": 3, "to": 10}]')
        if not all(isinstance(r, dict) and r.keys() == {"from", "to"} and all(_sentence(v) for v in r.values()) for r in rows):
            raise RushesError("usage", "a Short is its first and its last sentence", fix='{"from": 3, "to": 10}')
        written = edit_history.choose_shorts(take, rows, origin.who())
    return shorts_view.overview(ctx) | {"written": written}


def _sentence(v: Any) -> bool:
    return type(v) is int and 0 <= v < 10**6


def compare(take: Path, a: Any, b: Any, dirs: list[str]) -> dict:
    first = _op(a)
    if first is None:
        raise RushesError("usage", "Compare needs a version.", fix="?a=<id>, and b=<id> for a second one")
    known = (take / edit_log.LOG).exists() or (take / "edits.json").exists()
    history = edit_log.load(take) if known else {"start": {}, "operations": []}
    return {"differences": edit_history.compare(history, first, _op(b), storyboard.Showing(take, history, dirs))}
