"""What a viewer hears, against the plan (#561): the finished master transcribed again and lined up with the words the
plan keeps, so a clipped or doubled word at a join, a false start the plan removed that is still heard, caption words
that no longer match the speech and words that moved are found from the speech itself, not from the plan.

The comparison is pure: words in edit (output) time on both sides, lined up token by token (``difflib``). The qa
family ``master_speech_family`` (``rushes.stages.qa``) runs the recogniser and writes the result.

Invariants:
- Both edges of one join share a line. Test: tests/test_master_speech.py::test_both_clipped_edges_share_one_line
- A planned word right at a join that is not heard fails. Test: tests/test_master_speech.py::test_a_clipped_first_word_after_a_join_is_flagged
- Heard words that match words the plan removed fail. Test: tests/test_master_speech.py::test_a_kept_false_start_is_flagged
"""

from __future__ import annotations

import difflib
import itertools
import math
import re
from pathlib import Path
from typing import Any

from .timeline import from_dicts, words_in_pieces

JOIN_WINDOW_S = 0.6  # a planned word this close to a join is "at" it (a clipped word sits right on the cut)


def token(w: str) -> str:
    return re.sub(r"[^\w']", "", str(w).lower()).strip("'")


def planned_words(words: list[dict], pieces: list[dict], trimmed: set[int]) -> list[dict]:
    """Every word the plan keeps, ``{w, t0, t1, i}`` in output time (a cold-open word twice), in output order; the
    words a trim removed and possible recogniser insertions (``unheard``) are not kept."""
    ps = from_dicts(pieces)
    out = []
    for k, w in enumerate(words):
        i = int(w.get("i", k))
        if w.get("unheard") or i in trimmed or not token(w["w"]):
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


def transcribe_master(ctx, master: Path, eng: str, span: tuple[float, float] | None = None) -> list[list]:  # noqa: ANN001
    """The master's speech as ``[[t0, t1, w]]`` in master time, from its own audio (16 kHz mono). ``span``: only these
    seconds of it. In the language the take was heard in: guessing again would lose the prompt that keeps doubled words."""
    from . import languages, speech_text  # noqa: PLC0415
    from .stages import transcribe as T  # noqa: PLC0415
    from .util import run  # noqa: PLC0415

    lang = languages.confirmed(ctx)
    if lang and str(ctx.p("transcribe.language", "en")) == "auto":
        ctx = languages.using(ctx, lang)
    wav = ctx.w("qa_speech16.wav")
    start, part = (span[0], ["-ss", f"{span[0]:.3f}", "-t", f"{span[1] - span[0]:.3f}"]) if span else (0.0, [])
    run(["ffmpeg", "-v", "error", "-y", *part, "-i", master, "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav])
    try:
        prompt = T.verbatim_prompt(ctx)
        context = prompt or T.style_prompt(ctx)  # as the take was read
        if eng == "whisper.cpp":
            words = T.whisper_cpp(ctx, wav, prompt, context=context, dtw=True, stem="qa_whisper")
        else:
            words = T.faster_whisper(ctx, wav, prompt, context=context)
            words = T.join_words(words) if languages.base(lang) in ("", "en") else speech_text.timed(words, lang)
    finally:
        wav.unlink(missing_ok=True)
    return [[float(w["t0"]) + start, float(w["t1"]) + start, str(w["w"])] for w in sorted(words, key=lambda w: w["t0"])]
