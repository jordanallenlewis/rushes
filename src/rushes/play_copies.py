"""The light copies of the recording, made while a run plans (#1069): an edit planned on the command line or by an agent
then plays in the studio as soon as one planned there does. A run the studio started leaves them to the studio, which
makes the same files (``serve.live_plan``).

They are made behind the run's own work, and the run waits for them only at its end, for the one the edit opens on and
the voice. What is not made by then the studio makes when the edit is opened.

Invariants:
- A run never fails, and never waits long, because of them. Test: tests/test_play_copies.py::test_a_run_goes_on_when_no_copy_can_be_made
- Nothing is left running when the run is over. Test: tests/test_play_copies.py::test_what_the_edit_opens_on_is_finished_and_the_rest_is_stopped
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .artifacts import read_artifact
from .procs import Children
from .util import log

LAST_S = 45.0  # how long a run that is done waits for the first picture and the voice

Job = tuple[Path, Callable[[], Any]]


class PlayCopies:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self._lock = threading.Lock()
        self._jobs: list[Job] = []
        self._row: dict | None = None
        self._children = Children()
        self._threads: list[threading.Thread] = []
        self._opens_on: Path | None = None  # the copy with the first picture of the edit
        self._over = False

    def on_done(self, stage: str) -> None:
        """A step of the run is done: the recording is known (``ingest``), or what the edit shows of it (``cut``). A run that
        starts with the cut has the recording from before."""
        try:
            if stage in ("ingest", "cut") and self._row is None:
                self._begin()
            if stage == "cut" and self._row is not None:
                self._order()
        except Exception as e:  # noqa: BLE001 - they are a help for later, never a reason to stop
            log(f"play copies: {type(e).__name__}: {e}")

    def _begin(self) -> None:
        from .serve import live_plan  # noqa: PLC0415
        from .storyboard import read  # noqa: PLC0415

        ing = read_artifact(Path(self.ctx.outdir) / "work/ingest.json", "ingest")
        take = Path(self.ctx.take)
        row, voice = live_plan._row(Path(ing["main"]), take), live_plan._voice(ing, take)
        self._row = row
        if row["kind"] == "video":
            self._jobs = live_plan._jobs(row, read.pieces_of(row), hurry=False)
            self._opens_on = self._jobs[0][0]
            self._start(self._pictures, "rushes-play-copies")
        if voice["file"] is not None and not voice["file"].is_file():
            self._start(lambda: read.voice_files(voice["row"], quiet=True), "rushes-play-voice")

    def _order(self) -> None:
        """What the edit shows first is made first."""
        from .serve import live_plan  # noqa: PLC0415
        from .storyboard import read  # noqa: PLC0415
        from .timeline import video_offset_s  # noqa: PLC0415

        work = Path(self.ctx.outdir) / "work"
        off = video_offset_s(read_artifact(work / "ingest.json", "ingest"), "main")
        spans = [(float(p["src0"]) + off, float(p["src1"]) + off) for p in read_artifact(work / "edl.json", "edl")["pieces"]]
        assert self._row is not None
        ordered = live_plan._jobs(self._row, live_plan._in_order(read.pieces_of(self._row), spans), hurry=False)
        with self._lock:
            left = {dst for dst, _ in self._jobs}
            self._jobs = [j for j in ordered if j[0] in left]
            self._opens_on = ordered[0][0]

    def _start(self, work: Callable[[], Any], name: str) -> None:
        def go() -> None:
            self._children.bind()
            try:
                work()
            except Exception as e:  # noqa: BLE001 - as above
                if not self._children.cancelled:
                    log(f"play copies: {type(e).__name__}: {e}")

        thread = threading.Thread(target=go, name=name, daemon=True)
        self._threads.append(thread)
        thread.start()

    def _pictures(self) -> None:
        while True:
            with self._lock:
                wanted = [j for j in self._jobs if not self._over or j[0] == self._opens_on]
                if not wanted:
                    return
                job = wanted[0]
                self._jobs.remove(job)
            try:
                if not job[0].is_file():
                    job[1]()
            except Exception as e:  # noqa: BLE001 - one that cannot be made never stops the others
                if self._children.cancelled:
                    return
                log(f"play copies: {job[0].stem}: {type(e).__name__}: {e}")

    def close(self, finish: bool) -> None:
        """The run is over. With an edit to play, its first picture and the voice are finished; the rest is stopped.
        ``finish`` False: it was interrupted, everything stops."""
        finish = finish and (Path(self.ctx.outdir) / "work/edl.json").is_file()
        with self._lock:
            self._over = True
            if not finish:
                self._jobs = []
        end = time.monotonic() + (LAST_S if finish else 0)
        for t in self._threads:
            t.join(max(0.0, end - time.monotonic()))
        self._children.cancel()
        for t in self._threads:
            t.join(2)
