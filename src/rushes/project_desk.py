"""What a program needs to run a project from its first file to its last version: ``rushes project overview``, ``new``,
``example``, ``add`` and ``show``.

A take is a folder of recordings; a project is that take with one style. ``show`` says where a project stands: what is
there, what waits and for whom, and why the last build stopped. It holds states, names of files and messages of Rushes,
no text of the recordings.

Invariants:
- Footage is copied, never moved, and never replaces a file. Test: tests/test_project_desk.py::test_footage_is_copied_and_never_replaces
- A copy says whom it owes a credit, as the original does. Test: tests/test_project_desk.py::test_a_copy_keeps_whom_it_owes
- A new project never uses a folder that is there already. Test: tests/test_project_desk.py::test_new_and_example
- Doing what ``next`` says always leads on, never back to the same step. Test: tests/test_project_desk.py::test_next_never_asks_for_what_is_done
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from . import projects
from .cache import leads_out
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


def _notes(p: Path, given: Path) -> dict[str, Path | bytes]:
    """The files that say whom a recording owes a credit, by name; for an output of a run they are made, and say too
    whether it was generated."""
    from . import made_facts  # noqa: PLC0415
    from .footage import owed  # noqa: PLC0415

    if there := owed.notes_of(p):
        return {n.name: n for n in there}
    shown, made = owed.of_file(given), made_facts.finished(given) or made_facts.finished(p)
    if not shown and (made is None or made.generated is False):
        return {}
    doc = {"file": p.name, "sources_shown": shown} | ({"generated": made.record(p)} if made else {})
    return {p.with_suffix(".json").name: (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode()}


def _bytes(note: Path | bytes) -> bytes:
    return note.read_bytes() if isinstance(note, Path) else note


def add(take: Path, files: list[str]) -> dict:
    """Copy recordings into a take. All are looked at before the first one is copied."""
    from .scenes.numbers import table as T  # noqa: PLC0415
    from .serve import home  # noqa: PLC0415

    take = Path(take)
    found = [Path(f).expanduser().resolve() for f in files]
    if not found:
        raise RushesError("usage", "add needs --file", fix="rushes project add <take> --file recording.mp4")
    tables = [p for p in found if p.suffix.lower() in (".csv", ".tsv")]
    found = [p for p in found if p not in tables]
    for p in [*found, *tables]:
        if not p.is_file():
            raise RushesError("usage", f"{p} is not a file", fix="name one recording per --file")
        if p in tables:  # looked at below, with every reason a table can have
            continue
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
    if any(len({p.name.casefold() for p in some}) < len(some) for some in (found, tables)):
        raise RushesError("usage", "two of these files have the same name", fix="rename one; nothing was copied")
    given = [f for f in (Path(f).expanduser() for f in files) if f.resolve() not in tables]
    notes = [(p, _notes(p, f)) for p, f in zip(found, given, strict=True)]
    names = [n for _, ns in notes for n in ns]
    if taken := [
        n
        for _, ns in notes
        for n in ns
        if names.count(n) > 1 or ((take / n).exists() and (take / n).read_bytes() != _bytes(ns[n]))
    ]:
        raise RushesError("usage", f"{taken[0]} is already in {take.name}, or two files need it", fix="nothing was copied")
    if shutil.disk_usage(take).free < sum(p.stat().st_size for p in found) + ROOM_LEFT:
        raise RushesError("bad_input", "there is not enough free space for a copy", fix="free some space; nothing was copied")
    for p in tables:  # all of them are read, and have room, before one is kept
        _table(p, take, look=True)
    with home.Folder(take.parent, take.name) as into:
        for p in tables:
            _table(p, take)
        for p, ns in notes:
            left = []  # of a copy that does not come to an end
            try:
                for name, note in ns.items():  # first: a copy never lies there without them
                    if (take / name).exists():
                        continue  # the same one, from an attempt that was cut off
                    temp, fd = into.create_temp(name)
                    left.append(temp)
                    with os.fdopen(fd, "wb") as out:
                        out.write(_bytes(note))
                    into.publish(temp, name)
                    left.append(name)
                home.copy_new(into, p, p.name)
            except BaseException as e:
                if isinstance(e, home.Exists) or not (take / p.name).exists():
                    for name in left:
                        into.remove(name)
                raise
    added = [p.name for p in found] + [f"{T.FOLDER}/{p.name}" for p in tables]
    return {"take": take.name, "added": added, "sources": sources(take)}


def _table(p: Path, take: Path, look: bool = False) -> None:
    """Read a table of numbers, and keep a copy in the take's ``data`` folder; ``look``: only see whether that works."""
    from .scenes.numbers import table as T  # noqa: PLC0415

    try:
        if p.stat().st_size > T.MOST_BYTES:
            raise T.BadTable(f"{p.name} is larger than {T.MOST_BYTES >> 20} MB")
        raw = p.read_bytes()
        if look:
            T.parse(p.name, raw)
            T.room(take, p.name, raw)
        else:
            T.keep(take, p.name, raw)
    except T.BadTable as e:
        raise RushesError("usage", f"{e}.", fix="correct the file; docs/stages/data-pictures.md says what is read") from None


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
    got = projects._read_json(run / "state.json").get("stages")  # noqa: SLF001
    return {n: s for n, s in got.items() if isinstance(s, dict)} if isinstance(got, dict) else {}


def _cut_short(s: dict) -> bool:
    return s.get("status") == "running" or s.get("kind") == "interrupted"


def stopped(stages: dict[str, Any]) -> dict | None:
    """Why the last build stopped: the step, what it said and what to do. ``interrupted``: somebody stopped it, or its
    process ended in the middle of a step (no run is there any more, and a step still says it is running)."""
    from .pipeline import STAGE_NAMES  # noqa: PLC0415
    from .signoff import SAYS  # noqa: PLC0415

    failed = [(str(s.get("at") or ""), n, s) for n, s in stages.items() if s.get("status") in ("failed", "held", "running")]
    waits = [r for r in failed if r[2]["status"] == "held" and str(r[2].get("error") or "").startswith(SAYS)]
    if len(waits) == len(failed):  # nothing but the sign-offs is missing: the final video says it for the vertical cuts too
        failed.sort(key=lambda r: r[1] != "render")
    if (stages.get("render") or {}).get("status") == "held":  # what failed after it was about the video before this one
        after = STAGE_NAMES[STAGE_NAMES.index("render") + 1 :]
        failed = [r for r in failed if r[1] not in after or r[2]["status"] == "running"]
    if not failed:
        return None
    order = [n for _, n, s in sorted(failed, key=lambda r: r[0]) if s.get("status") in ("failed", "running")]
    order.sort(key=lambda n: _cut_short(stages[n]))  # a step that failed by itself says more than one that was stopped
    name = order[0] if order else failed[0][1]  # the first step that failed; the ones after it only follow
    s = stages[name]
    return {
        "stage": name, "state": s["status"], "why": str(s.get("error") or s.get("note") or ("interrupted" if _cut_short(s) else "")),
        "fix": str(s.get("fix") or ("Run it again: the finished steps are kept." if _cut_short(s) else "")),
        "others": sorted(n for _, n, _ in failed if n != name), "interrupted": _cut_short(s),
    }  # fmt: skip


def overview(root: Path) -> dict:
    """Every take directly under ``root`` with its projects, in names, numbers and states."""
    from .hidden import hidden_set  # noqa: PLC0415

    root, away, out = Path(root), hidden_set(), []
    for d in sorted(root.iterdir()):
        try:
            row = _overview_of(d, away)
        except OSError:  # not ours to read (``lost+found``): the others are listed all the same
            continue
        if row is not None:
            out.append(row)
    return {"folder": root.name, "takes": out}


def _overview_of(d: Path, away: set[str]) -> dict | None:
    if d.name.startswith((".", "_")) or d.is_symlink() or not d.is_dir() or str(d.resolve()) in away:
        return None
    if leads_out(d / "_rushes"):  # nothing is read, or asked for a lock, through a link; the command says it
        return None
    rows = []
    for r in projects.list_projects(d, sizes=False):
        run = Path(r["outdir"])
        try:
            live = projects._live(run)  # noqa: SLF001
        except OSError:  # a folder nobody may write to: no run can be there
            live = False
        rows.append({
            "profile": r["profile"], "storyboard": _board(run), "video": (run / "out/master.mp4").is_file(),
            "running": live, "stopped": not live and stopped(_state(run)) is not None,
        })  # fmt: skip
    n = len(sources(d))
    return {"take": d.name, "recordings": n, "projects": rows} if n or rows else None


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
    if str(projects._read_json(ctx.outdir / "storyboard.json").get("at") or "") > str(turns[-1].get("at") or ""):  # noqa: SLF001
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
    begun = any(s.get("status") == "running" for s in stages.values())  # a step was stopped since, in the middle of its work
    return bool(at) and not begun and all(str(s.get("at") or "") <= at for s in stages.values())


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
    out["stopped"] = None if out["running"] else stopped(stages)
    if (run / "work/storyboard/proposal.json").is_file():
        got = approve.current(take, run, prof.name, profile=prof)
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
    if d.get("put_back") and video:
        return "done", "The version you went back to is there. Look at it, and ask for changes."
    if stop and stop["interrupted"]:
        return "run", "The last run was stopped. Run it again: the finished steps are kept."
    if stop and stop["state"] == "failed":
        return "fix", f"The step {stop['stage']} failed. Read why, fix it and run again."
    from .signoff import SAYS, VIDEOS  # noqa: PLC0415

    asks = stop and stop["state"] == "held" and (stop["stage"] in VIDEOS or stop["why"].startswith(SAYS))
    if asks and (r := next((r for r in d["signoff"] if r["state"] != "signed"), None)):
        if not r["can_sign"]:
            if d["signoff"][0]["state"] == "signed":  # the cut: what comes after it was not made yet
                return "run", "The cut is signed off. Run again to prepare the look and package."
            return "run", "Some steps the sign-off covers have not finished. Run it."
        if d.get("edits_newer"):
            return "run", "The edit was changed after the last run. Run it again, then sign off."
        if not (d["draft"] and d["draft"]["current"]):
            return "draft", f"Make a draft and review the {r['group']} before signing off."
        return "sign", f"Review the {r['group']} in the draft and sign it off."
    if stop or not video:
        return "run", "Run it."
    if d["changes_waiting"]:
        return "run", "The video does not show the last changes yet. Run it again."
    return "done", "The video is there. Look at it, read the check, and ask for changes."


def text_of(d: dict) -> str:
    lines = [f"{d['take']} ({d['profile']}): {len(d['sources'])} recordings, storyboard {d['storyboard']['state']}"]
    if s := d["stopped"]:
        lines.append(f"stopped at {s['stage']}: {s['why']}" + (f"\n  fix: {s['fix']}" if s["fix"] else ""))
    lines += [f"  {r['group']:<8} {r['state']}" for r in d["signoff"]]
    lines += [f"  {o['path']}  {o['bytes'] / 1e6:.1f} MB" for o in d["outputs"]]
    return "\n".join([*lines, d["next"]])
