"""The light read (``rushes storyboard``, #849): what a folder of recordings holds, before anything heavy starts.

Per file: probe and kind, a 24 kHz voice, the words as the full edit hears them, a small light copy in 30 s pieces, faces,
shots and one still per shot. Nothing here is a pipeline stage and nothing here reaches the finished video. Results are
kept per recording and voice in ``<take>/_rushes/.look/``, shared by all profiles, so a second read, another profile or
one more clip only does what is new.

Invariants:
- Results arrive in order: every file, then words and pictures as they are ready, then the end. Test: tests/test_storyboard_read.py::test_partial_results_arrive_in_order
- A saved recording list sets membership and order. Test: tests/test_sources.py::test_join_preserves_the_selected_order
- Playback and recognition use the same saved track, even after a change. Test: tests/test_storyboard_voice.py::test_saved_voice_replaces_cached_playback_and_words
- A selected main clip remains part of the talk when another has the same words. Test: tests/test_sources.py::test_selected_roles_win_over_globs_and_repeated_words
- A file that does not open, or breaks half way, never stops the others. Test: tests/test_storyboard_read.py::test_a_damaged_file_does_not_stop_the_rest
- A second read of the same files decodes and recognises nothing. Test: tests/test_storyboard_read.py::test_a_second_read_is_a_cache_hit
- It hears what the full edit hears, which takes the words from here. Test: tests/test_hearing.py::test_the_full_edit_takes_the_storyboards_transcript
- In a single recording even a short line counts as talking, as in the full edit. Test: tests/test_made_up_words.py::test_a_short_countdown_keeps_the_same_launch_with_a_storyboard
- Among confirmed English recordings a shout does not make a clip the talk. Test: tests/test_storyboard_read.py::test_a_shout_in_one_of_several_clips_leaves_them_all_footage
- Short speech counts in other languages even when a whole sentence has one timestamp. Test: tests/test_keep_speech.py::test_mixed_board
- Speech that was not understood is named, never left out silently. Test: tests/test_storyboard_read.py::test_speech_nobody_understood_is_told
- Where the video could not start or end is judged by the final check's own rule. Test: tests/test_storyboard_edges.py::test_the_read_says_where_the_video_cannot_start
- Without its speech model the read ends and says so; it never goes on without the words. Test: tests/test_speech_model.py::test_a_storyboard_is_not_made_without_its_words
- A wordless loud part stays between transcript words. Test: tests/test_made_up_words.py::test_approved_loud_parts_never_restore_a_word
- Only a recording with sound gets the shared transcript. Test: tests/test_storyboard_read.py::test_only_the_recording_with_sound_gets_the_transcript
- Words are never taken from sound in which nobody speaks. Test: tests/test_storyboard_read.py::test_no_words_without_a_voice
"""

from __future__ import annotations

import json
import math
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

from .. import sdr, sources
from ..cache import atomic_write, read_text_shared, remove_links_out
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
    real_duration,
    video_stream,
    voice_filter,
)
from ..pipeline import Ctx
from ..source_tags import DROP
from ..util import log, run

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
    """The selected files in order, or everything in the folder in natural name order."""
    return list(recordings(take))


def recordings(take: Path) -> dict[Path, dict]:
    """The files and their saved choices in one read. Discovered files have no overrides."""
    if saved := sources.read(take):
        return dict(zip(saved.files(), saved.rows, strict=True))
    return {p: {} for p in _discovered(take)}


def _discovered(take: Path) -> list[Path]:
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
    """Seconds of a recording, as `media.real_duration` finds them: also where a recorder was cut off."""
    return real_duration(pr, path)[0]


def check_voice(row: dict, source: dict) -> None:
    """Older entries only say whether track zero exists. Only that track can use those entries."""
    sources.check_track(source, row.get("audio_streams", int(row["sound"])))


def look_at_file(path: Path, take: Path, memo: Path, root: Path, audio_track: int | None = None) -> dict:
    """Probe one file: a file that does not open comes back as ``kind = "unreadable"`` with a plain ``problem``."""
    row: dict[str, Any] = {"name": path.name, "path": str(path), "duration": 0.0, "sound": False, "problem": None}
    try:
        own = root / folder(path, take, memo, audio_track).name
        row["dir"] = str(own)
        if (old := _load(own / "file.json")) is not None:
            return {**old, "name": path.name, "path": str(path), "dir": str(own)}
        if audio_track:
            row["audio_track"] = audio_track
        pr = probe(path)
        vs = video_stream(pr)
        if path.suffix.lower() in STILL_EXT:
            if vs is None:
                raise ValueError("no picture in it")
            row |= {"kind": "still", "width": int(vs["width"]), "height": int(vs["height"])}
        else:
            streams = audio_streams(pr)
            row |= {"duration": round(length_of(pr, path), 3), "sound": bool(streams), "audio_streams": len(streams)}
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
                row["hdr"] = bool(sdr.curve(vs))
        return _store(own / "file.json", row)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, RushesError) as e:
        why = "it is empty" if path.is_file() and not path.stat().st_size else "it is damaged or not a media file"
        if isinstance(e, RushesError):
            why = e.message.removeprefix(f"{path.name}: ")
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
            graph = f"[0:a:{row.get('audio_track', 0)}]{voice_filter()},asplit[play][hear]"
            one = ["-c:a", "pcm_s16le", "-f", "wav"]
            cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", row["path"], "-filter_complex", graph]
            cmd += ["-map", "[play]", *one, "-ar", "24000", str(a), "-map", "[hear]", *one, "-ar", "16000", str(b)]
            r = subprocess.run(cmd, capture_output=True, check=False)
            if a.stat().st_size <= 44 if a.is_file() else True:
                raise OSError(r.stderr.decode(errors="replace")[-300:] or "no sound came out")
    return play, hear


def loud_parts(row: dict, most: float) -> list[dict]:
    """Where something much louder than the voice happens between the words of a file, by the rule the cut keeps it by
    (``loud_moments.moments``): ``{kept, rest}``, in seconds."""
    import soundfile as sf  # noqa: PLC0415

    from .. import loud_moments  # noqa: PLC0415
    from ..media import black_runs  # noqa: PLC0415
    from ..voice_activity import speech_spans, voiced  # noqa: PLC0415

    wav = voice_files(row)[1]
    y, rate = sf.read(str(wav), dtype="float32")
    black = lambda a, b: black_runs(row["path"], a, b) if row["kind"] == "video" else []  # noqa: E731
    words = loud_moments.measured_by(y, rate, row["words"], voiced(row["words"], speech_spans(wav)) or row["words"])
    found = loud_moments.moments(y, rate, words, most, black, fps=row.get("fps", 0))

    def inward(a: float, b: float) -> list[float]:
        # The storyboard stores hundredths. Approval rounds back out to whole frames.
        return [math.ceil(a * 100 - 1e-6) / 100, math.floor(b * 100 + 1e-6) / 100]

    return [{"kept": inward(*m.kept), "rest": [[*inward(a, b), why] for a, b, why in m.rest]} for m in found]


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
    (``stages.transcribe.hear``, which then takes it from here). ``unclear``: speech that nobody understood."""
    from .. import languages
    from ..footage_log import sidecar_of  # noqa: PLC0415
    from ..stages import transcribe as T  # noqa: PLC0415

    ctx = languages.for_file(ctx, Path(row["path"]).name)
    side = sidecar_of(Path(row["path"])) or row.get("sidecar")
    lang = str(ctx.p("transcribe.language", "en"))
    if side is not None:
        speech = languages.sidecar(Path(side), lang)
        words = T.sidecar_words(Path(side), speech["confirmed"])
        got = {"words": words, "timing": "sidecar", "engine": "sidecar", "language": speech["confirmed"], "speech": speech}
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

    if holds_nothing(wav):
        speech = {**languages.decision(lang), "silent": True}
        nothing = {"words": [], "timing": "none", "engine": "none", "language": speech["confirmed"], "speech": speech}
        return _store(kept, {**nothing, "heard": {"gaps": [], "record": {}, "ran": {}}})
    # this computer only: the storyboard must not wait for, or fail on, a busy worker
    heard = T.hear(ctx, wav, engine, amode, local=True)
    for w in heard["words"]:
        w |= {k: round(float(v), 4) for k, v in w.items() if isinstance(v, float)}
    words, timing = heard["words"], "aligned" if heard["record"].get("amode", amode) == "ctc" else "asr"
    speech = heard["record"]
    language = speech.get("confirmed", speech.get("language") or lang)
    if words and timing == "asr" and language.startswith("en"):
        words, timing = _aligned(words, wav, threads)  # the page plays by these times, whatever the edit asks for
    if words == heard["words"]:
        del heard["words"]  # they are the same: kept once
    doc = {"words": words, "timing": timing, "engine": engine, "language": language, "unclear": unclear(heard["gaps"], words)}
    return _store(kept, {**doc, "heard": heard, "speech": speech})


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
    vf += sdr.then(row["path"])  # the colours of the finished video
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
    from .. import languages  # noqa: PLC0415

    alone = sum(r["kind"] in ("video", "sound") for r in rows) == 1
    preserve = any(r.get("words") and languages.base(r.get("language")) != "en" for r in rows)
    voice_role = "audio" if any(r.get("source_role") == "audio" for r in rows) else "main"
    for r in rows:
        if r["kind"] == "unreadable":
            r["role"] = "unreadable"
        elif r["kind"] == "still":
            r["role"] = "still"
        else:
            if "source_role" in r:
                speaks = r["source_role"] == voice_role and bool(r["words"])
            else:
                speaks = _talks(r, alone or preserve)
            r["role"] = "talk" if speaks else "sound" if r["kind"] == "sound" else "footage"
    if preserve or any("source_role" in r for r in rows):
        return  # Matching words alone cannot demote another take to a second camera.
    talk = [r for r in rows if r["role"] == "talk"]
    for i, a in enumerate(talk):
        for b in talk[i + 1 :]:
            if a.get("same_as") or b.get("same_as") or (off := _same_moment(a, b)) is None:
                continue
            face = {id(r): max((s["face"] or 0.0 for s in r["shots"]), default=0.0) for r in (a, b)}
            main, other = (a, b) if face[id(a)] >= face[id(b)] else (b, a)
            other |= {"role": "screen", "same_as": main["name"], "offset": round(off if other is b else -off, 3)}


def _talks(r: dict, alone: bool) -> bool:
    """Whether a recording is somebody talking. Beside others a word or two is part of the footage: the talk decides what
    the whole storyboard is made of."""
    if alone or not r["words"]:
        return bool(r["words"])
    spoken = sum(w["t1"] - w["t0"] for w in r["words"])
    return len(r["words"]) >= 8 and (r["kind"] == "sound" or spoken >= 0.08 * r["duration"])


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
        self.over = False  # nobody needs the rest of the pictures any more

    def tell(self, kind: str, **data: Any) -> None:
        with self._lock:  # one at a time, so a listener needs no lock of its own
            self._tell(kind, at=round(time.monotonic() - self.started, 2), **data)

    def files(self) -> list[dict]:
        selected = recordings(self.take)
        found = list(selected)
        if not found:
            raise RushesError("bad_input", f"no recordings in {self.take}", fix="put your video, sound or picture files there")
        memo = self.take / "_rushes" / "hashes.json"
        remove_links_out(memo.parent)
        memo.parent.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(min(4, self.threads)) as pool:
            rows = list(pool.map(lambda p: look_at_file(p, self.take, memo, self.root, selected[p].get("audio_track")), found))
        from ..speech_model import transcripts  # noqa: PLC0415

        sound = {p for p, r in zip(found, rows) if r["sound"] and r["kind"] in ("video", "sound")}
        sides = transcripts(self.take, found, sound)
        for path, r in zip(found, rows):
            if source := selected[path]:
                if r["kind"] != "unreadable":
                    check_voice(r, source)
                r.update(source_role=source["role"], audio_track=source["audio_track"])
            if side := sides.get(path):
                r["sidecar"] = str(side)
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
        from ..speech_model import NoSpeechModel  # noqa: PLC0415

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
                    "speech": got.get("speech"),
                }
                r["unclear"] = got.get("unclear") or []
                if r["unclear"]:
                    from .board import not_understood  # noqa: PLC0415

                    self.tell("problem", file=r["name"], message=not_understood(r))
                if self.ctx.p("cut.loud_moments", True):
                    r["loud"] = loud_parts(r, float(self.ctx.p("cut.loud_max_s", 8.0)))
                if got["words"]:
                    r["edges"] = edge_words(r, got["words"], self.ctx.profile)
                if got["timing"] == "asr" and got["words"] and (r["language"] or "").startswith("en"):
                    msg = f"Word times in {r['name']} are rough: the word aligner is not installed (rushes models fetch-core)."
                    self.tell("problem", file=r["name"], message=msg)
            except NoSpeechModel:  # not one file's fault: a talking video would become a storyboard without a word
                self.over = True
                raise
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
            if self.over:
                return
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
