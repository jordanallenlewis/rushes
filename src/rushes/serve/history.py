"""The edit history over HTTP (#850): the list, one step (undo, redo, back, name, forget), and two versions side by side.

A step runs inside this process and never starts a run. It is taken while a run is working as well: the history has it
at once, edits.json follows when the run has let go of it (``written`` is false until then).

Invariants:
- A step is taken while a run holds the take. Test: tests/test_serve_edits.py::test_undo_while_a_run_is_working
- An undo never leaves a storyboard nobody can play. Test: tests/test_undo_storyboard.py::test_an_undo_never_leaves_a_storyboard_nobody_can_play
- Two pages at once: a step names its change, so the second page never undoes another one. Test: tests/test_serve_edits.py::test_two_pages_at_once
- Thumbnail previews draw without changing the edit or its history. Test: tests/test_serve_edits.py::test_preview_one_thumbnail_does_not_save_or_pick
"""

from __future__ import annotations

import base64
import io
import json
import re
import tempfile
from pathlib import Path
from typing import Any

from .. import artifacts, edit_effects, edit_history, edit_log, origin, shorts_view
from ..contract import RushesError
from ..pipeline import Ctx
from ..profiles import Profile, load, with_take_values
from . import guard, media, storyboard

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
    return seen | {"written": written, "waiting": edit_effects.waiting(_ctx(take, run, prof, dirs), now) if ready else None}


def step(take: Path, run: Path, prof: str, dirs: list[str], body: dict, boards: storyboard.Boards | None = None) -> dict:
    """The answer of ``POST /edits``: what was done or has to be agreed to first, what it makes again, and the list."""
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


def _thumbnail_slot(body: dict) -> int:
    slot = body.get("slot")
    if body.keys() - {"profile", "slot", "change"} or type(slot) is not int or "change" not in body:
        raise RushesError("usage", "Choose a thumbnail and the fields to change.", fix="Supply slot and change.")
    part = {"items": {str(slot): body["change"]}}
    artifacts._check("edits", {"schema": artifacts.schema_id("edits"), "thumbnail": part}, "thumbnail")
    return slot


def thumbnail(take: Path, body: dict, run: Path | None = None, prof: str = "", dirs: list[str] | None = None) -> dict:
    """Save a partial change, or restore this slot with an empty change."""
    slot = _thumbnail_slot(body)
    prof = prof or body.get("profile") or "talking-head"

    def check(change: dict) -> None:
        folder = run or guard.confine(take, "_rushes", prof)
        thumbnail_preview(take, folder, prof, dirs or [], {**body, "change": change}, saving=True)

    return {"written": edit_history.choose_thumbnail(take, slot, body["change"], origin.who(), check)}


def thumbnail_preview(take: Path, run: Path, prof: str, dirs: list[str], body: dict, *, saving: bool = False) -> dict:
    """Draw a preview or check a pending save without changing the files of the run."""
    from PIL import Image  # noqa: PLC0415

    from ..stages import thumbnails as stage  # noqa: PLC0415
    from ..thumbs import rounds  # noqa: PLC0415

    slot, change = _thumbnail_slot(body), body["change"]
    try:
        for name in ("edl", "ingest", "analysis", "picture", "scan", "redact", "screen", "thumbs/originals"):
            guard.confine(run, f"work/{name}.json")
        edits = guard.confine(take, "edits.json")
        doc = artifacts.read_artifact(edits, "edits") if edits.exists() else {}
        if not saving:
            current = doc.get("thumbnail", {}).get("items", {}).get(str(slot), {})
            change = edit_history.thumbnail_item(current, change)
        profile = with_take_values(load(prof, dirs), doc.get("profile", {}), "edits.json")
        ctx = Ctx(take, run, profile, apply_take_profile=False)
        work = guard.confine(run, "work/thumbs")
        settings = profile.section("thumbnails")
        score = stage.table(settings, "score")
        limits = rounds.limits_from(score)
        originals = work / "originals.json"
        saved = json.loads(originals.read_text()) if originals.is_file() else None

        def cleared(line: str) -> bool:
            return stage._cleared(ctx, line)

        try:
            if saved is None:
                if saving:
                    rounds.check_words(change.get("text", ""), limits, cleared)
                    return {}
                raise RushesError("usage", "Make the thumbnails before previewing a change.")
            card = saved["cards"][slot - 1]
            pool = saved.get("pool", [])
            text, design, at, _ = rounds.edit_fields(card, change, pool, limits, cleared)
        except ValueError as exc:
            raise RushesError("usage", str(exc), fix="Change the words or layout.") from None
        width = rounds.PREVIEW
        height = round(width * profile.get("thumbnails.height") / profile.get("thumbnails.width"))
        if at is None:
            at = card.get("take_t")
        edl = artifacts.read_artifact(ctx.w("edl.json"), "edl")
        redacted = stage.redaction_windows(ctx, edl["pieces"])
        if at is not None and any(start - 0.2 <= at <= end + 0.2 for start, end in redacted):
            raise RushesError("usage", "This frame is in a private moment.", fix="Try a suggested frame.")
        photo = None
        if at is None or at == card.get("take_t"):
            raw = card["_photo"]
            name = Path(raw["path"]).relative_to(work).as_posix()
            raw["path"] = guard.confine(work, name)
            photo = rounds.Photo(**raw)
        elif saved.get("measurements"):
            photo = stage.cached_choice(work / f"chosen-{at:.6f}.png", saved["measurements"], at)
        with tempfile.TemporaryDirectory() as tmp:
            if not photo:
                ingest = artifacts.read_artifact(ctx.w("ingest.json"), "ingest")
                analysis = artifacts.read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else {}
                role = stage.presenter_role(ctx, ingest, analysis)
                ingest[role] = str(media._source(take, run, ingest[role]))
                presenter = (analysis.get("rushes") or {}).get(role) or {"offset": stage.video_offset_s(ingest, role)}
                plan = artifacts.read_artifact(ctx.w("picture.json"), "picture") if ctx.w("picture.json").exists() else {}
                photo = stage.chosen_photo(
                    ctx,
                    at,
                    Path(tmp) / "frame.png",
                    edl,
                    ingest,
                    role,
                    presenter,
                    redacted,
                    settings.get("work_height", 0) if saving else height,
                    stage.grade(plan, role),
                    preview=not saving,
                )
                if not photo:
                    raise RushesError("usage", "Choose a clear frame inside a kept shot.", fix="Try a suggested frame.")
            style = card.get("layout", saved.get("style", "poster"))
            options = stage.design_options(ctx, style)
            if saving or (style not in ("band", "poster") and set(change) == {"text"}):
                try:
                    trial = rounds.redraw(
                        {**card, "slot": slot, "_photo": photo},
                        change,
                        pool,
                        (settings["width"], settings["height"]),
                        score,
                        options,
                        Path(tmp),
                        lambda _: photo,
                        cleared,
                        stage.restager(ctx, root=work),
                    )
                except ValueError as exc:
                    raise RushesError("usage", str(exc), fix="Try another frame or fewer words.") from None
                if saving:
                    return {}
                with Image.open(trial["file"]) as rendered:
                    image = rendered.resize((width, height))
            else:
                made = rounds.draw(
                    photo,
                    design,
                    text,
                    (width, height),
                    options.get("position", "auto"),
                    final=False,
                    style=style,
                    options=options,
                )
                if not made.gates["whole_head"]:
                    raise RushesError("usage", "This crop cuts through a head.", fix="Try a suggested frame.")
                image = made.image
            jpg = io.BytesIO()
            image.save(jpg, format="JPEG", quality=90)
            return {"jpeg": base64.b64encode(jpg.getvalue()).decode("ascii")}
    except (guard.Refused, media.NotThere, OSError, KeyError, IndexError, ValueError, TypeError):
        raise RushesError("usage", "This thumbnail preview is unavailable.", fix="Make the thumbnails again.") from None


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
