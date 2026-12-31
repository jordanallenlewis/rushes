"""The edit history over HTTP (#850): the list, one step (undo, redo, back, name, forget), and two versions side by side.

A step runs inside this process and never starts a run. It is taken while a run is working as well: the history has it
at once, edits.json follows when the run has let go of it (``written`` is false until then).

Invariants:
- A step is taken while a run holds the take. Test: tests/test_serve_edits.py::test_undo_while_a_run_is_working
- An undo never leaves a storyboard nobody can play. Test: tests/test_undo_storyboard.py::test_an_undo_never_leaves_a_storyboard_nobody_can_play
- Two pages at once: a step names its change, so the second page never undoes another one. Test: tests/test_serve_edits.py::test_two_pages_at_once
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .. import edit_effects, edit_history, edit_log, origin, shorts_view
from ..contract import RushesError
from ..pipeline import Ctx
from ..profiles import Profile, ProfileError, load, with_take_values
from . import start, storyboard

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
    known = (take / edit_log.LOG).exists() or (take / "edits.json").exists()
    written = not known or edit_log.settle(take)
    seen = edit_history.view(edit_log.load(take) if known else {"start": {}, "operations": []})
    seen.update(written=written, waiting=None)
    now = edit_log.snapshot(take) if known else {}
    try:
        base = load(prof, dirs)
        current = with_take_values(base, edit_log.document(now).get("profile", {}), "edits.json")
    except (ProfileError, RushesError):
        return seen
    mode, lock = start.subtitles(current)
    upright = start.shape_of(current) == "upright"
    seen["captions"] = {"mode": mode, "burn": current.get("captions.burn"), "upright": upright, "lock": lock}
    if known and (run / "state.json").is_file():
        seen["waiting"] = edit_effects.waiting(Ctx(take, run, base), now)
    return seen


def step(take: Path, run: Path, prof: str, dirs: list[str], body: dict, boards: storyboard.Boards | None = None) -> dict:
    """The answer of ``POST /edits``: what was done or has to be agreed to first, what it makes again, and the list."""
    agreed, dry, alone = body.get("agreed", []), body.get("dry", False), body.get("alone", False)
    known = {"action", "op", "name", "agreed", "alone", "dry", "profile"}
    if body.keys() - known or not isinstance(dry, bool) or not isinstance(alone, bool):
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
        alone=alone,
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
