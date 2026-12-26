"""What publish may ship (ADR 0007, DESIGN 10.15): only a master whose gates ran after it was rendered, and passed; and
only a Short of the edit as it is now (``Shorts``)."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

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
    them alone. A setting that only switches them off is left out: it says nothing about the ones that are there. Publish,
    status, the Outputs page and the agent tools all ask here.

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
        from ..profiles import from_anywhere  # noqa: PLC0415

        sets, hardware = newest_run(self.run)
        self._own = from_anywhere(list(self.sets))  # of this command
        self.sets = list(dict.fromkeys(reversed([*sets, *self._own])))[::-1]  # the last of two equal ones: the last one wins
        self.hardware = self.hardware or hardware
        self._first = ""  # what a person has to do before the command helps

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
        return pasteable(words)

    def outdated(self) -> dict[str, str] | None:
        """Why they are not the ones of the edit as it is now: ``why`` (one plain sentence) and ``fix``. None when they
        are, and when the finished step made none. Never fails: what cannot be read is an answer too."""
        said, _, changed = self._judged()
        return said or (self._changed_files() if changed else None)

    def _judged(self, n: int | None = None, *, include_empty: bool = False) -> tuple[dict[str, str] | None, list[dict], set[str]]:
        """A reason that applies to every Short, the list as made, and the individual clips that changed or went missing."""
        from ..pipeline import load_state  # noqa: PLC0415
        from ..skill_guides import one_look  # noqa: PLC0415

        try:
            with one_look():  # a model server that is not there is asked once
                ctx = self._switched_on()
                state = load_state(ctx)
                items = self.items()
                if not include_empty and items == [] and _record(state):
                    return None, [], set()
                if said := self._outdated(ctx, state):
                    return said, [], set()
                if items is None or not _as_made(ctx, state, "out/shorts.json"):
                    return self._changed_files(), [], set()
                check = items if n is None else items[n - 1 : n]
                changed = {name for name in map(clip_name, check) if not _as_made(ctx, state, f"out/{name}")}
                return None, items, changed
        except Exception as e:  # noqa: BLE001 - run and status end as they would without this check
            why = " ".join(str(getattr(e, "message", e)).split()).rstrip(".") or type(e).__name__
            fix = getattr(e, "fix", "") or self.command
            if known := self._known():
                fix = self._helps(*known)
            return {"why": f"Rushes cannot tell whether the Shorts are of this edit: {why}", "fix": fix}, [], set()

    def _helps(self, sets: list[str], hardware: str | None) -> str:
        """The command without what this Rushes no longer has; it switches the Shorts on like every other."""
        other = replace(self, sets=())
        other.sets, other.hardware = sets, hardware
        with contextlib.suppress(Exception):  # what else cannot be read is said with the next publish
            other._switched_on()
        return other._first + other.command

    def _known(self) -> tuple[list[str], str | None] | None:
        """What still loads together of the settings, the newest first, and the hardware preset; none that switches the
        Shorts off. None when all of it loads, or the profile itself does not."""
        from ..profiles import load  # noqa: PLC0415

        def loads(sets: Sequence[str], hardware: str | None) -> bool:
            try:
                return bool(load(self.profile, list(self.paths), hardware, list(sets)))
            except Exception:  # noqa: BLE001 - a preset can be any file
                return False

        if loads(self.sets, self.hardware) or not loads([], None):
            return None
        hardware, sets = self.hardware if loads([], self.hardware) else None, _switched(self.sets)[0]
        keep: set[int] = set()
        for i in [*reversed(range(len(sets))), *range(len(sets))]:  # twice: one may need another one
            if loads([v for k, v in enumerate(sets) if k in keep | {i}], hardware):
                keep.add(i)
        return [v for k, v in enumerate(sets) if k in keep], hardware

    def _gone(self) -> list[str]:
        """Files and folders that a --set names in full and that are not there any more."""
        from ..profiles import PATH_KEYS, is_there, setting  # noqa: PLC0415

        named = [str(v) for k, v in dict(map(setting, self.sets)).items() if k in PATH_KEYS and v]  # the last one wins
        return [v for v in named if not is_there(v)]

    def _ctx(self, plain: bool = False) -> Ctx:
        """The run as it is given again; ``plain``: with the profile alone."""
        from ..pipeline import Ctx  # noqa: PLC0415
        from ..profiles import load  # noqa: PLC0415

        prof = load(self.profile, list(self.paths), *((None, []) if plain else (self.hardware, list(self.sets))))
        return Ctx(Path(self.take).resolve(), self.run, prof)

    def _switched_on(self) -> Ctx:
        """The run that makes Shorts: ``sets`` without the ones that switch them off, and with what it takes to switch
        them on where the profile does. How many were asked for before is told by the Shorts that are there, as long as nothing else of theirs changed. Shorts that
        a person chose (``edits.json``) are made whatever ``shorts.enabled`` and ``shorts.count`` say."""
        from ..artifacts import chosen_shorts  # noqa: PLC0415
        from ..pipeline import load_stages, load_state, own_key  # noqa: PLC0415
        from ..profiles import load, setting  # noqa: PLC0415

        ctx, self._first = self._ctx(), ""
        chosen, st = bool(chosen_shorts(ctx.take)), load_stages()["shorts"]
        record = _record(load_state(ctx))

        def like_these(c: Ctx) -> bool:
            return own_key(c, st, record) == record.get("own_key")

        as_given = _with(ctx, {"stages.skip": _without_shorts(ctx.p("stages.skip"))})
        self.sets, dropped = _switched(self.sets)
        if dropped:
            ctx = self._ctx()
        wanted: dict[str, Any] = {}
        if _off("stages.skip", ctx.p("stages.skip")):
            wanted["stages.skip"] = _without_shorts(ctx.p("stages.skip"))
        if _off("shorts.enabled", ctx.p("shorts.enabled")) and not chosen:
            wanted["shorts.enabled"] = True
        now = int(ctx.p("shorts.count") or 0)
        if "shorts.count" in dropped or (now <= 0 and not chosen):
            usual = now if now > 0 else int(load("builtin:base").get("shorts.count"))
            tried = (n for n in dict.fromkeys([usual, *range(1, 11)]) if like_these(_with(ctx, {**wanted, "shorts.count": n})))
            if (count := next(tried, usual)) != now:
                wanted["shorts.count"] = count
        if wanted:
            self.sets = [text for text in self.sets if setting(text)[0] not in wanted]
            self.sets += [_said(k, v) for k, v in wanted.items()]
            ctx = self._ctx()
            if own := [k for k, v in wanted.items() if ctx.p(k) != v]:  # this video's own settings come after every --set
                self._first = f'take {" and ".join(own)} out of the "profile" part of edits.json, then '
            ctx = _with(ctx, wanted)
        return as_given if chosen and like_these(as_given) else ctx

    def _outdated(self, ctx: Ctx, state: dict) -> dict[str, str] | None:
        from ..project_desk import sources  # noqa: PLC0415
        from ..storyboard import approve  # noqa: PLC0415

        if not _record(state):
            return {"why": "the Shorts are not finished", "fix": self._first + self.command}
        asks, waits = approve.wanted(ctx, _entries(ctx))
        if not _stands(ctx, state, asks):
            if not sources(ctx.take):
                why = "the recording is no longer in the project, so Rushes cannot tell whether the Shorts are of this edit"
                return {"why": why, "fix": f"put the recording back into {ctx.take}, then try again"}
            from ..profiles import setting  # noqa: PLC0415

            if (gone := self._gone()) and gone[0] in [setting(text)[1] for text in self._own]:
                return {"why": f"{gone[0]}, which this command names, is not there", "fix": "name a file that is there"}
            if gone:
                why = f"{gone[0]}, which the last run was told to use, is no longer there"
                return {"why": why, "fix": "put it back and try again, or make the video again with another one"}
            why = "the Shorts are not up to date: " + (
                "the files of this project have other times than when Rushes made them, as in a copy that does not keep them"
                if _times_lost(ctx, state)
                else "the edit, the captions, the settings or Rushes itself changed since they were made"
            )
            first = "look at the storyboard and approve it, then " if waits else ""  # a run stops there
            return {"why": why, "fix": self._first + first + self._unsaid(ctx) + self.command}
        return None

    def _changed_files(self) -> dict[str, str]:
        why = "the files of the Shorts are not the ones the last run made"
        return {"why": why, "fix": f"{self._first}{self.command} --only shorts --force"}

    def _unsaid(self, ctx: Ctx) -> str:
        """A project whose last run was of a Rushes that did not note its --set: the settings that are others now."""
        try:
            state = jload(self.run / "state.json")
            had = {} if "newest_run" in state else state["profile_values"]
            other = sorted(k for k, v in had.items() if k in ctx.profile.values and ctx.profile.values[k] != v)
        except (OSError, ValueError, LookupError, TypeError, AttributeError):
            return ""
        names = ", ".join(other[:5]) + (" and more" if other[5:] else "")
        return f"add the settings of the last run that an older Rushes did not note ({names}) to this: " if other else ""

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
        said, items, changed = self._judged()
        made = {clip_name(item) for item in items}
        old = {
            n: "this Short is left over from an earlier run, and the last one did not make it." for n in clips if n not in made
        }
        if said or changed:
            affected = clips if said else changed.intersection(clips)
            said = said or self._changed_files()
            do = (
                "Run again to make them new."
                if said["fix"] == self.command and self._plain_run_makes_them()
                else f"To make it right: {said['fix']}"
            )
            old.update(dict.fromkeys(affected, f"{said['why']}." if _working(self.run) else f"{said['why']}. {do}"))
        return old

    def _plain_run_makes_them(self) -> bool:
        """Whether a run without this command's settings makes Shorts at all, as the button on the page starts one."""
        from ..artifacts import chosen_shorts  # noqa: PLC0415

        try:
            ctx = self._ctx(plain=True)
            off = [k for k in ("shorts.enabled", "shorts.count") if _off(k, ctx.p(k))]
            return not _off("stages.skip", ctx.p("stages.skip")) and (not off or bool(chosen_shorts(ctx.take)))
        except Exception:  # noqa: BLE001 - the whole command is always right
            return False

    def pick(self, n: int) -> dict:
        """Short ``n`` (from 1), its ``file`` in this run's own out/. ``gate_failed`` when the Shorts are not current,
        ``usage`` when there is no such number."""
        said, items, changed = self._judged(n)
        if changed:
            said = self._changed_files()
        if said:
            raise RushesError(
                "gate_failed",
                f"publish refused: {said['why']}. To make it right: {said['fix']}",  # the terminal shows the message only
                stage="shorts",
                file="out/shorts.json",
                fix=said["fix"],
            )
        if not items:  # they were switched off, or no part of the video was fit for one
            again, _, _ = self._judged(include_empty=True)
            none = "drop --short, or choose other sentences for the Shorts: none could be made of this video"
            fix = again["fix"] if again else none
            raise RushesError("usage", f"there are no Shorts in this run. To make it right: {fix}", fix=fix)
        if not 1 <= n <= len(items):
            have = "only --short 1" if len(items) == 1 else f"--short 1 to {len(items)}"
            raise RushesError("usage", f"there is no Short {n} in this run: it has {have}", fix=f"this run has {have}")
        return items[n - 1]


def pasteable(words: Sequence[str], windows: bool = os.name == "nt") -> str:
    """A command as a person can paste it: on Windows also in quotes where only the shell there reads a sign (``R&D``)."""
    if not windows:
        return shlex.join(words)

    def said(word: str) -> str:
        plain = subprocess.list2cmdline([word])
        if '"' in plain or not re.search(r"[&|<>^()%]", plain):
            return plain
        return f'"{word}{word[len(word.rstrip(chr(92))) :]}"'  # backslashes before the last quote count double

    return " ".join(map(said, words))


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
    """Whether a run would leave the Shorts alone: no edit waits (one made while a run reads edits.json), and their key
    is still right, or will be again once the run has brought back the earlier results of the steps before them."""
    from .. import edit_log, kept  # noqa: PLC0415
    from ..pipeline import load_stages, stage_graph  # noqa: PLC0415
    from ..storyboard import approve  # noqa: PLC0415

    if not edit_log.settle(ctx.take):
        return False
    records, stages, skip = {**state["stages"], "shorts": _record(state)}, load_stages(), set(ctx.p("stages.skip") or [])
    deps, todo, chain = stage_graph(ctx.profile, stages), ["shorts"], set()
    while todo:
        if (n := todo.pop()) not in chain | skip:
            chain.add(n)
            todo += deps[n]
    was = approve.asked(ctx)
    asked_the_same = all((was.get(n) or []) == (asks.get(n) or []) for n in chain | skip)
    if asked_the_same and all(_finished(ctx, stages[n], records.get(n) or {}) for n in chain):
        return True

    # An undone edit or a stopped run: the next one may find the results of an earlier run again, one after the other.
    memo: dict = {}
    mine, records["shorts"] = records["shorts"].get("key"), {**records["shorts"], "status": "done"}
    runs = [made for made in reversed(kept._states(ctx).values()) if mine and made.get("shorts") == mine]  # noqa: SLF001
    return any(kept.will_stand(ctx, stages, chain, records, made, asks, memo) for made in runs)


def _finished(ctx: Ctx, st: Stage, record: dict) -> bool:
    """The runner's own answer (``kept.finished``). A step that ran on another device than planned (the worker or the
    graphics card was busy) is of this edit too: a run may repeat it on the better device, for no change to the edit.
    Shorts that the newest run skipped or held back are still the ones their key says."""
    from .. import kept  # noqa: PLC0415
    from ..pipeline import cache_key  # noqa: PLC0415

    if kept.finished(ctx, st):
        return True
    if st.name == "shorts" and not record.get("planned_key"):
        return bool(record) and cache_key(ctx, st) == record.get("key")
    planned = record.get("planned_key")
    return bool(planned and record.get("status") == "done" and cache_key(ctx, st) == planned)


def _record(state: dict) -> dict:
    """What is recorded of the Shorts that are there, also when a later run skipped them or held them back; {} when the
    step that makes them has not finished."""
    from ..pipeline import finished_record  # noqa: PLC0415

    record = state["stages"].get("shorts") or {}
    return record if record.get("status") == "skipped" and record.get("key") else finished_record(record)


def _off(key: str, value: Any) -> bool:
    """This setting switches the Shorts off. A value of the wrong kind does not: loading it says what is wrong."""
    if key == "shorts.enabled":
        return value is False
    if key == "shorts.count":
        return value is None or (isinstance(value, int | float) and value <= 0)
    return key == "stages.skip" and isinstance(value, list) and "shorts" in value


def _switched(sets: Sequence[str]) -> tuple[list[str], set[str]]:
    """The settings without the ones that switch the Shorts off, and the keys of those. What else a list of steps skips
    stays skipped."""
    from ..profiles import setting  # noqa: PLC0415

    out, dropped = [], set()
    for text in sets:
        k, v = setting(text) if "=" in text else (text, None)
        if not _off(k, v):
            out.append(text)
            continue
        dropped.add(k)
        if k == "stages.skip":
            out.append(_said(k, _without_shorts(v)))
    return out, dropped


def _without_shorts(skip: list[str] | None) -> list[str]:
    return [n for n in skip or [] if n != "shorts"]


def _said(key: str, value: Any) -> str:
    return f"{key}={json.dumps(value)}"


def _with(ctx: Ctx, values: dict[str, Any]) -> Ctx:
    """The same run with other settings; none of them moves the picture size, so they need no second look."""
    return replace(ctx, profile=replace(ctx.profile, values={**ctx.profile.values, **values}), apply_take_profile=False)


def _times_lost(ctx: Ctx, state: dict) -> bool:
    """Every file the steps wrote is there with its size and another time: the project was copied. The runner cannot tell
    such files from changed ones and makes the steps again."""
    from ..pipeline import _file_id  # noqa: PLC0415

    ids = [(_file_id(ctx.outdir / rel), f.get("id") or [None, None]) for rel, f in (state.get("files") or {}).items()]
    there = [(now, made) for now, made in ids if now]
    return bool(there) and all(now[0] == made[0] and now[1] != made[1] for now, made in there)


def _as_made(ctx: Ctx, state: dict, rel: str) -> bool:
    """The file is there and is the one the step wrote (an older version of the video can be put back over it)."""
    from ..pipeline import _file_id  # noqa: PLC0415

    now, made = _file_id(ctx.outdir / rel), (state.get("files") or {}).get(rel)
    return now is not None and (not made or made.get("id") == now)
