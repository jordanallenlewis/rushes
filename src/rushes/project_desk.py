"""What a program needs to run a project from its first file to its last version: ``rushes project overview``, ``new``,
``example``, ``add`` and ``show``.

A take is a folder of recordings; a project is that take with one style. ``show`` says where a project stands: what is
there, what waits and for whom, and why the last build stopped. It holds states, names of files and messages of Rushes,
no text of the recordings.

Invariants:
- Footage is copied, never moved, and never replaces a file. Test: tests/test_project_desk.py::test_footage_is_copied_and_never_replaces
- A new project never uses a folder that is there already. Test: tests/test_project_desk.py::test_new_and_example
- Whether the finished video is the approved one is told by what it was made for; no draft, edit or undo changes that. Test: tests/test_done_or_ready.py::test_a_project_stands_as_what_happened_says
- Doing what ``next`` says always leads on, never back to the same step. Test: tests/test_project_desk.py::test_next_never_asks_for_what_is_done
"""

from __future__ import annotations

import contextlib
import functools
import shutil
from pathlib import Path
from typing import Any

from . import projects
from .contract import RushesError
from .media import AUDIO_EXT, VIDEO_EXT

STILL_EXT = {".jpg", ".jpeg", ".png", ".webp"}
RESERVED = {"profiles", "example"}  # <root>/profiles holds the profiles of a root; "example" is a route of the studio
ROOM_LEFT = 2 << 30  # bytes a copy leaves free


def _kind(p: Path) -> str | None:
    ext = p.suffix.lower()
    return "video" if ext in VIDEO_EXT else "sound" if ext in AUDIO_EXT else "picture" if ext in STILL_EXT else None


def sources(take: Path) -> list[dict]:
    """The recordings directly in the take folder."""
    return [
        {"name": p.name, "kind": kind, "bytes": p.stat().st_size}
        for p in sorted(Path(take).iterdir())
        if not p.name.startswith(".") and p.is_file() and (kind := _kind(p))
    ]


# ------------------------------------------------------------------------------------------------------- a new project
def new(folder: Path, *, example: bool = False) -> dict:
    """Make the take folder ``folder``; ``example``: with the sample recording that comes with Rushes."""
    from .serve import home, spec  # noqa: PLC0415 - the studio makes them the same way

    folder = Path(folder)
    if not home.new_name_ok(folder.name) or folder.name in RESERVED:
        raise RushesError(
            "usage", f"{folder.name!r} is not a name for a project folder", fix="use letters, digits, spaces, - and _"
        )
    if not folder.parent.is_dir():
        raise RushesError("usage", f"{folder.parent} is not a folder", fix="name a folder directly under one that exists")
    files = []
    if example:
        src = spec.example_source()
        files = [src / n for n in ("take.mp4", "take.mp4.json", "transcript.json", "MANIFEST.md")]
        if not files[0].is_file():
            raise RushesError("missing_tool", "the example is not part of this installation", fix="add footage of your own")
    try:
        made = home.mkdir_beneath(folder.parent, folder.name)
    except home.Exists:
        made = False
    if not made:
        raise RushesError("usage", f"{folder.name!r} already exists", fix="pick another name, or add footage to that one")
    if files:
        with home.Folder(folder.parent, folder.name) as into:
            for f in files:
                if f.is_file():
                    home.copy_new(into, f, f.name)
    return {"take": folder.name, "sources": sources(folder)}


def add(take: Path, files: list[str]) -> dict:
    """Copy recordings into a take. All are looked at before the first one is copied."""
    from .serve import home  # noqa: PLC0415

    take = Path(take)
    found = [Path(f).expanduser().resolve() for f in files]
    if not found:
        raise RushesError("usage", "add needs --file", fix="rushes project add <take> --file recording.mp4")
    for p in found:
        if not p.is_file():
            raise RushesError("usage", f"{p} is not a file", fix="name one recording per --file")
        if _kind(p) and not home.new_name_ok(p.name):
            raise RushesError(
                "usage",
                f"{p.name!r} has a character that no file of a project may have",
                fix="rename it: letters, digits, spaces, . - and _",
            )
        if _kind(p) is None:
            raise RushesError(
                "usage", f"{p.name} is not a video, a sound or a picture Rushes reads", fix="mp4, mov, wav, mp3, jpg ..."
            )
        if (take / p.name).exists():
            raise RushesError("usage", f"{p.name} is already in {take.name}", fix="rename the file first; nothing was copied")
    if len({p.name for p in found}) < len(found):
        raise RushesError("usage", "two of these files have the same name", fix="rename one; nothing was copied")
    if shutil.disk_usage(take).free < sum(p.stat().st_size for p in found) + ROOM_LEFT:
        raise RushesError("bad_input", "there is not enough free space for a copy", fix="free some space; nothing was copied")
    with home.Folder(take.parent, take.name) as into:
        for p in found:
            home.copy_new(into, p, p.name)
    return {"take": take.name, "added": [p.name for p in found], "sources": sources(take)}


def check_restore(take: Path, trash_id: str) -> None:
    """An agent session brings back no finished video from the trash that the person did not sign, where they asked to."""
    from . import agent_rights, profiles  # noqa: PLC0415

    run = Path(take) / "_rushes" / projects.TRASH_DIR / str(trash_id)
    if not agent_rights.origin.guarded() or run.parent.name != projects.TRASH_DIR:
        return
    name = run.name.partition("~")[0]
    try:
        prof: Any = profiles.load(name, validate_it=False)
    except profiles.ProfileError:
        prof = name
    videos = [agent_rights.video_steps(run, take, k) for k in ("main", "vertical")]
    if any(v is not None for v in videos):
        agent_rights.check_video(run, take, prof, videos, "bring this project back")


# ------------------------------------------------------------------------------------------------------ where it stands
def _state(run: Path) -> dict[str, Any]:
    return steps_of(projects._read_json(run / "state.json"))  # noqa: SLF001


def steps_of(doc: Any) -> dict[str, Any]:
    """The steps in a ``state.json``, whatever else is in it: one damaged file must not take the project list away."""
    got = doc.get("stages") if isinstance(doc, dict) else None
    return {n: s for n, s in got.items() if isinstance(s, dict)} if isinstance(got, dict) else {}


def _asks(step: dict[str, Any]) -> bool:
    """Whether a step was held for a person. One that was held because the storyboard could not be made or read is a
    fault: nothing a person approves or signs ends it. Older versions wrote both waits as ``gate_failed``."""
    return step.get("status") == "held" and step.get("kind") in (None, "needs_answer", "gate_failed")


def failed_steps(stages: dict[str, Any]) -> list[str]:
    """The steps that failed. A final check that failed before the newest render, however that one ended, says nothing
    about this video (``rushes qa`` calls it stale), so it is not among them."""
    at = lambda n: str(stages.get(n, {}).get("at") or "")  # noqa: E731
    bad = [n for n, s in stages.items() if s.get("status") == "failed" or (s.get("status") == "held" and not _asks(s))]
    return [n for n in bad if n != "qa" or at("render") <= at("qa")]


def _held(stages: dict[str, Any], *, still: bool = False) -> tuple[str, str] | None:
    """``(when, step)`` of the hold the last build ended at, or None. It is over, or not the news:

    - when a step failed in the same build, before or after the hold, or since then (on a tie the failure counts);
    - when a heavy step finished since: the build went on (``still``: the hold is given all the same)."""
    from .events import ended_at  # noqa: PLC0415
    from .pipeline import STAGE_NAMES  # noqa: PLC0415
    from .signoff import GATED_STAGE, VIDEOS  # noqa: PLC0415
    from .storyboard.approve import LIGHT  # noqa: PLC0415

    at = {n: str(s.get("at") or "") for n, s in stages.items()}
    held = max(((at[n], n) for n, s in stages.items() if _asks(s)), default=None)
    if held is None:
        return None
    if held[1] in VIDEOS and _asks(stages.get(GATED_STAGE, {})):  # the final video says it for the vertical cuts too
        held = (at[GATED_STAGE], GATED_STAGE)
    video = held[1] in VIDEOS
    # a video is only held once the steps before it are finished: one of them that failed did so since
    needed = STAGE_NAMES[: STAGE_NAMES.index(GATED_STAGE)] if video else ()
    # when the build that was held began; older versions did not say it
    since = began if isinstance(began := stages[held[1]].get("since"), str) else held[0]
    if ended_at(held[1], {held[1]}, [n for n in failed_steps(stages) if at[n] >= since or n in needed]) != held[1]:
        return None  # the rule by which the run itself says where it ended
    went_on = not video and any(at[n] > held[0] for n, s in stages.items() if s.get("status") == "done" and n not in LIGHT)
    return None if went_on and not still else held


def _approved(run: Path, take: Path) -> bool:
    """Whether the storyboard as it is now is the one that was approved. It is compared, not dated: a change that was
    taken back is no change, and the approval is as old as it was."""
    if not (run / "storyboard.json").is_file():
        return False
    from .storyboard import approve  # noqa: PLC0415

    # one damaged file must not take the whole project list away; what cannot be read approves nothing
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, RushesError):
        approved = approve.load(run) or {}
        got = approve.current(take, run, approved.get("profile") or run.name)
        if got is None:  # the proposal was cleaned away: what was approved still stands
            return not approve.unsupported(approved)
        return approve.state(run, got[0], got[2], got[3])["state"] == "approved"
    return False


def _approval(run: Path) -> tuple[str, str, str]:
    """The version of the approved storyboard, when it was approved, and by whom."""
    from .storyboard import approve  # noqa: PLC0415

    st = (Path(run) / approve.FILE).stat()
    return _approval_of(Path(run), st.st_mtime_ns, st.st_size, st.st_ino)


@functools.lru_cache(maxsize=1024)
def _approval_of(run: Path, *_same_file: int) -> tuple[str, str, str]:
    """Read once for each state of the file: the project list asks every few seconds, and a long film has much in it."""
    from .storyboard import approve  # noqa: PLC0415

    approved = approve.load(run) or {}
    return approve.said_rev(approved), str(approved.get("at") or ""), str(approved.get("by") or "")


def _follows(stages: dict[str, Any], run: Path) -> bool | None:
    """Whether the finished video is the one of the storyboard as it is approved: the approval it was made for against the
    one that stands. The steps before it are not asked: a draft or a build of a part makes them again and leaves the video
    as it is. None: nobody can say; a version of before made the video, or the approval cannot be read."""
    from .pipeline import finished_record  # noqa: PLC0415
    from .storyboard import approve  # noqa: PLC0415

    if (stages.get("render") or {}).get("status") == "skipped":
        return None  # the profile makes no video
    render = finished_record(stages.get("render"))
    if not render or not (run / "out/master.mp4").is_file():
        return False
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, RushesError):
        now, when, _ = _approval(run)
        if isinstance(made_for := render.get("board"), str):
            return made_for == now or render.get("instead_of") == f"{now} {when}"  # chosen in spite of this very approval
        if "instead_of" in render:  # an earlier version put back that did not say it: the rest is about the one it replaced
            return None
        # An older version made it and did not say it. The final check did, when it passed: it compares the video with the storyboard
        at, qa = str(render.get("at") or ""), finished_record(stages.get("qa"))
        checked = (qa.get("inputs") or {}).get(approve.FILE)
        if checked and str(qa.get("at") or "") >= at:
            return checked == f"{approve.FILE}:{now}"
        if when > at:  # approved after the video was made
            return False
    return None


def _signed(stages: dict[str, Any], run: Path) -> bool:
    from . import agent_rights, signoff  # noqa: PLC0415

    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, RushesError):
        doc = signoff.count(signoff.load(run), agents=agent_rights.agents(run))
        rows = signoff.group_status(doc, signoff.fingerprints(stages))
        return all(r["state"] == "signed" for r in rows)
    return False


def _asks_again(run: Path, take: Path) -> bool:
    """Whether a person has to approve the storyboard again; not where the style approves it by itself."""
    if not (run / "storyboard.json").is_file() or _approved(run, take):
        return False
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, RushesError):
        return _approval(run)[2] != "profile"
    return True


def went_back(run: Path) -> str:
    """When somebody went back to the earlier version whose video is there now; "" when nobody did. What failed before
    that is about the version that was left."""
    from . import agent_rights  # noqa: PLC0415

    if agent_rights.put_back_steps(run) is None:
        return ""
    turns = projects._read_json(run / "history.json").get("turns") or []  # noqa: SLF001
    return next((str(t.get("at") or "") for t in reversed(turns) if t.get("reverted_to")), "")


def hold(stages: dict[str, Any], run: Path | None = None, take: Path | None = None) -> tuple[str | None, bool]:
    """What the last build stopped for: ``storyboard``, ``signoff``, or None; and whether a person has done it since (only
    with ``run``), so that the build can go on. ``take``: where the run folder is not in ``<take>/_rushes``."""
    from . import signoff  # noqa: PLC0415

    if (held := _held(stages)) is None:
        # some steps were made on their own since: what was approved is made only once the held ones are done as well
        if run is None:
            return None, False
        rest = _follows(stages, run) is False
        # or none is held any more, but the video was made for another approval than the one that stands
        rest = rest and (_held(stages, still=True) is not None or (not failed_steps(stages) and "render" in stages))
        return ("storyboard", True) if rest and _approved(run, take or run.parent.parent) else (None, False)
    name = held[1]
    if name in signoff.VIDEOS and signoff.SAYS in str(stages[name].get("error") or ""):
        if run is not None and _asks_again(run, take or run.parent.parent):
            return "storyboard", False  # it changed since: what there was to sign is not the video any more
        return "signoff", run is not None and _signed(stages, run)
    if run is None or not _approved(run, take or run.parent.parent):
        return "storyboard", False
    # a change that was made and taken back: nothing waits, and there is nothing to make either
    return ("storyboard", True) if _follows(stages, run) is False else (None, False)


def waits_for(stages: dict[str, Any], run: Path | None = None, take: Path | None = None) -> str | None:
    """What the last build waits for from a person. With ``run``, what was approved or signed since then is no wait any
    more."""
    what, over = hold(stages, run, take)
    return None if over else what


def ready(stages: dict[str, Any], run: Path, take: Path | None = None) -> str | None:
    """What the last build waited for that a person has done since: it can go on now."""
    if any(s.get("status") == "running" for s in stages.values()):
        return None  # somebody went on with it already: it works, or it was killed (``stopped``)
    what, over = hold(stages, run, take)
    return what if over else None


def _cut_short(s: dict) -> bool:
    return s.get("status") == "running" or s.get("kind") == "interrupted"


def stopped(stages: dict[str, Any], run: Path | None = None, take: Path | None = None) -> dict | None:
    """Why the last build stopped: the step that waits or, when nothing waits, the first that failed; what it said and
    what to do. None once what it waited for is done (``run``: approved and signed since then count). ``interrupted``:
    somebody stopped it, or its process ended in the middle of a step (no run is there any more, and a step still says it
    is running)."""
    from .pipeline import STAGE_NAMES  # noqa: PLC0415

    what, over = hold(stages, run, take)
    broken = [n for n, s in stages.items() if s.get("status") == "running"]
    if over and not broken:  # it can go on; what failed before the hold was a build before this one
        return None
    if what and not over and (held := _held(stages)):
        name = held[1]
    elif failed := broken if over else [*(n for n in failed_steps(stages) if n != "qa" or not broken), *broken]:
        # (a check of the video before it says nothing about a run that was killed)
        # the first of the video's steps: one after it only follows, or failed in a build before that came further; and one
        # that failed by itself says more than one that was stopped
        first = lambda n: STAGE_NAMES.index(n) if n in STAGE_NAMES else len(STAGE_NAMES)  # noqa: E731
        name = min(failed, key=lambda n: (_cut_short(stages[n]), first(n)))
    else:
        return None
    s, waits = stages[name], bool(what) and not over
    short = not waits and _cut_short(s)
    return {
        "stage": name, "state": "held" if waits else "running" if s.get("status") == "running" else "failed",
        "why": str(s.get("error") or s.get("note") or ("interrupted" if short else "")),
        "fix": str(s.get("fix") or ("Run it again: the finished steps are kept." if short else "")),
        "others": sorted(n for n, s in stages.items() if s.get("status") in ("failed", "held", "running") and n != name),
        "interrupted": short,
    }  # fmt: skip


def overview(root: Path) -> dict:
    """Every take directly under ``root`` with its projects, in names, numbers and states."""
    from .hidden import hidden_set  # noqa: PLC0415

    root, away, out = Path(root), hidden_set(), []
    for d in sorted(root.iterdir()):
        if d.name.startswith((".", "_")) or d.is_symlink() or not d.is_dir() or str(d.resolve()) in away:
            continue
        rows = []
        for r in projects.list_projects(d, sizes=False):
            run = Path(r["outdir"])
            try:
                live = projects._live(run)  # noqa: SLF001
            except OSError:  # a folder nobody may write to: no run can be there
                live = False
            rows.append({
                "profile": r["profile"], "storyboard": _board(run), "video": (run / "out/master.mp4").is_file(),
                "running": live, "stopped": not live and stopped(_state(run), run) is not None,
            })  # fmt: skip
        n = len(sources(d))
        if n or rows:
            out.append({"take": d.name, "recordings": n, "projects": rows})
    return {"folder": root.name, "takes": out}


def _board(run: Path) -> str:
    """none | unfinished: its making was stopped, so the words were not read to the end | made | approved."""
    if (run / "storyboard.json").is_file():
        return "approved"
    if not (run / "work/storyboard/proposal.json").is_file():
        return "none"
    return "made" if (run / "work/storyboard/work/sentences.json").is_file() else "unfinished"


def _draft(run: Path, stages: dict[str, Any]) -> dict | None:
    """The draft to look at before a sign-off, and whether it shows the edit as it is now."""
    from .draft import RECORD  # noqa: PLC0415
    from .signoff import GROUPS  # noqa: PLC0415

    at = str(projects._read_json(run / "work/draft" / RECORD).get("at") or "")  # noqa: SLF001
    if not at or not (run / "work/draft/draft.mp4").is_file():
        return None
    last = max((str((stages.get(n) or {}).get("at") or "") for g in GROUPS.values() for n in g), default="")
    return {"at": at, "current": at >= last}


def _put_back(ctx: Any) -> str:
    """When somebody went back to an earlier version, whose video and edits are the ones that are there now; else ""."""
    from . import edit_log, history  # noqa: PLC0415

    turns = history.load(ctx.outdir)["turns"]
    back = turns[-1].get("reverted_to") if turns else None
    src = next((t.get("version") for t in turns if back is not None and t["n"] == back), None)
    if not src:
        return ""
    late = str(projects._read_json(ctx.outdir / "storyboard.json").get("at") or "") > str(turns[-1].get("at") or "")  # noqa: SLF001
    if late and _follows(_state(ctx.outdir), ctx.outdir) is not True:
        return ""  # a storyboard approved since then is not in it
    # by what they say: a list that is empty says the same as one that is not there
    now, then = (
        edit_log.file_part(edit_log._entries(projects._read_json(p)))  # noqa: SLF001
        for p in (ctx.take / "edits.json", ctx.outdir / src / "edits.json")
    )
    return str(turns[-1].get("at") or "") if now == then else ""


def _stands_put_back(ctx: Any, stages: dict[str, Any]) -> bool:
    """Whether nothing ran since somebody went back: what a step still says is about the version that was left."""
    try:
        at = _put_back(ctx)
    except (RushesError, OSError, ValueError, KeyError, TypeError):
        return False  # a file of another version of Rushes
    return bool(at) and all(str(s.get("at") or "") <= at for s in stages.values())


def _newer(take: Path, stages: dict[str, Any], approved: str) -> bool:
    """Whether the edits were changed, or a storyboard ``approved``, after the last run ended: what waits for a sign-off
    is then an older edit."""
    import datetime  # noqa: PLC0415

    try:
        changed = datetime.datetime.fromtimestamp((take / "edits.json").stat().st_mtime, datetime.UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    except OSError:
        changed = ""
    last = max((str(s.get("at") or "") for s in stages.values()), default="")
    return bool(last) and max(changed, approved) > last


def _waiting(ctx: Any) -> dict | None:
    """The changes the finished video does not show yet: ``{say, approve}``. None: there are none, or it is not known."""
    from . import edit_effects, edit_log  # noqa: PLC0415

    if not (ctx.take / edit_log.LOG).exists() and not (ctx.take / "edits.json").exists():
        return None
    try:
        if _put_back(ctx):
            return None
        got = edit_effects.waiting(ctx, edit_log.snapshot(ctx.take))
    except (RushesError, OSError, ValueError, KeyError):
        return None  # a file of another version of Rushes: the step that reads it says so
    return got and {"say": got["say"], "approve": got["approve"]}


def show(take: Path, prof: Any, run: Path) -> dict:
    """Where one project stands, and the next step."""
    from . import agent_rights, signoff  # noqa: PLC0415
    from .pipeline import Ctx, load_state  # noqa: PLC0415
    from .serve.guard import files_beneath  # noqa: PLC0415
    from .storyboard import approve, steer  # noqa: PLC0415

    take, run = Path(take), Path(run)
    ctx = Ctx(take=take, outdir=run, profile=prof)
    stages = load_state(ctx)["stages"] if (run / "state.json").is_file() else {}
    new = (
        not ((run / projects.PROJECT_FILE).is_file() or stages or agent_rights.persons(take, prof, run))
        and agent_rights.mode() == "own"
    )
    out: dict[str, Any] = {
        "take": take.name, "profile": prof.name, "sources": sources(take), "running": run.is_dir() and projects._live(run),  # noqa: SLF001
        "storyboard": {"state": "none"}, "asks_first": approve.mode_of(ctx) == "ask",
        "steps": {n: s.get("status") for n, s in stages.items()}, "outputs": [],
        # null before the work starts: only then is it known whose project it is
        "agent_may_sign": None if new else agent_rights.agent_may_sign(run, take, prof),
    }  # fmt: skip
    # what it stopped for, or could go on with, is being made while a run works on it
    out["stopped"] = None if out["running"] else stopped(stages, run, take)
    out["ready"] = None if out["running"] else ready(stages, run, take)
    if (run / "work/storyboard/proposal.json").is_file():
        got = approve.current(take, run, prof.name)
        if got is None:
            out["storyboard"] = {"state": "unreadable"}  # made by another version of Rushes: it can be made again
        else:
            doc, _, entries, said, _ = got
            state = approve.state(run, doc, entries, said, ctx=ctx)
            out["storyboard"] = {k: state[k] for k in ("state", "at", "by")}
            if state["state"] == "none":  # nobody approved it, and it is there
                out["storyboard"]["state"] = "made" if _board(run) == "approved" else _board(run)
            board_ctx = Ctx(take=take, outdir=run / "work/storyboard", profile=prof)
            out["storyboard"]["style_changes"] = steer.style_changes(doc, board_ctx)
    if "at" not in out["storyboard"] and _approved(run, take):  # the proposal was cleaned away: what was approved stands
        out["storyboard"] = {"state": "approved"}
    if (run / "out").is_dir():
        out["outputs"] = [
            {"path": f"out/{n}", "bytes": st.st_size} for n, st in files_beneath(run, "out") if not n.startswith(".")
        ]
    signed = signoff.standing(ctx)[1] if stages else []
    out["signoff"] = [{k: r[k] for k in ("group", "state", "by", "can_sign", "missing", "waiting", "changed")} for r in signed]
    out["draft"] = _draft(run, stages)
    out["changes_waiting"] = _waiting(ctx) if any(o["path"] == "out/master.mp4" for o in out["outputs"]) else None
    out["put_back"] = _stands_put_back(ctx, stages)
    out["edits_newer"] = _newer(take, stages, str(out["storyboard"].get("at") or ""))
    out["step"], out["next"] = _next(out)
    return out


def _next(d: dict) -> tuple[str, str]:
    """What to do now: the step (``STEPS``) and one sentence."""
    board, video = d["storyboard"]["state"], any(o["path"] == "out/master.mp4" for o in d["outputs"])
    stop = d["stopped"]
    if d["running"]:
        return "wait", "A run is working on this project. Wait for it."
    if not d["sources"]:
        return "add", "Add footage."
    if board == "unfinished":
        return "make", "The storyboard was not finished. Make it again."
    if board in ("none", "unreadable") and (d["asks_first"] or not d["steps"]):
        return "make", "Make the storyboard."
    if board == "made" and (d["asks_first"] or not d["steps"]):
        return "approve", "Look at the storyboard, change it, then approve it."
    if board == "changed":
        return "approve", "The storyboard changed after it was approved. Approve it again."
    if d["ready"] == "storyboard":  # also after going back: what was approved since is another video
        return "run", "The storyboard is approved. Run it."
    if d.get("put_back") and video:
        return "done", "The version you went back to is there. Look at it, and ask for changes."
    if stop and stop["interrupted"]:
        return "run", "The last run was stopped. Run it again: the finished steps are kept."
    if d["ready"]:
        return "run", "All three are signed. Run it."
    if stop and stop["state"] == "failed":
        return "fix", f"The step {stop['stage']} failed. Read why, fix it and run again."
    if stop and stop["stage"] in ("render", "shorts") and (r := next((r for r in d["signoff"] if r["state"] != "signed"), None)):
        if not r["can_sign"]:
            return "run", "Some steps the sign-off covers have not finished. Run it."
        if d.get("edits_newer"):
            return "run", "The edit was changed after the last run. Run it again, then sign off."
        if not (d["draft"] and d["draft"]["current"]):
            return "draft", f"The final video waits: make a draft, look at the {r['group']} and sign it off."
        return "sign", f"The final video waits: look at the {r['group']} in the draft and sign it off."
    if stop or not video:
        return "run", "Run it."
    if d["steps"].get("qa") == "failed":  # not why it stopped: it failed for the video before this one
        return "run", "The video is there, but it has not been checked. Run it."
    if d["changes_waiting"]:
        return "run", "The video does not show the last changes yet. Run it again."
    return "done", "The video is there. Look at it, read the check, and ask for changes."


def text_of(d: dict) -> str:
    lines = [f"{d['take']} ({d['profile']}): {len(d['sources'])} recordings, storyboard {d['storyboard']['state']}"]
    if s := d["stopped"]:
        lines.append(
            f"{'waits' if s['state'] == 'held' else 'stopped'} at {s['stage']}: {s['why']}"
            + (f"\n  fix: {s['fix']}" if s["fix"] else "")
        )
    lines += [f"  {r['group']:<8} {r['state']}" for r in d["signoff"]]
    lines += [f"  {o['path']}  {o['bytes'] / 1e6:.1f} MB" for o in d["outputs"]]
    return "\n".join([*lines, d["next"]])
