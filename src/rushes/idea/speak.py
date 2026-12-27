"""One small recording per line of a script: the voice over a plain ground, with its words beside it.

``line-0200.mov`` is the line, ``line-0200.srt`` its words for the storyboard, and ``transcript.srt`` the words of all lines
joined, for the run. All lines have one format, so the run joins them without encoding them again.

The voice is any provider of ``[generate]``. Where there is none, every line is silent and as long as reading it takes: the
words stand on the screen. A person's own recording (``script.record``) goes through the same steps, with its own picture.

Invariants:
- All imported recordings are present before speech starts. Test: tests/test_idea_speak.py::test_a_lost_recording_stops_the_other_lines_before_speech
- A rejected batch imports no recordings. Test: tests/test_idea_film.py::test_a_rejected_batch_imports_no_recordings
- Only a line that changed is spoken again; the files of the others stay as they are. Test: tests/test_idea_speak.py::test_only_the_changed_line_is_spoken_again
- A line file that somebody put there by hand is never written over. Test: tests/test_idea_speak.py::test_a_file_of_the_person_stays
- One voice for the whole film: a line that cannot be spoken stops, with the reason. Test: tests/test_idea_speak.py::test_a_line_that_fails_stops
- No two lines are the same file, also when neither says a word: a recording is known by what is in it.
  Test: tests/test_idea_speak.py::test_two_silent_lines_are_two_recordings
- Without a voice the film is silent, and it says so. Test: tests/test_idea_speak.py::test_no_voice_is_a_silent_film
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import shutil
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .. import generate
from ..cache import atomic_write, file_lock
from ..contract import RushesError
from ..made_facts import Facts, look, mark, safely, sha256_of
from ..media import AUDIO_EXT, VIDEO_EXT, format_duration, probe, video_stream
from ..source_tags import DROP
from ..util import log, put_in_place, run, vhash
from ..voiceover import SR, _srt_time, speech_span
from . import script

FOLDER = ".idea"  # <project>/_rushes: what was spoken, and the person's own recordings of lines
RECIPE = 1
FPS = 30
LEAD_S = 0.12
TAIL_S = 2.1  # after the words, in every line: the cut shortens it to a breath, and the last drawing of the film can rest (``cut.tail``)
READ_S = 1.6  # a silent line stays at least this long
READ_WORDS_S = 2.4
SPEECH_DB = -21.0  # every line's speech at this level, whoever says it
PEAK = 0.89
CREST_DB = 11.0  # how far the peaks of a made voice stand over its level
LIGHT = 22.0  # how much brighter the middle of the ground is, of 255
OWN_MOST_S = 60.0
AT_ONCE = 4


@dataclass
class Line:
    n: int
    file: str
    say: str
    seconds: float
    span: tuple[float, float]  # where the words are, in the line
    by: str  # voice | silent | person


# In the project and not under ``_rushes``, which may be deleted at any time: the person's own recordings, and what tells their
# files from ours (``Ledger``).
OWN = "recordings"


def folder(take: Path) -> Path:
    return Path(take) / "_rushes" / FOLDER


class Ledger:
    """What Rushes made for each line, and every file it ever put there, by its name and checksum: a file that is not in
    it is the person's, also a copy of another line. A file is written down before it is put in its place, so work that was
    stopped half way stays known as ours. ``hand``: the person's files among the lines, as they were last used. ``words``: the
    texts Rushes wrote beside them. Where the ledger is gone every file is the person's, and none is lost."""

    def __init__(self, take: Path):
        self.path, self._lock = Path(take) / OWN / "lines.json", threading.Lock()
        try:
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            self.rows: dict[str, dict] = {str(int(n)): row | {} for n, row in doc["rows"].items()}
            self.made: list[str] = list(doc["made"])
            self.hand: dict[str, str] = dict(doc.get("hand") or {})
            self.words: dict[str, str] = dict(doc.get("words") or {})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.rows, self.made, self.hand, self.words = {}, [], {}, {}

    def note(self, n: int, row: dict) -> None:
        with self._lock:
            self.rows[str(n)] = row
            if (mark := f"{script.FILES.format(n)} {row['sha256']}") not in self.made:
                self.made.append(mark)
            self._save()

    def by_hand(self, files: dict[int, Path]) -> None:
        with self._lock:
            self.hand = {str(n): sha256_of(p) for n, p in files.items()}
            self._save()

    def write(self, p: Path, text: str) -> None:
        """Put a text beside the lines. One that somebody else wrote stays, under another name."""
        data, mark = text.encode(), hashlib.sha256(text.encode()).hexdigest()
        now = p.read_bytes() if p.is_file() else None
        if now != data:
            if now is not None and self.words.get(p.name) != hashlib.sha256(now).hexdigest():
                put_in_place(p, _free(p))
            with atomic_write(p) as tmp:
                tmp.write_bytes(data)  # the same words leave the file alone: nothing after this has to notice
        if self.words.get(p.name) != mark:
            with self._lock:
                self.words[p.name] = mark
                self._save()

    def heard(self, n: int) -> str:
        """What is heard in a line, by checksum: another voice or recording has its words at other times."""
        return self.hand.get(str(n)) or str((self.rows.get(str(n)) or {}).get("heard") or "")

    def drop(self, n: int) -> None:
        with self._lock:
            self.rows.pop(str(n), None)
            self._save()

    def _save(self) -> None:
        with atomic_write(self.path) as tmp:
            tmp.write_text(
                json.dumps({k: getattr(self, k) for k in ("rows", "made", "hand", "words")}, indent=1) + "\n", encoding="utf-8"
            )

    def theirs(self, p: Path) -> bool:
        """Whether somebody else put the file there, or changed it."""
        return p.is_file() and f"{p.name} {sha256_of(p)}" not in self.made

    def stands(self, n: int, key: str, p: Path) -> bool:
        """Whether the file is the one that was made for ``key``, whole."""
        row = self.rows.get(str(n)) or {}
        return row.get("key") == key and p.is_file() and sha256_of(p) == row["sha256"]


def ours(take: Path, file: str) -> bool:
    """Whether a line's file is the one Rushes made last."""
    m, p = script.IS_LINE.fullmatch(file), Path(take) / file
    row = Ledger(take).rows.get(str(int(m[1]))) if m else None
    return bool(row) and p.is_file() and p.stat().st_size == row["bytes"]


def still_by_hand(take: Path, numbers: list[int], wanted: list[dict]) -> list[str]:
    """What to say when a line was given a recording or the made voice, and a file somebody put in its place goes on playing.
    ``numbers``: of the lines as they were before the changes."""
    asked = {c.get("line") for c in wanted if c["do"] in ("record", "speak")}
    ledger, files = Ledger(take), [script.FILES.format(n) for k, n in enumerate(numbers, 1) if k in asked]
    return [f"{f} was put there by hand and goes on playing. Take it away first." for f in files if ledger.theirs(Path(take) / f)]


def recording(take: Path, name: str) -> Path | None:
    path = take / OWN / Path(name).name
    return path if not path.is_symlink() and path.is_file() else None


def own_recording(take: Path, line: dict, file: str, copies: dict[Path, Path] | None = None) -> str:
    """Check a recording and return its name. A batch collects the copies until all files have passed."""
    src = Path(file).expanduser()
    if not src.is_file() or src.suffix.lower() not in VIDEO_EXT | AUDIO_EXT:
        raise RushesError(
            "usage", f"{src} is not a video or a sound file.", fix="name the recording of this line. Nothing was changed."
        )
    pr = probe(src)
    seconds = format_duration(pr, src)
    if seconds > OWN_MOST_S:
        raise RushesError(
            "usage", f"{src.name} is {seconds:.0f} s long; one line is at most {OWN_MOST_S:.0f} s.",
            fix="give only the part for this line. Nothing was changed.",
        )  # fmt: skip
    if not any(s.get("codec_type") == "audio" for s in pr["streams"]):
        raise RushesError(
            "usage", f"{src.name} has no sound, so it cannot say the line.",
            fix="give a recording with your voice, or show it over the line as a picture of the kind file. Nothing was changed.",
        )  # fmt: skip
    if not any(_filmed(s) for s in pr["streams"]):  # many phones and browsers write a sound alone into a video file
        ext = src.suffix.lower() if src.suffix.lower() in AUDIO_EXT else ".m4a"
    elif src.suffix.lower() in VIDEO_EXT:
        ext = src.suffix.lower()
    else:
        ext = ".mov"
    name = f"own-{line['n']:04d}-{sha256_of(src)[:8]}{ext}"
    if (dst := Path(take) / OWN / name).parent.is_file():
        raise RushesError("usage", f"{OWN} is a file here, and your recordings go into a folder of that name.", fix="rename it")
    if copies is None:
        with import_recordings({dst: src}):
            return name
    copies[dst] = src
    return name


@contextlib.contextmanager
def import_recordings(copies: dict[Path, Path]) -> Iterator[None]:
    """Keep new recordings only if every copy and the script save succeed."""
    with contextlib.ExitStack() as undo:
        for dst, src in copies.items():
            if dst.is_file():
                continue
            with atomic_write(dst) as tmp:
                shutil.copyfile(src, tmp)
            undo.callback(dst.unlink, missing_ok=True)
        yield
        undo.pop_all()


def _filmed(s: dict) -> bool:
    """A stream with a moving picture, and not the cover of a song."""
    return s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")


# ---------------------------------------------------------------------------------------------------------- the sound
def _sound(path: Path) -> np.ndarray:
    """A file's sound, mono at 48 kHz."""
    import tempfile  # noqa: PLC0415

    import soundfile as sf  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="rushes-line-") as tmp:
        wav = Path(tmp) / "a.wav"
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-i",
                path,
                "-map",
                "0:a:0",
                "-ac",
                "1",
                "-ar",
                str(SR),
                "-c:a",
                "pcm_f32le",
                wav,
            ]
        )
        y, _ = sf.read(str(wav), dtype="float32")
    return y


def level(y: np.ndarray, span: tuple[float, float], made: bool = False) -> np.ndarray:
    """The line with its speech at ``SPEECH_DB``, so that a voice and a person's recording sit together. The sharp peaks of a
    ``made`` voice are rounded first: the finish of the sound would cut them off, and that sounds harsh."""
    a, b = (round(t * SR) for t in span)
    said = y[a:b]
    if not len(said) or float(np.max(np.abs(said))) < 1e-4:
        return y
    rms = float(np.sqrt(np.mean(np.square(said, dtype=np.float64))))
    if made:
        y = _rounded(y, rms * 10 ** (CREST_DB / 20))
    gain = min(10 ** (SPEECH_DB / 20) / max(rms, 1e-6), PEAK / float(np.max(np.abs(y))))
    return (y * gain).astype(np.float32)


def _rounded(y: np.ndarray, most: float) -> np.ndarray:
    """No sample over ``most``: the level goes down smoothly around each peak, 6 ms on both sides."""
    from scipy.ndimage import minimum_filter1d, uniform_filter1d  # noqa: PLC0415

    n = 2 * round(0.006 * SR) + 1
    need = np.minimum(1.0, most / np.maximum(np.abs(y), 1e-9))
    return (y * uniform_filter1d(minimum_filter1d(need, n), n)).astype(np.float32)


def framed(y: np.ndarray, span: tuple[float, float]) -> tuple[np.ndarray, tuple[float, float], int]:
    """The speech with a breath before and after it, in whole frames: (sound, where the words are, frames)."""
    a, b = max(0, round(span[0] * SR)), min(len(y), round(span[1] * SR))
    said = y[a:b]
    frames = int(np.ceil((LEAD_S + len(said) / SR + TAIL_S) * FPS))
    out = np.zeros(frames * SR // FPS, np.float32)
    at = round(LEAD_S * SR)
    out[at : at + len(said)] = said
    return out, (LEAD_S, LEAD_S + len(said) / SR), frames


def silent(say: str) -> tuple[np.ndarray, tuple[float, float], int]:
    long = max(READ_S, script.words_in(say) / READ_WORDS_S)
    frames = int(np.ceil((LEAD_S + long + TAIL_S) * FPS))
    return np.zeros(frames * SR // FPS, np.float32), (LEAD_S, LEAD_S + long), frames


# ---------------------------------------------------------------------------------------------------------- the files
def ground_picture(dst: Path, size: tuple[int, int], colour: str) -> Path:
    """The ground behind the words: the style's colour with a soft light in the middle, finely grained so that no bands show."""
    from PIL import Image  # noqa: PLC0415

    w, h = size
    base = np.array([int(colour.lstrip("#")[k : k + 2], 16) for k in (0, 2, 4)], np.float32)
    lit = base + (LIGHT if base.mean() < 128 else -LIGHT)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    far = np.hypot((x - w / 2) / (0.62 * w), (y - 0.46 * h) / (0.62 * h))
    share = np.clip(1.0 - far, 0.0, 1.0)[..., None] ** 1.3
    grain = np.random.default_rng(7).uniform(-0.5, 0.5, (h, w, 1)).astype(np.float32)
    Image.fromarray(np.clip(np.rint(base + (lit - base) * share + grain), 0, 255).astype(np.uint8)).save(dst)
    return dst


def _write(
    dst: Path,
    y: np.ndarray,
    frames: int,
    size: tuple[int, int],
    ground: Path,
    film: Path | None,
    facts: Facts,
    made: bool,
    name: str,
) -> Path:
    """The recording of one line: ``film`` (a person's own picture) or the plain ground, with the sound ``y``: still beside its place ``dst``."""
    import soundfile as sf  # noqa: PLC0415

    w, h = size
    wav, tmp = (
        folder(dst.parent) / f"{dst.stem}.part{e}" for e in (".wav", ".mov")
    )  # the project's own folder is looked at all the time
    wav.parent.mkdir(parents=True, exist_ok=True)
    try:
        sf.write(str(wav), np.clip(y, -1, 1), SR, subtype="PCM_24")
        if film is None:
            picture = ["-loop", "1", "-framerate", str(FPS), "-i", str(ground)]
            vf = "format=yuv420p"
        else:
            from ..stages.ingest import HDR_TRANSFERS  # noqa: PLC0415
            from ..storyboard.read import TONES  # noqa: PLC0415

            picture = ["-i", str(film)]
            v = video_stream(probe(film)) or {}
            tones = f"{TONES}," if v.get("color_transfer") in HDR_TRANSFERS else ""
            if tones and "unknown" in (v.get("color_primaries", "unknown"), v.get("color_space", "unknown")):
                tones = "setparams=color_primaries=bt2020:colorspace=bt2020nc," + tones  # what every HDR recording has
            vf = f"{tones}fps={FPS},scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1,tpad=stop=-1:stop_mode=clone,format=yuv420p"
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", *picture, "-i", str(wav), "-map", "0:v:0", "-map", "1:a", "-vf", vf]
        cmd += [
            "-frames:v",
            str(frames),
            "-r",
            str(FPS),
            "-c:v",
            "libx264",
            "-profile:v",
            "high",
            "-crf",
            "14",
            "-preset",
            "veryfast",
        ]
        cmd += ["-g", str(FPS), "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv"]
        cmd += ["-video_track_timescale", "30000", "-c:a", "pcm_s24le", *DROP, "-metadata:s:a:0", "title=voice"]
        cmd += ["-metadata", f"title={name}"]  # two silent lines of one length would be one and the same file
        cmd += [*mark(facts, *(["voice"] if made else [])), str(tmp)]
        done = run(cmd, capture_output=True, encoding="utf-8", errors="replace", check=False)
        if done.returncode:
            raise RushesError(
                "stage_failed", f"{dst.name} could not be written: {done.stderr.strip()[-300:]}", fix="see the message"
            )
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        wav.unlink(missing_ok=True)
    return tmp


def srt(rows: list[tuple[float, float, str]]) -> str:
    return "\n".join(f"{n}\n{_srt_time(a)} --> {_srt_time(b)}\n{text}\n" for n, (a, b, text) in enumerate(rows, 1))


def _voice(ctx: Any, doc: dict, lines: list[dict], tell: Callable[..., None]) -> tuple[dict[int, Any], str, list[str]]:
    """(line number -> what was spoken, the voice, notices). An empty voice: there is none here."""
    provider, reasons = generate.voice_ready(ctx)
    if provider is None or not lines:
        return {}, provider or "", reasons
    texts = list(dict.fromkeys(ln["say"] for ln in lines))
    cache = folder(ctx.take) / "voice"

    language = str(doc.get("language") or ctx.p("transcribe.language", "en") or "en")

    def one(text: str) -> Any:
        voice = str(doc.get("voice") or "")
        got = generate.voice(text, voice_description=voice, language=language, ctx=ctx.profile, cache_dir=cache)
        tell("spoken", text=text)
        return got

    with ThreadPoolExecutor(AT_ONCE if provider.startswith("cli:") else 1) as pool:
        got = dict(zip(texts, pool.map(one, texts)))
    for k, ln in enumerate(lines, 1):
        res = got[ln["say"]]
        if res.path is None:
            raise RushesError(
                "engine_unavailable", f"Line “{ln['say'][:80]}” could not be spoken: {'; '.join(res.notices)[-300:]}",
                fix="run it again, choose another voice program (docs/how-to/idea.md), or record the line yourself",
            )  # fmt: skip
        if k > 1 and res.provider != got[lines[0]["say"]].provider:
            raise RushesError(
                "engine_unavailable", f"{got[lines[0]['say']].provider} did not speak every line, and two voices would tell one story.",
                fix="run it again, or name one voice program with --set generate.provider=...",
            )  # fmt: skip
    notices = []
    if provider == "cli:say" and language.split("-")[0] not in ("en", "auto"):
        notices.append("The voice is the one chosen in the settings of this Mac. It has to speak the language of the script.")
    return {ln["n"]: got[ln["say"]] for ln in lines}, provider, notices


def make(ctx: Any, doc: dict, tell: Callable[..., None] = lambda kind, **data: None) -> dict:
    """Bring the recordings of the project in line with the script. ``{lines, voice, spoken, kept, removed, notices}``."""
    with file_lock(folder(ctx.take) / "lock"):
        return _make(ctx, doc, tell)


def _make(ctx: Any, doc: dict, tell: Callable[..., None]) -> dict:
    take, ledger, notices = Path(ctx.take), Ledger(ctx.take), []
    size = (int(ctx.p("render.width", 1920)), int(ctx.p("render.height", 1080)))
    ground = str(ctx.p("scenes.paper") or "#14130f")
    theirs = {ln["n"] for ln in doc["lines"] if ledger.theirs(take / script.file_of(ln))}
    recordings = {}
    for ln in doc["lines"]:
        if ln.get("record") and ln["n"] not in theirs:
            own = recording(take, ln["record"])
            if own is None:
                raise RushesError(
                    "bad_input", f"Your recording {ln['record']} is missing.", fix="give it again with `rushes idea change`"
                )
            recordings[ln["n"]] = own
    ours = [ln for ln in doc["lines"] if not ln.get("record") and ln["n"] not in theirs]
    voices, voice, reasons = _voice(ctx, doc, ours, tell)
    if ours and not voice:
        notices.append(
            f"No voice program is set up here ({reasons[0]}), so the video is silent and its words are on the screen. "
            "Install a voice program (docs/how-to/idea.md) or record the lines yourself."
        )
    notices += reasons if voice else []
    out: list[Line] = []
    todo: list[tuple[dict, str, Any, str]] = []
    for ln in doc["lines"]:
        name = script.file_of(ln)
        if ln["n"] in theirs:
            notices.append(
                f"{name} was put there by hand. It stays, and it has to say the words of its line. "
                "For the made voice or a recording you name, take that file away."
            )
            if str(ln["n"]) in ledger.rows:  # it took the place of ours: what lay beside that one says nothing about it
                (take / f"{name}.json").unlink(missing_ok=True)
                ledger.drop(ln["n"])
            continue
        res = voices.get(ln["n"])
        own = recordings.get(ln["n"])
        heard = own or (res.path if res else None)
        sound = sha256_of(heard) if heard else "silent"
        key = vhash([RECIPE, ln["say"], sound, size, ground if own is None else "", FPS])
        if ledger.stands(ln["n"], key, take / name):
            continue
        todo.append((ln, key, own or res, sound))
    behind = folder(take) / f"ground-{size[0]}x{size[1]}-{ground.lstrip('#')}.png"
    if todo and not behind.is_file():
        ground_picture(behind, size, ground)
    with ThreadPoolExecutor(AT_ONCE) as pool:
        spoken = list(pool.map(lambda t: _line(ctx, *t, size, behind, ledger), todo))
    removed = _tidy(take, doc, ledger, notices)
    ledger.by_hand({ln["n"]: take / script.file_of(ln) for ln in doc["lines"] if ln["n"] in theirs})
    clock, cues, starts = 0.0, [], {}
    for ln in doc["lines"]:
        name = script.file_of(ln)
        row = _adopted(take / name) if ln["n"] in theirs else ledger.rows[str(ln["n"])]
        a, b = row["span"]
        ledger.write(take / f"{Path(name).stem}.srt", srt([(a, b, ln["say"])]))
        starts[name] = round(clock, 4)
        cues.append((clock + a, clock + b, ln["say"]))
        out.append(Line(ln["n"], name, ln["say"], row["seconds"], (a, b), row["by"]))
        clock += row["seconds"]
    ledger.write(take / "transcript.srt", srt(cues))
    with atomic_write(folder(take) / "starts.json") as tmp:
        tmp.write_text(json.dumps(starts), encoding="utf-8")
    log(f"idea: {len(out)} lines, {clock:.1f} s, {len(spoken)} made now" + (f", spoken by {voice}" if voice else ""))
    return {
        "lines": [{"n": x.n, "file": x.file, "say": x.say, "seconds": round(x.seconds, 3), "by": x.by} for x in out],
        "seconds": round(clock, 2), "voice": voice, "made": spoken, "removed": removed, "notices": notices,
    }  # fmt: skip


def _line(ctx: Any, ln: dict, key: str, source: Any, heard: str, size: tuple[int, int], ground: Path, ledger: Ledger) -> str:
    """Make one line and put it in its place; its file name."""
    take, own = Path(ctx.take), source if isinstance(source, Path) else None
    dst, film, facts = take / script.file_of(ln), None, Facts()
    if own is not None:
        facts = safely(lambda: look(own, filmed=True, heard=True))
        y = _sound(own)
        span, by = speech_span(y), "person"
        if any(_filmed(s) for s in probe(own)["streams"]):  # as it was filmed, from its first frame on
            film, y = own, level(y, span)
            frames = max(FPS, int(len(y) / SR * FPS))
            y = np.pad(y, (0, SR))[: frames * SR // FPS]
        else:
            y, span, frames = framed(level(y, span), span)
    elif source is not None:
        y = _sound(source.path)
        span, by = speech_span(y), "voice"
        y, span, frames = framed(level(y, span, made=True), span)
    else:
        (y, span, frames), by = silent(ln["say"]), "silent"
    tmp = _write(dst, y, frames, size, ground, film, facts, by == "voice", f"{dst.stem} {vhash([ln['say']])[:12]}")
    side = dst.with_name(dst.name + ".json")
    row = {"key": key, "bytes": tmp.stat().st_size, "sha256": sha256_of(tmp), "seconds": frames / FPS,
           "span": [round(t, 3) for t in span], "by": by, "heard": heard}  # fmt: skip
    if by == "voice":  # the record beside it: the upload details name a made voice (rushes.made_facts)
        record = {"schema": "rushes.generated-asset/1", "generated": True, "capability": "voice", "provider": source.provider,
                  "model": source.model, "prompt": ln["say"], "duration_s": frames / FPS, "bytes": row["bytes"], "sha256": row["sha256"]}  # fmt: skip
        with atomic_write(side) as beside:
            beside.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    else:
        side.unlink(missing_ok=True)
    ledger.note(ln["n"], row)
    put_in_place(tmp, dst)
    return dst.name


def _adopted(p: Path) -> dict:
    """A line file of the person's own, as it is."""
    pr = probe(p)
    seconds = format_duration(pr, p)
    if not any(s.get("codec_type") == "audio" for s in pr["streams"]):
        return {"seconds": seconds, "span": [min(LEAD_S, seconds / 4), max(seconds - 0.4, seconds / 2)], "by": "person"}
    a, b = speech_span(_sound(p))
    return {"seconds": seconds, "span": [round(a, 3), round(min(b, seconds), 3)], "by": "person"}


def _tidy(take: Path, doc: dict, ledger: Ledger, notices: list[str]) -> list[str]:
    """Take away the files of lines that are gone. A file of the person's stays under another name, with what lies beside it."""
    here, out = {ln["n"] for ln in doc["lines"]}, []
    for p in sorted(take.glob("line-*.mov")):
        m = script.IS_LINE.fullmatch(p.name)
        if not m or int(m[1]) in here:
            continue
        beside = [q for q in (p.with_suffix(".srt"), p.with_name(p.name + ".json")) if q.is_file()]
        if ledger.theirs(p):
            k = next(k for k in range(1, 1000) if not (take / _kept(p.name, k)).exists())
            for q in (*beside, p):
                put_in_place(q, take / _kept(q.name, k))
            notices.append(f"{p.name}, which you put there, belongs to no line any more. It is kept as {_kept(p.name, k)}.")
        else:
            for q in (p, *beside):
                q.unlink(missing_ok=True)
            out.append(p.name)
        ledger.drop(int(m[1]))
    return out


def _free(p: Path) -> Path:
    """Where a file of the person's is kept: beside it, under a name that nothing has."""
    return next(q for k in range(1, 10_000) if not (q := p.with_name(_kept(p.name, k))).exists())


def _kept(name: str, k: int) -> str:
    return f"kept-{name}" if k == 1 else f"kept{k}-{name}"


def current(ctx: Any, doc: dict) -> bool:
    """Whether every line has its recording with its words, without speaking anything."""
    take, ledger = Path(ctx.take), Ledger(ctx.take)
    for ln in doc["lines"]:
        p = take / script.file_of(ln)
        side, n = p.with_suffix(".srt"), str(ln["n"])
        if not p.is_file() or sha256_of(p) != (ledger.hand.get(n) or (ledger.rows.get(n) or {}).get("sha256")):
            return False
        if (
            not p.is_file()
            or not side.is_file()
            or side.read_text(encoding="utf-8", errors="replace").strip().split("\n", 2)[-1] != ln["say"]
        ):
            return False
    files = {script.file_of(ln) for ln in doc["lines"]}
    return all(p.name in files for p in take.glob("line-*.mov") if script.IS_LINE.fullmatch(p.name))
