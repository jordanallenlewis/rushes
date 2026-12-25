"""What publish may ship (ADR 0007, DESIGN 10.15): only a master whose gates ran after it was rendered, and passed; and
only a Short of the edit as it is now (``Shorts``)."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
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


@dataclass
class Shorts:
    """The Shorts of one run folder. They are current when ``rushes run``, given again what the newest run was given (its
    --set and --hardware, ``state.json`` ``newest_run``; this command's own after them), would leave the step that makes
    them alone. Publish, status, the Outputs page and the agent tools all ask here.

    Times say nothing (ADR 0020): a Short that is still right keeps its older time, and Shorts are made beside the
    master."""

    take: Path | str
    run: Path
    profile: str
    paths: Sequence[str] = ()
    sets: Sequence[str] = ()
    hardware: str | None = None
    out: str | None = None

    def __post_init__(self) -> None:
        sets, hardware = newest_run(self.run)
        self.sets = list(dict.fromkeys(reversed([*sets, *self.sets])))[::-1]  # the last of two equal ones: the last one wins
        self.hardware = self.hardware or hardware

    @property
    def command(self) -> str:
        """The `rushes run` that makes them again, ready to paste."""
        return self._command(self.sets, self.hardware)

    def _command(self, sets: Sequence[str] = (), hardware: str | None = None) -> str:
        words = ["rushes", "run", str(self.take), "--profile", self.profile]
        words += [w for d in self.paths for w in ("--profile-path", d)]
        words += ["--hardware", hardware] if hardware else []
        words += [w for v in sets for w in ("--set", v)]
        words += ["--out", self.out] if self.out else []
        return subprocess.list2cmdline(words) if os.name == "nt" else shlex.join(words)

    def outdated(self) -> dict[str, str] | None:
        """Why they are not the ones of the edit as it is now: ``why`` (one plain sentence) and ``fix``. None when they
        are, and when the finished step made none. Never fails: what cannot be read is an answer too."""
        from ..pipeline import Ctx  # noqa: PLC0415
        from ..profiles import ProfileError, load  # noqa: PLC0415

        try:
            prof = load(self.profile, list(self.paths), self.hardware, list(self.sets))
            return self._outdated(Ctx(Path(self.take).resolve(), self.run, prof))
        except Exception as e:  # noqa: BLE001 - run and status end as they would without this check
            why = " ".join(str(getattr(e, "message", e)).split()).rstrip(".") or type(e).__name__
            fix = getattr(e, "fix", "") or self.command
            if isinstance(e, ProfileError) and (self.sets or self.hardware):
                fix = self._command()  # a setting that this Rushes no longer has: a run without it helps
            return {"why": f"Rushes cannot tell whether the Shorts are of this edit: {why}", "fix": fix}

    def _outdated(self, ctx: Ctx) -> dict[str, str] | None:
        from ..pipeline import load_state  # noqa: PLC0415
        from ..project_desk import sources  # noqa: PLC0415
        from ..storyboard import approve  # noqa: PLC0415

        out, state = ctx.outdir / "out", load_state(ctx)
        done = (state["stages"].get("shorts") or {}).get("status") == "done"
        items = self.items()
        if done and items == []:
            return None
        if (
            "shorts" in (ctx.p("stages.skip") or [])
            or ctx.p("shorts.enabled", True) is False
            or int(ctx.p("shorts.count") or 0) <= 0
        ):
            if not any(out.glob("short_*.mp4")):
                return None
            fix = f"switch them on (shorts.enabled, shorts.count, stages.skip), then {self.command}"
            return {"why": "Shorts are switched off in the settings, and these are from an earlier run", "fix": fix}
        if not done:
            return {"why": "the Shorts are not finished", "fix": self.command}
        entries = _entries(ctx)
        asks, waits = approve.wanted(ctx, entries)
        if not _stands(ctx, state, asks):
            if not sources(ctx.take):
                why = "the recording is no longer in the project, so Rushes cannot tell whether the Shorts are of this edit"
                return {"why": why, "fix": f"put the recording back into {ctx.take}, then try again"}
            why = "the Shorts are not up to date: the edit, the captions, the settings or Rushes itself changed since they were made"
            first = "look at the storyboard and approve it, then " if waits else ""  # a run stops there
            return {"why": why, "fix": first + self.command}
        if items is None or not all(
            _as_made(ctx, state, f) for f in ["out/shorts.json", *(f"out/{clip_name(i)}" for i in items)]
        ):
            why = "the files of the Shorts are not the ones the last run made"
            return {"why": why, "fix": f"{self.command} --only shorts --force"}  # the runner looks at the step's key only
        return None

    def items(self) -> list[dict] | None:
        """out/shorts.json, each ``file`` in this run's own out/ (a copied project names the first one's); None when it
        cannot be read."""
        out = self.run / "out"
        try:
            return [{**item, "file": str(out / clip_name(item))} for item in read_artifact(out / "shorts.json", "shorts")]
        except (OSError, ValueError, TypeError, AttributeError, RushesError):
            return None

    def outdated_files(self, names: list[str]) -> dict[str, str]:
        """``file name -> why`` for the Shorts among ``names`` (files in out/) that are not current, and for the ones left
        over from a run that made more."""
        clips = [n for n in names if re.fullmatch(r"short_\d+\.mp4", n)]
        if not clips:
            return {}
        if said := self.outdated():
            do = "Run again to make them new." if said["fix"] == self.command else f"To make it right: {said['fix']}"
            return dict.fromkeys(clips, f"{said['why']}." if _working(self.run) else f"{said['why']}. {do}")
        made = {clip_name(item) for item in self.items() or []}
        return {
            n: "this Short is left over from an earlier run, and the last one did not make it." for n in clips if n not in made
        }

    def pick(self, n: int) -> dict:
        """Short ``n`` (from 1), its ``file`` in this run's own out/. ``gate_failed`` when the Shorts are not current,
        ``usage`` when there is no such number."""
        if said := self.outdated():
            raise RushesError(
                "gate_failed",
                f"publish refused: {said['why']}. To make it right: {said['fix']}",  # the terminal shows the message only
                stage="shorts",
                file="out/shorts.json",
                fix=said["fix"],
            )
        if not (items := self.items()):
            fix = f"drop --short, or switch them on (shorts.enabled, shorts.count), then {self.command}"
            raise RushesError("usage", "there are no Shorts in this run", fix=fix)
        if not 1 <= n <= len(items):
            have = "only --short 1" if len(items) == 1 else f"--short 1 to {len(items)}"
            raise RushesError("usage", f"there is no Short {n} in this run", fix=f"this run has {have}")
        return items[n - 1]


def newest_run(run: Path) -> tuple[list[str], str | None]:
    """The --set and --hardware of the newest run, also one that stopped (``pipeline.run`` writes them down)."""
    try:
        got = jload(Path(run) / "state.json")["newest_run"]
        sets, hardware = got["set"], got["hardware"]
    except (OSError, ValueError, LookupError, TypeError):  # no run yet, or one of an older Rushes
        return [], None
    return [str(v) for v in sets] if isinstance(sets, list) else [], hardware if isinstance(hardware, str) else None


def _working(run: Path) -> bool:
    try:
        return any(s.get("status") == "running" for s in jload(run / "state.json")["stages"].values())
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        return False


def _entries(ctx: Ctx) -> dict:
    """The edits in force, also one that is not in edits.json yet."""
    from .. import edit_log  # noqa: PLC0415

    there = (ctx.take / edit_log.LOG).exists() or (ctx.take / "edits.json").exists()
    return edit_log.snapshot(ctx.take) if there else {}


def _stands(ctx: Ctx, state: dict, asks: dict) -> bool:
    """Whether a run would leave the Shorts alone: no edit waits (one made while a run reads edits.json), their key and
    that of every step they are made from is still right, or their results are kept and come back, and the storyboard
    asks of them (``asks``) what it asked then."""
    from .. import edit_log, kept  # noqa: PLC0415
    from ..pipeline import load_stages, stage_graph  # noqa: PLC0415
    from ..storyboard import approve  # noqa: PLC0415

    if not edit_log.settle(ctx.take):
        return False
    records, stages, skip = state["stages"], load_stages(), set(ctx.p("stages.skip") or [])
    deps, todo, chain = stage_graph(ctx.profile, stages), ["shorts"], set()
    while todo:
        if (n := todo.pop()) not in chain | skip:
            chain.add(n)
            todo += deps[n]
    late, was = {n for n in chain if not _finished(ctx, stages[n], records.get(n) or {})}, approve.asked(ctx)
    if not late and all((was.get(n) or []) == (asks.get(n) or []) for n in chain | skip):
        return True

    def read(names: set[str]) -> set[Path]:
        """The files from outside the run folder and Rushes itself."""
        own = (ctx.outdir, Path(__file__).parents[1], ctx.take / "edits.json")
        return {p for n in names for p in map(Path, stages[n].input_paths(ctx)) if not any(p.is_relative_to(o) for o in own)}

    # an undone edit or a stopped run: the next run brings the earlier results back, and these Shorts are one of them.
    # A file from outside is the same one only when a step that is still the one from then has read it
    decided = ctx.edits(), ctx.profile.values, asks
    made = kept._states(ctx).get(kept.decisions(ctx, *decided)) or {}  # noqa: SLF001
    there = {n for n in chain if made.get(n) and (records.get(n) or {}).get("key") == made[n]}
    files = [rel for rel, f in (state.get("files") or {}).items() if f.get("stage") in there]
    return (
        "shorts" in there
        and all(deps[n] & chain - (there - late) for n in there & late)  # else its own files changed, or are gone
        and read(chain - (there - late)) <= read(there - late)
        and all(_as_made(ctx, state, rel) for rel in files)
        and kept.still_there(ctx, *decided)
    )


def _finished(ctx: Ctx, st: Stage, record: dict) -> bool:
    """The runner's own answer (``kept.finished``). A step that ran on another device than planned (the worker or the
    graphics card was busy) is of this edit too: a run may repeat it on the better device, for no change to the edit."""
    from .. import kept  # noqa: PLC0415
    from ..pipeline import cache_key  # noqa: PLC0415

    planned = record.get("planned_key")
    return kept.finished(ctx, st) or bool(planned and record.get("status") == "done" and cache_key(ctx, st) == planned)


def _as_made(ctx: Ctx, state: dict, rel: str) -> bool:
    """The file is there and is the one the step wrote (an older version of the video can be put back over it)."""
    from ..pipeline import _file_id  # noqa: PLC0415

    now, made = _file_id(ctx.outdir / rel), (state.get("files") or {}).get(rel)
    return now is not None and (not made or made.get("id") == now)
