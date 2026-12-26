"""The light read (``rushes storyboard``, #849): what a folder of recordings holds, before anything heavy starts.

Per file: probe and kind, a 24 kHz voice, the words as the full edit hears them, a small light copy in 30 s pieces, faces,
shots and one still per shot. Nothing here is a pipeline stage and nothing here reaches the finished video. Results are
kept per file in ``<take>/_rushes/.look/<file hash>/``, shared by all profiles, so a second read, another profile or one
more clip only does what is new.

Invariants:
- Results arrive in order: every file, then words and pictures as they are ready, then the end. Test: tests/test_storyboard_read.py::test_partial_results_arrive_in_order
- A file that does not open, or breaks half way, never stops the others. Test: tests/test_storyboard_read.py::test_a_damaged_file_does_not_stop_the_rest
- A second read of the same files decodes and recognises nothing. Test: tests/test_storyboard_read.py::test_a_second_read_is_a_cache_hit
- It hears what the full edit hears, which takes the words from here. Test: tests/test_hearing.py::test_the_full_edit_takes_the_storyboards_transcript
- Speech that was not understood is named, never left out silently. Test: tests/test_storyboard_read.py::test_speech_nobody_understood_is_told
- Where the video could not start or end is judged by the final check's own rule. Test: tests/test_storyboard_edges.py::test_the_read_says_where_the_video_cannot_start
- Words nobody is heard saying at a loud moment are judged as the cut judges them. Test: tests/test_one_speech_rule.py::test_the_storyboard_shows_a_doubtful_line_and_the_moment_around_it
- The hint follows the requested language. Test: tests/test_one_speech_rule.py::test_automatic_language_detection_gives_no_hint
- Words are never taken from sound in which nobody speaks and nothing loud can hide a voice. Test: tests/test_storyboard_read.py::test_no_words_without_a_voice
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from ..cache import atomic_write, read_text_shared
from ..contract import RushesError
from ..hearing import LOOK_DIR, RECIPE, VOICE, folder, transcript  # noqa: F401 - RECIPE: part of the names of what is kept
from ..media import (
    AUDIO_EXT,
    VIDEO_EXT,
    audio_streams,
    format_duration,
    fps_of,
    fps_rational,
    picture_end,
    probe,
    video_stream,
)
from ..pipeline import Ctx
from ..source_tags import DROP
from ..util import log, run
from ..voice_activity import SPEECH_MIN_S, near

STILL_EXT = {".jpg", ".jpeg", ".png", ".webp"}
PIECE_S = 30.0  # one light copy file; playback can start before the rest is ready
COPY_SIDE = 960  # longest side of a light copy (never upscaled)
COPY_GOP = 15
COPY_FPS_MAX = 30.0
FACE_FPS = 5.0
FACE_WIDTH = 640
CUT_FPS = 10.0
CUT_WIDTH = 64
FACE_MIN = 0.004  # share of the picture a face must fill to count as someone talking to the camera
DARK = 0.03  # mean brightness under this is a black picture
BLEND_S, BLEND_MIN = 0.7, 0.10  # half of a slow blend between two shots, and how far apart the pictures around it are
RUN_S = 1.2  # a face must come or go for this long before it is another shot (a glance away is not)
UH_MAX_S = 1.5  # a drawn-out "uh" lasts this long at most

Tell = Callable[..., None]


def _nothing(kind: str, **data: Any) -> None:
    """The default listener."""


def material(take: Path) -> list[Path]:
    """The recordings, sounds and pictures directly in ``take``, in name order with numbers by value."""
    from ..footage_log import natural_key  # noqa: PLC0415

    known = VIDEO_EXT | AUDIO_EXT | STILL_EXT
    got = [p for p in take.iterdir() if p.is_file() and p.suffix.lower() in known and not p.name.startswith(".")]
    return sorted(got, key=lambda p: (natural_key(p.stem), p.suffix.lower()))


def _load(path: Path) -> Any:
    try:
        return json.loads(read_text_shared(path))
    except (OSError, ValueError):
        return None


def _store(path: Path, doc: Any) -> Any:
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(path) as tmp:
        tmp.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return doc


# ------------------------------------------------------------------------------------------------------------- files
def length_of(pr: dict, path: Path) -> float:
    """Seconds of a recording. A recorder that was cut off writes no length: then the time of the last packet."""
    try:
        return format_duration(pr, path)
    except RushesError:
        cmd = ["ffprobe", "-v", "error", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(path)]
        last = 0.0
        with subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace"
        ) as p:
            for line in p.stdout or ():
                try:
                    last = max(last, float(line.strip().strip(",")))
                except ValueError:
                    continue
        if last <= 0:
            raise
        return last


def look_at_file(path: Path, take: Path, memo: Path, root: Path) -> dict:
    """Probe one file: ``{name, dir, kind, duration, width, height, fps, sound}``; a file that does not open comes back
    as ``kind = "unreadable"`` with a plain ``problem``."""
    row: dict[str, Any] = {"name": path.name, "path": str(path), "duration": 0.0, "sound": False, "problem": None}
    try:
        own = root / folder(path, take, memo).name
        row["dir"] = str(own)
        if (old := _load(own / "file.json")) is not None:
            return {**old, "name": path.name, "path": str(path), "dir": str(own)}
        pr = probe(path)
        vs = video_stream(pr)
        if path.suffix.lower() in STILL_EXT:
            if vs is None:
                raise ValueError("no picture in it")
            row |= {"kind": "still", "width": int(vs["width"]), "height": int(vs["height"])}
        else:
            row |= {"duration": round(length_of(pr, path), 3), "sound": bool(audio_streams(pr))}
            if vs is None:
                if not row["sound"]:
                    raise ValueError("neither picture nor sound in it")
                row["kind"] = "sound"
            else:
                from ..engines.face import display_size  # noqa: PLC0415

                w, h = display_size(path)
                end = picture_end(pr, path)
                row |= {"kind": "video", "width": w, "height": h, "fps": round(fps_of(vs), 3)}
                row["picture_s"] = round(min(row["duration"], end or row["duration"]), 3)
                row["hdr"] = vs.get("color_transfer") in ("smpte2084", "arib-std-b67")
        return _store(own / "file.json", row)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, RushesError) as e:
        why = "it is empty" if path.is_file() and not path.stat().st_size else "it is damaged or not a media file"
        log(f"storyboard: {path.name} does not open ({type(e).__name__}); the other files go on")
        return {**row, "kind": "unreadable", "problem": f"{path.name} does not open: {why}. It is left out."}


# ------------------------------------------------------------------------------------------------------------- sound
def voice_files(row: dict) -> tuple[Path, Path]:
    """(24 kHz mono for playing, 16 kHz mono for the recogniser)."""
    folder = Path(row["dir"])
    play, hear = folder / "voice24.wav", folder / VOICE
    if not play.is_file() or not hear.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        with atomic_write(play) as a, atomic_write(hear) as b:
            one = ["-map", "0:a:0", "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav"]
            # by the same steps as the full edit (``ingest``, then ``transcribe``): several channels mixed at 48 kHz without
            # rounding, then 16 kHz. Mixed in 16 bits they come out 3 dB quieter, and another level is heard differently.
            mixed = ["-af", "aformat=sample_fmts=flt:sample_rates=48000:channel_layouts=mono"]
            # a broken stream still gives its good part; -xerror would throw that away
            r = subprocess.run(
                ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", row["path"], *one, "-ar", "24000", str(a)]
                + [*one, *mixed, "-ar", "16000", str(b)],
                capture_output=True,
                check=False,
            )
            if a.stat().st_size <= 44 if a.is_file() else True:
                raise OSError(r.stderr.decode(errors="replace")[-300:] or "no sound came out")
    return play, hear


def loud_parts(row: dict, most: float, gap: float = 1.6, get: Callable | None = None) -> list[dict]:
    """Where something much louder than the voice happens between the words of a file, by the rule the cut keeps it by
    (``loud_moments.moments``): ``{kept, rest}``, in seconds (``kept`` empty: lines fill what would play of it). Words nobody was heard saying (``row["unvoiced"]``) are judged
    as the cut judges them (``voice_activity.made_up``): the recogniser's own hint hides no loud moment and is marked in
    ``row["made_up"]``. A doubtful line over a long black picture is under ``on_black``. Other lines play, with the moment
    around them (``row["doubted"]``: where such lines start)."""
    import soundfile as sf  # noqa: PLC0415

    from .. import loud_moments  # noqa: PLC0415
    from ..cut_spans import minus  # noqa: PLC0415
    from ..media import black_runs  # noqa: PLC0415
    from ..stages.cut import sound_spans  # noqa: PLC0415
    from ..stages.transcribe import sentences_from_words  # noqa: PLC0415
    from ..voice_activity import made_up, voice_of  # noqa: PLC0415

    wav = voice_files(row)[1]
    y, rate = sf.read(str(wav), dtype="float32")
    words, silent = row["words"], set(row.get("unvoiced") or [])
    heard = [w for w in words if w["i"] not in silent]
    lines: list = []  # where a line plays that nobody was heard saying
    get = get or {}.get
    lang = str(get("transcribe.language", row.get("language") or "en"))
    sents = sentences_from_words(words, gap, None, lang) if silent else []
    voice = voice_of(wav, words, sents, heard, lang)
    heard = voice.words
    sound = sound_spans(wav, len(y) / rate, sents, get) if voice.nobody else None
    black = lambda a, b: black_runs(row["path"], a, b) if row["kind"] == "video" else []  # noqa: E731
    moments = loud_moments.moments(y, rate, heard, most, black, sound=sound)
    if silent:
        out, doubted = made_up(words, sents, heard, [m.span for m in moments], lang)
        out |= set() if heard else voice.hint  # nothing but the hint: the cut then goes by the sound alone
        doubted = (doubted.keys() | voice.nobody) - out
        row["made_up"] = [i for s in sents if s["id"] in out for i in range(s["w0"], s["w1"] + 1)]
        dark = loud_moments.over_black(sents, doubted, moments, heard) if get("cut.loud_moments", True) else set()
        row["on_black"] = [i for s in sents if s["id"] in dark for i in range(s["w0"], s["w1"] + 1)]
        doubted -= dark
        out |= dark
        row["doubted"] = [round(words[s["w0"]]["t0"], 2) for s in sents if s["id"] in doubted]
        known = {w["i"] for w in heard}
        clear = loud_moments.CLEAR_S
        for s in sents:  # also a sentence of which the noise hides only some words
            for w in words[s["w0"] : s["w1"] + 1] if s["id"] not in out else []:
                if w["i"] not in known:
                    before, after = (words[k] if s["w0"] <= k <= s["w1"] else None for k in (w["i"] - 1, w["i"] + 1))
                    a = before["t1"] if before and w["t0"] - before["t1"] < loud_moments.LEAST_S else w["t0"] - clear
                    b = after["t0"] if after and after["t0"] - w["t1"] < loud_moments.LEAST_S else w["t1"] + clear
                    lines.append((a, max(a, b)))
    two = lambda t: round(t, 2)  # noqa: E731
    parts: list[dict] = []
    for m in moments:
        kept: list[Any] = [m.kept]
        rest: list[Any] = list(m.rest)
        if lines:
            around: Callable[..., Any] = minus  # seconds here
            kept = [(a, b) for a, b in around(kept, sorted(lines)) if b - a >= loud_moments.LEAD_S]
            rest = [(a, b, why) for x, z, why in rest for a, b in around([(x, z)], sorted(lines))]
            rest = [r for r in rest if r[1] - r[0] >= loud_moments.LEAST_S]
        rows = [[two(a), two(b), why] for a, b, why in rest]
        for span in kept[:-1]:
            parts.append({"kept": [two(t) for t in span], "rest": []})
        if kept or rows:
            parts.append({"kept": [two(t) for t in kept[-1]] if kept else [], "rest": rows})
    return parts


def edge_words(row: dict, words: list[dict], prof: Any) -> dict[str, dict[str, str]]:
    """The words of a file the video could not start or end on, by the rule of the final check (``edges.unclean_words``):
    ``{"starts": {"12": why}, "ends": {...}}``, kept beside the words for the page."""
    from .. import edges  # noqa: PLC0415
    from ..voice_activity import voice_envelope  # noqa: PLC0415

    room = edges.room_of(prof.get)
    kept = edges_file(Path(row["dir"]), words, edges_tag(prof))
    if (old := _load(kept)) is not None:
        os.utime(kept)
        return old
    env = voice_envelope(voice_files(row)[1])
    found = edges.unclean_words([dict(w, i=i) for i, w in enumerate(words)], env, row["duration"], room, row.get("fps") or 0.0)
    return _store(kept, {side: {str(k): why for k, why in rows.items()} for side, rows in found.items()})


def edges_tag(prof: Any) -> str:
    """The style's part of the name ``edge_words`` keeps its answer under: another style may ask for more room. The
    storyboard remembers it (``made.edges``), so its page shows the notes of the style it was made with."""
    from .. import edges  # noqa: PLC0415
    from ..util import vhash  # noqa: PLC0415

    return vhash([edges.room_of(prof.get), RECIPE])[:8]


def edges_file(folder: Path, words: list[dict], tag: str) -> Path:
    return folder / f"edges-{words_key(words)}-{tag}.json"


def words_key(words: list[dict]) -> str:
    from ..util import vhash  # noqa: PLC0415

    return vhash([[w["w"], w["t0"], w["t1"]] for w in words])[:12]


def edges_kept(folder: Path, words: list[dict], tag: str | None) -> dict:
    """What ``edge_words`` found for exactly these words and this style (``edges_tag``), or nothing."""
    return (_load(edges_file(folder, words, tag)) if tag else None) or {}


def hear_words(row: dict, ctx: Ctx, threads: int) -> dict:
    """``{words, timing, engine, unclear}`` of one file, from a transcript beside it or as the full edit hears it
    (``stages.transcribe.hear``, which then takes it from here). ``unclear``: speech that nobody understood; ``unvoiced``: the
    places of the words with no voice heard under them."""
    from ..footage_log import sidecar_of  # noqa: PLC0415
    from ..stages import transcribe as T  # noqa: PLC0415

    side = sidecar_of(Path(row["path"])) or row.get("sidecar")
    lang = str(ctx.p("transcribe.language", "en"))
    if side is not None:
        words = T.join_words(sorted(T.read_sidecar(Path(side)), key=lambda w: w["t0"]))
        got = {"words": words, "timing": "sidecar", "engine": "sidecar", "language": lang}
        # kept like heard words are: the page and the approval read a part's words from there, the newest file counts
        return _store(Path(row["dir"]) / "words-sidecar.json", got) if row.get("dir") else got
    engine = "whisper.cpp" if T.asr_engine(ctx, sidecar=False) == "whisper.cpp" else "faster-whisper"
    amode, _ = T.align_mode(ctx, engine)
    kept = Path(row["dir"]) / f"words-{T.hear_key(ctx, engine, amode)}.json"
    if (old := transcript(kept)) is not None and "timing" in old:
        os.utime(kept)
        return old
    _, wav = voice_files(row)
    from ..media import holds_nothing  # noqa: PLC0415
    from ..voice_activity import speech_spans  # noqa: PLC0415

    spans = speech_spans(wav)
    # without the speech detector, sound with nothing on it still never reaches the recogniser (it makes words up)
    # a detector that hears nobody is not to be believed where something loud can hide a voice
    little = spans is not None and sum(b - a for a, b in spans) < SPEECH_MIN_S
    if holds_nothing(wav) or (little and not _loud_enough_to_hide(wav)):
        nothing: dict[str, Any] = {"words": [], "timing": "none", "engine": "none", "language": lang}
        if not spans:  # with a little voice in it, the full edit listens to it itself
            nothing["heard"] = {"gaps": [], "record": {}, "ran": {}}
        return _store(kept, nothing)
    # this computer only: the storyboard must not wait for, or fail on, a busy worker
    heard = T.hear(ctx, wav, engine, amode, local=True)
    for w in heard["words"]:
        w |= {k: round(float(v), 4) for k, v in w.items() if isinstance(v, float)}
    words, timing = heard["words"], "aligned" if amode == "ctc" else "asr"
    language = heard["record"].get("language") or lang
    if words and timing == "asr" and language.startswith("en"):
        words, timing = _aligned(words, wav, threads)  # the page plays by these times, whatever the edit asks for
    if words == heard["words"]:
        del heard["words"]  # they are the same: kept once
    doc = {"words": words, "timing": timing, "engine": engine, "language": language, "unclear": unclear(heard["gaps"], words)}
    if spans is not None:
        there = {id(w) for w in near(words, spans)}
        if silent := [i for i, w in enumerate(words) if id(w) not in there]:
            doc["unvoiced"] = silent
    return _store(kept, {**doc, "heard": heard})


def _loud_enough_to_hide(wav: Path) -> bool:
    import soundfile as sf  # noqa: PLC0415

    from ..loud_moments import hides_a_voice  # noqa: PLC0415

    y, rate = sf.read(str(wav), dtype="float32")
    return bool(hides_a_voice(y, rate, []))


def unclear(gaps: list[dict], words: list[dict]) -> list[list[float]]:
    """The stretches to show as speech that was not understood: ``[from, to]``. A short one next to an "uh" is that "uh"
    drawn out, which the aligner times by its first sound."""
    from ..trims import is_filler  # noqa: PLC0415

    def drawn(g: dict) -> bool:
        near = [w for w in words if w["t1"] > g["t0"] - 0.1 and w["t0"] < g["t1"] + 0.1]
        return g["speech_s"] < UH_MAX_S and any(is_filler(w["w"]) for w in near)

    return [[round(g["t0"], 3), round(g["t1"], 3)] for g in gaps if not drawn(g)]


def _aligned(words: list[dict], wav16: Path, threads: int) -> tuple[list[dict], str]:
    from .. import align  # noqa: PLC0415

    if align.readiness() is not None:
        return words, "asr"
    import soundfile as sf  # noqa: PLC0415

    from ..models import model_path  # noqa: PLC0415

    x, rate = sf.read(str(wav16), dtype="float32")
    out, _ = align.align_words(x, words, align.onnx_emitter(model_path(align.MODEL_ID), threads=threads), rate)
    return out, "aligned"


# ----------------------------------------------------------------------------------------------------------- pictures
def pieces_of(row: dict) -> list[tuple[int, float, float]]:
    """(number, from, to) of the light copy files of one recording."""
    end = float(row.get("picture_s") or 0.0)
    n = max(1, int(np.ceil((end - 0.5) / PIECE_S)))  # no file for a last half second
    return [(k, k * PIECE_S, end if k == n - 1 else (k + 1) * PIECE_S) for k in range(n)]


def copy_fps(fps: float) -> float:
    """The light copy's constant rate: the recording's own, halved until it is at most 30."""
    while fps > COPY_FPS_MAX + 0.5:
        fps /= 2
    return max(1.0, fps)


def copy_args(row: dict, start: float, end: float, dst: Path, threads: int) -> list[str]:
    side = max(row["width"], row["height"])
    k = min(1.0, COPY_SIDE / side)
    w, h = (max(2, round(x * k / 2) * 2) for x in (row["width"], row["height"]))
    rate = fps_rational(copy_fps(row["fps"]))
    vf = f"fps={rate.numerator}/{rate.denominator},scale={w}:{h}:flags=fast_bilinear"
    if row.get("hdr"):  # shown simply; the finished video has its own conversion
        vf += ",zscale=t=linear:npl=100,format=gbrpf32le,tonemap=hable:desat=0,zscale=p=bt709:t=bt709:m=bt709:r=tv"
    return [
        *("ffmpeg", "-v", "error", "-nostdin", "-y", "-threads", str(threads)),
        *("-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", row["path"], "-map", "0:v:0", "-an", "-sn", "-dn"),
        *("-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-threads", str(threads)),
        *("-g", str(COPY_GOP), "-keyint_min", str(COPY_GOP), "-sc_threshold", "0", *DROP),
        *("-movflags", "+faststart", "-f", "mp4", str(dst)),
    ]


def in_the_background(cmd: list[str], hurry: bool = False) -> subprocess.CompletedProcess:
    """Run ``cmd`` after everything else that wants the processor: the picture being watched must not stutter for a copy.
    ``hurry``: nothing is there to watch yet, so it goes first."""
    if hurry:
        return subprocess.run(cmd, capture_output=True, check=False)
    if os.name == "nt":
        low = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
        return subprocess.run(cmd, capture_output=True, check=False, creationflags=low)
    return subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), *cmd], capture_output=True, check=False)


class Stopped(OSError):
    """ffmpeg was told to end. It closes a short file then; the recording is not damaged."""


def was_stopped(code: int) -> bool:
    return code in (255, -signal.SIGTERM, -signal.SIGINT, 128 + signal.SIGTERM, 128 + signal.SIGINT)


def light_copy(row: dict, piece: tuple[int, float, float], threads: int, hurry: bool = False) -> dict:
    """One light copy file: ``{file, from, to, bad}``. ``bad``: the seconds of it that could not be decoded."""
    k, a, b = piece
    dst = Path(row["dir"]) / "light" / f"{k:03d}.mp4"
    note = dst.with_suffix(".json")
    # "ended": how ffmpeg ended. A copy cut short that does not say it is from before, and may only have been stopped.
    if dst.is_file() and (old := _load(note)) is not None and (not old["bad"] or "ended" in old):
        return {**old, "file": str(dst)}
    for stale in dst.parent.glob(f"{dst.stem}-*.json"):  # what was seen in the older copy
        stale.unlink(missing_ok=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    got = 0.0
    with atomic_write(dst) as tmp:
        r = in_the_background(copy_args(row, a, b, tmp, threads), hurry)
        if was_stopped(r.returncode):
            raise Stopped(f"the copy from {a:.0f} s on was stopped")
        if r.returncode < 0:
            raise OSError(f"the copy from {a:.0f} s on ended by signal {-r.returncode}")
        if tmp.is_file() and tmp.stat().st_size:
            try:
                got = format_duration(probe(tmp), tmp)
            except (RushesError, ValueError, subprocess.CalledProcessError):
                got = 0.0
        if got <= 0.0:
            raise OSError(f"no picture from {a:.0f} s on: {r.stderr.decode(errors='replace')[-200:]}")
    bad = [[round(a + got, 2), round(b, 2)]] if b - a - got > 0.5 else []
    doc = {"from": a, "to": round(a + got, 3) if bad else b, "bad": bad}
    if bad:
        doc["ended"] = r.returncode
    _store(note, doc)
    return {**doc, "file": str(dst)}


def look_at_piece(row: dict, copy: dict, ctx: Ctx, face: Any, threads: int) -> dict:
    """Faces (5 a second) and the change from picture to picture (10 a second) of one light copy file."""
    from ..compute import share  # noqa: PLC0415
    from ..engines.face import FaceReq, decode  # noqa: PLC0415
    from ..stages.analyze import frame_diffs  # noqa: PLC0415

    note = Path(copy["file"]).with_name(Path(copy["file"]).stem + f"-{'faces' if face else 'nofaces'}.json")
    if (old := _load(note)) is not None:
        return old
    frames = list(decode(Path(copy["file"]), CUT_FPS, CUT_WIDTH, "gray"))
    faces = None
    if face is not None:
        with share(threads):
            res = face.run(FaceReq(Path(copy["file"]), FACE_FPS, FACE_WIDTH), ctx)
        faces = []
        for line in Path(res.path).read_text(encoding="utf-8").splitlines():
            boxes = [b for b in json.loads(line)["boxes"] if b[2] * b[3] >= FACE_MIN]
            faces.append([len(boxes), round(boxes[0][2] * boxes[0][3], 4) if boxes else 0.0])
    doc = {
        "from": copy["from"],
        "diffs": [round(float(v), 4) for v in frame_diffs(frames)],
        "luma": [round(float(f.mean()) / 255, 3) for f in frames],
        "detail": [round(float(f.std()) / 255, 3) for f in frames],
        "first": frames[0].tolist() if frames else [],
        "last": frames[-1].tolist() if frames else [],
        "grid": [_grid(f) for f in frames],
        "faces": faces,
    }
    return _store(note, doc)


def _grid(frame: np.ndarray) -> list[int]:
    """A picture as 40 grey fields: enough to tell two views apart, small enough to keep for every sample."""
    rows = [r.mean(axis=0) for r in np.array_split(np.asarray(frame, float), 5, axis=0)]
    return [int(c.mean()) for r in rows for c in np.array_split(r, 8)]


def blends_of(grids: np.ndarray) -> list[int]:
    """Samples in the middle of a slow blend: another picture before than after, and both stand still by comparison. A
    hard cut is one large step; a blend is many small ones that no single step gives away."""
    n = round(BLEND_S * CUT_FPS)
    if len(grids) < 4 * n:
        return []
    g = grids.astype(float) / 255
    apart = lambda i, j: float(np.abs(g[i] - g[j]).mean())  # noqa: E731
    step = [apart(i - n, i + n) if n <= i < len(g) - n else 0.0 for i in range(len(g))]
    out: list[int] = []
    for i in range(2 * n, len(g) - 2 * n):
        near = step[i - n : i + n + 1]
        if step[i] < BLEND_MIN or step[i] < max(near) or (out and i - out[-1] < n):
            continue
        if max(apart(i - 2 * n, i - n), apart(i + n, i + 2 * n)) <= 0.35 * step[i]:
            out.append(i)
    return out


def _runs(on: np.ndarray, least: int) -> list[tuple[int, int, bool]]:
    """Runs of equal values, those shorter than ``least`` samples swallowed by the run before (or after) them."""
    out: list[list] = []
    for i, v in enumerate(on.tolist()):
        if out and out[-1][2] == v:
            out[-1][1] = i + 1
        else:
            out.append([i, i + 1, v])
    while len(out) > 1:
        k = min(range(len(out)), key=lambda n: out[n][1] - out[n][0])
        if out[k][1] - out[k][0] >= least:
            break
        if k == 0:
            out[1][0] = out[0][0]
        else:
            out[k - 1][1] = out[k][1]
        del out[k]
        for j in range(len(out) - 1, 0, -1):
            if out[j][2] == out[j - 1][2]:
                out[j - 1][1] = out[j][1]
                del out[j]
    return [(a, b, v) for a, b, v in out]


def shots_of(row: dict, looks: list[dict]) -> list[dict]:
    """Shots of one recording: at hard cuts, and where a face comes or goes (a walking camera turns, it does not cut)."""
    from ..stages.analyze import cut_samples  # noqa: PLC0415

    if not looks:
        return []
    diffs, luma, detail, faces, known = [], [], [], [], True
    grids: list[list[int]] = []
    last = None
    for k in looks:
        d = list(k["diffs"])
        if d and last is not None and k["first"] and np.shape(last) == np.shape(k["first"]):
            d[0] = float(np.abs(np.array(k["first"], float) - np.array(last, float)).mean()) / 255
        last = k["last"]
        diffs += d
        luma += k["luma"]
        detail += k["detail"]
        grids += k.get("grid") or []
        known = known and k["faces"] is not None
        faces += k["faces"] or []
    if not diffs:
        return []
    end = float(row["picture_s"])
    edges = {round(i / CUT_FPS, 2) for i in cut_samples(np.array(diffs))}
    if len(grids) == len(diffs):
        blends = [round(i / CUT_FPS, 2) for i in blends_of(np.array(grids))]
        edges |= {t for t in blends if all(abs(t - e) > BLEND_S for e in edges)}
    black = _runs(np.array(luma) < DARK, round(0.3 * CUT_FPS))  # a fade through black is a new shot as well
    edges |= {t for a, _, _ in black[1:] if all(abs((t := round(a / CUT_FPS, 2)) - e) > 0.3 for e in edges)}
    if known and faces:
        runs = _runs(np.array([f[0] > 0 for f in faces]), round(RUN_S * FACE_FPS))
        turns = [round(a / FACE_FPS, 2) for a, _, _ in runs[1:]]
        edges |= {t for t in turns if all(abs(t - e) > 0.6 for e in edges)}
    marks = [0.0, *sorted(e for e in edges if 0.3 < e < end - 0.3), end]
    marks = [m for i, m in enumerate(marks) if i == 0 or m - marks[i - 1] >= 0.3 or m == end]
    out = []
    for a, b in zip(marks, marks[1:]):
        i, j = int(a * CUT_FPS), max(int(a * CUT_FPS) + 1, int(b * CUT_FPS))
        fs = faces[int(a * FACE_FPS) : max(int(a * FACE_FPS) + 1, int(b * FACE_FPS))] if known else []
        lum, det = float(np.mean(luma[i:j] or [0])), float(np.mean(detail[i:j] or [0]))
        seen = [f for f in fs if f[0]]
        calm = np.array(diffs[i + 1 : j - 1] or [0.0])
        out.append(
            {
                "t0": round(a, 2),
                "t1": round(b, 2),
                "face": round(len(seen) / len(fs), 2) if fs else None,
                "people": int(np.median([f[0] for f in seen])) if seen else 0,
                "size": round(float(np.median([f[1] for f in seen])), 3) if seen else 0.0,
                "motion": round(float(calm.mean()), 4),
                "empty": det < 0.03 or lum < DARK,
                "still_t": round(_calmest(diffs, i, j) / CUT_FPS, 2),
            }
        )
    return out


def _calmest(diffs: list[float], i: int, j: int) -> float:
    """The sample in the middle of the shot with the least movement around it: a still that is not a blur."""
    a, b = i + (j - i) // 5, max(i + (j - i) // 5 + 1, j - (j - i) // 5)
    return min(range(a, b), key=lambda k: (sum(diffs[max(0, k - 1) : k + 2]), abs(k - (i + j) / 2)))


def still_of(row: dict, copies: list[dict], shot: dict) -> str | None:
    """A JPEG of one shot, taken from the light copy."""
    dst = Path(row["dir"]) / "stills" / f"{round(shot['still_t'] * 1000):09d}.jpg"
    if dst.is_file():
        return str(dst)
    copy = next((c for c in copies if c["from"] <= shot["still_t"] < c["to"]), None)
    if copy is None:
        return None
    dst.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(dst) as tmp:
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{shot['still_t'] - copy['from']:.3f}", "-i", copy["file"]]
        run([*cmd, "-frames:v", "1", "-vf", "scale=640:640:force_original_aspect_ratio=decrease", "-f", "mjpeg", tmp])
    return str(dst)


# ------------------------------------------------------------------------------------------------------------- roles
def give_roles(rows: list[dict]) -> None:
    """``role`` per file: talk, footage, still, sound, screen, unreadable. Files that recorded the same moment become one
    talk and its second view (``same_as``, ``offset``); the person can change all of it."""
    for r in rows:
        made_up = set(r.get("made_up") or [])
        words = [w for w in r["words"] if w["i"] not in made_up] if made_up else r["words"]
        if r["kind"] == "unreadable":
            r["role"] = "unreadable"
        elif r["kind"] == "still":
            r["role"] = "still"
        elif r.get("loud") and (r.get("doubted") or r.get("on_black")) and len(r["unvoiced"]) == len(r["words"]):
            r["role"] = "talk"
        elif r["kind"] == "sound":
            r["role"] = "talk" if len(words) >= 8 else "sound"
        else:
            spoken = sum(w["t1"] - w["t0"] for w in words)
            r["role"] = "talk" if len(words) >= 8 and spoken >= 0.08 * r["duration"] else "footage"
    talk = [r for r in rows if r["role"] == "talk"]
    for i, a in enumerate(talk):
        for b in talk[i + 1 :]:
            if a.get("same_as") or b.get("same_as") or (off := _same_moment(a, b)) is None:
                continue
            face = {id(r): max((s["face"] or 0.0 for s in r["shots"]), default=0.0) for r in (a, b)}
            main, other = (a, b) if face[id(a)] >= face[id(b)] else (b, a)
            other |= {"role": "screen", "same_as": main["name"], "offset": round(off if other is b else -off, 3)}


def _same_moment(a: dict, b: dict) -> float | None:
    """Where ``b`` starts on ``a``'s clock when both heard the same words, else None."""
    from difflib import SequenceMatcher  # noqa: PLC0415

    from ..broll import norm  # noqa: PLC0415

    wa, wb = [norm(w["w"]) for w in a["words"]], [norm(w["w"]) for w in b["words"]]
    pairs = [
        a["words"][m.a + k]["t0"] - b["words"][m.b + k]["t0"]
        for m in SequenceMatcher(None, wa, wb, autojunk=False).get_matching_blocks()
        for k in range(m.size)
        if m.size >= 4
    ]
    if len(pairs) < 0.6 * min(len(wa), len(wb)):
        return None
    mid = float(np.median(pairs))
    return mid if np.mean(np.abs(np.array(pairs) - mid) < 0.5) > 0.7 else None


# --------------------------------------------------------------------------------------------------------- the read
class Reader:
    """One light read. ``rows`` fills up as parts arrive; ``tell(kind, **data)`` hears of each in this order:
    ``file`` (one per file, name order), then ``words``, ``copy`` and ``pictures`` as they are ready, ``problem`` at any
    time, ``read`` last."""

    def __init__(self, ctx: Ctx, tell: Tell = _nothing, threads: int = 0):
        from ..compute import thread_count  # noqa: PLC0415

        self.ctx, self.take = ctx.for_stage("storyboard"), Path(ctx.take)
        self._tell, self._lock = tell, threading.RLock()
        self.threads = threads or thread_count(ctx.p("hardware.threads", 0), reserve=ctx.p("hardware.reserve_cores", 1))
        self.root = self.take / "_rushes" / LOOK_DIR
        self.rows: list[dict] = []
        self.seconds: dict[str, float] = {}
        self.started = time.monotonic()

    def tell(self, kind: str, **data: Any) -> None:
        with self._lock:  # one at a time, so a listener needs no lock of its own
            self._tell(kind, at=round(time.monotonic() - self.started, 2), **data)

    def files(self) -> list[dict]:
        found = material(self.take)
        if not found:
            raise RushesError("bad_input", f"no recordings in {self.take}", fix="put your video, sound or picture files there")
        memo = self.take / "_rushes" / "hashes.json"
        memo.parent.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(min(4, self.threads)) as pool:
            rows = list(pool.map(lambda p: look_at_file(p, self.take, memo, self.root), found))
        from ..stages.transcribe import _sidecar  # noqa: PLC0415

        recorded = [r for r in rows if r["kind"] in ("video", "sound")]
        if len(recorded) == 1 and (side := _sidecar(self.take)) is not None:
            recorded[0]["sidecar"] = str(side)  # the take's own transcript, as the full run reads it
        for r in rows:
            r |= {"words": [], "timing": "none", "shots": [], "copies": [], "bad": []}
            self.tell("file", file=r["name"], kind_of=r["kind"], duration=r["duration"])
            if r["problem"]:
                self.tell("problem", file=r["name"], message=r["problem"])
        self.rows = rows
        if not any(r["kind"] in ("video", "sound", "still") for r in rows):
            raise RushesError(
                "bad_input", "none of the files opens: " + " ".join(r["problem"] for r in rows), fix="copy or export them again"
            )
        self.seconds["files"] = round(time.monotonic() - self.started, 2)
        return rows

    def words(self) -> None:
        from ..compute import share  # noqa: PLC0415

        for r in self.rows:
            if not r["sound"] or r["kind"] not in ("video", "sound"):
                continue
            try:
                n = self.share_of("words")
                with share(n):
                    got = hear_words(r, self.ctx, n)
                r |= {
                    "words": [dict(w, i=i) for i, w in enumerate(got["words"])],
                    "timing": got["timing"],
                    "language": got.get("language"),
                }
                r["unclear"], r["unvoiced"] = got.get("unclear") or [], got.get("unvoiced") or []
                if r["unclear"]:
                    from .board import not_understood  # noqa: PLC0415

                    self.tell("problem", file=r["name"], message=not_understood(r))
                keeps = bool(self.ctx.p("cut.loud_moments", True))
                if keeps or r["unvoiced"]:  # its words are judged also where the moments themselves are not kept
                    most, gap = float(self.ctx.p("cut.loud_max_s", 8.0)), float(self.ctx.p("transcribe.sentence_gap", 1.6))
                    r["loud"] = loud_parts(r, most, gap, self.ctx.p)
                    r["loud"] = r["loud"] if keeps else []
                    if r.get("doubted"):
                        from .board import nobody_heard  # noqa: PLC0415

                        self.tell("problem", file=r["name"], message=nobody_heard(r))
                if got["words"]:
                    r["edges"] = edge_words(r, got["words"], self.ctx.profile)
                if got["timing"] == "asr" and got["words"]:
                    msg = f"Word times in {r['name']} are rough: the word aligner is not installed (rushes models fetch-core)."
                    self.tell("problem", file=r["name"], message=msg)
            except (OSError, RushesError, ValueError, LookupError, RuntimeError, subprocess.CalledProcessError) as e:
                failed = (
                    "the speech recognition tool failed" if isinstance(e, subprocess.CalledProcessError) else type(e).__name__
                )
                r["problem"] = f"The words of {r['name']} could not be read: {getattr(e, 'message', None) or failed}."
                log(f"storyboard: {r['problem']} ({e})")
                self.tell("problem", file=r["name"], message=r["problem"])
            self.tell("words", file=r["name"], words=len(r["words"]), timing=r["timing"])
        self.seconds["words"] = round(time.monotonic() - self.started, 2)

    def share_of(self, what: str) -> int:
        """Words and pictures side by side halve the threads, the odd one is for the words, which take longer; whoever is
        alone gets them all."""
        other = "pictures" if what == "words" else "words"
        alone = other in self.seconds or (what == "words" and not any(r["kind"] == "video" for r in self.rows))
        half = self.threads // 2
        return self.threads if alone or self.threads == 1 else self.threads - half if what == "words" else half

    def pictures(self) -> None:
        from ..stages.analyze import _select_face  # noqa: PLC0415

        rows = [r for r in self.rows if r["kind"] == "video"]
        try:
            face, why = _select_face(self.ctx)
        except RushesError as e:
            face, why = None, e.message
        if face is None and rows:
            self.tell("problem", file=None, message=f"Faces are not looked for: {why}")
        looks: dict[str, list[dict]] = {r["name"]: [] for r in rows}
        todo = [(k, r, p) for r in rows for k, p in enumerate(pieces_of(r))]
        for k, r, p in sorted(todo, key=lambda x: x[0] > 0):  # the start of every file first
            n = self.share_of("pictures")
            try:
                copy = light_copy(r, p, n)
                r["copies"].append(copy)
                r["bad"] += copy["bad"]
                self.tell("copy", file=r["name"], start=copy["from"], end=copy["to"], path=copy["file"])
                looks[r["name"]].append(look_at_piece(r, copy, self.ctx, face, n))
            except Stopped as e:
                raise KeyboardInterrupt from e  # the run is being stopped with it
            except (OSError, RushesError, ValueError, subprocess.CalledProcessError) as e:
                r["bad"].append([round(p[1], 2), round(p[2], 2)])
                log(f"storyboard: {r['name']} from {p[1]:.0f} s: {e}")
            if k == len(pieces_of(r)) - 1:
                self._shots(r, looks.pop(r["name"]))
        for r in self.rows:
            if r["kind"] == "still":
                r["shots"] = [{"t0": 0.0, "t1": 0.0, "face": None, "people": 0, "size": 0.0, "motion": 0.0, "empty": False,
                               "still_t": 0.0, "still": r["path"]}]  # fmt: skip
        self.seconds["pictures"] = round(time.monotonic() - self.started, 2)

    def _shots(self, r: dict, looks: list[dict]) -> None:
        r["copies"].sort(key=lambda c: c["from"])
        if r["bad"]:
            holes: list[list[float]] = []
            for a, b in sorted(map(list, r["bad"])):
                if holes and a <= holes[-1][1] + 0.5:
                    holes[-1][1] = max(b, holes[-1][1])
                else:
                    holes.append([a, b])
            r["bad"] = holes
            lost = " and ".join(f"{a:.0f} to {b:.0f} s" for a, b in r["bad"])
            r["problem"] = f"{r['name']} is damaged from {lost}. The rest of it is used."
            self.tell("problem", file=r["name"], message=r["problem"])
        looks.sort(key=lambda k: k["from"])
        good = min([b[0] for b in r["bad"]], default=r["picture_s"])  # sample numbers are only right up to a hole
        r["shots"] = shots_of({**r, "picture_s": good}, [k for k in looks if k["from"] < good])
        for s in r["shots"]:
            s["still"] = still_of(r, r["copies"], s)
        self.tell("pictures", file=r["name"], shots=len(r["shots"]))

    def read(self, on_words: Callable[[], None] | None = None) -> dict:
        """The whole read. ``on_words`` runs when all words are known (pictures may still be coming)."""
        self.files()
        with ThreadPoolExecutor(1) as pool:
            pics = pool.submit(self.pictures)
            self.words()
            if on_words is not None and not pics.done():
                on_words()
            pics.result()
        give_roles(self.rows)
        self.seconds["read"] = round(time.monotonic() - self.started, 2)
        self.tell("read", files=len(self.rows), seconds=dict(self.seconds))
        return {"files": self.rows, "seconds": self.seconds}
