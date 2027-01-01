"""One document after recognition, one array search after emission. Python owns the words and artifacts."""

from __future__ import annotations

import json

import numpy as np

from . import _F64, _U8, _U32, _done, _view, library, text
from .exact import _seconds


def transcript(words: list[dict], proper: dict, gap: float, duration: float | None, lang: str) -> tuple[list, list, str] | None:
    """Use original dictionaries for every optional field. Only corrections, spaces and sentence labels return."""
    if library() is None or type(words) is not list or type(proper) is not dict or type(lang) is not str:
        return None
    if any(type(k) is not str or type(v) is not str for k, v in proper.items()):
        return None
    try:
        rows: list[tuple] = []
        for i, w in enumerate(words):
            if type(w) is not dict or type(w["w"]) is not str:
                return None
            row: tuple = (w["w"], _seconds(w["t0"]), _seconds(w["t1"]))
            if lang != "en":
                if "sep" in w and type(w["sep"]) is not str:
                    return None
                end = bool(w.get("cue")) or (i + 1 < len(words) and words[i + 1].get("file") != w.get("file"))
                row += (end, "sep" in w)
            rows.append(row)
        names = list(proper.items())
        data = [lang, _seconds(gap), None if duration is None else _seconds(duration), names, rows]
        ask = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    if (got := text("transcript", ask)) is None:
        return None
    edits, spaces, sentences = json.loads(got)
    out = [w.copy() for w in words]
    for i, w in enumerate(out):
        w.pop("_probability", None)
        w["i"] = i
    for i, k, left, right in edits:
        if not (0 <= i < len(out) and 0 <= k < len(names) and 0 <= left < right <= len(out[i]["w"])):
            return None
        raw = out[i]["w"]
        out[i]["w"] = raw[:left] + names[k][1] + raw[right:]
    spaced = set(spaces)
    if any(not 0 < i < len(out) for i in spaced):
        return None
    result, lines = [], []
    a = 0
    for b, prefix in sentences:
        if not a <= b < len(out):
            return None
        if lang == "en":
            line = " ".join(w["w"] for w in out[a : b + 1])
        else:
            line = out[a]["w"] + "".join(out[j].get("sep", " " if j in spaced else "") + out[j]["w"] for j in range(a + 1, b + 1))
        result.append({"id": len(result), "w0": a, "w1": b, "t0": out[a]["t0"], "t1": out[b]["t1"], "text": line})
        lines.append(prefix + line)
        a = b + 1
    return (out, result, "\n".join(lines)) if a == len(out) else None


def align_words(samples: np.ndarray, words: list[dict], logp: np.ndarray, check_fillers: bool) -> tuple[list[dict], int] | None:
    """All token paths and retries in one call. Supply NumPy's reductions and Python's NFKD token sequences."""
    from .. import align

    lib = library()
    if lib is None or type(words) is not list or len(words) > 200_000 or type(logp) is not np.ndarray:
        return None
    if logp.dtype != np.float64 or logp.ndim != 2 or logp.shape[1] != 32 or len(logp) > 2_000_000 or samples.ndim != 1:
        return None
    if not np.isfinite(logp).all() or logp.max(initial=0) > 0:
        return None
    times, meta, labels = [], [], bytearray()
    try:
        for k, w in enumerate(words):
            if type(w) is not dict or type(w["w"]) is not str:
                return None
            times.extend((_seconds(w["t0"]), _seconds(w["t1"])))
            labels.extend(align.tokens_of(w["w"]))
            if len(labels) > 4_000_000:
                return None
            flags = align._is_filler(w["w"]) | (align._fragment(words, k) << 1) | (bool(w.get("unheard")) << 2)
            meta.extend((len(labels), flags))
    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
        return None
    energy, floor = align._energy(samples, len(logp))
    quiet = floor * align.MAX_UNHEARD_ENERGY_RATIO + align.ENERGY_EPS
    emitted = np.exp(logp[:, 5:]).sum(axis=1) > align.MAX_UNHEARD_LETTER_P
    evidence = (logp.argmax(axis=1) > 4).astype(np.uint8)
    evidence[emitted | (energy > quiet)] |= 2
    spans = np.empty((len(words), 3), np.uint32)
    status = lib.rushes_align_words(
        *_view(np.ascontiguousarray(logp), _F64),
        *_view(np.asarray(times, np.float64), _F64),
        *_view(np.asarray(meta, np.uint32), _U32),
        *_view(np.frombuffer(labels, np.uint8), _U8),
        *_view(evidence, _U8),
        *_view(spans, _U32),
    )
    if not _done(lib, "align_words", status):
        return None
    out, done = [], []
    step = align.HOP / align.RATE
    for w, (a, b, kind) in zip(words, spans.tolist(), strict=True):
        word = dict(w, asr_t0=w["t0"], asr_t1=w["t1"], aligned=kind == 1)
        if kind == 1:
            if not 0 <= a < b <= len(logp):
                return None
            word.update(t0=round(a * step, 3), t1=round(b * step, 3))
        elif kind == 2:
            if not word.get("unheard"):
                word["unheard"] = True
        elif kind != 0:
            return None
        out.append(word)
        done.append(kind == 1)
    return align._finish_alignment(out, done, set(), logp, check_fillers)
