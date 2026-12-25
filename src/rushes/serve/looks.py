"""A quick look at a shared style: the first half minute of a project, drafted in that style.

The project is only read. Its start is copied, without encoding it again, into this computer's cache folder, and the draft
is made there by the same ``rushes run --tier draft`` as any other. Nothing is written into the project, no project list and
no page of it knows of the run, and nothing leaves the computer. There is one look at a time: a new one ends the one before.
The copy of the start stays until another project is looked at or the server ends, so that the next style of the same
project neither copies nor transcribes it again.

Invariants:
- The project's folder is byte for byte as before. Test: tests/test_style_look.py::test_a_look_leaves_the_project_as_it_is
- The look shows the start and nothing after it. Test: tests/test_style_look.py::test_a_look_leaves_the_project_as_it_is
- A look is in no list of runs. Test: tests/test_style_look.py::test_one_look_at_a_time_and_in_no_list
- Stopped, replaced or at the server's end, its run ends and its files go. Test: tests/test_style_look.py::test_a_stopped_look_leaves_nothing
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .. import procs
from ..contract import RushesError
from ..draft import SHARED_STAGES, SUBTREE_STAGES
from ..hub import HubError
from ..media import AUDIO_EXT, VIDEO_EXT, probe
from ..util import jload, log, user_cache_dir
from .runs import LIVE, Run, Runs

SECONDS = 30.0  # of the recording, from its start
COPY_S = 120.0  # copying half a minute takes a second or two; a disk that sleeps, a little longer
STEPS = (*SHARED_STAGES, *SUBTREE_STAGES, "render")
SIDECARS = ("transcript.json", "words.json", "transcript.srt", "transcript.vtt")  # the first one there is used


OLD_S = 86400.0  # what a server that was killed left behind goes after a day: another one may be using it until then


def folder() -> Path:
    return user_cache_dir() / "style-looks"


def _start_of(src: Path, dst: Path) -> Path:
    """The first ``SECONDS`` of ``src`` as ``dst``, its pictures and sound as they are. Matroska takes what the recording's
    own container does not."""
    from .media import _ffmpeg  # noqa: PLC0415

    tries = [dst] if dst.suffix.lower() == ".mkv" or src.suffix.lower() in AUDIO_EXT else [dst, dst.with_suffix(".mkv")]
    said = ""
    for out in tries:
        cmd = [_ffmpeg(), "-v", "error", "-nostdin", "-y", "-t", f"{SECONDS:g}", "-i", str(src), "-map", "0:v?", "-map", "0:a?",
               "-c", "copy", "-map_metadata", "0", str(out)]  # fmt: skip
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=COPY_S, check=False, creationflags=procs.start_flags())  # noqa: S603
        except subprocess.TimeoutExpired:
            raise RushesError("stage_failed", f"reading {src.name} takes too long", fix="is its disk connected?") from None
        if r.returncode == 0 and out.is_file() and out.stat().st_size:
            return out
        said = r.stderr.decode(errors="replace").strip()[-300:]
        out.unlink(missing_ok=True)
    raise RushesError("stage_failed", f"the start of {src.name} could not be read", fix=said or "check that the file plays")


def _recordings(take: Path, ref: str, scratch: Path) -> list[Path]:
    """The files the edit would be made of: the recording, a camera beside it, and sound recorded apart. Chosen here from
    the whole files, since the biggest one counts, and a copy of the start has another size."""
    from .. import profiles as P  # noqa: PLC0415
    from ..pipeline import Ctx  # noqa: PLC0415
    from ..stages.ingest import choose_rushes, media_files  # noqa: PLC0415

    files = media_files(take)
    ctx = Ctx(take=take, outdir=scratch, profile=P.load(ref))
    main, cam, _brolls = choose_rushes(ctx, files)
    return [f for f in (main, cam) if f] + [f for f in files if f.suffix.lower() in AUDIO_EXT]


def _words(take: Path, dst: Path) -> None:
    """The words somebody put beside the recording, as far as the look goes."""
    from ..stages.transcribe import read_sidecar  # noqa: PLC0415

    f = next((take / n for n in SIDECARS if (take / n).is_file()), None)
    if f is None:
        return
    text = json.dumps({"words": [w for w in read_sidecar(f) if w["t1"] <= SECONDS]})
    out = dst / "transcript.json"
    if not out.is_file() or out.read_text(encoding="utf-8") != text:  # as it was, nothing after it is made again
        out.write_text(text, encoding="utf-8")


class Look:
    def __init__(self, source: Path, style: str, profile: str, place: Path):
        self.id = uuid.uuid4().hex[:12]
        self.source = source  # the project's folder, only read
        self.take, self.style, self.profile = source.name, style, profile
        self.dir = place  # for this project, the run below it for this style
        self.started = time.time()
        self.run: Run | None = None
        self.over = threading.Event()  # it is no longer wanted
        self.made = threading.Event()  # its thread is through: the run has started, or never will
        self.tidying, self.swept = threading.Lock(), False
        self.problem: RushesError | None = None
        self.seconds = SECONDS
        self.noted = False  # that somebody tried this style

    @property
    def outdir(self) -> Path:
        return self.dir / self.take / "_rushes" / self.profile

    @property
    def video(self) -> Path:
        return self.outdir / "work" / "draft" / "draft.mp4"

    @property
    def state(self) -> str:
        if self.over.is_set():
            return "stopped"
        if self.problem:
            return "failed"
        if self.run is None or self.run.state in LIVE:
            return "running"
        return "done" if self.run.state == "done" and self.video.is_file() else "failed"

    def _done(self) -> set[str]:
        done: set[str] = set()
        for f in (self.outdir / "state.json", self.outdir / "work" / "draft" / "state.json"):
            with contextlib.suppress(OSError, ValueError, AttributeError, TypeError):
                done |= {k for k, v in jload(f)["stages"].items() if v.get("status") in ("done", "cached", "skipped", "ok")}
        return done

    def _error(self) -> dict[str, str]:
        """Why it failed, for a person: the sentence made for them where there is one, and no folder of this computer."""
        e: Any = (self.run.envelope or {}).get("error") if self.run else None
        if self.problem:
            e = {"message": self.problem.message, "fix": self.problem.fix, "detail": getattr(self.problem, "detail", "")}
        e = e if isinstance(e, dict) else {}
        said = {"message": str(e.get("detail") or e.get("message") or "the draft stopped before its end"),
                "fix": "" if e.get("detail") else str(e.get("fix") or "")}  # fmt: skip
        for k, v in said.items():
            for place in (str(self.dir / self.take), str(self.source), str(self.dir)):
                v = v.replace(place, "the project")
            said[k] = v[:400]
        return said

    def view(self) -> dict[str, Any]:
        """What the page sees: no path, no command."""
        state = self.state
        done = self._done() if state == "running" else set()
        step = next((s for s in STEPS if s not in done), STEPS[-1]) if self.run else ""
        error: dict[str, str] | None = None
        if state == "failed":
            error = self._error()
        return {
            "id": self.id,
            "style": self.style,
            "take": self.take,
            "state": state,
            "step": step,
            "part": round(len([s for s in STEPS if s in done]) / len(STEPS), 2),
            "seconds": round(self.seconds, 1),
            "started": round(self.started, 3),
            "error": error,
        }


class Looks:
    """The one look there is. Its run is in a registry of its own, so that no page takes it for an edit of the project."""

    def __init__(self, runs: Runs):
        self._edits = runs  # only for the command it starts
        self._runs = Runs(runs.cwd)
        self._lock = threading.Lock()
        self._now: Look | None = None
        self._last: Look | None = None  # the newest one there was: the next one begins when its files are gone
        self._name = uuid.uuid4().hex

    def going(self) -> int:
        look = self._now
        return int(look is not None and look.state == "running")

    def now(self) -> dict[str, Any] | None:
        look = self._now
        return look.view() if look else None

    def get(self, which: str) -> Look:
        look = self._now
        if look is None or look.id != which:
            raise HubError("no_look", "that look is over", "try the style again", "usage")
        return look

    def start(self, take: Path, style: str, profile: str) -> dict[str, Any]:
        """``style``: ``handle/name@version`` as it is on this computer."""
        look = Look(take, style, profile, self._place(take))
        with self._lock:
            old, self._now, self._last = self._last, look, look
        self._cancel(old)
        threading.Thread(target=self._make, args=(look, old), daemon=True, name="style-look").start()
        return look.view()

    def _place(self, take: Path) -> Path:
        """This project's folder here. Another server on this computer has its own."""
        return folder() / hashlib.sha256(f"{self._name} {take}".encode()).hexdigest()[:16]

    def _make(self, look: Look, old: Look | None) -> None:
        try:
            self._finish(old, keep=look.dir)
            self._sweep_old(look.dir)
            self._still(look)
            files = _recordings(look.source, f"hub:{look.style}", look.dir / "choice")
            place = look.dir / look.take
            stamp = json.dumps([[f.name, f.stat().st_size, f.stat().st_mtime_ns] for f in files])
            note = look.dir / "of.json"
            if not note.is_file() or note.read_text(encoding="utf-8") != stamp:
                shutil.rmtree(place, ignore_errors=True)
                note.unlink(missing_ok=True)
                place.mkdir(parents=True)
                for f in files:
                    self._still(look)
                    _start_of(f, place / f.name)
                note.write_text(stamp, encoding="utf-8")
            _words(look.source, place)
            video = next(f for f in sorted(place.iterdir()) if f.suffix.lower() in VIDEO_EXT)
            look.seconds = min(SECONDS, float(probe(video)["format"].get("duration") or SECONDS))
            with self._lock:  # after stop nothing begins
                if not look.over.is_set():
                    self._runs.prefix = self._edits.prefix
                    argv = ["run", str(place), "--profile", f"hub:{look.style}", "--tier", "draft"]
                    look.run = self._runs.start(look.take, look.profile, look.outdir, argv, False)
        except RushesError as e:
            look.problem = e
        except Exception as e:  # noqa: BLE001 - whatever it is, the page has to hear that it is over
            log(f"style look: {type(e).__name__}: {e}")
            look.problem = RushesError(
                "stage_failed", "the start of this project could not be prepared", fix="try another project"
            )
        finally:
            look.made.set()

    @staticmethod
    def _still(look: Look) -> None:
        if look.over.is_set():
            raise RushesError("interrupted", "not wanted any more")

    def stop(self, which: str) -> dict[str, Any]:
        """End it and leave nothing of it."""
        with self._lock:
            look = self._now if self._now is not None and self._now.id == which else None
            if look is not None:
                self._now = None
        if look is not None:  # else another tab was quicker
            self._cancel(look)
            threading.Thread(target=self._finish, args=(look,), daemon=True, name="style-look-tidy").start()
        return {"id": which, "state": "stopped"}

    def _cancel(self, look: Look | None) -> None:
        if look is None:
            return
        with self._lock:
            look.over.set()
            run = look.run
        if run is not None:
            with contextlib.suppress(RushesError):  # it had ended
                self._runs.cancel(run, grace_s=2.0)

    def _finish(self, look: Look | None, keep: Path | None = None, wait_s: float = COPY_S) -> None:
        """Wait for a cancelled look's end, then delete its draft; the copy of the project's start too, unless the next
        look is of the same project (``keep``). Once: the next look waits here while a stop is still at it."""
        if look is None:
            return
        with look.tidying:
            if look.swept:
                return
            look.made.wait(wait_s)
            if look.run is not None:
                look.run.done.wait(15)
            shutil.rmtree(look.outdir if look.dir == keep else look.dir, ignore_errors=True)
            look.swept = True

    @staticmethod
    def _sweep_old(but: Path) -> None:
        with contextlib.suppress(OSError):
            for d in folder().iterdir():
                if d != but and time.time() - d.stat().st_mtime > OLD_S:
                    shutil.rmtree(d, ignore_errors=True)

    def shutdown(self) -> None:
        with self._lock:
            look, self._now = self._now, None
        if look is not None:
            look.over.set()
            self._runs.shutdown()
            self._finish(look, wait_s=5.0)
