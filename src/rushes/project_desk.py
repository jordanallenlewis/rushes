"""What a program needs to run a project from its first file to its last version: ``rushes project overview``, ``new``,
``example``, ``add`` and ``show``.

A take is a folder of recordings; a project is that take with one style. ``show`` says where a project stands: what is
there, what waits and for whom, and why the last build stopped. It holds states, names of files and messages of Rushes,
no text of the recordings.

Invariants:
- Footage is copied, never moved, and never replaces a file. Test: tests/test_project_desk.py::test_footage_is_copied_and_never_replaces
- A new project never uses a folder that is there already. Test: tests/test_project_desk.py::test_new_and_example
- Whether the finished video is the approved one is told by what it was made for; no draft, edit or undo changes that. Test: tests/test_done_or_ready.py::test_a_project_stands_as_what_happened_says
"""

from __future__ import annotations

import contextlib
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
        files = [src / n for n in ("take.mp4", "transcript.json", "MANIFEST.md")]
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
        if _kind(p) is None or not home.new_name_ok(p.name):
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


# ------------------------------------------------------------------------------------------------------ where it stands
def _state(run: Path) -> dict[str, Any]:
    return steps_of(projects._read_json(run / "state.json"))  # noqa: SLF001


def steps_of(doc: Any) -> dict[str, Any]:
    """The steps in a ``state.json``, whatever else is in it: one damaged file must not take the project list away."""
    got = doc.get("stages") if isinstance(doc, dict) else None
    return {n: s for n, s in got.items() if isinstance(s, dict)} if isinstance(got, dict) else {}


def _asks(step: dict[str, Any]) -> bool:
    """Whether a step was held for a person. One that was held because the storyboard could not be made or read is a
    fault: nothing a person approves or signs ends it. Runs of Rushes up to 0.4 wrote both waits as ``gate_failed``."""
    return step.get("status") == "held" and step.get("kind") in (None, "needs_answer", "gate_failed")


def failed_steps(stages: dict[str, Any]) -> list[str]:
    """The steps that failed. A final check that failed before the newest render, however that one ended, says nothing
    about this video (``rushes qa`` calls it stale), so it is not among them."""
    at = lambda n: str(stages.get(n, {}).get("at") or "")  # noqa: E731
    bad = [n for n, s in stages.items() if s.get("status") == "failed" or (s.get("status") == "held" and not _asks(s))]
    return [n for n in bad if n != "qa" or at("render") <= at("qa")]


def _held(stages: dict[str, Any], *, still: bool = False) -> tuple[str, str] | None:
    """``(when, step)`` of the hold the last build ended at, or None. A step that failed in the same build, before or
    after the hold, always counts for more than one that waits; so does one that failed since. A heavy step that
    finished since says that the build went on (``still``: the hold is given all the same). On a tie the failure counts."""
    from .events import ended_at  # noqa: PLC0415
    from .storyboard.approve import LIGHT  # noqa: PLC0415

    at = {n: str(s.get("at") or "") for n, s in stages.items()}
    held = max(((at[n], n) for n, s in stages.items() if _asks(s)), default=None)
    if held is None:
        return None
    # when the build that was held began; runs of Rushes up to 0.4 did not say it
    since = began if isinstance(began := stages[held[1]].get("since"), str) else held[0]
    if ended_at(held[1], {held[1]}, [n for n in failed_steps(stages) if at[n] >= since]) != held[1]:
        return None  # the rule by which the run itself says where it ended
    went_on = held[1] != "render" and any(
        at[n] > held[0] for n, s in stages.items() if s.get("status") == "done" and n not in LIGHT
    )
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
        approved = approve.load(run) or {}
        if isinstance(made_for := render.get("board"), str):
            return made_for == approve.said_rev(approved)
        # Rushes up to 0.4 did not say it. The final check did, when it passed: it compares the video with the storyboard
        at, qa = str(render.get("at") or ""), finished_record(stages.get("qa"))
        checked = (qa.get("inputs") or {}).get(approve.FILE)
        if checked and str(qa.get("at") or "") >= at:
            return checked == f"{approve.FILE}:{approve.said_rev(approved)}"
        if str(approved.get("at") or "") > at:  # approved after the video was made
            return False
    return None


def _signed(stages: dict[str, Any], run: Path) -> bool:
    from . import signoff  # noqa: PLC0415

    with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, RushesError):
        rows = signoff.group_status(signoff.load(run), signoff.fingerprints(stages))
        return all(r["state"] == "signed" for r in rows)
    return False


def hold(stages: dict[str, Any], run: Path | None = None, take: Path | None = None) -> tuple[str | None, bool]:
    """What the last build stopped for: ``storyboard``, ``signoff``, or None; and whether a person has done it since (only
    with ``run``), so that the build can go on. ``take``: where the run folder is not in ``<take>/_rushes``."""
    if (held := _held(stages)) is None:
        # some steps were made on their own since: what was approved is made only once the held ones are done as well
        if run is None:
            return None, False
        rest = _follows(stages, run) is False
        # or none is held any more, but the video was made for another approval than the one that stands
        rest = rest and (_held(stages, still=True) is not None or (not failed_steps(stages) and "render" in stages))
        return ("storyboard", True) if rest and _approved(run, take or run.parent.parent) else (None, False)
    name = held[1]
    if name == "render" and "review.signoff" in str(stages[name].get("error") or ""):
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
    what, over = hold(stages, run, take)
    return what if over else None


def stopped(stages: dict[str, Any], run: Path | None = None, take: Path | None = None) -> dict | None:
    """Why the last build stopped: the step that waits or, when nothing waits, the first that failed; what it said and
    what to do. None once what it waited for is done (``run``: approved and signed since then count)."""
    from .pipeline import STAGE_NAMES  # noqa: PLC0415

    what, over = hold(stages, run, take)
    if over:  # it can go on; what failed before the hold was a build before this one
        return None
    if what and (held := _held(stages)):
        name = held[1]
    elif failed := failed_steps(stages):
        # the first of the video's steps: one after it only follows, or failed in a build before that came further
        name = min(failed, key=lambda n: STAGE_NAMES.index(n) if n in STAGE_NAMES else len(STAGE_NAMES))
    else:
        return None
    s = stages[name]
    return {
        "stage": name, "state": "held" if what else "failed", "why": str(s.get("error") or s.get("note") or ""), "fix": str(s.get("fix") or ""),
        "others": sorted(n for n, s in stages.items() if s.get("status") in ("failed", "held") and n != name),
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
            rows.append({
                "profile": r["profile"], "storyboard": _board(run), "video": (run / "out/master.mp4").is_file(),
                "stopped": stopped(_state(run), run) is not None, "running": projects._live(run),  # noqa: SLF001
            })  # fmt: skip
        n = len(sources(d))
        if n or rows:
            out.append({"take": d.name, "recordings": n, "projects": rows})
    return {"folder": root.name, "takes": out}


def _board(run: Path) -> str:
    if (run / "storyboard.json").is_file():
        return "approved"
    return "made" if (run / "work/storyboard/proposal.json").is_file() else "none"


def show(take: Path, prof: Any, run: Path) -> dict:
    """Where one project stands, and the next step."""
    from . import agent_rights, signoff  # noqa: PLC0415
    from .pipeline import Ctx, load_state  # noqa: PLC0415
    from .serve.guard import files_beneath  # noqa: PLC0415
    from .storyboard import approve, steer  # noqa: PLC0415

    take, run = Path(take), Path(run)
    ctx = Ctx(take=take, outdir=run, profile=prof)
    stages = load_state(ctx)["stages"] if (run / "state.json").is_file() else {}
    out: dict[str, Any] = {
        "take": take.name, "profile": prof.name, "sources": sources(take), "running": run.is_dir() and projects._live(run),  # noqa: SLF001
        "storyboard": {"state": "none"}, "asks_first": approve.mode_of(ctx) == "ask",
        "steps": {n: s.get("status") for n, s in stages.items()}, "stopped": stopped(stages, run, take),
        "ready": ready(stages, run, take), "outputs": [],
        # null before the work starts: only then is it known whose project it is
        "agent_may_sign": agent_rights.mode() == "all" or (agent_rights.mode() == "own" and agent_rights.started_by_agent(run))
        if (run / projects.PROJECT_FILE).is_file() or stages or agent_rights.mode() != "own"
        else None,
    }  # fmt: skip
    if (run / "work/storyboard/proposal.json").is_file():
        got = approve.current(take, run, prof.name)
        if got is None:
            out["storyboard"] = {"state": "unreadable"}  # made by another version of Rushes: it can be made again
        else:
            doc, _, entries, said, _ = got
            state = approve.state(run, doc, entries, said)
            out["storyboard"] = {k: state[k] for k in ("state", "at", "by")}
            board_ctx = Ctx(take=take, outdir=run / "work/storyboard", profile=prof)
            out["storyboard"]["style_changes"] = steer.style_changes(doc, board_ctx)
    there = "at" in out["storyboard"]
    if not there and _approved(run, take):  # the proposal was cleaned away: what was approved still stands
        out["storyboard"] = {"state": "approved"}
    if out["running"]:  # what it could go on with is being made
        out["ready"] = None
    out["storyboard"] = {**out["storyboard"], "made": there or out["storyboard"]["state"] == "approved"}
    if (run / "out").is_dir():
        out["outputs"] = [
            {"path": f"out/{n}", "bytes": st.st_size} for n, st in files_beneath(run, "out") if not n.startswith(".")
        ]
    signed = signoff.group_status(signoff.load(run), signoff.fingerprints(stages), signoff.waiting(ctx)) if stages else []
    out["signoff"] = [{k: r[k] for k in ("group", "state", "by", "can_sign", "missing", "waiting", "changed")} for r in signed]
    out["next"] = _next(out)
    return out


def _next(d: dict) -> str:
    """What to do now, in one sentence."""
    board, video = d["storyboard"]["state"], any(o["path"] == "out/master.mp4" for o in d["outputs"])
    if d["running"]:
        return "A run is working on this project. Wait for it."
    if not d["sources"]:
        return "Add footage."
    if not d["storyboard"]["made"] and (d["asks_first"] or not d["steps"]):
        return "Make the storyboard."
    if not d["ready"] and (board == "changed" and d["asks_first"] or board == "none" and (d["asks_first"] or not d["steps"])):
        return "Look at the storyboard, change it, then approve it."
    if board == "changed":
        return "The storyboard changed after it was approved. Approve it again."
    if d["ready"]:
        return "The storyboard is approved. Run it." if d["ready"] == "storyboard" else "All three are signed. Run it."
    if d["stopped"] and d["stopped"]["state"] == "failed" and d["stopped"]["stage"] != "render":
        return f"The step {d['stopped']['stage']} failed. Read why, fix it and run again."
    if d["stopped"] or not video:
        ready = next((r["group"] for r in d["signoff"] if r["can_sign"] and r["state"] != "signed"), None)
        if d["stopped"] and ready:
            return f"The final video waits: make a draft, look at the {ready} and sign it off."
        return "Run it."
    if d["steps"].get("qa") == "failed":  # not why it stopped: it failed for the video before this one
        return "The video is there, but it has not been checked. Run it."
    return "The video is there. Look at it, read the check, and ask for changes."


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
