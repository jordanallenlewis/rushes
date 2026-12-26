"""What a viewer hears, against the plan (#561): the finished master heard again and compared with the words the plan
keeps, so a clipped or doubled word at a join, a false start the plan removed that is still heard, caption words that no
longer match the speech and sound that slipped are found from the sound itself, not from the plan.

``listen_again`` does it with two witnesses (``rushes.listen``): the sound is measured everywhere and the recogniser
reads the suspicious places only. ``compare`` is the recogniser alone, for a run without the recording's own sound; it
is pure: words in edit (output) time on both sides, lined up token by token (``difflib``). The qa family
``master_speech_family`` (``rushes.stages.qa``) turns both into gates.

Invariants:
- Both edges of one join share a line. Test: tests/test_master_speech.py::test_both_clipped_edges_share_one_line
- A planned word right at a join that is not heard fails. Test: tests/test_master_speech.py::test_a_clipped_first_word_after_a_join_is_flagged
- A speech engine that fails is a note, and what the sound says stays.
  Test: tests/test_listen.py::test_a_failing_speech_engine_is_a_note_and_not_the_end_of_the_run
- Heard words that match words the plan removed fail. Test: tests/test_master_speech.py::test_a_kept_false_start_is_flagged
"""

from __future__ import annotations

import difflib
import itertools
import math
import os
import re
import subprocess
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np

from . import listen
from .moved_cuts import spoken
from .timeline import from_dicts, heard_pieces, words_in_pieces
from .util import log

JOIN_WINDOW_S = 0.6  # a planned word this close to a join is "at" it (a clipped word sits right on the cut)


def token(w: str) -> str:
    return re.sub(r"[^\w']", "", str(w).lower()).strip("'")


def planned_words(words: list[dict], pieces: list[dict], trimmed: set[int]) -> list[dict]:
    """Every word the plan keeps, ``{w, t0, t1, i}`` in output time (a cold-open word twice), in output order; the
    words a trim removed, possible recogniser insertions (``unheard``) and entries without a sound (`spoken`) are not kept."""
    ps = from_dicts(pieces)
    out = []
    for k, w in enumerate(words):
        i = int(w.get("i", k))
        if w.get("unheard") or i in trimmed or not spoken(w["w"]):
            continue
        out += [{"w": str(w["w"]), "t0": float(a), "t1": float(b), "i": i} for a, b, _ in words_in_pieces([w], ps)]
    return sorted(out, key=lambda p: p["t0"])


def removed_words(words: list[dict], planned: list[dict]) -> list[dict]:
    """The take's words the plan does not keep (a cut sentence, a false start, a trimmed word), by source index."""
    kept = {p["i"] for p in planned}
    return [dict(w, i=int(w.get("i", k))) for k, w in enumerate(words) if int(w.get("i", k)) not in kept and not w.get("unheard")]


def joins(pieces: list[dict]) -> list[float]:
    """Output times where one kept piece meets the next."""
    return [round(float(p["out0"]), 6) for p in pieces[1:]]


def _matches_removed(heard: list[str], removed: list[str]) -> bool:
    """Most of the extra heard tokens are, in order, among the removed words of that stretch of the take."""
    if not heard or not removed:
        return False
    same = sum(b.size for b in difflib.SequenceMatcher(None, heard, removed, autojunk=False).get_matching_blocks())
    return same >= max(1, math.ceil(0.6 * len(heard)))


def compare(
    heard: list[list],
    planned: list[dict],
    removed: list[dict],
    join_times: list[float],
    captions: list[list],
    *,
    fps: float,
    max_shift_frames: float,
    window: float = JOIN_WINDOW_S,
) -> dict[str, Any]:
    """Heard words ``[[t0, t1, w]]`` against the planned words, both in output time. ``joins``: a planned word right
    at a join that is not heard (``missing``) or heard as something else (``changed``), or the word at a join heard
    twice (``doubled``); ``kept_removed``: heard words the plan removed between two kept ones; ``shifted``: words heard
    more than ``max_shift_frames`` from their planned start; ``caption_mismatch``: caption words not heard."""
    heard = [h for h in heard if token(h[2])]
    planned = [p for p in planned if token(p["w"])]  # a "%" alone has no letters to compare
    P, H = [token(p["w"]) for p in planned], [token(h[2]) for h in heard]
    ops = difflib.SequenceMatcher(None, P, H, autojunk=False).get_opcodes()
    at_join: dict[int, float] = {}  # planned position -> the join it sits at (the last word before, the first after)
    for j in join_times:
        before = [k for k, p in enumerate(planned) if p["t0"] < j]
        after = [k for k, p in enumerate(planned) if p["t0"] >= j]
        if before and j - planned[before[-1]]["t1"] <= window:
            at_join.setdefault(before[-1], j)
        if after and planned[after[0]]["t0"] - j <= window:
            at_join.setdefault(after[0], j)
    found_joins, kept, shifted = [], [], []
    for op, i1, i2, j1, j2 in ops:
        if op == "equal":
            for k in range(i2 - i1):
                p, h = planned[i1 + k], heard[j1 + k]
                frames = round((float(h[0]) - p["t0"]) * fps)
                if abs(frames) > max_shift_frames:
                    shifted.append({"t": round(p["t0"], 3), "word": p["w"], "frames": frames})
            continue
        for k in range(i1, i2):  # planned words not heard as planned
            if k in at_join:
                found_joins.append({"t": at_join[k], "kind": "missing" if op == "delete" else "changed", "word": planned[k]["w"]})
        # heard words beyond the planned ones they stand for (a replace that heard more, or an insert)
        extra_h = heard[j1:j2][i2 - i1 :] if op in ("replace", "insert") else []
        extra = [token(h[2]) for h in extra_h]
        if not extra:
            continue
        lo = planned[i1 - 1]["i"] if i1 > 0 else -1
        hi = planned[i2]["i"] if i2 < len(planned) else math.inf
        if _matches_removed(extra, [token(w["w"]) for w in removed if lo < w["i"] < hi]):
            kept.append({"t": round(float(extra_h[0][0]), 3), "words": " ".join(str(h[2]) for h in extra_h)})
            continue
        for k in (i1 - 1, i2):  # the word at a join heard twice
            if k in at_join and 0 <= k < len(P) and P[k] in extra:
                found_joins.append({"t": at_join[k], "kind": "doubled", "word": planned[k]["w"]})
                break
    C = [token(c[2]) for c in captions if token(c[2])]
    cap = [c for c in captions if token(c[2])]
    mismatch = []
    for op, i1, i2, _j1, _j2 in difflib.SequenceMatcher(None, C, H, autojunk=False).get_opcodes():
        if op in ("delete", "replace"):
            mismatch += [{"t": round(float(cap[k][0]), 3), "word": str(cap[k][2])} for k in range(i1, i2)]
    found_joins.sort(key=lambda j: j["t"])
    lines = [
        f"{t:.2f} s join: " + ", ".join(_join_detail(j) for j in group)
        for t, group in itertools.groupby(found_joins, key=lambda j: j["t"])
    ]
    lines += [f"{k['t']:.2f} s kept words the plan removed: '{k['words']}'" for k in kept]
    return {
        "planned": len(planned),
        "heard": len(heard),
        "joins": found_joins,
        "kept_removed": kept,
        "shifted": shifted,
        "caption_mismatch": mismatch,
        "lines": lines,
    }


def _join_detail(j: dict) -> str:
    why = {
        "missing": "is missing (a clipped word)",
        "changed": "is heard as another word (clipped?)",
        "doubled": "is heard twice",
    }
    return f"'{j['word']}' {why[j['kind']]}"


def speech_engine(ctx) -> str | None:  # noqa: ANN001
    """The recogniser for the master (``transcribe.engine``, or the one installed), or None: a sidecar transcript is
    the take's, not the master's, so it never counts."""
    from .stages.transcribe import asr_engine  # noqa: PLC0415

    eng = asr_engine(ctx, sidecar=False)
    return eng if eng in ("whisper.cpp", "faster-whisper") else None


class EngineFailed(Exception):
    """The speech engine did not give a reading. The text says so in plain words."""


@contextmanager
def engine_guard(ctx, eng: str) -> Iterator[None]:  # noqa: ANN001
    """A failing speech engine is a check that was not made, never the end of a run. A run that is being stopped
    (Ctrl+C reaches the engine too, or Rushes ends it) stays stopped."""
    from .pipeline import cancelled  # noqa: PLC0415

    try:
        yield
    except Exception as e:  # noqa: BLE001 - whatever an engine, its model or its driver may raise
        code = e.returncode if isinstance(e, subprocess.CalledProcessError) else None
        if cancelled(ctx) or code in (-2, -15, 0xC000013A):  # SIGINT, SIGTERM, Ctrl+C on Windows
            raise
        said = e.stderr if code is not None else str(e)
        said = said.decode("utf-8", "replace") if isinstance(said, bytes) else str(said or "")
        log(f"qa: the speech engine {eng} failed: {type(e).__name__}: {' '.join(said.split())[-300:]}")
        raise EngineFailed(f"the speech engine {eng} failed" + (f" (exit code {code})" if code is not None else "")) from e


def transcribe_master(ctx, master: Path, eng: str, span: tuple[float, float] | None = None) -> list[list]:  # noqa: ANN001
    """The master's speech as ``[[t0, t1, w]]`` in master time, from its own audio (16 kHz mono). ``span``: only these
    seconds of it."""
    from .stages import transcribe as T  # noqa: PLC0415
    from .util import run  # noqa: PLC0415

    wav = ctx.w("qa_speech16.wav")
    start, part = (span[0], ["-ss", f"{span[0]:.3f}", "-t", f"{span[1] - span[0]:.3f}"]) if span else (0.0, [])
    run(["ffmpeg", "-v", "error", "-y", *part, "-i", master, "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav])
    try:
        prompt = T.verbatim_prompt(ctx)
        context = prompt or T.style_prompt(ctx)  # as the take was read
        with engine_guard(ctx, eng):
            if eng == "whisper.cpp":
                ctx.w("qa_whisper.json").unlink(missing_ok=True)  # never an earlier reading for this one
                words = T.whisper_cpp(ctx, wav, prompt, context=context, dtw=True, stem="qa_whisper")
            else:
                words = T.join_words(T.faster_whisper(ctx, wav, prompt, context=context))
    finally:
        wav.unlink(missing_ok=True)
    return [[float(w["t0"]) + start, float(w["t1"]) + start, str(w["w"])] for w in sorted(words, key=lambda w: w["t0"])]


GAP_S = 1.0  # quiet between two stretches read together


def pack(parts: list[tuple[np.ndarray, list[tuple[float, float]]]], rate: int = 16000) -> tuple[np.ndarray, list[list[tuple]]]:
    """The stretches of each sound one after the other with ``GAP_S`` of quiet between them, and per sound its rows
    ``(start in the pack, (a, b))``: a recogniser takes as long for two seconds as for thirty, so they are read at once."""
    out, rows, at = [], [], 0
    for x, spans in parts:
        rows.append([])
        for a, b in spans:
            cut = x[int(a * rate) : int(b * rate)]
            rows[-1].append((at / rate, (a, b)))
            out += [cut, np.zeros(int(GAP_S * rate), np.float32)]
            at += len(cut) + int(GAP_S * rate)
    return (np.concatenate(out) if out else np.zeros(0, np.float32)), rows


def unpack(rows: list[tuple], words: list[list]) -> list[tuple[tuple[float, float], list[list]]]:
    """Each stretch with the words read in it, in the time of its own sound."""
    return [
        ((a, b), [[t0 - at + a, t1 - at + a, w] for t0, t1, w in words if at - 0.2 <= (t0 + t1) / 2 <= at + b - a + 0.5])
        for at, (a, b) in rows
    ]


def reader(ctx, fetch: bool) -> tuple[str | None, str]:  # noqa: ANN001
    """The recogniser that can read the master now, else None and why. ``fetch`` False: one that would have to download
    its model first does not count, since the last check of a run is no time for that."""
    eng = speech_engine(ctx)
    if eng is None:
        return None, 'no speech engine is installed (pip install "rushes[asr]" or whisper.cpp)'
    if eng == "faster-whisper" and not fetch and not _model_here(ctx):
        return None, "the speech model is not on this computer yet"
    return eng, ""


def _model_here(ctx) -> bool:  # noqa: ANN001
    from .engines.asr import MODEL_REVISIONS  # noqa: PLC0415
    from .stages.transcribe import _a_worker, faster_whisper_model  # noqa: PLC0415

    model = faster_whisper_model(ctx)
    if _a_worker() or Path(model).is_dir():
        return True
    try:
        from faster_whisper.utils import _MODELS  # noqa: PLC0415
        from huggingface_hub import try_to_load_from_cache  # noqa: PLC0415
    except ImportError:
        return False
    at = {"cache_dir": os.environ.get("RUSHES_MODELS"), "revision": MODEL_REVISIONS.get(model)}
    return isinstance(try_to_load_from_cache(_MODELS.get(model, model), "model.bin", **at), str)


def _read(ctx, eng: str, wav: Path, spans: list[tuple[float, float]]) -> list[tuple[tuple[float, float], list[list]]]:  # noqa: ANN001
    """The words of each stretch of ``wav`` (seconds of it), in one quick reading."""
    import soundfile as sf  # noqa: PLC0415
    from scipy.signal import resample_poly  # noqa: PLC0415

    from .stages import transcribe as T  # noqa: PLC0415

    if not spans:
        return []
    have = sf.info(str(wav))
    rate, parts = have.samplerate, []
    for a, b in spans:
        at, n = min(have.frames, max(0, round(a * rate))), max(1, round((b - a) * rate))
        x, _ = sf.read(str(wav), start=at, frames=n, dtype="float32", always_2d=True)
        x = np.pad(x.mean(axis=1), (0, n - len(x)))  # the sound may end before the picture
        parts.append((resample_poly(x, 16000, rate).astype(np.float32), [(0.0, b - a)]))
    pcm, rows = pack(parts)
    out = ctx.w("qa_speech16.wav")
    sf.write(str(out), pcm, 16000, subtype="PCM_16")
    try:
        context = T.verbatim_prompt(ctx) or T.style_prompt(ctx)  # as the take was read
        with engine_guard(ctx, eng):
            if eng == "whisper.cpp":
                ctx.w("qa_whisper.json").unlink(missing_ok=True)  # never an earlier reading for this one
                words = T.whisper_cpp(ctx, out, None, context=context, dtw=True, stem="qa_whisper")
            else:
                words = T.join_words(T.faster_whisper(ctx, out, None, context=context, quick=True))
    finally:
        out.unlink(missing_ok=True)
    at = [(row[0][0], span) for row, span in zip(rows, spans, strict=True)]
    return unpack(at, [[float(w["t0"]), float(w["t1"]), str(w["w"])] for w in words])


def listen_again(
    ctx,  # noqa: ANN001
    master: Path,
    edl: dict,
    words: list[dict],
    cues: list[dict],
    *,
    offset: float,
    limit_s: float,
    effects: Sequence[tuple[float, float]] = (),
    everything: bool = False,
) -> dict[str, Any] | None:
    """Hear the finished video again: ``{findings, repairs, slipped, places, read_s, seconds, state, heard?}``, times in
    edit time. None without the recording's own sound (``work/voice.wav``). ``everything``: read the whole master
    (``heard``), also where the sound gives no reason to."""
    from .trims import envelope_file  # noqa: PLC0415
    from .util import run  # noqa: PLC0415

    voice = ctx.w("voice.wav")
    if not voice.exists() or not master.exists() or not words:
        return None
    began = time.monotonic()
    pieces = heard_pieces(edl["pieces"])  # at a split join the sound changes some frames away from the picture
    wav = ctx.w("qa_listen.wav")
    head = ["-ss", f"{offset:.6f}"] if offset else []
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            master,
            *head,
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            wav,
        ]
    )
    try:
        by = {int(w.get("i", k)): w for k, w in enumerate(words)}
        left_out = {int(i) for key in ("trimmed_words", "stray_words") for i in edl.get(key) or []}
        planned = [
            p | {"src0": float(by[p["i"]]["t0"]), "src1": float(by[p["i"]]["t1"]), "aligned": bool(by[p["i"]].get("aligned"))}
            for p in planned_words(words, pieces, left_out)
        ]
        removed = removed_words(words, planned)
        end = round(float(pieces[-1]["out1"]) / listen.HOP)
        sound = listen.Sound(envelope_file(voice), envelope_file(wav)[:end], pieces, effects)
        found = listen.screen(sound, planned, cues, removed, effects)
        out: dict[str, Any] = {"state": "clear", "findings": [], "repairs": [], "places": len(found), "read_s": 0.0}
        out["slipped"] = listen.slipped(sound, limit_s)
        eng, why = reader(ctx, fetch=everything) if found or everything else (None, "")
        if eng:
            spans = [(0.0, sound.end)] if everything else listen.windows(found, sound)
            try:
                video = _read(ctx, eng, wav, spans)
                found, shifts = listen.word_slips(found, sound, planned, video, limit_s)
                out["slipped"].extend(shifts)
                again = listen.doubts(found, sound, planned, video)
                # one reading each: heard together, a recogniser fills a gap in one with the words of the other
                second = [_read(ctx, eng, path, part) for path, part in zip((voice, wav, voice), again, strict=True)]
            except EngineFailed as e:  # what the sound says stays
                return out | {
                    "state": "skipped",
                    "why": str(e),
                    "seconds": round(time.monotonic() - began, 2),
                    "planned": planned,
                }
            out["findings"] = listen.judge(found, sound, planned, removed, video, *second)
            out["repairs"] = listen.repairs(out["findings"], sound, planned, removed)
            out |= {"state": "read", "engine": eng, "read_s": round(sum(b - a for part in (spans, *again) for a, b in part), 1)}
            if everything:
                out["heard"] = video[0][1]
        elif why:
            out |= {"state": "skipped", "why": why}
        return out | {"seconds": round(time.monotonic() - began, 2), "planned": planned}
    finally:
        wav.unlink(missing_ok=True)
