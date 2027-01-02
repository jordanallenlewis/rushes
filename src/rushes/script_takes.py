"""The best take of each scripted line (``retakes.script``), over one recording or several joined clips.

Pure: words, sentences and clip spans in, a plan out. Split pairs of complete lines first. Each remaining sentence goes to the script line it shares most words with;
neighbouring sentences of one clip that carry the line on are one attempt, and a line started again is the next one. An
attempt is complete when it has nearly all of the line's words and reaches its end. In English, prefer attempts
whose numbers, dates and negation match the script. Within that group, use ``mode``:

- ``last`` (default): the last complete attempt, as a speaker who says a line again means the new one.
- ``best``: the complete attempt with the best score: completeness, less fillers, restarts, other words, long pauses and
  an uneven level. Equal scores: the last one.

With no complete attempt the fullest one is taken, and ``why`` says so. A choice in edits.json ``takes``
(``{line, t}``: a moment inside the attempt) wins. Speech that matches no line is left to the other rules.

Invariants:
- A sentence can carry two independently chosen lines. Test: tests/test_script_takes.py::test_two_lines_in_one_sentence_can_be_chosen_independently
- One attempt per line is chosen, by the rule or by the edits. Test: tests/test_script_takes.py::test_the_expected_take_of_every_line
- A choice in edits.json holds on every run. Test: tests/test_script_takes.py::test_a_take_set_in_edits_survives_a_new_run
- A chosen instruction overrides editor talk. Test: tests/test_protected_speech.py::test_chosen_instruction_overrides_editor_flag
- Matching facts outrank delivery and order. Test: tests/test_protected_speech.py::test_script_facts_beat_order_and_score
"""

from __future__ import annotations

from difflib import SequenceMatcher

import numpy as np

from . import protected_speech
from .trims import detect, is_filler, norm

MODES = ("last", "best")
MIN_SHARE = 0.6  # a sentence belongs to a line when this share of its words is the line's
MIN_WORDS = 3  # and at least this many (a shorter one only when it is the line's opening)
COMPLETE = 0.8  # this share of the line's words said, its end included: the recogniser mishears a word now and then
END_WORDS = 2  # the end is said when one of the last this many words is
LONG_PAUSE_S = 0.6
STEADY_DB = 6.0  # word levels vary this much in an even delivery
COSTS = {"fillers": 0.05, "restarts": 0.1, "extra": 0.03, "long_pauses": 0.05}
UNEVEN_COST = 0.02  # per dB over STEADY_DB


def read_lines(text: str) -> list[str]:
    """The script's lines: one per text line, without blank lines and ``#`` comments."""
    return [" ".join(x.split()) for x in text.splitlines() if x.strip() and not x.lstrip().startswith("#")]


def _tokens(text: str, lang: str) -> list[str]:
    return [n for w in text.split() if (n := norm(w)) and not is_filler(w, lang)]


def _hits(said: list[str], line: list[str]) -> list[int]:
    """The positions of ``line`` that ``said`` has, in order."""
    blocks = SequenceMatcher(None, said, line, autojunk=False).get_matching_blocks()
    return [b.b + k for b in blocks for k in range(b.size)]


def _line_of(said: list[str], lines: list[list[str]]) -> tuple[int, list[int]] | None:
    best = None
    for n, line in enumerate(lines):
        hits = _hits(said, line)
        if not hits or len(hits) < MIN_SHARE * len(said):
            continue
        opening = len(hits) >= 2 and hits == list(range(len(said)))  # "The mirror-": a start given up at once
        if len(hits) < min(MIN_WORDS, len(line)) and not opening:
            continue
        rank = (len(hits), len(hits) / len(line))
        if best is None or rank > best[0]:
            best = (rank, n, hits)
    return None if best is None else (best[1], best[2])


def _measure(ws: list[dict], line: list[str], env: np.ndarray | None, lang: str) -> dict:
    said = _tokens(" ".join(w["w"] for w in ws), lang)
    hits = _hits(said, line)
    coverage = len(hits) / len(line)
    again = [c for c in detect(ws, lang, fillers=False) if c["reason"] != "filler"]
    repeated = sum(int(c["w1"]) - int(c["w0"]) + 1 for c in again)
    out = {
        "coverage": round(coverage, 3),
        "complete": coverage >= COMPLETE and hits[-1] >= len(line) - END_WORDS,
        "fillers": sum(is_filler(w["w"], lang) for w in ws),
        "restarts": len(again),
        "extra": max(0, len(said) - len(hits) - repeated),
        "long_pauses": sum(float(b["t0"]) - float(a["t1"]) > LONG_PAUSE_S for a, b in zip(ws, ws[1:])),
        "level_spread_db": None,
    }
    if env is not None and len(env):
        levels = [
            env[round(float(w["t0"]) * 100) : max(round(float(w["t0"]) * 100) + 1, round(float(w["t1"]) * 100))] for w in ws
        ]
        peaks = [float(np.percentile(x, 80)) for x in levels if len(x)]
        out["level_spread_db"] = round(float(np.std(peaks)), 1) if peaks else None
    uneven = max(0.0, (out["level_spread_db"] or 0.0) - STEADY_DB)
    out["score"] = round(coverage - sum(cost * out[k] for k, cost in COSTS.items()) - UNEVEN_COST * uneven, 3)
    return out


def _parts(s: dict, words: list[dict], lines: list[list[str]], lang: str):
    """Split only when two complete lines explain more words than one. Keep the original sentence id."""
    ids = [i for i in range(s["w0"], s["w1"] + 1) if _tokens(words[i]["w"], lang)]
    said = [norm(words[i]["w"]) for i in ids]
    if not said:
        return
    whole = _line_of(said, lines)
    best = len(whole[1]) if whole else 0
    if best == len(said):
        yield s, whole
        return
    pair = None
    # Either half can supply the boundary when the recogniser missed a word in the other.
    for i in sorted({len(line) for line in lines} | {len(said) - len(line) for line in lines}):
        if not 0 < i < len(said):
            continue
        left, right = _line_of(said[:i], lines), _line_of(said[i:], lines)
        if not left or not right or left[0] == right[0]:
            continue
        if any(len(h) < COMPLETE * len(lines[n]) or h[-1] < len(lines[n]) - END_WORDS for n, h in (left, right)):
            continue
        score = len(left[1]) + len(right[1])
        if score > best:
            pair, best = (ids[i], left, right), score
    if not pair:
        yield s, whole
        return
    mid, left, right = pair
    yield s | {"w1": mid - 1, "t1": words[mid - 1]["t1"]}, left
    yield s | {"w0": mid, "t0": words[mid]["t0"]}, right


def _attempts(
    sents: list[dict], words: list[dict], lines: list[list[str]], clips: list[dict], lang: str
) -> tuple[list[dict], list[int]]:
    """``({line, clip, sids}, sentences of no line)``, in the order they are said."""

    def clip_of(s: dict) -> int:
        mid = (float(s["t0"]) + float(s["t1"])) / 2
        return next((k for k, c in enumerate(clips) if float(c["t0"]) <= mid < float(c["t1"])), 0)

    out: list[dict] = []
    other: list[int] = []
    parts = (part for sent in sents for part in _parts(sent, words, lines, lang))
    for s, got in parts:
        if got is None:
            other.append(int(s["id"]))
            out.append({"line": None, "sids": []})  # something else was said: the line is not carried on after it
            continue
        n, hits = got
        clip, last = clip_of(s), out[-1] if out else None
        if last is not None and last["line"] == n and last["clip"] == clip and hits[0] > last["end"]:
            last["sids"].append(int(s["id"]))
            last["end"] = hits[-1]
            last["w1"] = s["w1"]
        else:
            out.append({"line": n, "clip": clip, "sids": [int(s["id"])], "end": hits[-1], "w0": s["w0"], "w1": s["w1"]})
    return [a for a in out if a["line"] is not None], other


def _why(a: dict, mode: str, mixed: bool) -> str:
    if mixed:
        return "The facts match the script." + ("" if a["complete"] else f" This take covers {a['coverage']:.0%} of the line.")
    if not a["complete"]:
        return f"no complete take; the fullest one ({a['coverage']:.0%} of the line)"
    parts = [
        f"{a[k]} {one if a[k] == 1 else many}"
        for k, one, many in (
            ("fillers", "filler", "fillers"),
            ("restarts", "restart", "restarts"),
            ("extra", "other word", "other words"),
            ("long_pauses", "long pause", "long pauses"),
        )
        if a[k]
    ]
    if (a["level_spread_db"] or 0.0) > STEADY_DB:
        parts.append("uneven level")
    which = "last complete take" if mode == "last" else f"best complete take (score {a['score']:.2f})"
    return f"{which}; {', '.join(parts) or 'clean'}"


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
) -> dict:
    """``{pick, lines, off_script, in_order}``. Each line: ``{line, text, attempts, chosen, runner_up, by, why}`` with
    ``chosen`` and ``runner_up`` indices into its attempts (None: there is none). ``clips``: ``{file, t0, t1}`` of the
    joined files; ``takes``: edits.json's choices; ``env``: the voice's level per 10 ms (dB)."""
    lines = [_tokens(x, lang) for x in script]
    found, other = _attempts(sents, words, lines, clips or [], lang)
    rows, starts = [], []
    for n, text in enumerate(script):
        attempts = []
        for a in found:
            if a["line"] != n:
                continue
            ws = words[a["w0"] : a["w1"] + 1]
            attempts.append(
                {
                    "clip": clips[a["clip"]]["file"] if clips else None,
                    "t": round(float(ws[0]["t0"]), 3),
                    "t1": round(float(ws[-1]["t1"]), 3),
                    "sids": a["sids"],
                    "w0": a["w0"],
                    "w1": a["w1"],
                    "text": " ".join(w["w"] for w in ws),
                    **_measure(ws, lines[n], env, lang),
                }
            )

        agrees = [True] * len(attempts)
        if len(attempts) > 1 and (lang or "en").split("-")[0].lower() == "en":
            # The first three groups are numbers, dates and negation.
            expected = protected_speech.facts(protected_speech.tokens(text))[:3]
            agrees = [protected_speech.facts(protected_speech.tokens(a["text"]))[:3] == expected for a in attempts]

        def rank(k: int, attempts: list[dict] = attempts, agrees: list[bool] = agrees) -> tuple:
            a = attempts[k]
            if not a["complete"]:
                return (agrees[k], False, a["coverage"], k)
            return (agrees[k], True, a["score"] if mode == "best" else 0.0, k)

        order = sorted(range(len(attempts)), key=rank, reverse=True)
        row = {"line": n + 1, "text": text, "attempts": attempts, "chosen": None, "runner_up": None, "by": "rule"}
        row["why"] = "never said"
        if order:
            row["chosen"], row["why"] = order[0], _why(attempts[order[0]], mode, any(agrees) and not all(agrees))
        if want := next((t for t in takes or [] if int(t["line"]) == n + 1), None):
            at = float(want["t"])
            k = next((k for k, a in enumerate(attempts) if a["t"] - 0.05 <= at <= a["t1"] + 0.05), None)
            if k is None:
                row["why"] += f"; edits.json takes names {at:g} s, where no take of this line is"
            else:
                row |= {"chosen": k, "by": "edits", "why": "set in edits.json"}
        row["runner_up"] = next((k for k in order if k != row["chosen"]), None)
        if row["chosen"] is not None:
            starts.append(attempts[row["chosen"]]["t"])
        rows.append(row)
    return {"pick": mode, "lines": rows, "off_script": other, "in_order": starts == sorted(starts)}


def apply(flags: dict[int, list[str]], doc: dict) -> None:
    """Drop unchosen takes unless the same sentence carries a chosen line."""
    chosen, rejected = set(), set()
    for row in doc["lines"]:
        for k, a in enumerate(row["attempts"]):
            (chosen if k == row["chosen"] else rejected).update(a["sids"])
    for sid in rejected - chosen:
        flags[sid].append("other_take")
    for sid in chosen:
        if "retake" in flags[sid]:
            flags[sid].remove("retake")
    finish(flags, doc)


def finish(flags: dict[int, list[str]], doc: dict) -> None:
    """An explicit choice wins over an automatic editor label, including one from an earlier pass."""
    for row in doc["lines"]:
        if row["by"] == "edits":
            for sid in row["attempts"][row["chosen"]]["sids"]:
                if "editor" in flags[sid]:
                    flags[sid].remove("editor")


def table(doc: dict) -> list[str]:
    """The plan as text rows: line, attempts, the take, why, and the runner-up (``t`` is what edits.json takes)."""

    def name(a: dict) -> str:
        return (f"{a['clip']} " if a["clip"] else "") + f"t={a['t']:.2f}"

    rows = [("line", "attempts", "take", "why", "runner-up")]
    for row in doc["lines"]:
        pick, second = (None if row[k] is None else row["attempts"][row[k]] for k in ("chosen", "runner_up"))
        text = row["text"] if len(row["text"]) <= 40 else row["text"][:39].rstrip() + "…"
        rows.append(
            (
                f"{row['line']} {text}",
                str(len(row["attempts"])),
                name(pick) if pick else "-",
                row["why"],
                name(second) if second else "-",
            )
        )
    width = [max(len(r[k]) for r in rows) for k in range(5)]
    return ["  ".join(c.ljust(w) for c, w in zip(r, width)).rstrip() for r in rows]
