"""Pictures made for the storyboard, over HTTP (#1099): what could be made, what was made, and the work under way.

The work is one child process per request (``rushes storyboard picture``), so that it runs beside everything else and can be
stopped. It writes how far it is to a file of its own (``storyboard.made``); the page reads that, whoever started it.
Choosing a version is no request of this kind: it is an ordinary edit of the storyboard.

Invariants:
- The page sees work a terminal or an agent started, and can stop it. Test: tests/test_serve_pictures.py::test_work_of_another_process_shows
- Pressed twice, a part is not made twice at the same time. Test: tests/test_serve_pictures.py::test_pressed_twice_is_one_job
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from .. import origin, procs
from ..contract import RushesError
from ..storyboard import made, make_picture
from .storyboard import _profile

GRACE_S = 12.0  # it ends the work at the service first
FIELDS = {"kind": str, "request": str, "like": str, "versions": int, "seconds": (int, float), "service": str}


class Painters:
    """The processes this server started, by the id of their job."""

    def __init__(self, cwd: Path):
        self.cwd = cwd
        self.prefix = [sys.executable, "-m", "rushes"]
        self._all: dict[str, tuple[Path, subprocess.Popen]] = {}
        self._lock = threading.Lock()

    def count_going(self) -> int:
        with self._lock:
            return sum(p.poll() is None for _, p in self._all.values())

    def start(self, take: Path, prof: str, part: str, flags: list[str], given: dict) -> str:
        with self._lock:
            for d in made.jobs(take):  # pressed twice: the same one
                if d["part"] == part and d["state"] in made.GOING:
                    return d["id"]
            job = uuid4().hex[:12]
            own = [f"--{k}={v}" for k, v in given.items() if v not in (None, "")]
            argv = [*self.prefix, "storyboard", "picture", str(take), "--profile", prof, *flags, f"--part={part}", *own]
            # the page shows the work from now on, before its process has read the first file
            made.save_job(take, {
                "id": job, "part": part, "title": "", "profile": prof, "kind": given.get("kind", "clip"), "state": "waiting",
                "request": given.get("request", ""), "versions": given.get("versions", make_picture.VERSIONS_USUAL), "now": 0,
                "share": None, "made": [], "problems": [], "error": "", "started": round(time.time(), 2), "name": "", "each_s": None,
                "place": "here", "computer": "", "service": given.get("service", ""), "by": "person",
            })  # fmt: skip
            proc = subprocess.Popen(  # noqa: S603 (our own CLI, argv built from checked fields)
                [*argv, "--json"], cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, start_new_session=os.name == "posix", creationflags=procs.start_flags(),
                env={**os.environ, make_picture.JOB_ENV: job},
            )  # fmt: skip
            procs.put_in_job(proc)
            self._all[job] = (take, proc)
        threading.Thread(target=self._follow, args=(take, job, proc), daemon=True).start()
        return job

    @staticmethod
    def _follow(take: Path, job: str, proc: subprocess.Popen) -> None:
        """A process that ends without a word must not leave its job waiting."""
        if proc.stderr is not None:
            proc.stderr.read()
        proc.wait()
        procs.close_job(proc)
        doc = next((d for d in made.jobs(take) if d["id"] == job), None)
        if doc is not None and doc["state"] in made.GOING:
            made.save_job(take, doc | {"state": "failed", "error": "Rushes stopped before this was finished."})

    def stop(self, take: Path, job: str | None) -> list[str]:
        going = made.stop(take, job)
        for j in going:
            if (own := self._all.get(j)) is not None:
                threading.Timer(GRACE_S, self._end, args=(own[1],)).start()
        return going

    @staticmethod
    def _end(proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            procs._kill_group(proc)  # noqa: SLF001 - it did not end by itself

    def shutdown(self) -> None:
        mine = [(t, j, p) for j, (t, p) in self._all.items() if p.poll() is None]
        for take, job, _ in mine:
            made.stop(take, job)
        until = time.monotonic() + GRACE_S
        for _, _, proc in mine:
            try:
                proc.wait(max(0.1, until - time.monotonic()))
            except subprocess.TimeoutExpired:
                self._end(proc)


def _on_page(record: dict) -> dict:
    """A version as the page needs it."""
    own = (
        "file", "kind", "part", "job", "request", "look", "like", "seed", "name", "model", "computer", "place", "at", "by", "seconds",
        "width", "height", "key", "doubts", "looked",
    )  # fmt: skip
    return {k: record.get(k) for k in own}


def view(take: Path, run: Path, prof: str, dirs: list[str], part: str | None) -> dict:
    out: dict[str, Any] = {"pictures": [_on_page(r) for r in made.records(take)], "jobs": made.jobs(take)}
    if part is not None:
        out["plan"] = make_picture.plan(take, run, _style(prof, dirs), part)
    return out


def _style(prof: str, dirs: list[str]) -> Any:
    got = _profile(prof, dirs)
    if got is None:
        raise RushesError("usage", "The style of this project does not load.", fix="Open the style and put it right first.")
    return got


def act(
    painters: Painters, take: Path, run: Path, prof: str, dirs: list[str], flags: list[str], body: dict
) -> dict:  # fmt: skip
    """``do``: make, stop, delete or suggest."""
    do, part = body.get("do"), body.get("part")
    if do == "stop":
        job = body.get("job")
        if job is not None and not made.JOB.fullmatch(str(job)):
            raise RushesError("usage", "This is not one of the requests.", fix="Reload the page.")
        painters.stop(take, job)
    elif do == "delete":
        with origin.acting(origin.at_page()):
            made.delete(take, str(body.get("file")))
    elif do == "suggest":
        return make_picture.suggest(take, run, _style(prof, dirs), str(part))
    elif do == "make":
        given = {k: body[k] for k in FIELDS if body.get(k) is not None}
        if not part or any(not isinstance(v, FIELDS[k]) or isinstance(v, bool) for k, v in given.items()):
            raise RushesError("usage", "This request is not complete.", fix="Reload the page and try again.")
        if len(given.get("request", "")) > make_picture.REQUEST_MOST:
            raise RushesError("usage", "This is too long.", fix=f"Use at most {make_picture.REQUEST_MOST} characters.")
        # what cannot work is said now, and not by a process that ends at once
        kind = given.get("kind", "clip")
        if kind not in made.KINDS:
            raise RushesError("usage", "There is no such kind of picture.", fix="Reload the page.")
        make_picture.choose(make_picture.services(_style(prof, dirs), kind), given.get("service"))
        painters.start(take, prof, str(part), flags, given)
    else:
        raise RushesError("usage", "Rushes does not know this request.", fix="do: make, stop, delete or suggest")
    return {"pictures": [_on_page(r) for r in made.records(take)], "jobs": made.jobs(take)}
