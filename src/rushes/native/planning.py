"""Whole rule and proposal passes. Python retains spelling, model checks and artifact construction."""

from __future__ import annotations

import json
import re

from .. import cold_open, phrases, salience
from ..util import norm_words
from . import library, text
from .exact import CARRY, _listed, _seconds

_REASONS = ("number", "turn", "emphasis", "punchline", "key_point", "none")


def _groups() -> list[str]:
    return [
        " ".join(sorted(g))
        for g in (
            phrases.FUNCTION_WORDS,
            phrases.FILLERS,
            phrases._JOINERS,
            phrases._NP_LEAD,
            phrases._HANGING,
            phrases._LY_NOUNS,
            phrases._WHEN,
            salience._NOT_SUPERLATIVE,
        )
    ]


def _clauses(line: str, words: list[str]) -> list:
    clauses = []
    for clause in phrases._CLAUSE.split(line):
        if clause.strip():
            tokens = phrases.tokens(clause)
            words.extend(tokens)
            clauses.append([(w.lower(), len(w)) for w in tokens])
    return clauses


def _ask(name: str, data: list) -> bytes | None:
    try:
        packed = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    except (TypeError, ValueError, OverflowError):
        return None
    return text(name, packed)


def _phrase(words: list, pick: list) -> str:
    i, a, b, _, _ = pick
    return phrases.sentence_case(" ".join(words[i][a:b]))


def package_phrase(lines: list[str]) -> tuple[str, str] | None:
    if library() is None or not _listed(lines) or any(type(s) is not str for s in lines):
        return None
    lines = [s for s in lines if s.strip()]
    words = [[] for _ in lines]
    rows = [[_clauses(s, words[i])] for i, s in enumerate(lines)]
    got = _ask("package_phrase", [CARRY, _groups(), rows])
    if got is None:
        return None
    p = json.loads(got)
    if not p:
        return phrases.NEUTRAL_TITLE, "no phrase of 3-8 words with content words at both ends" if lines else "no transcript"
    return _phrase(words, p), f"transcript phrase from sentence {p[3]} (score {p[4]:.2f})"


def _score(sid: int, state: tuple, ends: bool, score: float | None = None, below: bool = False) -> dict:
    (a, x, b, y), before, after = state
    base, reason = (b, y) if ends else (a, x)
    cues = before + (["ends a topic"] if ends else []) + after
    return {
        "id": sid,
        "score": 0 if not cues else base if score is None else score,
        "reason": "none" if below else _REASONS[reason],
        "cues": cues,
        "source": "rules",
    }


def rules(kept: list[dict], every: float, gap: float, chapters: list[dict] | None, states: list) -> tuple | None:
    """Keep the two possible end-of-topic scores for the pass after a checked proposal."""
    if library() is None or not _listed(kept):
        return None
    rows, words, nums = [], [], []
    try:
        chapter_ids = {c["id"] for c in chapters or []}
        for s in kept:
            line = s["text"]
            if type(line) is not str or type(s["id"]) is not int:
                return None
            raw = []
            numbers = salience._NUMBER_WORDS.findall(line)
            nums.append(numbers)
            rows.append(
                (
                    _seconds(s["t0"]),
                    _seconds(s["t1"]),
                    line.strip().lower(),
                    len(numbers),
                    s["id"] in chapter_ids,
                    _clauses(line, raw),
                )
            )
            words.append(raw)
        data = [
            CARRY,
            chapters is None,
            _seconds(every),
            _seconds(gap),
            _groups(),
            salience._TURN,
            salience._EMPHASIS,
            salience._KEY,
            rows,
        ]
    except (TypeError, AttributeError, KeyError, ValueError, OverflowError):
        return None
    if (got := _ask("plan_rules", data)) is None:
        return None
    p, starts, keys, scores = json.loads(got)
    if p:
        topic = (_phrase(words, p), f"transcript phrase from kept sentence {p[3]} (score {p[4]:.2f})")
    else:
        topic = ("", "no transcript phrase of 3-8 words with content words at both ends")
    if chapters is None:
        chapters = []
        for n, (i, span) in enumerate(starts, 1):
            title = "Intro" if n == 1 else _phrase(words, span) if span else f"Part {n}"
            chapters.append({"id": kept[i]["id"], "title": title})
    keywords = [norm_words(kept[i]["text"])[k] for i, k in keys]
    sal = []
    for i, (ends, values) in enumerate(scores):
        a, x, b, y, turn, emph, extra, key, dense = values
        before = [f"number: {n}" for n in dict.fromkeys(n.lower() for n in nums[i])][:3]
        before.extend(salience._TURN[j] for j in turn)
        emph_words = [salience._EMPHASIS[j] for j in emph] + [words[i][j] for j in extra]
        before.extend(emph_words[:3] or (["!"] if rows[i][2].endswith("!") else []))
        after = [salience._KEY[j] for j in key]
        if dense >= 2:
            after.append(f"{dense} keywords")
        state = ((a, x, b, y), before, after)
        states.append(state)
        sal.append(_score(kept[i]["id"], state, ends))
    return topic, chapters, keywords, sal


def proposal(kept: list[dict], starts: set[int], states: list, picks: dict, tier: str) -> list[dict] | None:
    if library() is None or not _listed(kept, states) or len(states) != len(kept):
        return None
    rows = []
    for i, s in enumerate(kept):
        end = i + 1 == len(kept) or kept[i + 1]["id"] in starts
        p = picks.get(s["id"])
        rows.append((end, bool(p), float(p["score"]) if p else states[i][0][0], states[i][0][2]))
    if (got := _ask("plan_proposal", [bool(picks), rows])) is None:
        return None
    sal = []
    for s, state, (ends, score, below) in zip(kept, states, json.loads(got), strict=True):
        sid = s["id"]
        if p := picks.get(sid):
            sal.append(
                {"id": sid, "score": score, "reason": "none" if below else p["reason"], "cues": ["model pick"], "source": tier}
            )
        else:
            sal.append(_score(sid, state, ends, score, below))
    return sal


def packaging(cands: list[dict], keywords: list[str], limit: int, lead: str, sents: list[str], tags: list[str]) -> tuple | None:
    if library() is None or not _listed(cands, keywords, sents, tags):
        return None
    try:
        rows = []
        for c in cands:
            t = c["title"]
            caps = sum(1 for w in t.split() if len(w) > 3 and w.isupper())
            weak = bool(re.search(r"\b(part \d+|tutorial|update|20\d\d)\b", t, re.I))
            rows.append((len(t), t[:40].lower(), t.strip().endswith("?"), caps, weak))
        first = " ".join(sents[:2])
        data = [limit, keywords[:3], rows, True] if lead else [limit, keywords[:3], rows, False, len(first)]
        got = _ask("package_copy", [*data, tags])
    except (KeyError, TypeError, AttributeError):
        return None
    if got is None:
        return None
    order, size, indices = json.loads(got)
    scored = []
    for i, bits, score in order:
        n = rows[i][0]
        reasons = (
            f"length {n}",
            "keyword in first 40 chars",
            "question ending",
            "shouting caps",
            "weak pattern",
            f"too long ({n})",
        )
        scored.append({**cands[i], "score": score, "why": [w for j, w in enumerate(reasons) if bits & (1 << j)]})
    return scored, lead or first[:size], [tags[i] for i in indices]


def opening(
    sents: list[dict], kept: set[int], out_at: dict, total: float, length: dict, scores: object, max_s: float
) -> tuple | None:
    if library() is None or not _listed(sents):
        return None
    try:
        sal = cold_open._scores(scores)
        groups = [
            " ".join(sorted(g)) for g in (cold_open._LEADS, cold_open._POINTS, cold_open._AFTER_THAT, cold_open.FUNCTION_WORDS)
        ]
        rows = []
        order = []
        for s in sents:
            i = int(s["id"])
            if i not in kept or i not in out_at:
                continue
            t = str(s["text"]).strip()
            rows.append(
                (
                    i,
                    _seconds(out_at[i]),
                    _seconds(length[i]),
                    float(sal.get(i, {"score": 0})["score"]),
                    bool(cold_open._END.search(t)),
                    bool(cold_open._BACK.search(t)),
                    [w.lower() for w in t.split()],
                )
            )
            order.append(i)
        got = _ask("opening", [True, groups, _seconds(total), _seconds(max_s), rows])
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    if got is None:
        return None
    first, count, top, late = json.loads(got)
    if not sal:
        return None, "no salience scores for this take"
    if first < 0:
        return (
            None,
            "no complete line that stands on its own is strong enough" if late else "the edit has nothing later than its opening",
        )
    ids = order[first : first + count]
    row = sal[order[top]]
    cues = ", ".join(str(c) for c in row.get("cues") or []) or str(row.get("reason", ""))
    dur = sum(length[i] for i in ids)
    return ids, f"salience {float(row['score']):.2f} ({cues}), {dur:.1f} s, stands on its own"


def named(phrase: str, words: list[dict], sents: list[dict], kept: set[int]) -> tuple | None:
    if library() is None or not _listed(words, sents):
        return None
    try:
        owner = [-1] * len(words)
        for s in sents:
            a, b = int(s["w0"]), int(s["w1"]) + 1
            i = int(s["id"])
            if not 0 <= a <= b <= len(words) or i < 0:
                return None
            owner[a:b] = [i if i in kept else -1] * (b - a)
        rows = [(w["w"].lower(), owner[i]) for i, w in enumerate(words)]
        got = _ask("opening", [False, [w.lower() for w in phrase.split()], rows])
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    return None if got is None else (json.loads(got) or None,)
