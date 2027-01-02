"""Exact audio-stage operations. The stage keeps the asset files, ramp generation and random choices."""

from __future__ import annotations

import json

import numpy as np

from .. import native
from . import _F32, _F64, _I64, _U8, _done, _view, library, text


def bed_duck(
    act: np.ndarray, db: float, attack: float, release: float, hold: int, n: int, step: int
) -> tuple[np.ndarray, np.ndarray] | None:
    from ..audio.soundscape import LOOKAHEAD_TAU, STEP_S

    lib = library()
    if lib is None or act.ndim != 1 or not act.size or act.dtype != bool or not 0 <= n <= 1_000_000_000:
        return None
    if not np.isfinite([db, attack, release]).all() or not 0 <= attack <= 250 or not 0 < step <= 1_000_000:
        return None
    ahead = round(LOOKAHEAD_TAU * attack / STEP_S)
    coeff = [np.exp(-STEP_S / max(v, 1e-6)) for v in (attack, release)]
    env, samples = np.empty(len(act)), np.empty(n)
    status = lib.rushes_bed_duck(
        *_view(np.ascontiguousarray(act), _U8),
        *_view(env, _F64),
        *_view(samples, _F64),
        step,
        min(len(act), max(0, hold)),
        ahead,
        db,
        *coeff,
        native.FUSED,
    )
    return (env, samples) if _done(lib, "bed_duck", status) else None


def bed_power(voice: np.ndarray, width: int) -> np.ndarray | None:
    lib = library()
    if lib is None or voice.ndim != 1 or voice.dtype != np.float32 or not 0 < width <= 1_000_000:
        return None
    out = np.empty(len(voice))
    status = lib.rushes_bed_power(*_view(np.ascontiguousarray(voice), _F32), *_view(out, _F64), width)
    return out if _done(lib, "bed_power", status) else None


def bed_grains(fr: np.ndarray, order: np.ndarray, window: np.ndarray, n: int) -> np.ndarray | None:
    lib = library()
    if lib is None or fr.ndim != 2 or fr.dtype != np.float32 or window.shape != (fr.shape[1],) or window.dtype != np.float32:
        return None
    if order.ndim != 1 or order.dtype != np.int64 or not 0 <= n <= 1_000_000_000:
        return None
    out = np.zeros(n, np.float32)
    status = lib.rushes_bed_grains(
        *_view(np.ascontiguousarray(fr), _F32),
        *_view(np.ascontiguousarray(order), _I64),
        *_view(np.ascontiguousarray(window), _F32),
        *_view(out, _F32),
    )
    return out if _done(lib, "bed_grains", status) else None


def bed_mix(n: int, lanes: list[tuple]) -> np.ndarray | None:
    """At most three runs (intro, body and outro). Pass the long decoded tracks without copying."""
    lib = library()
    if lib is None or not 0 <= n <= 1_000_000_000 or len(lanes) > 3:
        return None
    tracks, runs, levels = [], [], []
    for y, start, stop, off, gain, up, down in lanes:
        if y.dtype != np.float32 or y.ndim != 2 or y.shape[1] != 2 or not 0 <= start <= stop <= n or not 0 <= off < len(y):
            return None
        if up.ndim != 1 or down.ndim != 1 or up.dtype != np.float64 or down.dtype != np.float64:
            return None
        tracks.append(np.ascontiguousarray(y))
        runs.extend([start, stop, off, len(up), len(down)])
        levels.extend(([gain], up, down))
    tracks.extend([np.empty(0, np.float32)] * (3 - len(tracks)))
    views = [v for track in tracks for v in _view(track, _F32)]
    ramps = np.concatenate(levels, dtype=np.float64) if levels else np.empty(0)
    out = np.zeros((n, 2), np.float32)
    status = lib.rushes_bed_mix(*views, *_view(np.array(runs, np.int64), _I64), *_view(ramps, _F64), *_view(out, _F32))
    return out if _done(lib, "bed_mix", status) else None


def sfx_arrange(
    events: list[dict],
    words: list,
    fps: float,
    end: float,
    cap: int,
    gap: float,
    main: tuple | None,
    mute: set[str] | None = None,
) -> tuple[list[dict], list[dict]] | None:
    """One placement pass, including merged events, the rolling cap and muted reservations."""
    from ..audio import sfxfamily as f

    if library() is None or type(events) is not list or not isinstance(words, (tuple, list)) or type(cap) is not int:
        return None
    if len(events) > 4096 or len(words) > 200000 or len(events) * len(words) > 50000000:
        return None
    try:
        ready = f._prepare(events, fps, main)
        lists: dict = {}
        rows = []
        for e in ready:
            role = e["role"]
            if type(e["weight"]) not in (float, int) or type(e["at"]) is not float or "more" in e:
                return None
            rows.append(
                (
                    e["at"],
                    e["weight"],
                    role in f.HITS,
                    e["kind"] in f.PAUSE_ONLY,
                    f.TAIL_S[role],
                    lists.setdefault(e.get("list"), len(lists)),
                    "step" in e,
                    bool(mute and e["id"] in mute),
                    bool(e.get("main")),
                )
            )
        if any(
            type(w) not in (list, tuple)
            or len(w) not in (2, 3)
            or type(w[0]) not in (float, int)
            or type(w[1]) not in (float, int)
            or (len(w) == 3 and type(w[2]) is not bool)
            for w in words
        ):
            return None
        samples = np.asarray([(w[0], w[1], len(w) == 2 or w[2]) for w in words], np.float64)
        data = [fps, end, gap, cap, bool(main), main[1] if main else 0.0, f.beginning(fps), rows]
        wire = json.dumps(data, allow_nan=False, separators=(",", ":")).encode()
    except (KeyError, ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None
    got = text("sfx_arrange", wire, room=128 * len(events) + 256, samples=samples)
    if got is None:
        return None
    kept, left = [], []
    result = json.loads(got)
    if len(result) != len(ready):
        return None
    for i, reason, other, *details in result:
        if not 0 <= i < len(ready) or not 0 <= other < len(ready):
            return None
        e = ready[i]
        if details:
            frame, lead, tail, lo, under, near = details
            peak = frame / fps
            e.update(t=peak, frame=frame, lead_s=lead, tail_s=tail, span=[peak - lead, peak + tail])
            if not reason:
                e["room"] = (lo, None)  # only the left edge is used to check the quiet
            if under is not None:
                e["under"] = [[float(words[k][0]), float(words[k][1])] for k in under]
            if near:
                e["stressed"] = [round(float(words[k][0]), 4) for k in near]
        if not reason:
            kept.append(e)
            continue
        if reason == 1:
            k = ready[other]
            why = f"one sound with {k['ref'] or k['kind']}, less than {f.MERGE} frames away"
        elif reason == 2:
            why = "no pause after it" if e["kind"] in f.PAUSE_ONLY else "no room off the beginning of the stressed words"
        elif reason == 3:
            quiet = f.AFTER_MAIN_S[0] if e["weight"] >= f.IMPORTANT else f.AFTER_MAIN_S[1]
            why = f"kept quiet for {quiet:g} s after the main message"
        elif reason == 4:
            why = f"within {gap:g} s of a sound that matters more"
        elif reason == 5:
            k = ready[other]
            why = f"it would run into {k['ref'] or k['kind']}"
        elif reason == 6:
            why = f"over the cap of {cap} per 60 s"
        elif reason in (7, 8):
            if reason == 8:
                e["more"] = True
            why = "muted in review"
        else:
            return None
        left.append(e | {"reason": why})
    return f._variations(kept, fps), sorted(left, key=lambda e: e["t"])


def sfx_tops(words: list, sound: np.ndarray, sr: int) -> np.ndarray | None:
    lib = library()
    if lib is None or sound.ndim != 1 or sound.dtype != np.float32 or not 1 <= sr <= 384000 or type(words) is not list:
        return None
    try:
        spans = []
        for a, b, *_ in words:
            start = min(len(sound), max(0, round(a * sr)))
            spans.append((start, min(len(sound), max(start, round(b * sr)))))
    except (ValueError, OverflowError, TypeError):
        return None
    out = np.empty(len(words))
    status = lib.rushes_sfx_tops(
        *_view(np.ascontiguousarray(sound), _F32),
        *_view(np.asarray(spans, np.int64), _I64),
        max(1, round(0.02 * sr)),
        *_view(out, _F64),
    )
    return out if _done(lib, "sfx_tops", status) else None
