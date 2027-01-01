"""Exact speech proposals for English edits in source order.

Invariants:
- A proposal includes every change to the trims and pauses. Test: tests/test_native_edl.py::test_edl_recorded_speech
- The cut's cache key omits this module. Test: tests/test_native_edl.py::test_edl_cache_ignores_exact_answers
"""

from __future__ import annotations

import json
import math

import numpy as np

from .. import edges, trims
from . import library, text
from .exact import _listed, _seconds, _spelling


def _probes(words, sents, sent_of, kept, removed, env, floor, fps, lead, minimum, scenes, faces, voice, found, veto):
    """Measure the likely first and last words. Blood checks the window before using the observations."""
    playing = [w for w in words if sent_of.get(w["i"]) in kept and w["i"] not in removed]
    if env is None or not playing:
        return [veto, False, 0.0, 0.0, 0, False, False, False, [], 0.0, 0.0, 0]
    first, last = playing[0], playing[-1]
    end = last["w"].rstrip().rstrip("\"')]”’").rstrip(".?!").lower()
    complete = edges._complete(last["w"]) and end not in edges.DANGLING
    sid = sent_of[last["i"]]
    stop = any(s["id"] == sid and edges.SENTENCE_END.search(s["text"].rstrip()) for s in sents)
    run_on = not edges.pause_follows(env, last["t1"], floor)
    a = first["t0"]
    blocked = [w["t1"] for w in words if sent_of.get(w["i"]) not in kept and w["t1"] <= a]
    blocked += [t["cut1"] for t in found if t["action"] == "cut" and t["cut1"] <= a]
    lo = max([0.0, *(x for x in scenes if x <= a + 0.01), *(edges.voice_end(env, b, floor, hi=a) + 0.03 for b in blocked)])
    lo = min(lo, a)
    onset = edges.onset_back(env, a, floor, lo=lo)
    start = max(lo, onset - max(lead, minimum))
    i = first["i"]
    if i and sent_of.get(i - 1) not in kept:
        clear = edges.after_filler(env, start, onset, words[i - 1], floor, fps)
        if start < clear <= onset - max(minimum, edges.BUS_HEAD_S):
            start = clear
    frame = math.floor(start * fps + 1e-6) / fps
    clicks = []
    if voice is not None:
        wave, rate = voice
        offset = max(0, round((frame - 0.01) * rate))
        clicks = [
            math.ceil((offset + b) * fps / rate) / fps for _, b, _ in edges.click_spans(wave[offset : round(onset * rate)], rate)
        ]
        for after in clicks:
            if start < after <= onset - max(minimum, edges.BUS_HEAD_S):
                start = after
    clean, reason, fade = edges.clean_inpoint(start, onset, minimum, faces)
    kind = (None, "eyes-open settled face sample", "no eyes-open settled face sample").index(reason)
    if fade != (kind == 2):
        raise ValueError
    return [veto, voice is not None, frame, onset, last["i"], run_on, complete, stop, clicks, start, clean, kind]


def _edge_info(row, words, duration, measured_onset):
    if not row:
        return {}
    i, j, why, follows, scene_follows, run_on, sentence, onset, start, end, ve, extra, nxt, lead, tail, source = row
    # onset_back returns its argument unchanged when there is no earlier voiced run.
    if type(measured_onset) is int:
        onset = int(onset)
    if type(duration) is int and type(words[j]["t1"]) is int:
        source = int(source)
    return {
        "onset": onset,
        "scene_start": start,
        "scene_end": end,
        "scene_follows": scene_follows,
        "first_word_t0": words[i]["t0"],
        "voice_end": ve,
        "last_word_t1": words[j]["t1"],
        "unaccounted_s": extra,
        "voice_follows": follows,
        "next_voice": nxt,
        "inpoint_clean": why != 2,
        "inpoint_reason": (None, "eyes-open settled face sample", "no eyes-open settled face sample")[why],
        "needs_fade_in": why == 2,
        "run_on": run_on,
        "sentence_end": sentence,
        "lead_s": lead,
        "tail_s": tail,
        "source_end_s": source,
    }


def _trim_rows(found):
    rows = []
    for item in found:
        active = item["action"] == "cut"
        a, b = (item["cut0"], item["cut1"]) if active else (0.0, 0.0)
        moved = {None: 0, "connector": 1, "min_piece": 2, "min_piece_short": 3}.get(item.get("moved"), 0)
        rows.append(
            (
                item["w0"],
                item["w1"],
                active,
                _seconds(a),
                _seconds(b),
                trims.KINDS.index(item["reason"]),
                bool(item.get("close")),
                moved,
                "release" in item,
                *([_seconds(item["release"])] if "release" in item else []),
            )
        )
    return rows


def _trims(rows, words, found):
    result = [dict(t) for t in found]
    added = []
    for pos, active, opener, narrow, k, moved, a, b in rows:
        item = result[pos]
        if opener:
            item = trims._cand(words, "false_start", k, k)
            trims.annotate([item], found[pos]["rush"])
            item["explanation"] = "isolated connector under one second before a removed restart"
            added.append((pos, item))
        if item["action"] == "cut":
            if narrow:
                item.update(
                    w0=k,
                    w1=k,
                    moved="min_piece" if moved == 2 else "min_piece_short",
                    words=[words[k]["w"]],
                    t0=float(words[k]["t0"]),
                    t1=float(words[k]["t1"]),
                )
            item.update(cut0=a, cut1=b)
            if not active:
                item.update(action="keep", why="min_piece")
    for pos, item in sorted(added, reverse=True, key=lambda pair: pair[0]):
        result.insert(pos, item)
    return result


def _notes(rows, words, silent):
    notes = []
    for kind, j, first, end, raw, t, actual, wanted in rows:
        if raw == 1:
            t = round(words[j]["t1"], 2)
        elif raw == 2:
            t = round(words[first]["t0"], 2)
        w = words[j]["w"]
        if kind == 3:
            group = [k for k in range(first, end) if k not in silent]
            notes.append(dict(kind="untrim", word=w, t=t, untrimmed=group, kept=" ".join(words[k]["w"] for k in group)))
        elif kind:
            notes.append(dict(kind="release" if kind == 1 else "start", word=w, t=t, release_s=actual, wanted_s=wanted))
        else:
            notes.append(dict(word=w, t=t, breath_s=actual, wanted_s=wanted))
    return notes


def speech_pieces(
    words: list[dict],
    kept: set[int],
    sents: list[dict],
    E: dict,
    found: list[dict],
    removed: set[int],
    unmatched: list[str],
    *,
    duration: float,
    fps: float,
    env: np.ndarray | None,
    floor: float,
    scenes: list[float],
    lead_in: float,
    tail: float,
    min_lead_s: float,
    face_samples: list[dict],
    voice: tuple[np.ndarray, int] | None,
    frame_drops: list[tuple[float, float]],
    avoid: list[tuple[float, float]],
    protected: set[int],
    gap: float,
    reorder: bool,
    lang: str,
    filter_damage: bool = False,
) -> tuple | None:
    """Source pieces, first and last edge facts, trim records, removed words, notes and pauses in one call."""
    if library() is None or not _listed(words, sents, found, scenes, frame_drops, avoid, unmatched) or lang != "en" or reorder:
        return None
    if not _listed(face_samples) or (filter_damage and not avoid):
        return None
    if env is not None and (type(env) is not np.ndarray or env.ndim != 1 or env.dtype != np.float64 or env.size > 4000000):
        return None
    try:
        if type(duration) not in (int, float) or type(fps) not in (int, float) or not 0.001 <= fps <= 1000:
            return None
        if len(words) > 30000 or len(found) > 2048 or len(sents) > len(words):
            return None
        if type(kept) is not set or type(removed) is not set or not isinstance(protected, (set, frozenset)):
            return None
        if any(type(s[k]) is not int for s in sents for k in ("id", "w0", "w1")):
            return None
        if any(not 0 <= s["w0"] <= s["w1"] < len(words) for s in sents) or len({s["id"] for s in sents}) != len(sents):
            return None
        if sum(s["w1"] - s["w0"] + 1 for s in sents) > len(words):
            return None
        if any(type(t[k]) is not int for t in found for k in ("w0", "w1")) or any(
            not 0 <= t["w0"] <= t["w1"] < len(words) for t in found
        ):
            return None
        if any(type(t[k]) is not float for t in found if t["action"] == "cut" for k in ("cut0", "cut1")):
            return None
        if removed != {i for t in found if t["action"] == "cut" for i in range(t["w0"], t["w1"] + 1)}:
            return None
        protected = protected | {i for t in found if t.get("why") == "veto" for i in range(t["w0"], t["w1"] + 1)}
        sent_of = {i: s["id"] for s in sents for i in range(s["w0"], s["w1"] + 1)}
        silent = E.get("silent", set())
        if any(type(i) is not int or not 0 <= i < len(words) for i in silent):
            return None
        keys = E.get("key_sids") or set()
        rows = []
        for i, w in enumerate(words):
            if type(w["i"]) is not int or w["i"] != i:
                return None
            if not 0 <= w["t0"] <= w["t1"] <= 1000000 or ("gap_t0" in w) != ("gap_t1" in w):
                return None
            sid = sent_of.get(i)
            written = w["w"]
            sound = "gap_t1" in w
            rows.append(
                (
                    _spelling(written),
                    _seconds(w["t0"]),
                    _seconds(w["t1"]),
                    sid if sid is not None else 0,
                    sid in kept,
                    i in silent,
                    sid in keys,
                    i in protected,
                    bool(w.get("aligned", True)),
                    bool(edges.SENTENCE_END.search(written)),
                    sound,
                    *(trims.sound_span(w) if sound else ()),
                )
            )
        settings = [
            fps,
            duration,
            E["pre_roll"],
            E["post_roll"],
            E["max_pause"],
            E["min_piece"],
            E.get("key_pause", 0.0),
            E.get("key_post", 0.0),
            lead_in,
            tail,
            min_lead_s,
            gap,
            floor + edges.VOICED_DB,
        ]
        probes = _probes(
            words,
            sents,
            sent_of,
            kept,
            removed,
            env,
            floor,
            fps,
            lead_in,
            min_lead_s,
            scenes,
            face_samples,
            voice,
            found,
            bool(unmatched),
        )
        data = [
            *map(_seconds, settings),
            env is not None,
            env is not None and not reorder,
            rows,
            _trim_rows(found),
            frame_drops,
            sorted(avoid),
            scenes,
            probes,
        ]
        ask = json.dumps(data, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode()
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, IndexError):
        return None
    got = text("speech_pieces", ask, samples=env if env is not None else np.empty(0))
    if got is None:
        return None
    info, parts, gone, changes, reasons, pauses = json.loads(got)
    pieces = []
    for a, b, raw, *ids in parts:
        # min() can retain a whole-number timestamp from the input, even after rounding.
        if raw:
            original = words[raw - 1]["t1"]
            if type(original) is int:
                b = int(b)
        pieces.append(dict(src0=a, sids=ids, src1=b))
    measured = (
        {i: (np.float64(a) if indexed else a, np.float64(b)) for i, a, b, indexed in pauses}
        if env is not None and len(pieces) > 1
        else None
    )
    return (
        pieces,
        _edge_info(info, words, duration, probes[3]),
        _trims(changes, words, found),
        set(gone),
        unmatched,
        _notes(reasons, words, silent),
        measured,
        None,
    )
