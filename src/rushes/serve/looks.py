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
import re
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
from ..folders import SHORT_WAIT_S, remove_folder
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


def _start_of(src: Path, dst: Path, seconds: float = SECONDS, over: threading.Event | None = None) -> Path:
    """The first ``seconds`` of ``src`` as ``dst``, its pictures and sound as they are. Matroska takes what the recording's
    own container does not. ``over``: nobody wants it any more, so the program ends at once."""
    from .media import _ffmpeg  # noqa: PLC0415

    other = dst.with_name(f"{dst.name}.mkv")  # the whole name: another recording may be called the same but for its ending
    tries = [dst] if dst.suffix.lower() == ".mkv" or src.suffix.lower() in AUDIO_EXT else [dst, other]
    said = ""
    for out in tries:
        cmd = [_ffmpeg(), "-v", "error", "-nostdin", "-y", "-t", f"{seconds:.3f}", "-i", str(src), "-map", "0:v?", "-map", "0:a?",
               "-c", "copy", "-map_metadata", "0", str(out)]  # fmt: skip
        proc = subprocess.Popen(  # noqa: S603
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=procs.start_flags()
        )
        procs.put_in_job(proc)  # Windows: it runs only once it is in its job; nothing elsewhere
        end, err = time.monotonic() + COPY_S, b""
        try:
            while True:
                try:
                    _none, err = proc.communicate(timeout=0.1)
                    break
                except subprocess.TimeoutExpired:
                    late = time.monotonic() > end
                    if late or (over is not None and over.is_set()):
                        procs._kill(proc)
                        proc.communicate()
                        if late:
                            raise RushesError(
                                "stage_failed", f"reading {src.name} takes too long", fix="is its disk connected?"
                            ) from None
                        raise RushesError("interrupted", "not wanted any more") from None
        finally:
            procs.close_job(proc)
        if proc.returncode == 0 and out.is_file() and out.stat().st_size:
            return out
        said = err.decode(errors="replace").strip()[-300:]
        out.unlink(missing_ok=True)
    log(f"style look: {src.name}: {said}")
    raise RushesError("stage_failed", f"the start of {src.name} could not be read", fix="check that the file plays")


def _recordings(take: Path, ref: str, scratch: Path) -> list[tuple[Path, float]]:
    """The files the edit would be made of, and how much of each: the recording, a camera beside it and the sound recorded
    apart, or the first ones of several clips. Chosen here from the whole files by the rules of the edit (``ingest``),
    since the biggest one counts and a copy of the start has another size."""
    from .. import profiles as P  # noqa: PLC0415
    from ..pipeline import Ctx  # noqa: PLC0415
    from ..stages.ingest import choose_rushes, clip_files, media_files, pick  # noqa: PLC0415

    files = media_files(take)
    scratch.mkdir(parents=True, exist_ok=True)
    # not the project's folder: its edits.json belongs to the edit it has, and a look shows none of that
    ctx = Ctx(take=scratch, outdir=scratch, profile=P.load(ref))
    main, cam, brolls = choose_rushes(ctx, files)
    inserts = {f for f in brolls.values() if f is not None}
    rest = [f for f in files if f not in inserts]
    clips = clip_files(ctx, [f for f in rest if f.suffix.lower() in VIDEO_EXT])
    if len(clips) > 1:
        out, left = [], SECONDS
        for f in clips:
            if left >= 0.5:
                out.append((f, left))
                left -= float(probe(f)["format"].get("duration") or SECONDS)
        return out
    pattern = ctx.p("ingest.audio")
    sound = pick(rest, pattern, {f for f in (main, cam) if f}) if pattern else None
    return [(f, SECONDS) for f in (main, cam, sound) if f]


def _cues(text: str) -> str:
    """Subtitles up to the end of the look; the one that is on then is cut short after the last word before it. They stay
    subtitles: their words have no exact times, and the edit cuts nothing by a guess."""
    from ..stages.transcribe import _ts  # noqa: PLC0415

    kept = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "")):
        m = re.search(r"([\d:.,]+)(\s*-->\s*)([\d:.,]+)[^\n]*\n?", block)
        if m is None or _ts(m[3]) <= SECONDS:
            kept.append(block)
            continue
        begin, end = _ts(m[1]), _ts(m[3])
        words = re.sub(r"<[^>]+>", "", block[m.end() :]).split()
        step = (end - begin) / max(1, len(words))  # as the edit spreads them over it
        n = min(len(words), int((SECONDS - begin) / step + 1e-6)) if begin < SECONDS and step > 0 else 0
        if n:
            ms = round((begin + n * step) * 1000)
            stop = f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}{',' if ',' in m[1] else '.'}{ms % 1000:03}"
            kept.append(f"{block[: m.start()]}{m[1]}{m[2]}{stop}\n{' '.join(words[:n])}")
    return "\n\n".join(kept)


def _words(take: Path, dst: Path) -> None:
    """The words somebody put beside the recording, as far as the look goes, in the form they have."""
    from ..stages.transcribe import read_sidecar  # noqa: PLC0415

    f = next((take / n for n in SIDECARS if (take / n).is_file()), None)
    text, name = "", "transcript.json"
    if f is not None:
        try:
            words = [w for w in read_sidecar(f) if w["t1"] <= SECONDS]
            if f.suffix == ".json" or not words:
                text = json.dumps({"words": words if f.suffix == ".json" else []})
            else:  # by the file's ending, not by how it begins: subtitles may start with a brace, as in {\\an8}
                name = f.name
                text = _cues(f.read_text(encoding="utf-8-sig", errors="replace"))
        except (ValueError, KeyError, TypeError, AttributeError):
            raise RushesError(
                "bad_input", f"{f.name} beside the recording cannot be read", fix="repair it or take it away"
            ) from None
    for n in SIDECARS:  # one that is gone from the project is gone here
        if f is None or n != name:
            (dst / n).unlink(missing_ok=True)
    if f is not None and not ((dst / name).is_file() and (dst / name).read_text(encoding="utf-8") == text):
        (dst / name).write_text(text, encoding="utf-8")  # as it was, nothing after it is made again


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
    def copy(self) -> Path:
        """The start of the project. A short name, since some systems end a path at 260 letters."""
        return self.dir / "take"

    @property
    def outdir(self) -> Path:
        return self.copy / "_rushes" / self.profile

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
        if (
            not e.get("detail")
            and self.run
            and e.get("kind") not in ("missing_tool", "engine_unavailable", "bad_input", "locked")
        ):
            # a limit or a step that failed on half a minute says nothing about the whole recording
            e = {"message": "this part of the recording did not work out. The whole edit can still work"}
        said = {"message": str(e.get("detail") or e.get("message") or "the draft stopped before its end"),
                "fix": "" if e.get("detail") else str(e.get("fix") or "")}  # fmt: skip
        for k, v in said.items():
            for place in (str(self.copy), str(self.source), str(self.dir)):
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
            place = look.copy
            stamp = json.dumps([[f.name, f.stat().st_size, f.stat().st_mtime_ns, n] for f, n in files])
            note = look.dir / "of.json"
            if not note.is_file() or note.read_text(encoding="utf-8") != stamp:
                remove_folder(place, seconds=SHORT_WAIT_S)
                note.unlink(missing_ok=True)
                place.mkdir(parents=True)
                for f, n in files:
                    self._still(look)
                    _start_of(f, place / f.name, n, look.over)
                note.write_text(stamp, encoding="utf-8")
            _words(look.source, place)
            clips = files if len({n for _f, n in files}) > 1 else files[:1]  # the recording is the first; a camera runs beside it
            look.seconds = min(SECONDS, sum(float(probe(f)["format"].get("duration") or SECONDS) for f, _n in clips))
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
        """The server ends: whatever there is of a look goes first, also one that was stopped a moment ago."""
        with self._lock:
            look, self._now = self._last, None
            if look is not None:
                look.over.set()
        if look is not None:
            self._runs.shutdown()
            self._finish(look, wait_s=5.0)
