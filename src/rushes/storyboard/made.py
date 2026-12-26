"""The pictures Rushes made for a storyboard (#1099): their files, where each came from, and the work under way.

They lie beside the recordings in ``_rushes/.made``, so every style of a project can show them: ``made-012-misty-pine.mp4``
(a clip) or ``.png`` (a still or a drawn picture), and ``made-012.json`` with the service, the model, the request, the
seed and what was found when it was looked at. A part shows one as it shows any other file, by its bare name.

``jobs/<id>.json`` is one request on its way, written by the process that makes it (``make_picture``). Whoever asks (the
page, a terminal, an agent) reads the same file, so all of them see work that somebody else started.

Invariants:
- A picture the history of the edits names keeps its file when it is deleted, so an undo still finds it.
  Test: tests/test_storyboard_made.py::test_a_deleted_picture_an_undo_needs_is_kept
- One that an undo brought back into the video is no deleted one any more, also when it is taken off again.
  Test: tests/test_storyboard_made.py::test_one_brought_back_by_undo_stays_after_it_is_taken_off
- A copy among the recordings is known by what is in the file, also after the version was deleted.
  Test: tests/test_storyboard_made.py::test_a_made_picture_copied_among_the_recordings_keeps_its_mark
- What is deleted is not in the video, also when somebody puts it there at that moment.
  Test: tests/test_storyboard_made.py::test_an_edit_at_the_moment_of_a_deletion_keeps_its_picture
- A damaged file breaks no list. Test: tests/test_storyboard_made.py::test_a_damaged_file_breaks_no_list
- ``restore`` brings back any other whose file is still there. Test: tests/test_storyboard_made.py::test_a_deleted_picture_can_be_restored
- One the video shows now is not deleted. Test: tests/test_storyboard_made.py::test_a_picture_in_the_video_is_not_deleted
- Work whose process is gone is not under way for ever. Test: tests/test_storyboard_made.py::test_work_that_lost_its_process_is_over
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import time
from pathlib import Path
from uuid import uuid4

from ..cache import atomic_write, read_text_shared
from ..contract import RushesError
from ..detect import scan_text
from ..util import _pid_alive

FOLDER, JOBS = ".made", "jobs"
NEW = ".new-"  # the folder of a version on its way, with the id of its job
NAME = re.compile(r"made-(\d{3,6})(?:-[a-z0-9-]{1,40})?\.(?:mp4|png)")
JOB = re.compile(r"[0-9a-f]{12}")
KINDS = ("clip", "still", "drawing")
LOST_S = 20.0  # a job whose file was not touched for this long has no process any more
ALIVE_S = 5.0  # one that works touches its file twice a second
KEEP_JOBS = 30
GOING = ("waiting", "running")
# what every reader of a picture's record, or of a job's file, counts on
RECORD = {"file": str, "n": int, "kind": str, "part": str, "request": str, "prompt": str, "service": str, "doubts": list}
JOB_USUAL = {"part": "", "title": "", "kind": "clip", "request": "", "name": "", "place": "here", "computer": "", "versions": 0, "now": 0,
             "share": None, "each_s": None, "made": [], "problems": [], "error": ""}  # fmt: skip


def folder(take: Path) -> Path:
    return Path(take) / "_rushes" / FOLDER


def _load(path: Path) -> dict:
    try:
        doc = json.loads(read_text_shared(path))
    except (OSError, ValueError, RecursionError):
        return {}
    return doc if isinstance(doc, dict) else {}


def file_digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _store(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(path) as tmp:
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


# ------------------------------------------------------------------------------------------------------ the pictures
def record_of(take: Path, name: str) -> dict:
    """What is known of a made picture, ``{}`` for any other file."""
    m = NAME.fullmatch(name)
    doc = _record(folder(take) / f"made-{m[1]}.json") if m else {}
    return doc if doc.get("file") == name else {}


def _record(path: Path) -> dict:
    doc = _load(path)
    if not isinstance(doc.get("looked"), dict):
        doc["looked"] = {"model": "", "letters": False, "jumps": False, "why": "Nobody wrote down who looked at it."}
    whole = all(isinstance(doc.get(k), t) for k, t in RECORD.items()) and doc["kind"] in KINDS
    return doc if whole and all(isinstance(d, dict) and d.get("say") for d in doc["doubts"]) else {}


def file_of(take: Path, name: str) -> Path | None:
    """The file of a made picture, also of one that was deleted and is kept for an undo."""
    path = folder(take) / name
    return path if NAME.fullmatch(name) and path.is_file() and not path.is_symlink() else None


def records(take: Path, *, deleted: bool = False) -> list[dict]:
    """Every made picture whose file is there, oldest first. ``deleted``: also those that are only kept for an undo."""
    rows = [_record(p) for p in sorted(folder(take).glob("made-*.json")) if not p.name.endswith((".png.json", ".mp4.json"))]
    rows = [r for r in rows if r.get("file") and file_of(take, r["file"])]
    back = _came_back(take, [r for r in rows if r.get("deleted")])
    rows = [_whole(r) if r["file"] in back else r for r in rows]
    if any(r.get("looking") for r in rows):  # one that is still looked at is not offered yet; one whose process died is
        going = {j["id"] for j in jobs(take) if j["state"] in GOING}
        rows = [r for r in rows if r.get("looking") not in going]
    return sorted((r for r in rows if deleted or not r.get("deleted")), key=lambda r: r["n"])


def _whole(record: dict) -> dict:
    return {k: v for k, v in record.items() if k not in ("deleted", "deleted_at")}


_SEEN: dict[tuple[str, str, int], tuple[int, bool]] = {}  # how far the history was read for one deleted picture, and what for


def _came_back(take: Path, gone: list[dict]) -> set[str]:
    """The files among these deleted ones that the video showed again after they were deleted: an undo brought them back. The
    history only grows, so each of its states is looked at once, and only those that an edit of such a place led to."""
    if not gone:
        return set()
    from .. import edit_log  # noqa: PLC0415

    start, rows = edit_log.peek(take)
    known, at = {}, {}
    for r in gone:
        when = r.get("deleted_at")
        when = min(when, len(rows)) if type(when) is int and when >= 0 else len(rows)
        known[r["file"]] = k = (str(take), r["file"], when)
        seen = _SEEN.get(k)
        # the state it was deleted in is looked at too: it did not show it, unless the history was begun again since
        at[r["file"]] = seen if seen and seen[0] <= len(rows) else (max(0, when - 1), False)
    first = min((n for n, back in at.values() if not back), default=len(rows))
    touches = _touching(start, rows, set(known)) if first < len(rows) else set()
    for n in range(first, len(rows)):
        if n not in touches and n != len(rows) - 1:
            continue
        shown = _files_of(edit_log.add_up(start, rows[: n + 1])["entries"])
        at = {f: (k, back or (f in shown and k <= n)) for f, (k, back) in at.items()}
    _SEEN.update({known[f]: (max(k, len(rows)), back) for f, (k, back) in at.items()})
    return {f for f, (_, back) in at.items() if back}


def _touching(start: dict, rows: list[dict], files: set[str]) -> set[int]:
    """The rows that can change whether one of these files shows: edits of a place that ever held one, and what undoes them."""
    from ..edit_log import undoes  # noqa: PLC0415

    sets = [(n, c["entry"], c.get("to")) for n, r in enumerate(rows) for c in r.get("set", [])]
    sets += [(-1, entry, value) for entry, value in start.items()]
    places = {entry for _, entry, value in sets if entry.endswith("/seen") and _files_of({entry: value or {}}) & files}
    for r in rows:
        if any(c["entry"] in places for c in r.get("set", [])):
            places |= set(r.get("needs", []))  # without these the edit itself does not count
    out, ops = set(), set()
    for n, r in enumerate(rows):
        if any(c["entry"] in places for c in r.get("set", [])) or ops.intersection(undoes(r)):
            out.add(n)
            ops.add(r.get("op"))
    return out


def new_place(take: Path, words: str, suffix: str) -> tuple[int, Path]:
    """A number nobody has yet and the file for it; two processes never get the same."""
    root = folder(take)
    root.mkdir(parents=True, exist_ok=True)
    n = max((int(m[1]) for p in root.iterdir() if (m := re.match(r"made-(\d+)", p.name))), default=0)
    while True:
        n += 1
        try:
            os.close(os.open(root / f"made-{n:03d}.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
            break
        except FileExistsError:
            continue
    slug = _slug(words)
    if scan_text(f"made-{n:03d}-{slug}") and not scan_text(words):
        # "300, 1945: ships" beside its number would read like a phone number, and no agent could be told of it
        slug = _slug(re.sub(r"\d", " ", words))
    return n, root / f"made-{n:03d}{'-' + slug if slug else ''}{suffix}"


def _slug(words: str) -> str:
    return "-".join(re.findall(r"[a-z0-9]+", words.lower())[:5])[:40].strip("-")


def keep(take: Path, n: int, doc: dict) -> dict:
    row = {"schema": "rushes.made/1", "n": n, **doc}
    if "sha256" not in row and (path := file_of(take, str(row.get("file")))) is not None:
        row |= {"bytes": path.stat().st_size, "sha256": file_digest(path)}
    _store(folder(take) / f"made-{n:03d}.json", row)
    return row


def drop_place(take: Path, n: int, *, record: bool = True) -> None:
    """``record`` False: what is known of it stays, and with it its number."""
    for p in folder(take).glob(f"made-{n:03d}[-.]*"):
        if record or p.name != f"made-{n:03d}.json":
            p.unlink(missing_ok=True)


def same_as(take: Path, path: Path) -> dict:
    """The record of the made picture that ``path``, a file elsewhere, is a copy of, under whatever name; ``{}`` for none. Only a
    file of the same length is read."""
    try:
        size = path.stat().st_size
        rows = [r for p in sorted(folder(take).glob("made-*.json")) if (r := _record(p)) and r.get("bytes") == size]
        mine = file_digest(path) if rows else ""
        rows = [r for r in rows if r.get("sha256") == mine]
        if not rows:  # one whose record cannot be read was made all the same: its own file tells
            alike = [p for p in folder(take).glob("made-*") if file_of(take, p.name) and p.stat().st_size == size]
            rows = [origin_of(take, p) for p in sorted(alike) if file_digest(p) == (mine := mine or file_digest(path))]
    except OSError:
        return {}
    return min(rows, key=lambda r: bool(r.get("deleted")), default={})  # the same bytes twice: the one that is still there


def origin_of(take: Path, path: Path) -> dict:
    """The record of a file the video shows, ``{}`` when Rushes did not make it. One in the folder of made pictures was made,
    also when its record cannot be read."""
    if path.parent != folder(take):
        return same_as(take, path)
    kind = "still" if path.suffix == ".png" else "clip"
    return record_of(take, path.name) or {"file": path.name, "kind": kind, "service": "unknown", "prompt": "", "request": ""}


def provenance(record: dict) -> dict:
    """What the finished video says about a made picture, wherever it says it."""
    return {
        "provider": record["service"], "name": record.get("name") or record["service"], "model": record.get("model"), "version": record.get("version"),
        "prompt": record["prompt"], "request": record["request"], "seed": record.get("seed"),
        "capability": "video-clip" if record["kind"] == "clip" else "image", "kind": record["kind"], "file": record["file"],
    }  # fmt: skip


def in_use(take: Path) -> tuple[set[str], str]:
    """The files the edits show now, and the whole history as text."""
    from .. import edit_log  # noqa: PLC0415

    if not (take / edit_log.LOG).exists():
        return set(), ""
    history = edit_log.load(take)
    return _files_of(edit_log.add_up(**history)["entries"]), json.dumps(history)


def _files_of(entries: dict) -> set[str]:
    seen = [v["seen"] for k, v in entries.items() if k.startswith("beats/") and k.endswith("/seen") and "seen" in v]
    return {s.get("file", "") for one in seen for s in (one, *one.get("more", []))}


def delete(take: Path, name: str) -> dict:
    """Take one version off the list: ``{file, kept}``. ``kept``: its file stays, because an undo or an agent's mistake
    could need it."""
    from .. import edit_log, origin  # noqa: PLC0415

    if (take / edit_log.LOG).exists():
        edit_log.sync(take)  # a change somebody made in the file by hand counts too
    with edit_log.held(take):  # nobody puts it into the video between the question and the deletion
        record, (start, rows) = record_of(take, name), edit_log.peek(take)
        if record.get("deleted") and _came_back(take, [record]):
            record = _whole(record)
        if record and name in _files_of(edit_log.add_up(start, rows)["entries"]):
            raise RushesError("usage", "This picture is in the video.", fix="Take it off its part first, then delete it.")
        if not record or record.get("deleted"):
            raise RushesError("usage", f"There is no made picture {name!r}.", fix="see `rushes storyboard pictures`")
        kept = json.dumps(name) in json.dumps([start, rows]) or origin.who() != origin.PERSON
        others = {r.get("key") for r in records(take, deleted=True) if r["file"] != name}  # the same bytes share a light copy
        spare = not kept and record.get("key") not in others and _only_its_own(take, record)
        # what it was stays known, so that a copy of it keeps its mark; first of all, so that its number is never free
        keep(take, record["n"], {**record, "deleted": True, "deleted_at": len(rows)})
        if not kept:
            drop_place(take, record["n"], record=False)
        if spare:
            shutil.rmtree(_light(take, record), ignore_errors=True)
    return {"file": name, "kept": kept}


def _light(take: Path, record: dict) -> Path:
    from .read import LOOK_DIR  # noqa: PLC0415

    return Path(take) / "_rushes" / LOOK_DIR / record["key"]


def _only_its_own(take: Path, record: dict) -> bool:
    """Whether the light copy serves nothing but this version: no copy of it among the recordings, and nothing heard in it."""
    if not KEY.fullmatch(str(record.get("key") or "")) or next(_light(take, record).glob("words-*"), None):
        return False
    same = (p for p in Path(take).iterdir() if p.is_file() and p.stat().st_size == record.get("bytes"))
    return not any(file_digest(p) == record.get("sha256") for p in same)


def restore(take: Path, name: str) -> dict:
    """Bring a deleted version back: ``{file, kept}``. It works as long as its file was kept."""
    record = record_of(take, name)
    if not record or file_of(take, name) is None:
        raise RushesError("usage", f"{name!r} cannot be brought back.", fix="its file is gone; make it again")
    if record.get("deleted"):
        keep(take, record["n"], _whole(record))
    return {"file": name, "kept": True}


KEY = re.compile(r"[0-9a-f]{20}-r\d{1,4}")


# ------------------------------------------------------------------------------------------------ the work under way
def job_path(take: Path, job: str) -> Path:
    return folder(take) / JOBS / f"{job}.json"


def new_job() -> str:
    """A name for a request on its way. It stands in every answer to an agent and in the folder a signed-in program is told to
    write to, so it never holds so many digits in a row that it reads as somebody's number."""
    while True:
        job = uuid4().hex[:12]
        if job[0].isalpha() and job[-1].isalpha() and not re.search(r"\d{7}", job):
            return job


def save_job(take: Path, doc: dict) -> None:
    _store(job_path(take, doc["id"]), doc)


def forget_job(take: Path, job: str) -> None:
    job_path(take, job).unlink(missing_ok=True)


def jobs(take: Path) -> list[dict]:
    """The newest requests, oldest first, each as it stands."""
    out = []
    for p in folder(take).glob(f"{JOBS}/*.json"):
        doc: dict = JOB_USUAL | _load(p)
        if doc.get("id") != p.stem or not isinstance(doc.get("state"), str) or not isinstance(doc.get("started"), (int, float)):
            continue  # damaged: nobody can say anything about it
        try:
            quiet = time.time() - p.stat().st_mtime
        except OSError:
            continue
        if doc["state"] in GOING and quiet > LOST_S:
            doc |= {"state": "failed", "error": "Rushes was closed before this was finished."}
        out.append(doc)
    return sorted(out, key=lambda d: d["started"])[-KEEP_JOBS:]


def worker() -> str:
    """This process, for its job's file: its number and a mark of this computer, since a project may lie on a shared disk."""
    return f"{os.getpid()}@{_here()}"


def _here() -> str:
    return hashlib.sha256(platform.node().encode()).hexdigest()[:8]


def _killed(job: dict) -> bool:
    """Whether the process that worked on it here is gone. Of another computer's nobody here can know."""
    pid, _, at = str(job.get("worker") or "").partition("@")
    return at == _here() and pid.isdigit() and not _pid_alive(int(pid))


def tidy(take: Path) -> None:
    """Old requests go; what they made stays. So does what a killed one left half done."""
    now = time.time()
    ages: dict[Path, float] = {}
    for p in (folder(take) / JOBS).glob("*"):
        try:
            ages[p] = p.stat().st_mtime
        except OSError:
            continue  # another job wrote or tidied at this moment
    going = {p.stem for p, at in ages.items() if p.suffix == ".json" and now - at < ALIVE_S and not _killed(_load(p))}
    for p in folder(take).glob(f"{NEW}*"):
        if p.is_dir() and not p.is_symlink() and p.name.removeprefix(NEW).partition("-")[0] not in going:
            shutil.rmtree(p, ignore_errors=True)
    files = sorted(ages, key=lambda p: ages[p])
    for p in files[: -2 * KEEP_JOBS]:
        p.unlink(missing_ok=True)


def stop(take: Path, job: str | None = None) -> list[str]:
    """Ask the process of a request to end (``None``: of every one). It sees the file within a second."""
    going = [d["id"] for d in jobs(take) if d["state"] in GOING and job in (None, d["id"])]
    for j in going:
        job_path(take, j).with_suffix(".stop").touch()
    return going


def stopped(take: Path, job: str) -> bool:
    return job_path(take, job).with_suffix(".stop").exists()
