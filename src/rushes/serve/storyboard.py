"""The storyboard over HTTP (#849): the board, its edits, and the light copies, stills and voice the page plays.

Making a storyboard is one child process (``rushes storyboard make``), because it runs models and may be stopped. An
edit never starts one: it is checked against the board and appended to the take's edit log inside this process.

Invariants:
- An edit that is refused leaves the log as it was, byte for byte. Test: tests/test_serve_storyboard.py::test_a_refused_edit_changes_nothing
- An edit is accepted while a run holds the take and its edits.json. Test: tests/test_serve_storyboard.py::test_an_edit_during_a_run_is_accepted
- Every version of the proposal a page was given is kept, so an edit always finds the parts it was made on. Test: tests/test_serve_storyboard.py::test_a_better_version_never_moves_what_was_edited
- Only files of a light copy folder are served, opened without following a link. Test: tests/test_serve_storyboard.py::test_only_light_copies_are_served
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import edit_log, origin, procs
from ..cache import atomic_write, read_text_shared, rush_hashes
from ..contract import RushesError
from ..decision_id import rev_of
from ..storyboard import approve, drawn, edits, films, large_type, numbers, read, strategy
from ..util import log, now
from . import guard

KEY = re.compile(r"[0-9a-f]{20}-r\d{1,4}")
PART = re.compile(r"light/\d{3}\.(?:mp4|webm)|voice24\.wav|picture\.(?:png|jpe?g|webp)")
REV = re.compile(r"[0-9a-f]{8}")
STILL_WIDTH = 480
KEEP_BOARDS = 40
OPS_MOST = 20
SAY_MOST = 200
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


# ----------------------------------------------------------------------------------------------------------- the board
class Boards:
    """What the page needs, per take and profile. Documents are kept in memory by content; everything else is read again."""

    def __init__(self) -> None:
        self._docs: dict[str, tuple[tuple, dict, str]] = {}  # path -> (stat, document, rev)
        self._library: dict[tuple[str, str], dict[str, str]] = {}  # (take, profile) -> clip name -> light copy folder
        self._busy: set[tuple[str, str]] = set()
        self.films = films.Films()
        self.large = large_type.Maker()
        self._lock = threading.Lock()

    def _doc(self, path: Path) -> tuple[dict, str] | None:
        """A proposal and its rev: what it says, without how long it took to make."""
        from ..artifacts import read_artifact  # noqa: PLC0415

        try:
            st = path.stat()
            ident = (st.st_mtime_ns, st.st_size, st.st_ino)
            if (hit := self._docs.get(str(path))) and hit[0] == ident:
                return hit[1], hit[2]
            doc = read_artifact(path, "storyboard")
        except (OSError, ValueError, RushesError):
            return None
        rev = rev_of({k: v for k, v in doc.items() if k != "made"})
        if len(self._docs) > 200:
            self._docs.clear()
        self._docs[str(path)] = (ident, doc, rev)
        return doc, rev

    def newest(self, run: Path) -> tuple[dict, str] | None:
        """The newest proposal; kept beside it under its rev the first time it is seen."""
        folder = run / "work" / "storyboard"
        got = self._doc(folder / "proposal.json")
        if got is None:
            return None
        kept = folder / "boards" / f"{got[1]}.json"
        if not kept.is_file():
            with atomic_write(kept) as tmp:
                tmp.write_text(json.dumps(got[0], ensure_ascii=False), encoding="utf-8")
            self._prune(kept.parent, run.parent.parent)
        return got

    @staticmethod
    def _prune(folder: Path, take: Path) -> None:
        old = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)[:-KEEP_BOARDS]
        if not old:
            return
        try:
            used = read_text_shared(take / edit_log.LOG)
        except OSError:
            used = ""
        for p in old:
            if p.stem not in used:
                p.unlink(missing_ok=True)

    def board(
        self, run: Path, prof: str, entries: dict, rev: str | None = None, *, read_only: bool = False
    ) -> tuple[dict, str, str] | None:
        """(document, its rev, the newest rev): the version asked for, else the one the person works on, else the newest."""
        new = self._doc(run / "work/storyboard/proposal.json") if read_only else self.newest(run)
        if new is None:
            return None
        want = rev or (entries.get(f"storyboard/{prof}") or {}).get("rev")
        if want and want != new[1] and REV.fullmatch(want):
            if got := self._doc(run / "work" / "storyboard" / "boards" / f"{want}.json"):
                return edits.pictured(got[0], entries), want, new[1]
        return edits.pictured(new[0], entries), new[1], new[1]

    # -- the material behind it
    def files(self, take: Path, prof: str) -> dict[str, dict]:
        """File name -> ``{key, kind, width, height, fps, duration, light: [bool], voice, words}`` for every recording that
        was looked at, and the profile's own clips that have a light copy."""
        found = read.material(take)
        rushes = take / "_rushes"
        keys = {}
        if found and (rushes / read.LOOK_DIR).is_dir():
            for p, digest in zip(found, rush_hashes(found, rushes / "hashes.json")):
                keys[p.name] = f"{digest[:20]}-r{read.RECIPE}"
        out = {}
        for name, key in {**self._library.get((str(take), prof), {}), **keys}.items():
            folder = rushes / read.LOOK_DIR / key
            row = read._load(folder / "file.json")
            if row is None or folder.is_symlink():
                continue
            pieces = len(read.pieces_of(row)) if row.get("kind") == "video" else 0
            out[name] = {
                "key": key, "kind": row["kind"], "duration": row["duration"], "width": row.get("width"), "height": row.get("height"),
                "fps": read.copy_fps(row["fps"]) if row.get("fps") else None, "voice": (folder / "voice24.wav").is_file(),
                "light": [(folder / "light" / f"{k:03d}.json").is_file() for k in range(pieces)],
            }  # fmt: skip
        return out

    @staticmethod
    def words(take: Path, files: dict[str, dict]) -> dict[str, list[dict]]:
        """File -> its words as last heard."""
        out = {}
        for name, row in files.items():
            kept = sorted((take / "_rushes" / read.LOOK_DIR / row["key"]).glob("words-*.json"), key=lambda p: p.stat().st_mtime)
            got = read._load(kept[-1]) if kept else None
            out[name] = got["words"] if got else []
        return out

    def said(self, take: Path, doc: dict, rev: str, files: dict[str, dict]) -> dict[str, dict]:
        key = f"said:{take}:{rev}"
        ident = tuple(sorted((n, r["key"], r["voice"]) for n, r in files.items()))
        if (hit := self._docs.get(key)) and hit[0] == ident:
            return hit[1]
        got = edits.words_of(doc, self.words(take, files))
        self._docs[key] = (ident, got, rev)
        return got

    def prepare(self, take: Path, run: Path, prof: str, dirs: list[str], doc: dict, files: dict[str, dict]) -> None:
        """Light copies of the clips the board takes from the profile's own folder, made once in the background."""
        wanted = {s["file"] for b in doc["beats"] for s in _shown(b["seen"]) if s.get("file")} - set(files)
        spot = (str(take), prof)
        if not wanted:
            return
        with self._lock:
            if spot in self._busy:
                return
            self._busy.add(spot)
        threading.Thread(target=self._prepare, args=(take, run, prof, dirs, wanted), daemon=True).start()

    def _prepare(self, take: Path, run: Path, prof: str, dirs: list[str], wanted: set[str]) -> None:
        from ..pipeline import Ctx  # noqa: PLC0415
        from ..profiles import load  # noqa: PLC0415
        from ..stages.ingest import library_videos  # noqa: PLC0415

        try:
            ctx = Ctx(take=take, outdir=run / "work" / "storyboard", profile=load(prof, dirs))
            rushes = take / "_rushes"
            for p in library_videos(ctx):
                if p.name not in wanted:
                    continue
                row = read.look_at_file(p, take, rushes / "hashes.json", rushes / read.LOOK_DIR)
                if row["kind"] != "video":
                    continue
                read.light_copy(row, read.pieces_of(row)[0], 2)  # a clip plays its first half minute at most
                self._library.setdefault((str(take), prof), {})[p.name] = Path(row["dir"]).name
        except Exception as e:  # noqa: BLE001 - the page shows the still and says that the picture is on its way
            log(f"storyboard: the profile's own clips could not be prepared ({type(e).__name__}: {e})")
        finally:
            # it stays "busy" when a clip is missing: asking again with every poll would not bring it back
            if wanted <= set(self._library.get((str(take), prof), {})):
                self._busy.discard((str(take), prof))


def _shown(seen: dict) -> list[dict]:
    return [seen, *seen.get("more", []), *(seen[k] for k in ("otherwise", "until_then") if k in seen)]


def _log_stamp(take: Path, run: Path) -> list:
    out = []
    for path in (take / edit_log.LOG, take / "edits.json", run / approve.FILE, run / "work/storyboard" / large_type.FILE):
        try:
            st = path.stat()
            out.append([st.st_mtime_ns, st.st_size])
        except OSError:
            out.append(None)
    return out


def view(
    boards: Boards, take: Path, run: Path, prof: str, dirs: list[str], making: dict | None, rev: str | None, stamp: str
) -> dict:
    """The answer of ``GET /storyboard``; ``{"same": true}`` when nothing changed since the page's ``stamp``."""
    new = boards.newest(run) if run.is_dir() else None
    if new is None:
        # a storyboard of another Rushes version, or a damaged one: it can be made again, the edits stay in the log
        there = (run / "work" / "storyboard" / "proposal.json").is_file()
        problem = "This storyboard was made by another version of Rushes and cannot be opened here." if there else ""
        return {"state": "none", "stamp": "", "making": making, "problem": problem}
    files = boards.files(take, prof)
    painted = boards.films.done
    tables = numbers.stamp(take)
    now_ = rev_of([new[1], rev, _log_stamp(take, run), files, painted, tables])
    if stamp == now_:
        return {"same": True, "stamp": now_, "making": making}
    history = edit_log.load(take) if (take / edit_log.LOG).exists() or (take / "edits.json").exists() else {}
    history = history or {"start": {}, "operations": []}
    entries = edit_log.add_up(**history)["entries"]
    doc, shown, newest = boards.board(run, prof, entries, rev)  # type: ignore[misc]
    p = _profile(prof, dirs)
    boards.prepare(take, run, prof, dirs, doc, files)
    said = boards.said(take, doc, shown, files)
    large, said = boards.large.view(take, run, p, doc, said, entries, files)
    captions = _captions_on(prof, dirs)
    why: dict[str, str] = {}
    return {
        "state": "ready",
        "stamp": rev_of(
            [new[1], rev, _log_stamp(take, run), files, painted, tables]
        ),  # the first look at edits.json may have made the log
        "making": making,
        "rev": shown,
        "newest": newest,
        "board": doc,
        "words": said,
        **({"type": large} if large else {}),
        "captions": edits.captions_of(doc, said, tall=_tall(doc, files)) if captions else {},
        "scenes": drawn.scenes_of(doc, said, entries, p, _first(doc, files), captions, boards.films.on(take, p), take, why),
        "numbers": {"tables": numbers.tables(take), "parts": numbers.view(doc, entries, why)},
        "files": files,
        "log": history,
        "approval": approve.state(run, doc, entries, said),
        "strategy": strategy.view(doc, said, history, p),
    }


def _tall(doc: dict, files: dict[str, dict]) -> bool:
    """Whether the sketch is upright: its first part's recording is."""
    first = _first(doc, files)
    return (first.get("height") or 0) > (first.get("width") or 0)


def _first(doc: dict, files: dict[str, dict]) -> dict:
    return (files.get(doc["beats"][0]["at"]["file"]) if doc["beats"] else None) or {}


def _profile(prof: str, dirs: list[str]) -> Any:
    from ..profiles import ProfileError, load  # noqa: PLC0415

    try:
        return load(prof, dirs)
    except ProfileError:
        return None


def _captions_on(prof: str, dirs: list[str], p: Any = None) -> bool:
    p = p or _profile(prof, dirs)
    if p is None:
        return True
    return bool(p.get("captions.burn", True)) and str(p.get("captions.mode", "running")) != "off"


def decide(take: Path, run: Path, prof: str, body: dict, dirs: list[str] | None = None) -> dict:
    """The person approves exactly what the page shows (``seen``), or takes the approval back."""
    if body.get("withdraw") is True and set(body) <= {"withdraw", "profile"}:
        approve.withdraw(run)
        return {"approved": False}
    seen = body.get("seen")
    if not isinstance(seen, str) or not REV.fullmatch(seen) or set(body) - {"seen", "profile"}:
        raise RushesError("usage", "This is not a version of the storyboard.", fix="Reload the page and look at it again.")
    got = approve.approve(take, run, prof, seen=seen, profile=_profile(prof, dirs or []))
    return {"approved": True, "at": got["at"], "parts": len(got["parts"])}


# ------------------------------------------------------------------------------------------------------------- an edit
def playable(boards: Boards, take: Path, run: Path, prof: str) -> Any:
    """The check of a step in the history: whatever it takes back, the storyboard can still be played."""

    def check(state: dict, history: dict) -> None:
        if (got := boards.board(run, prof, state["entries"])) is not None:
            doc, rev, _ = got
            edits.check_result(doc, boards.said(take, doc, rev, boards.files(take, prof)), state["entries"])

    return check


def edit(boards: Boards, take: Path, run: Path, prof: str, body: dict) -> dict:
    """Append the page's operations, all or none. The answer holds every operation the page does not know yet."""
    given, seen = body.get("operations"), body.get("seen", 0)
    if not isinstance(given, list) or not 1 <= len(given) <= OPS_MOST or not isinstance(seen, int) or seen < 0:
        raise RushesError("usage", "send one or more edits", fix='{"operations": [{"op": "id", "set": [...]}], "seen": 0}')
    rows = [_operation(x) for x in given]

    def check(state: dict, history: dict) -> None:
        entries = state["entries"]
        got = boards.board(run, prof, entries)
        if got is None:
            raise RushesError("usage", "There is no storyboard here yet.", fix="Make the storyboard first.")
        doc, rev, _ = got
        said = boards.said(take, doc, rev, boards.files(take, prof))
        by_op = {r["op"]: r for r in history["operations"]}
        for row in rows:
            edits.check(doc, said, row)
            if "set" in row and (needs := {*row.get("needs", []), *edits.leans(entries, row["set"])}):
                row["needs"] = sorted(needs)
            if any(by_op[k]["by"] == "file" for k in edit_log.undoes(row) if k in by_op):
                raise RushesError("usage", "This was changed outside the storyboard.", fix="Change it back where it was made.")
            for change in row.get("set", []):
                want = (change.get("to") or {}).get("rev") if change["entry"].startswith("storyboard/") else None
                if want and not (REV.fullmatch(want) and (run / "work/storyboard/boards" / f"{want}.json").is_file()):
                    raise RushesError("usage", "This version of the storyboard is not kept any more.", fix="Reload the page.")
        edits.check_result(doc, said, entries)

    _, history, _ = edit_log.write(take, rows, check)
    return {"operations": history["operations"][seen:], "total": len(history["operations"])}


def try_numbers(take: Path, run: Path, prof: str, body: dict, dirs: list[str]) -> dict:
    """What showing numbers on a part would look like: the row to save as an edit and the scene to play. Nothing is
    written but a new table (``table``: {text} of a pasted one, or {name, base64}: a file as it is), which goes into the take's
    ``data`` folder."""
    import base64  # noqa: PLC0415

    from ..scenes.numbers import T  # noqa: PLC0415
    from ..storyboard import steer  # noqa: PLC0415

    known = {"profile", "part", "file", "text", "data", "word", "until", "table", "entry", "decimal", "letters"}
    if set(body) - known or not all(
        isinstance(body.get(k, ""), str) for k in ("part", "file", "text", "word", "until", "entry", "decimal", "letters")
    ):
        raise RushesError("usage", "This is not a request for numbers.", fix="Reload the page and try again.")
    try:
        json.dumps(body, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:  # half of a letter, which no file can hold
        raise RushesError("usage", "There is a damaged letter in this text.", fix="Type it again.") from None
    out: dict[str, Any] = {}
    if (new := body.get("table")) is not None:
        if (
            not isinstance(new, dict)
            or set(new) - {"name", "text", "base64"}
            or not all(isinstance(v, str) for v in new.values())
            or ("text" in new) == ("base64" in new)
        ):
            raise RushesError("usage", "This is not a table.", fix='{"table": {"name": "a.csv", "text": "..."}}')
        try:
            if "base64" in new:  # which letters it is written in is for the reader to say, not for the browser
                kept = T.keep(take, new.get("name", ""), base64.b64decode(new["base64"], validate=True))
            else:
                kept = T.keep(take, new["name"], new["text"].encode("utf-8")) if new.get("name") else T.pasted(take, new["text"])
        except T.BadTable as e:
            raise RushesError("usage", f"{e}.", fix="Choose another file, or correct this one.") from None
        except ValueError:  # no base64
            raise RushesError("usage", "This is not a table.", fix="Reload the page and try again.") from None
        out["file"] = kept.name
    if "part" in body and ("text" in body or "data" in body):
        p = _profile(prof, dirs)
        if p is None:
            raise RushesError("profile_invalid", "The style of this project cannot be read.", fix="Choose another style.")
        if not isinstance(body.get("data", {}), dict) or len(body.get("text", "")) > steer.WORDS_MOST:
            raise RushesError("usage", "This is not a request for numbers.", fix="Reload the page and try again.")
        t = steer.Table(take, run, p)
        c = {k: v for k, v in body.items() if k in ("file", "text", "data", "word", "until", "entry", "decimal", "letters")}
        with origin.acting(origin.at_page()):
            out |= steer.plan_numbers(t, c, t.part(body["part"]))
    return out | {"tables": numbers.tables(take)}


def _operation(x: Any) -> dict:
    """What the page sent, with who and when from here."""
    if not isinstance(x, dict) or set(x) - {"op", "say", "set", "needs", "undo"} or not NAME.fullmatch(str(x.get("op", ""))):
        raise RushesError("usage", "This edit is not one the storyboard knows.", fix="Reload the page and try again.")
    if "say" in x and (not isinstance(x["say"], str) or len(x["say"]) > SAY_MOST):
        raise RushesError("usage", "The description of the edit is too long.", fix=f"Use at most {SAY_MOST} characters.")
    return {
        "schema": edit_log.SCHEMA,
        "op": x["op"],
        "by": origin.at_page(),
        "at": now(),
        **{k: v for k, v in x.items() if k != "op"},
    }


# --------------------------------------------------------------------------------------------------------------- media
def still(take: Path, key: str, at: float) -> bytes:
    """A small JPEG of a recording at ``at`` seconds, from its light copy (or the picture file itself), kept beside it."""
    rel = f"_rushes/{read.LOOK_DIR}/{key}"
    at = round(at, 1)
    dst = take / rel / "stills" / f"at-{round(at * 1000):09d}.jpg"
    try:
        with os.fdopen(guard.open_beneath(take, f"{rel}/stills/{dst.name}"), "rb") as f:
            return f.read(4 << 20)
    except guard.Refused:
        pass
    with os.fdopen(guard.open_beneath(take, f"{rel}/file.json"), "rb") as f:  # Refused: no such folder, or a link
        row = json.loads(f.read(1 << 20))
    guard.confine(take, rel)
    if row["kind"] == "still":
        src = next((p for p in read.material(take) if p.name == row["name"]), None)
        if src is None or src.is_symlink():
            raise guard.Refused(key)
        cmd = ["-i", str(src)]
    else:
        n = int(at // read.PIECE_S)
        os.close(guard.open_beneath(take, f"{rel}/light/{n:03d}.mp4"))
        cmd = ["-ss", f"{at - n * read.PIECE_S:.3f}", "-i", str(take / rel / "light" / f"{n:03d}.mp4")]
    dst.parent.mkdir(exist_ok=True)
    with atomic_write(dst) as tmp:
        scale = f"scale={STILL_WIDTH}:{STILL_WIDTH}:force_original_aspect_ratio=decrease"
        full = ["ffmpeg", "-v", "error", "-nostdin", "-y", *cmd, "-frames:v", "1", "-vf", scale, "-f", "mjpeg", str(tmp)]
        done = subprocess.run(full, capture_output=True, check=False, timeout=30)
        if done.returncode or not tmp.stat().st_size:
            raise guard.Refused(key)
        data = tmp.read_bytes()
    return data


# ------------------------------------------------------------------------------------------------------------- making
@dataclass
class Making:
    proc: subprocess.Popen
    started: float = field(default_factory=time.time)
    step: str = "files"
    files: list[dict] = field(default_factory=list)
    improved: int = 0
    problems: list[str] = field(default_factory=list)
    error: str = ""
    stopped: bool = False
    over: bool = False

    def view(self) -> dict:
        state = "running" if not self.over else "stopped" if self.stopped else "failed" if self.error else "done"
        return {
            "state": state, "step": self.step, "started": round(self.started, 2), "files": self.files, "improved": self.improved,
            "problems": self.problems, "error": self.error,
        }  # fmt: skip

    def hear(self, ev: dict) -> None:
        step = ev.get("step")
        row = next((f for f in self.files if f["name"] == ev.get("file")), None)
        if step == "file":
            self.files.append(
                {"name": ev["file"], "kind": ev["kind_of"], "duration": ev["duration"], "words": None, "pictures": False}
            )
        elif step == "words" and row:
            row["words"] = ev["words"]
        elif step == "pictures" and row:
            row["pictures"] = True
        elif step == "problem":
            self.problems.append(str(ev["message"]))
        elif step == "improved":
            self.improved += 1
        if step in ("file", "words", "copy", "pictures"):
            self.step = "reading" if self.step == "files" else self.step
        elif step in ("read", "sketch", "story", "done"):
            self.step = "sketch-pictures" if step == "sketch" and not ev.get("complete") else step


class Makers:
    """The storyboards being made by this server, one per take and profile."""

    def __init__(self, cwd: Path):
        self.cwd = cwd
        self.prefix = [sys.executable, "-m", "rushes"]  # tests put a stand-in here
        self._all: dict[tuple[str, str], Making] = {}
        self._lock = threading.Lock()

    def view(self, take: str, prof: str) -> dict | None:
        got = self._all.get((take, prof))
        return got.view() if got else None

    def count_going(self) -> int:
        with self._lock:
            return sum(not made.over for made in self._all.values())

    def start(self, take: str, prof: str, flags: list[str]) -> dict:
        with self._lock:
            if (old := self._all.get((take, prof))) and not old.over:
                return old.view()  # pressed twice: the same one
            argv = [*self.prefix, "storyboard", "make", take, "--profile", prof, *flags, "--json", "--events", "-"]
            proc = subprocess.Popen(  # noqa: S603 (our own CLI, argv built from validated fields)
                argv, cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                start_new_session=os.name == "posix", creationflags=procs.start_flags(),
            )  # fmt: skip
            procs.put_in_job(proc)  # Windows: Stop, and the end of this server, end it with every program it started
            made = self._all[(take, prof)] = Making(proc)
        threading.Thread(target=self._follow, args=(made,), daemon=True).start()
        return made.view()

    @staticmethod
    def _follow(made: Making) -> None:
        envelope: dict = {}
        for line in made.proc.stdout or ():
            try:
                ev = json.loads(line)
                if ev.get("type") == "storyboard":
                    made.hear(ev)
                elif "ok" in ev:
                    envelope = ev
            except (ValueError, KeyError, AttributeError):
                continue
        code = made.proc.wait()
        procs.close_job(made.proc)
        if code and not made.stopped:
            error = envelope.get("error") or {}
            made.error = str(error.get("message") or "Rushes stopped before the storyboard was finished.")
        made.over = True

    def stop(self, take: str, prof: str) -> dict | None:
        made = self._all.get((take, prof))
        if made and not made.over:
            made.stopped = True
            self._signal(made, signal.SIGTERM)
            threading.Timer(3.0, lambda: made.proc.poll() is None and self._signal(made, getattr(signal, "SIGKILL", 15))).start()
        return made.view() if made else None

    @staticmethod
    def _signal(made: Making, sig: int) -> None:
        try:
            if os.name == "posix" and made.proc.poll() is None:
                os.killpg(made.proc.pid, sig)
            elif (job := getattr(made.proc, "_rushes_job", None)) is not None:
                procs.terminate_job(job)
            elif made.proc.poll() is None:
                made.proc.terminate()
        except ProcessLookupError:
            pass

    def shutdown(self) -> None:
        for take, prof in list(self._all):
            self.stop(take, prof)
