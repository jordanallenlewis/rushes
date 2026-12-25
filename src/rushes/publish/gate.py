"""What publish may ship (ADR 0007, DESIGN 10.15): only a master whose gates ran after it was rendered, and passed; and
only a Short of the edit as it is now (``shorts_outdated``)."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

from ..artifacts import read_artifact
from ..contract import RushesError
from ..util import jload

if TYPE_CHECKING:
    from ..pipeline import Ctx, Stage


def check_publishable(outdir: Path) -> None:
    """Raise ``gate_failed`` unless out/qa.json passed AND state.json shows render then qa both done, qa after render.

    A missing qa.json is ``usage`` (the run never got that far). Render deletes qa.json when it starts and writes a
    failing one when a render gate fails, so an older passing verdict can never stand for a newer master."""
    qa_p = Path(outdir) / "out" / "qa.json"
    if not qa_p.exists():
        raise RushesError(
            "usage",
            "publish needs a passed run (out/qa.json pass); run `rushes run` first",
            fix="rushes run <take> with the same profile",
        )
    qa = jload(qa_p)
    st_p = Path(outdir) / "state.json"
    stages = jload(st_p).get("stages", {}) if st_p.exists() else {}
    r, q = stages.get("render", {}), stages.get("qa", {})
    why = ""
    if qa.get("pass") is not True:
        why = f"the master failed its QA gates {qa.get('failed') or []}"
    elif r.get("status") != "done" or q.get("status") != "done":
        why = f"render is {r.get('status', 'not run')} and qa is {q.get('status', 'not run')} (both must be done)"
    elif str(q.get("at", "")) < str(r.get("at", "")):
        why = "qa ran before the latest render: the master on disk was never gated"
    if why:
        raise RushesError(
            "gate_failed",
            f"publish refused: {why} (out/qa.json, state.json)",
            stage="qa",
            file="out/qa.json",
            fix="re-run `rushes run` until render and qa pass, then publish",
        )


def clip_name(item: dict) -> str:
    """The file name of a Short in out/shorts.json, which names it by the full path it had when it was made."""
    return re.split(r"[\\/]", str(item.get("file") or ""))[-1]


def given(outdir: Path) -> dict:
    """The ``set`` and ``hardware`` of the command that made the Shorts (``rushes run --set ... --hardware ...``)."""
    try:
        got = jload(Path(outdir) / "state.json")["stages"]["shorts"]["given"]
        return {"set": [str(v) for v in got.get("set") or []], "hardware": got.get("hardware") or None}
    except (OSError, ValueError, LookupError, AttributeError, TypeError):
        return {"set": [], "hardware": None}


def as_run(ctx: Ctx, paths: list[str]) -> Ctx:
    """``ctx`` with the settings the Shorts' run was given on its command line, which a page or a listing cannot know. A change
    of the profile since is still seen."""
    from ..pipeline import Ctx  # noqa: PLC0415
    from ..profiles import ProfileError, load  # noqa: PLC0415

    said = given(ctx.outdir)
    if not said["set"] and not said["hardware"]:
        return ctx
    try:
        prof = load(str(ctx.profile.path or ctx.profile.name), paths, said["hardware"], said["set"])
    except ProfileError:  # a setting that this version of Rushes no longer has
        return ctx
    return Ctx(ctx.take, ctx.outdir, prof)


def shorts_outdated(ctx: Ctx, command: str = "") -> dict[str, str] | None:
    """Why the Shorts in out/ are not the ones of the edit as it is now: ``why`` (one plain sentence) and ``fix`` (the
    command that makes them again). None when they are, and when the finished step made none.

    Up to date means what the runner means by it: ``rushes run`` would leave the Shorts step alone, and every step it
    is made from. Times say nothing (ADR 0020): a Short that is still right keeps its older time, and Shorts are made
    beside the master."""
    from ..pipeline import load_state  # noqa: PLC0415

    command = command or f"rushes run <take> --profile {ctx.profile.name}"
    out = ctx.outdir / "out"
    again = {"why": "the files of the Shorts are not the ones the last run made", "fix": f"{command} --only shorts --force"}
    state = load_state(ctx)
    done = (state["stages"].get("shorts") or {}).get("status") == "done"
    try:
        names = [clip_name(item) for item in read_artifact(out / "shorts.json", "shorts")]
    except (OSError, ValueError, RushesError):
        names = None if done else []
    if done and names == []:
        return None
    if "shorts" in (ctx.p("stages.skip") or []) or ctx.p("shorts.enabled", True) is False or int(ctx.p("shorts.count") or 0) <= 0:
        if not any(out.glob("short_*.mp4")):
            return None
        fix = f"switch them on (shorts.enabled, shorts.count, stages.skip), then {command}"
        return {"why": "Shorts are switched off in the settings, and these are from an earlier run", "fix": fix}
    if not done:
        return {"why": "the Shorts are not finished", "fix": command}
    if not _stands(ctx, "shorts"):
        from ..project_desk import sources  # noqa: PLC0415

        if not sources(ctx.take):
            why = "the recording is no longer in the project, so Rushes cannot tell whether the Shorts are of this edit"
            return {"why": why, "fix": f"put the recording back into {ctx.take}, then try again"}
        why = "the Shorts are not up to date: the edit, the captions, the settings or Rushes itself changed since they were made"
        if _board_waits(ctx):
            command = f"look at the storyboard and approve it, then {command}"  # a run stops there
        return {"why": why, "fix": command}
    if names is None or not all(_as_made(ctx, state, f"out/{name}") for name in ["shorts.json", *names]):
        return again  # the runner looks at the step's key only, so it is told to make them
    return None


def _board_waits(ctx: Ctx) -> bool:
    """Whether a person has to approve the storyboard before a run goes on."""
    from ..storyboard import approve  # noqa: PLC0415

    return approve.wanted(ctx, _entries(ctx))[1]


def _entries(ctx: Ctx) -> dict:
    """The edits in force, also one that is not in edits.json yet."""
    from .. import edit_log  # noqa: PLC0415

    there = (ctx.take / edit_log.LOG).exists() or (ctx.take / "edits.json").exists()
    return edit_log.snapshot(ctx.take) if there else {}


def _stands(ctx: Ctx, name: str) -> bool:
    """Whether a run would leave the step ``name`` alone, and every step it is made from: their keys are still right,
    no edit waits (one made while a run reads edits.json), and the storyboard asks of them what it asked then."""
    from .. import edit_log  # noqa: PLC0415
    from ..pipeline import load_stages, load_state, stage_graph  # noqa: PLC0415
    from ..storyboard import approve  # noqa: PLC0415

    if not edit_log.settle(ctx.take):
        return False
    stages, records, skip = load_stages(), load_state(ctx)["stages"], ctx.p("stages.skip") or []
    deps, todo, seen = stage_graph(ctx.profile, stages), [name], set(skip)
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            if not _finished(ctx, stages[n], records.get(n) or {}):
                return False
            todo += deps[n]
    was, asks = approve.asked(ctx), approve.wanted(ctx, _entries(ctx))[0]
    return all((was.get(n) or []) == (asks.get(n) or []) for n in seen)


def _finished(ctx: Ctx, st: Stage, record: dict) -> bool:
    """The runner's own answer (``kept.finished``). A step that ran on another device than planned (the worker or the
    graphics card was busy) is of this edit too: a run may repeat it on the better device, for no change to the edit."""
    from .. import kept  # noqa: PLC0415
    from ..pipeline import cache_key  # noqa: PLC0415

    if kept.finished(ctx, st):
        return True
    planned = record.get("planned_key")
    try:
        return bool(planned) and record.get("status") == "done" and cache_key(ctx, st) == planned
    except (OSError, RushesError):
        return False


def _as_made(ctx: Ctx, state: dict, rel: str) -> bool:
    """The file is there and is the one the step wrote (an older version of the video can be put back over it)."""
    from ..pipeline import _file_id  # noqa: PLC0415

    now, made = _file_id(ctx.outdir / rel), (state.get("files") or {}).get(rel)
    return now is not None and (not made or made.get("id") == now)


# run folder -> when it was looked at, what it looked like, and the answer for it
_TOLD: dict[str, tuple[float, str, dict[str, str]]] = {}
_TOLD_S = 30.0  # not longer: a file outside the project (an intro clip) is not among the ones looked at


def _look(ctx: Ctx, names: list[str]) -> str | None:
    """What the answer depends on, by the sizes and times of the files. For a page that asks again and again; publish
    never goes by it."""
    from ..pipeline import qa_inputs  # noqa: PLC0415

    if (take := qa_inputs(ctx.take, ctx.profile)) is None:
        return None
    run = ctx.outdir
    files = [run / "state.json", run / "storyboard.json", run.parent / "storyboard-modes.json", run / "out/shorts.json"]
    files += sorted((run / "work/storyboard").glob("*.json")) + [run / "out" / n for n in names]
    stats = [(str(f), s.st_size, s.st_mtime_ns) for f in files if f.is_file() and (s := f.stat())]
    return repr((take, names, stats))


def outdated_files(ctx: Ctx, names: list[str], paths: list[str] | None = None) -> dict[str, str]:
    """``file name -> why`` for the Shorts among ``names`` (files in out/) that are not of the edit as it is now, and
    for the ones left over from a run that made more. Never fails: a listing shows what is there."""
    clips = [n for n in names if re.fullmatch(r"short_\d+\.mp4", n)]
    if not clips:
        return {}
    try:
        ctx = as_run(ctx, paths or [])
        look = _look(ctx, clips)
        at, seen, answer = _TOLD.get(str(ctx.outdir), (0.0, "", {}))
        if look is None or seen != look or time.monotonic() - at > _TOLD_S:
            answer = _outdated(ctx, clips)
            _TOLD[str(ctx.outdir)] = (time.monotonic(), look or "", answer)
        return dict(answer)
    except (OSError, ValueError, RushesError):
        return dict.fromkeys(clips, "Rushes cannot read what this Short was made from")


def _outdated(ctx: Ctx, clips: list[str]) -> dict[str, str]:
    from ..pipeline import load_state  # noqa: PLC0415

    try:
        if said := shorts_outdated(ctx, "run again"):
            working = any(s.get("status") == "running" for s in load_state(ctx)["stages"].values())
            do = "Run again to make them new" if said["fix"] == "run again" else f"To make it right: {said['fix']}"
            return dict.fromkeys(clips, said["why"] if working else f"{said['why']}. {do}")
        made = {clip_name(item) for item in read_artifact(ctx.outdir / "out" / "shorts.json", "shorts")}
    except (OSError, ValueError, RushesError):
        return dict.fromkeys(clips, "the list of the Shorts cannot be read")
    return {n: "this Short is left over from an earlier run, and the last one did not make it" for n in clips if n not in made}


def check_short(ctx: Ctx, n: int, command: str) -> dict:
    """Short ``n`` (from 1) of the run, its ``file`` in this run's own out/. ``gate_failed`` when the Shorts are not of
    the edit as it is now, ``usage`` when there is no such number."""
    if said := shorts_outdated(ctx, command):
        raise RushesError(
            "gate_failed",
            f"publish refused: {said['why']}. To make it right: {said['fix']}",  # the terminal shows the message only
            stage="shorts",
            file="out/shorts.json",
            fix=said["fix"],
        )
    p = ctx.outdir / "out" / "shorts.json"
    items = read_artifact(p, "shorts") if p.is_file() else []
    if not items:
        raise RushesError(
            "usage",
            "there are no Shorts in this run",
            fix=f"drop --short, or switch them on (shorts.enabled, shorts.count), then {command}",
        )
    if not 1 <= n <= len(items):
        have = "only --short 1" if len(items) == 1 else f"--short 1 to {len(items)}"
        raise RushesError("usage", f"there is no Short {n} in this run", fix=f"this run has {have}")
    return {**items[n - 1], "file": str(ctx.outdir / "out" / clip_name(items[n - 1]))}
