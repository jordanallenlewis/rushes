"""Whether the Shorts belong to the finished video (#1115): the question of ``in_step``, for ``rushes publish --short``.

A Short shows the same cut, words, blurs, pictures and sound as the video, and is made beside it. So what it was made from
(``inputs`` in ``state.json``) is held against what the video was made from. What only a Short reads counts by its own
last change, and a setting given for one run (``--set``) counts for that run. Only what is known to be older is refused:
where nothing was noted, the cut and the words are still compared (``shorts_choice.verified``).

Invariants:
- A Short of an older edit, older captions or older settings is refused. Test: tests/test_publish_shorts_in_step.py::test_an_edit_and_a_run_to_the_check
- A Short of which nothing was noted is published as before. Test: tests/test_publish_shorts_in_step.py::test_what_is_not_known_is_no_reason
- A Short that is still right is not refused. Test: tests/test_publish_shorts_in_step.py::test_still_right
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from .. import kept, pipeline
from ..contract import RushesError
from . import in_step

if TYPE_CHECKING:
    from ..pipeline import Ctx

SHORTS = "out/shorts.json"
SETTINGS = "were made with other settings"


def outdated(ctx: Ctx, command: str) -> dict | None:
    """None when the Shorts belong to the finished video or there are none, else ``why``, ``fix`` and ``run`` in the form of
    ``in_step.outdated``."""
    try:
        return _outdated(ctx, command)
    except in_step.DAMAGED:  # by records that somebody changed: nothing is known
        return None


def _outdated(ctx: Ctx, command: str) -> dict | None:
    run, now = ctx.outdir, pipeline.load_state(ctx)
    listed = in_step._report(run / SHORTS)
    if listed is not None and not listed.get("items"):
        return None
    if listed is None and not (run / SHORTS).is_file() and not now["stages"].get("shorts"):
        return None
    known = [now, *in_step._versions(run)]
    film, film_known = in_step._film(run, known)
    state, _ = in_step._state_of(run, SHORTS, known)
    why = _fault(ctx, now, film, state) if film_known else ""  # else nothing is known of the video; the cut is still compared
    if not why:
        return None
    skip, on = ctx.p("stages.skip") or [], []
    if "shorts" in skip:  # the last --set counts
        on.append(f"stages.skip={json.dumps([n for n in skip if n != 'shorts'])}")
    if not ctx.shorts_enabled:
        on.append("shorts.enabled=true")
    if on:  # a run would leave them as they are
        command += " " + in_step.typed([w for value in on for w in ("--set", value)])
        why += ", and Shorts are switched off now"
    force = kept.finished(ctx, pipeline.load_stages()["shorts"])  # the runner itself would find nothing to do
    fix, do = (command + " --force", {"force": True}) if force else (command, {})
    return in_step._with_storyboard(ctx, {"why": f"the Shorts {why}", "fix": fix} | ({} if on else {"run": do}))


def _fault(ctx: Ctx, now: dict, film: dict, state: dict) -> str:
    run, record = ctx.outdir, in_step._record(state, "shorts")
    video = {**in_step._inputs(film["stages"].get("qa")), **in_step._inputs(film["stages"].get("render"))}
    why = in_step._fault(ctx, now, film, state, "shorts", video, moved=True)
    if why == in_step.UNKNOWN:
        return ""
    if why == in_step.MAYBE:  # that input can be the same; the others are compared below
        why = in_step._wish(ctx, "shorts", record)
    if why and not why.startswith("may "):
        return why
    made = in_step._inputs(record)
    other = [(rel, video[rel]) for rel in made if rel in video and made[rel] != video[rel]]
    if state is film is now:  # what the video does not read itself, as it was when the video was made
        files, made_at = now.get("files") or {}, in_step._at(now, "render")
        for rel in made.keys() - video.keys():
            by, there = (files.get(rel) or {}).get("stage"), in_step._now(run, now, rel)
            if by and there and there != made[rel] and in_step._at(now, by) <= made_at:
                other.append((rel, there))
    if any(not in_step._unclear(run, now, rel, made[rel], there) for rel, there in other):
        return in_step.OTHER
    style, then = pipeline.style_values(ctx, "shorts"), record.get("style")
    if isinstance(then, dict) and any(style[k] != v for k, v in then.items() if k in style and k != "shorts.enabled"):
        return SETTINGS
    return ""


def check(ctx: Ctx, command: str) -> None:
    """Raise ``gate_failed`` when the Shorts do not belong to the finished video."""
    if old := outdated(ctx, command):
        raise RushesError(
            "gate_failed",
            f"publish refused: {old['why']}. To make them again: {old['fix']}",  # a terminal shows the message only
            stage="shorts",
            file=SHORTS,
            fix=old["fix"],
        )
