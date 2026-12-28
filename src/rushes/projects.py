"""Projects: a take's run folders (``<take>/_rushes/<profile>``) as the studio lists them, named and deletable.

A project's display name is, in order: the name the user gave it (``project.json`` in the run folder; it wins over
every later automatic title), the title Rushes chose for the finished video (``out/meta.json`` ``snippet.title``,
written by the package stage, so it follows whichever title variant ends up in the video), else the take folder's
name, marked untitled.

Deleting moves the run folder into ``<take>/_rushes/.trash/<id>/`` (one rename, same file system), where it stays
restorable for ``TRASH_DAYS`` days; the trash is emptied by ``purge`` (``rushes project trash --empty`` and a job of
``rushes serve``). Only the run folder is touched: the take's footage, ``edits.json`` and ``feedback.json`` (shared by
every profile of the take) are never moved or deleted, and a link in the run folder is removed as a link, never
followed. A run that holds the folder's lock (``.lock``) cannot be deleted; a delete holds every lock it moves under
(in sorted path order, the lock order of ``serve.runs.Runs``, after the server's registry when it comes through the
API), and writes each trash record under those locks too: any failure puts every project back. Standard library only.
"""

from __future__ import annotations

import calendar
import contextlib
import json
import os
import re
import shutil
import stat
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from .cache import RunLock, leads_out, remove_links_out
from .contract import RushesError
from .folders import SHORT_WAIT_S, FolderInUse, move_folder
from .profiles import checked_name, name_problem

PROJECT_FILE = "project.json"
PRIVATE_FILE = ".private"  # <take>/_rushes/.private: the take is private, whatever becomes of its projects
PROJECT_SCHEMA = "rushes.project/1"
TRASH_DIR = ".trash"
TRASH_FILE = ".trashed.json"
TRASH_DAYS = 7
NAME_MAX = 120
_TRASHED = re.compile(r"\d{8}T\d{6}(-\d+)?", re.ASCII)  # what follows the profile and "~" in a trash id
_GOING = ".deleting-"  # a permanent delete in progress (not a trash id: never listed or restored)
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _read_json(p: Path) -> dict:
    try:
        if p.is_symlink() or not p.is_file():
            return {}
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return d if isinstance(d, dict) else {}


def _clean(text: object) -> str:
    return " ".join(_CONTROL.sub(" ", text).split()) if isinstance(text, str) else ""


def video_title(outdir: Path) -> str | None:
    """The finished video's title (``out/meta.json`` ``snippet.title``), or None before the package stage wrote it."""
    snippet = _read_json(Path(outdir) / "out" / "meta.json").get("snippet")
    title = _clean(snippet.get("title")) if isinstance(snippet, dict) else ""
    return title or None


def manual_name(outdir: Path) -> str | None:
    return _clean(_read_json(Path(outdir) / PROJECT_FILE).get("name")) or None


def display_name(take: str, outdir: Path) -> dict:
    """``{name, source, title, untitled}``: source is ``manual`` (typed by a person, also before the first run), ``title``
    (the video's title), ``file`` (the recording's name) or ``take`` (the folder's)."""
    title, manual = video_title(outdir), manual_name(outdir)
    if manual:
        return {"name": manual, "source": "manual", "title": title, "untitled": False}
    begun = _read_json(Path(outdir).parent / "start.json")  # ``rushes.serve.start``: the name from before the first run
    first = _clean(begun.get("name"))
    if first and begun.get("named") == "person":
        return {"name": first, "source": "manual", "title": title, "untitled": False}
    if title:
        return {"name": title, "source": "title", "title": title, "untitled": False}
    if first:
        return {"name": first, "source": "file", "title": None, "untitled": False}
    return {"name": take, "source": "take", "title": None, "untitled": True}


def check_name(name: object) -> str:
    """A project name as stored: one line, whitespace collapsed, 1 to ``NAME_MAX`` characters."""
    if not isinstance(name, str):
        raise RushesError("usage", "the project name must be text", fix='rushes project rename <take> -p <profile> --name "..."')
    clean = _clean(name)
    if not clean:
        raise RushesError("usage", "the project name is empty", fix="pass a name, or --clear to go back to the video's title")
    if len(clean) > NAME_MAX:
        raise RushesError("usage", f"the project name is longer than {NAME_MAX} characters", fix="shorten it")
    return clean


def _trash_id(name: object) -> bool:
    """``<profile>~YYYYmmddTHHMMSS``, with ``-2`` for the second one of a second. No profile name holds a ``~``."""
    profile, _, when = name.partition("~") if isinstance(name, str) else ("", "", "")
    return name_problem(profile) is None and _TRASHED.fullmatch(when) is not None


def run_folder(take: Path, profile: str) -> Path:
    """``<take>/_rushes/<profile>``: a real folder (a link is refused, so nothing outside the take is ever touched)."""
    od = Path(take) / "_rushes" / checked_name(profile)
    try:
        st = os.lstat(od)
    except FileNotFoundError:
        raise RushesError(
            "usage", f"no project {profile!r} in {Path(take).name}", fix="list them with `rushes project list <take>`"
        ) from None
    if not stat.S_ISDIR(st.st_mode):
        raise RushesError("usage", f"{od} is not a run folder (a link or a file)", fix="remove it by hand if it is yours")
    return od


def _forget_first_name(take: Path) -> None:
    """A name typed before the first run counts as typed until it is taken back, like the one of ``rename``."""
    from .util import jsave  # noqa: PLC0415

    p = take / "_rushes" / "start.json"
    if (begun := _read_json(p)).get("named") == "person":
        jsave(p, {**begun, "named": "file"})


def rename(take: Path, profile: str, name: str | None) -> dict:
    """Give the project a name (``None``: drop the manual name, so the video's title shows again)."""
    od = run_folder(take, profile)
    p = od / PROJECT_FILE
    if p.is_symlink():
        raise RushesError("usage", f"{p} is a link", fix="remove it by hand")
    doc = _read_json(p)
    if name is None:
        doc.pop("name", None)
        _forget_first_name(Path(take))
    else:
        doc["name"] = check_name(name)
    save(od, doc)
    return {"take": Path(take).name, "profile": profile, **display_name(Path(take).name, od)}


# ------------------------------------------------------------------------------------------------------ private projects
def _closed(p: Path) -> str:
    """Why this project file stands for a private project; "" when it does not. A file that is there and cannot be read
    may have said so: then it does."""
    try:
        if not stat.S_ISREG(os.lstat(p).st_mode):
            return "unreadable"
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        return ""
    except (OSError, ValueError, RecursionError):
        return "unreadable"
    if not isinstance(doc, dict):
        return "unreadable"
    return "marked" if doc.get("private", False) is not False else ""


def _project_files(take: Path) -> Iterator[Path]:
    """The project file of every project of a take, those in the trash too. Raises OSError where that cannot be seen."""
    for root in (take / "_rushes", take / "_rushes" / TRASH_DIR):
        if not os.path.lexists(root):
            return
        with os.scandir(root) as it:
            yield from [Path(e.path) / PROJECT_FILE for e in it if e.is_dir() or e.is_symlink()]


def private_mark(take: Path) -> str:
    """Why this take is private, by its own files alone; "" when it is not."""
    try:
        if not os.path.lexists(take / "_rushes"):
            return ""
        if os.path.lexists(take / "_rushes" / PRIVATE_FILE):
            return "marked"
        return next(filter(None, map(_closed, _project_files(take))), "")
    except OSError:
        return "unreadable"


def _on_the_way(link: Path) -> set[Path]:
    """Every link that is passed from a link to its file, and where each leads: the way may go over a private take."""
    out: set[Path] = set()
    todo, at = list(link.parts[1:]), Path(link.anchor)
    left = 200  # links; a system follows fewer
    while todo:
        part = todo.pop(0)
        if part == "..":
            at = at.parent
            continue
        at /= part
        if at.is_symlink():
            if (left := left - 1) < 0:
                raise OSError("links that go round in a circle")
            out |= {at, at.parent}
            to = Path(os.path.join(at.parent, os.readlink(at)))
            todo, at = [*to.parts[1:], *todo], Path(to.anchor)
    return out | {at, at.parent}


def private_why(outdir: Path, take: Path | None = None) -> str:
    """Why Rushes asks no library on the internet here (``rushes.footage``): ``marked``, ``unreadable`` (a project file
    that is damaged may have said so), or "" when it may ask.

    The mark is about the recordings, so it holds for the whole take: for every style, for a run folder elsewhere
    (``outdir``), for a folder inside the take, and for a folder whose recordings are links into the take."""
    try:
        places = {Path(p) for p in (outdir, take) if p is not None}
        if take is not None and Path(take).is_dir():
            with os.scandir(take) as it:
                for e in it:
                    if e.is_symlink():
                        places |= _on_the_way(Path(os.path.abspath(e.path)))
        places |= {p.resolve() for p in places} | {Path(os.path.abspath(p)) for p in places}
    except (OSError, RuntimeError):  # RuntimeError: links that go round in a circle
        return "unreadable"
    if why := _closed(Path(outdir) / PROJECT_FILE):
        return why
    return next(filter(None, map(private_mark, {f for p in places for f in (p, *p.parents)})), "")


def is_private(outdir: Path, take: Path | None = None) -> bool:
    """Whether Rushes may ask nobody on the internet for this project (`private_why`)."""
    return bool(private_why(outdir, take))


def save(outdir: Path, doc: dict) -> None:
    """Write a project's file. A private mark that is there, or may be in a damaged file, stays; the damaged file is kept
    beside it."""
    from .util import jsave  # noqa: PLC0415

    p = Path(outdir) / PROJECT_FILE
    if p.is_symlink():
        raise RushesError("usage", f"{p} is a link", fix="remove it by hand")
    why = _closed(p)
    if why == "unreadable":
        _set_aside(p)
    jsave(p, {**doc, **({"private": True} if why else {}), "schema": PROJECT_SCHEMA})


def _set_aside(p: Path) -> None:
    n = next(k for k in range(1, 10_000) if not os.path.lexists(p.with_name(f"{p.name}.damaged-{k}")))
    os.replace(p, p.with_name(f"{p.name}.damaged-{n}"))


def set_private(take: Path, profile: str | None, private: bool) -> dict:
    """Mark a take's projects private, or take the mark off. It is about the recordings, so it holds for every project of
    the take, also one made later; ``profile`` is the one it was asked for. Only a person takes it off."""
    from . import origin  # noqa: PLC0415
    from .util import jsave  # noqa: PLC0415

    if not private and origin.guarded():
        raise RushesError("usage", "Only the person takes the private mark off a project.", fix="ask them")
    take = Path(take)
    if profile is not None:
        checked_name(profile)
    mark = take / "_rushes" / PRIVATE_FILE
    if private:
        mark.parent.mkdir(exist_ok=True)
        jsave(mark, {"private": True})
        if profile is not None and os.path.lexists(take / "_rushes" / profile):
            od = run_folder(take, profile)
            save(od, {**_read_json(od / PROJECT_FILE), "private": True})
    else:
        for p in [p for p in _project_files(take) if _closed(p)]:
            if p.is_symlink():
                raise RushesError("usage", f"{p} is a link", fix="remove it by hand")
            doc = {k: v for k, v in _read_json(p).items() if k != "private"}
            if _closed(p) == "unreadable":
                _set_aside(p)
            jsave(p, {**doc, "schema": PROJECT_SCHEMA})
        mark.unlink(missing_ok=True)
    return {"take": take.name, "profile": profile, "private": private}


def disk_bytes(folder: Path) -> int:
    """Bytes deleting ``folder`` frees: regular files only, links not followed, a hard-linked file counted only when
    every one of its links is inside the folder (a file shared with the footage frees nothing)."""
    seen: dict[tuple[int, int], list[int]] = {}  # (dev, ino) -> [links seen here, nlink, size]
    stack = [str(folder)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        st = os.lstat(e.path)  # not e.stat(): on Windows it gives every file the same id and no links
                    except OSError:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        stack.append(e.path)
                    elif stat.S_ISREG(st.st_mode):
                        rec = seen.setdefault((st.st_dev, st.st_ino), [0, st.st_nlink, st.st_size])
                        rec[0] += 1
        except OSError:
            continue
    return sum(size for here, nlink, size in seen.values() if here >= nlink)


def _project_row(take: Path, od: Path, sizes: bool) -> dict:
    row = {"profile": od.name, "outdir": str(od), **display_name(take.name, od)}
    if sizes:
        row["bytes"] = disk_bytes(od)
    return row


def list_projects(take: Path, sizes: bool = True) -> list[dict]:
    rr = Path(take) / "_rushes"
    if not rr.is_dir():
        return []
    return [
        _project_row(Path(take), p, sizes)
        for p in sorted(rr.iterdir())
        if name_problem(p.name) is None and not p.is_symlink() and p.is_dir()
    ]


def _live(od: Path) -> bool:
    """Whether a run holds the folder's lock (the lock frees itself when the run's process exits)."""
    try:
        with RunLock(od):
            return False
    except RushesError:
        return True


def _stamp(t: float) -> str:
    return time.strftime("%Y%m%dT%H%M%S", time.gmtime(t))


def _running(take: Path, od: Path) -> RushesError:
    return RushesError(
        "locked",
        f"{take.name}/{od.name} is running; it cannot be deleted until it stops",
        fix="stop the run (cancel it), then delete the project",
    )


@contextlib.contextmanager
def _held(take: Path, folders: list[Path]) -> Iterator[None]:
    """Hold the run lock of every folder for the whole delete (POSIX), so no run can start in one between the check and
    the move. Windows cannot rename a folder with an open file in it: there each lock is probed and released."""
    with contextlib.ExitStack() as stack:
        for od in sorted(folders):  # the lock order of serve.runs.Runs: several run locks in sorted path order
            try:
                if os.name == "posix":
                    stack.enter_context(RunLock(od))
                elif _live(od):
                    raise RushesError("locked", f"{od} is running")
            except RushesError:
                raise _running(take, od) from None
        yield


def _move(src: Path, dst: Path, again: Callable[[], None] | None = None) -> None:
    """Move a project's folder; one that stays in use is said in plain words, in the studio as in the terminal."""
    try:
        move_folder(src, dst, seconds=SHORT_WAIT_S, again=again)
    except FolderInUse as e:
        raise RushesError("locked", e.said, fix=e.fix) from e


def delete(take: Path, profiles: list[str], *, permanent: bool = False, dry_run: bool = False, now: float | None = None) -> dict:
    """Move each project to the take's trash (``permanent``: delete it now, no undo). All or nothing: a missing project
    or one that is running refuses the whole call, and every project is moved out under its held run lock, the moves
    rolled back if one fails. A permanent delete moves the folders to a private place in the trash first and removes
    them from there, so a run that starts afterwards gets a fresh folder and nothing it writes is deleted."""
    take = Path(take)
    if not profiles:
        raise RushesError("usage", "no project named", fix="pass -p <profile> (repeatable) or --all")
    folders = [run_folder(take, p) for p in dict.fromkeys(profiles)]
    t = time.time() if now is None else now
    trash = take / "_rushes" / TRASH_DIR
    moved: list[tuple[Path, Path, dict]] = []
    with _held(take, folders):
        rows = [{"profile": od.name, "name": display_name(take.name, od)["name"], "bytes": disk_bytes(od)} for od in folders]
        if not dry_run:
            trash.mkdir(exist_ok=True)
            if trash.is_symlink():
                raise RushesError("usage", f"{trash} is a link", fix="remove it by hand")
            from .util import jsave  # noqa: PLC0415

            # Every step that can fail (each move, each trash record) happens here, under the held run locks; a failure
            # puts every project back where it was, so the call changes nothing. A trash entry never exists without
            # its record (its undo window would otherwise start from the folder's old time).
            try:
                for od, row in zip(folders, rows):
                    base = f"{od.name}~{_stamp(t)}"
                    tid = _free_id(trash, f"{_GOING}{base}" if permanent else base)

                    def idle(od: Path = od) -> None:  # where the lock is not held (see _held), look again each time
                        if os.name != "posix" and _live(od):
                            raise _running(take, od)

                    _move(od, trash / tid, again=idle)
                    moved.append((od, trash / tid, {**row, "trash_id": None if permanent else tid}))
                    if not permanent:
                        with contextlib.suppress(FileNotFoundError):  # the record's name is ours: never followed
                            (trash / tid / TRASH_FILE).unlink()
                        record = {k: row[k] for k in ("profile", "name", "bytes")} | {"trashed_at": round(t, 3)}
                        jsave(trash / tid / TRASH_FILE, record)
            except BaseException:
                _put_back(moved)
                raise
    if dry_run:
        out = rows
    else:
        out = []
        for _od, dst, row in moved:
            if permanent:
                _remove_tree(dst)
                out.append({**row, "expires": None})
            else:
                out.append({**row, "expires": round(t + TRASH_DAYS * 86400, 3)})
        if permanent and trash.is_dir() and not trash.is_symlink() and not any(trash.iterdir()):
            trash.rmdir()
    return {
        "take": take.name,
        "dry_run": dry_run,
        "permanent": permanent,
        "bytes": sum(r["bytes"] for r in out),
        "projects": out,
    }


def _put_back(moved: list[tuple[Path, Path, dict]]) -> None:
    """Undo the moves of a failed delete (newest first), dropping any trash record written into a moved folder."""
    for od, dst, _ in reversed(moved):
        try:
            with contextlib.suppress(FileNotFoundError):
                (dst / TRASH_FILE).unlink()
            move_folder(dst, od, seconds=SHORT_WAIT_S)
        except OSError:  # put back the others; this one stays in the trash, its id dating it (see trash_list)
            continue


def _trashed_at(trash_id: str) -> float | None:
    """The delete time in a trash id (``<profile>~YYYYmmddTHHMMSS``, UTC)."""
    m = re.search(r"~(\d{8}T\d{6})", trash_id)
    if not m:
        return None
    try:
        return float(calendar.timegm(time.strptime(m.group(1), "%Y%m%dT%H%M%S")))
    except ValueError:
        return None


def _free_id(trash: Path, base: str) -> str:
    tid, n = base, 1
    while os.path.lexists(trash / tid):
        n += 1
        tid = f"{base}-{n}"
    return tid


def _remove_tree(p: Path) -> None:
    if os.path.islink(p):  # never followed
        os.unlink(p)
    else:
        shutil.rmtree(p)


def trash_list(take: Path, now: float | None = None) -> list[dict]:
    trash = Path(take) / "_rushes" / TRASH_DIR
    if trash.is_symlink() or not trash.is_dir():
        return []
    t = time.time() if now is None else now
    out = []
    for d in sorted(trash.iterdir()):
        if not _trash_id(d.name) or d.is_symlink() or not d.is_dir():
            continue
        m = _read_json(d / TRASH_FILE)
        at = m.get("trashed_at")
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            # no record (a delete from before records, or one lost by hand): never older than the delete itself, which
            # the id carries; the folder's own time is the time of its last change before the delete
            at = max(_trashed_at(d.name) or 0.0, d.stat().st_mtime)
        profile = m.get("profile") if isinstance(m.get("profile"), str) else d.name.split("~", 1)[0]
        expires = at + TRASH_DAYS * 86400
        out.append(
            {
                "take": Path(take).name,
                "trash_id": d.name,
                "profile": profile,
                "name": _clean(m.get("name")) or Path(take).name,
                "bytes": m.get("bytes") if isinstance(m.get("bytes"), int) else disk_bytes(d),
                "trashed_at": round(at, 3),
                "expires": round(expires, 3),
                "expired": expires <= t,
            }
        )
    return out


def restore(take: Path, trash_id: str) -> dict:
    """Move a trashed project back to ``<take>/_rushes/<profile>``; refused when a run folder of that name exists."""
    take = Path(take)
    if not _trash_id(trash_id):
        raise RushesError("usage", f"{trash_id!r} is not a trash id", fix="list them with `rushes project trash <take>`")
    entry = next((e for e in trash_list(take) if e["trash_id"] == trash_id), None)
    if entry is None:
        raise RushesError("usage", f"nothing called {trash_id} in the trash of {take.name}", fix="it may have been emptied")
    profile = checked_name(entry["profile"])
    dst = take / "_rushes" / profile
    if os.path.lexists(dst):
        raise RushesError(
            "locked",
            f"{take.name} has a run folder {profile} again",
            fix=f"delete or rename {dst} first, then restore {trash_id}",
        )
    src = take / "_rushes" / TRASH_DIR / trash_id
    _move(src, dst)
    (dst / TRASH_FILE).unlink(missing_ok=True)
    return {"take": take.name, "profile": profile, "trash_id": trash_id, **display_name(take.name, dst)}


def purge(take: Path, *, days: float = TRASH_DAYS, now: float | None = None) -> dict:
    """Delete the trash entries of ``take`` older than ``days`` (0: all of them)."""
    if (Path(take) / "_rushes" / TRASH_DIR).is_dir():
        remove_links_out(Path(take) / "_rushes")
    t = time.time() if now is None else now
    gone = []
    for e in trash_list(take, now=t):
        if e["trashed_at"] + days * 86400 <= t:
            _remove_tree(Path(take) / "_rushes" / TRASH_DIR / e["trash_id"])
            gone.append(e)
    trash = Path(take) / "_rushes" / TRASH_DIR
    if trash.is_dir() and not trash.is_symlink():
        for d in trash.iterdir():  # what an interrupted permanent delete left behind
            if d.name.startswith(_GOING) and not d.is_symlink() and d.is_dir():
                _remove_tree(d)
    if trash.is_dir() and not trash.is_symlink() and not any(trash.iterdir()):
        trash.rmdir()
    return {"take": Path(take).name, "removed": gone, "bytes": sum(e["bytes"] for e in gone)}


def takes_under(folder: Path) -> list[Path]:
    """``folder`` itself when it is a take (has ``_rushes``), else its sub-folders that are takes. One whose ``_rushes`` is
    a link to another place is none: nothing is listed, or deleted, through it."""
    folder = Path(folder)
    if (folder / "_rushes").is_dir():
        return [folder]
    if not folder.is_dir():
        return []
    kids = [d for d in sorted(folder.iterdir()) if not d.is_symlink() and os.path.isdir(d / "_rushes")]
    return [d for d in kids if not leads_out(d / "_rushes")]
