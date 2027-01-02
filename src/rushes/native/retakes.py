"""Private positional records for retake flags and script attempts."""

from __future__ import annotations

import json
import re

import numpy as np

from .. import protected_speech, script_takes, trims
from . import library, text
from .exact import CARRY, _listed, _seconds, _spelling, _trim_vocabulary


def flags(sents: list[dict], filler: set[str], editor: list[str], min_shared: int = 3, fragments: bool = False) -> dict | None:
    if (got := proposals(sents, filler, editor, min_shared, fragments)) is None:
        return None
    labels, pairs, _ = got
    protected_speech.protect(labels, sents, pairs, minimum=min_shared, native=True)
    return labels


def proposals(
    sents: list[dict], filler: set[str], editor: list[str], min_shared: int, fragments: bool
) -> tuple[dict, list[list[int]], list[dict]] | None:
    from ..stages.retakes import ASIDE_WORDS

    if library() is None or not _listed(sents, editor) or not isinstance(filler, (set, frozenset)):
        return None
    if any(type(x) is not str or " " in x for x in filler):
        return None
    try:
        ed = [re.compile(p, re.I) for p in editor]
        ids = [s["id"] for s in sents]
        if len(set(ids)) != len(ids) or any(type(i) is not int for i in ids):
            return None
        protected = []
        rows = [(s["text"].lower(), protected_speech.editor_match(s, ed, protected)) for s in sents]
        groups = [" ".join(sorted(g)) for g in (filler, trims._LEX["en"])]
        ask = json.dumps([min_shared, fragments, ASIDE_WORDS, groups, rows], ensure_ascii=False, allow_nan=False).encode()
    except (KeyError, AttributeError, ValueError, TypeError, OverflowError):
        return None
    if (got := text("retake_flags", ask)) is None:
        return None
    labels = ("filler", "editor", "retake", "fragment")
    pairs, values = json.loads(got)
    flags = {k: [s for j, s in enumerate(labels) if bits & (1 << j)] for k, bits in zip(ids, values, strict=True)}
    return flags, pairs, protected


def _groups() -> list[str]:
    return [" ".join(sorted(g)) for g in protected_speech.GROUPS.values()]


def speech_conflicts(pairs: list[tuple[list[str], list[str]]], minimum: int = 3) -> list[int] | None:
    if library() is None or not _listed(pairs):
        return None
    try:
        groups = _groups() + [" ".join(sorted(g)) for g in protected_speech.CONTEXT]
        ask = json.dumps([groups, minimum, pairs], ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, TypeError, OverflowError):
        return None
    got = text("speech_conflicts", ask)
    return None if got is None else json.loads(got)


def match(
    script: list[str],
    words: list[dict],
    sents: list[dict],
    clips: list[dict] | None = None,
    *,
    mode: str = "last",
    takes: list[dict] | None = None,
    env: np.ndarray | None = None,
    lang: str = "en",
    labels: dict | None = None,
) -> dict | tuple[dict, dict] | None:
    if library() is None or not _listed(script, words, sents) or mode not in script_takes.MODES:
        return None
    if (clips is not None and not _listed(clips)) or (takes is not None and not _listed(takes)):
        return None
    if env is None:
        env = np.empty(0)
    if type(env) is not np.ndarray or env.dtype != np.float64 or env.ndim != 1:
        return None
    try:
        language = (lang or "en").split("-")[0].lower()
        manual: dict[int, float] = {}
        for t in takes or []:
            manual.setdefault(int(t["line"]), float(t["t"]))
        data = [
            *_trim_vocabulary(language),
            language == "en",
            trims.BREAK_PAUSE,
            trims._BROKEN_REACH,
            trims._AGAIN_REACH,
            mode == "best",
            CARRY,
            [[w.lower() for w in line.split()] for line in script],
            [(_spelling(w["w"]), _seconds(w["t0"]), _seconds(w["t1"]), None, bool(w.get("unheard"))) for w in words],
            [(float(c["t0"]), float(c["t1"])) for c in clips or []],
            [manual.get(i + 1) for i in range(len(script))],
            _groups(),
        ]
        if language == "en":
            data.append([protected_speech.tokens(line) for line in script])
            data.append([protected_speech.tokens(w["w"]) for w in words])
        data.append([(s["w0"], s["w1"] + 1, float(s["t0"]), float(s["t1"])) for s in sents])
        ask = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    if (got := text("script_attempts", ask, samples=env)) is None:
        return None
    decisions, other, ordered, actions = json.loads(got)
    rows = []
    for n, (line, (found, first, second, edit, mixed)) in enumerate(zip(script, decisions, strict=True), 1):
        attempts = []
        for clip, a, b, ids, complete, fillers, restarts, extra, pauses, level, start, end, coverage, score in found:
            attempts.append(
                {
                    "clip": clips[clip]["file"] if clips else None,
                    "t": start,
                    "t1": end,
                    "sids": [int(sents[i]["id"]) for i in ids],
                    "w0": a,
                    "w1": b - 1,
                    "text": " ".join(w["w"] for w in words[a:b]),
                    "coverage": coverage,
                    "complete": complete,
                    "fillers": fillers,
                    "restarts": restarts,
                    "extra": extra,
                    "long_pauses": pauses,
                    "level_spread_db": level,
                    "score": score,
                }
            )
        why = "never said" if first < 0 else script_takes._why(attempts[first], mode, mixed)
        if edit >= 0:
            why = "set in edits.json"
        elif n in manual:
            why += f"; edits.json takes names {manual[n]:g} s, where no take of this line is"
        rows.append(
            {
                "line": n,
                "text": line,
                "attempts": attempts,
                "chosen": None if first < 0 else first,
                "runner_up": None if second < 0 else second,
                "by": "edits" if edit >= 0 else "rule",
                "why": why,
            }
        )
    doc = {"pick": mode, "lines": rows, "off_script": [int(sents[i]["id"]) for i in other], "in_order": ordered}
    if labels is None:
        return doc
    updated = {k: v.copy() for k, v in labels.items()}
    if len({s["id"] for s in sents}) != len(sents):
        return None
    for sentence, action in zip(sents, actions, strict=True):
        items = updated[int(sentence["id"])]
        if action == 1:
            items.append("other_take")
        elif action == 2 and "retake" in items:
            items.remove("retake")
    script_takes.finish(updated, doc)
    return doc, updated
