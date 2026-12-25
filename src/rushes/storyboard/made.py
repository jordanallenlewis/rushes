"""The pictures Rushes made for a storyboard (#1099): their files, where each came from, and the work under way.

They lie beside the recordings in ``_rushes/.made``, so every style of a project can show them: ``made-012-misty-pine.mp4``
(a clip) or ``.png`` (a still or a drawn picture), and ``made-012.json`` with the service, the model, the request, the
seed and what was found when it was looked at. A part shows one as it shows any other file, by its bare name.

``jobs/<id>.json`` is one request on its way, written by the process that makes it (``make_picture``). Whoever asks (the
page, a terminal, an agent) reads the same file, so all of them see work that somebody else started.

Invariants:
- A picture the history of the edits names keeps its file when it is deleted, so an undo still finds it.
  Test: tests/test_storyboard_made.py::test_a_deleted_picture_an_undo_needs_is_kept
- One that an undo brought back into the video is no deleted one any more.
  Test: tests/test_storyboard_made.py::test_an_undo_brings_a_deleted_picture_back_whole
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

from ..cache import atomic_write, read_text_shared
from ..contract import RushesError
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


def folder(take: Path) -> Path:
    return Path(take) / "_rushes" / FOLDER


def _load(path: Path) -> dict:
    try:
        doc = json.loads(read_text_shared(path))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _store(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(path) as tmp:
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


# ------------------------------------------------------------------------------------------------------ the pictures
def record_of(take: Path, name: str) -> dict:
    """What is known of a made picture, ``{}`` for any other file."""
    m = NAME.fullmatch(name)
    doc = _load(folder(take) / f"made-{m[1]}.json") if m else {}
    return doc if doc.get("file") == name else {}


def file_of(take: Path, name: str) -> Path | None:
    """The file of a made picture, also of one that was deleted and is kept for an undo."""
    path = folder(take) / name
    return path if NAME.fullmatch(name) and path.is_file() and not path.is_symlink() else None


def records(take: Path, *, deleted: bool = False) -> list[dict]:
    """Every made picture whose file is there, oldest first. ``deleted``: also those that are only kept for an undo."""
    rows = [_load(p) for p in sorted(folder(take).glob("made-*.json")) if not p.name.endswith((".png.json", ".mp4.json"))]
    rows = [r for r in rows if r.get("file") and file_of(take, r["file"])]
    if any(r.get("deleted") for r in rows):
        from .. import edit_log  # noqa: PLC0415

        shown = _files_of(edit_log.peek(Path(take)))  # an undo brought it back: it is in the video, so it is there
        rows = [{k: v for k, v in r.items() if k != "deleted"} if r["file"] in shown else r for r in rows]
    return sorted((r for r in rows if deleted or not r.get("deleted")), key=lambda r: r["n"])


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
    slug = "-".join(re.findall(r"[a-z0-9]+", words.lower())[:5])[:40].strip("-")
    return n, root / f"made-{n:03d}{'-' + slug if slug else ''}{suffix}"


def keep(take: Path, n: int, doc: dict) -> dict:
    row = {"schema": "rushes.made/1", "n": n, **doc}
    _store(folder(take) / f"made-{n:03d}.json", row)
    return row


def drop_place(take: Path, n: int) -> None:
    for p in folder(take).glob(f"made-{n:03d}[-.]*"):
        p.unlink(missing_ok=True)


def provenance(record: dict) -> dict:
    """What the finished video says about a made picture, wherever it says it."""
    return {
        "provider": record["service"], "name": record.get("name") or record["service"], "model": record.get("model"), "version": record.get("version"),
        "prompt": record["prompt"], "request": record["request"], "seed": record["seed"],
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
    seen = [v["seen"] for k, v in entries.items() if k.startswith("beats/") and k.endswith("/seen")]
    return {s.get("file", "") for one in seen for s in (one, *one.get("more", []))}


def delete(take: Path, name: str) -> dict:
    """Take one version off the list: ``{file, kept}``. ``kept``: its file stays, because an undo or an agent's mistake
    could need it."""
    from .. import origin  # noqa: PLC0415

    record = record_of(take, name)
    now, history = in_use(take)
    if record and name in now:
        raise RushesError("usage", "This picture is in the video.", fix="Take it off its part first, then delete it.")
    if not record or record.get("deleted"):
        raise RushesError("usage", f"There is no made picture {name!r}.", fix="see `rushes storyboard pictures`")
    kept = json.dumps(name) in history or origin.who() != origin.PERSON
    if kept:
        keep(take, record["n"], {**record, "deleted": True})
    else:
        others = {r.get("key") for r in records(take, deleted=True) if r["file"] != name}  # the same bytes share a light copy
        if KEY.fullmatch(str(record.get("key") or "")) and record["key"] not in others:
            from .read import LOOK_DIR  # noqa: PLC0415

            shutil.rmtree(Path(take) / "_rushes" / LOOK_DIR / record["key"], ignore_errors=True)
        drop_place(take, record["n"])
    return {"file": name, "kept": kept}


def restore(take: Path, name: str) -> dict:
    """Bring a deleted version back: ``{file, kept}``. It works as long as its file was kept."""
    record = record_of(take, name)
    if not record or file_of(take, name) is None:
        raise RushesError("usage", f"{name!r} cannot be brought back.", fix="its file is gone; make it again")
    if record.get("deleted"):
        keep(take, record["n"], {k: v for k, v in record.items() if k != "deleted"})
    return {"file": name, "kept": True}


KEY = re.compile(r"[0-9a-f]{20}-r\d{1,4}")


# ------------------------------------------------------------------------------------------------ the work under way
def job_path(take: Path, job: str) -> Path:
    return folder(take) / JOBS / f"{job}.json"


def save_job(take: Path, doc: dict) -> None:
    _store(job_path(take, doc["id"]), doc)


def forget_job(take: Path, job: str) -> None:
    job_path(take, job).unlink(missing_ok=True)


def jobs(take: Path) -> list[dict]:
    """The newest requests, oldest first, each as it stands."""
    out = []
    for p in folder(take).glob(f"{JOBS}/*.json"):
        doc = _load(p)
        if not doc.get("id"):
            continue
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
