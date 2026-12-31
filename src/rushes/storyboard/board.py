"""The storyboard document (``rushes.storyboard/1``): beats, what they show, why, and how it reads as text.

``units`` cuts the words of the light read into the smallest parts worth choosing: a sentence, or a clause of a long
one. A *plan* says which units stay, in which order, where a beat begins and what each beat shows. ``lay_out`` turns
units and plan into the document. Rules and models only ever change the plan; everything a person sees is computed here,
from the recording's own words and times.

Invariants:
- Keep the words, pauses and edges of mixed and unconfirmed speech. Test: tests/test_keep_speech.py::test_mixed_board
- Keep speech the aligner heard under a filler. Test: tests/test_storyboard_board.py::test_the_storyboard_keeps_speech_under_a_filler_mark
- The same read, plan and profile give the same bytes. Test: tests/test_storyboard_board.py::test_same_input_same_bytes
- A beat is never longer than 12 s unless one part cannot be split, and then it says so. Test: tests/test_storyboard_board.py::test_no_beat_over_twelve_seconds_without_a_reason
- A kept beat only holds words that were said, in the order they were said in that beat. Test: tests/test_storyboard_board.py::test_words_are_never_invented_or_reordered
- The sketch never opens where the final check would refuse it, nor ends in running speech, when another place is in reach. Test: tests/test_storyboard_edges.py::test_the_sketch_opens_and_ends_where_the_sound_allows_it
- A taste that cuts by silence, or not at all, keeps its pauses, and the storyboard is as long as the video.
  Test: tests/test_storyboard_cutting.py::test_the_storyboard_shows_the_length_of_the_video
- A thumbnail always comes from the light read. Test: tests/test_storyboard_promise.py::test_a_thumbnail_is_a_still_of_the_light_read
- A rule is never given as a reason. Test: tests/test_storyboard_board.py::test_a_rule_is_not_a_reason
"""

from __future__ import annotations

import re
import textwrap
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .. import broll, languages, loud_moments, pace_fit, trims
from ..cut_spans import minus
from ..decision_id import decision_key, ms, rev_of
from ..edges import SOURCE_ENDS
from ..phrases import is_function
from . import in_time

BEAT_MIN_S, BEAT_GOOD_S, BEAT_MAX_S = 4.0, 9.0, 12.0
BEAT_LONG_S = 6.5  # from here on two beats are better than one, where the words allow a break
UNIT_S = 5.0  # a sentence longer than this is offered in clauses
UNIT_MIN_S = 1.4
UNCLEAR_MIN_S = 0.5  # what a loud moment leaves of speech nobody understood is a part from this length on
LOOK_MIN_S, LOOK_MAX_S = 2.0, 6.0  # beats without speech
JOINS = ("cut", "dissolve")  # what the render can put between two shots of the recording
CLIP_JOINS = ("cut", "dissolve", "dip", "whip", "zoom", "slide")  # and into or out of an insert
_END = re.compile(r"[.?!…][\"')\]]*$")
_CLAUSE = re.compile(r"[,;:—–][\"')\]]*$")
_TURN = {"and", "but", "so", "because", "which", "when", "while", "or", "then", "if", "although", "though", "until"}
_LEAD = {"and", "but", "so", "or", "well", "okay", "ok", "alright", "um", "uh", "yeah", "now", "then"}
_TIE = set(
    "the a an of to in on at my your our their his her its is are was were be been have has had do does did very really "
    "with for by from as that this than like just not can could will would should may might must i we you he she they it "
    "im its so and but or because when which if".split()
)  # a line never stops after one of these


# ------------------------------------------------------------------------------------------------------------- units
STUMBLE_GAP_S = 0.15  # the pause left where a stumble went, half of it on each side


def own_cutting(prof: Any) -> str:
    """How the profile cuts when that is not by the words: "none" keeps every pause, "silence" cuts the quiet ones."""
    engine = str(prof.get("cut.engine", "words"))
    return engine if engine in ("none", "silence") else ""


Quiet = Callable[[float, float], tuple[float, float]]  # the stretch that goes between two times; an empty one: nothing


def _quiet(r: dict, cutting: str) -> Quiet | None:
    """What a taste that does not cut by the words takes out of a pause: the longest quiet stretch in it, or nothing."""
    if not cutting:
        return None
    rows = r.get("quiet") or [] if cutting == "silence" else []
    return lambda a, b: max(((max(a, x), min(b, y)) for x, y in rows), key=lambda s: s[1] - s[0], default=(a, a))


def _played(words: list[dict], idx: list[int], max_pause: float, quiet: Quiet | None = None) -> tuple[float, list[list[float]]]:
    """Seconds the words ``idx`` play for, and the spans inside them that are taken out."""
    out, gone = 0.0, []
    for k, i in enumerate(idx):
        w = words[i]
        out += w["t1"] - w["t0"]
        if k:
            gap = w["t0"] - words[idx[k - 1]]["t1"]
            skipped = i - idx[k - 1] > 1
            if quiet is not None:
                a, b = quiet(words[idx[k - 1]]["t1"], w["t0"])
                cut = b - a if b - a > 0.05 else 0.0
                out += max(0.0, gap - cut)
                gone += [[round(a, 2), round(b, 2)]] if cut else []
                continue
            keep = min(gap, STUMBLE_GAP_S if skipped else max_pause)
            out += max(0.0, keep)
            if gap - keep > 0.05:
                a = words[idx[k - 1]]["t1"] + keep / 2
                gone.append([round(a, 2), round(a + gap - keep, 2)])
    return round(out, 2), gone


def _clean(words: list[dict], idx: list[int]) -> str:
    """The words as a person would write them down: a dash or comma left alone by a cut stumble goes."""
    said = [words[i]["w"] for i in idx]
    for k in range(1, len(said)):
        if idx[k] - idx[k - 1] > 1:  # a stumble went: its comma goes with it
            said[k - 1] = said[k - 1].rstrip(",-–—") or said[k - 1]
    for k in range(1, len(said)):  # a capital the recogniser put in the middle of a sentence
        if not _END.search(said[k - 1]) and said[k] != "I" and not said[k].startswith("I'") and is_function(said[k]):
            said[k] = said[k][:1].lower() + said[k][1:]
    text = " ".join(said)
    text = re.sub(r"\s+([,.?!;:])", r"\1", text)
    text = re.sub(r"([,;:]) *(?=[,;:.?!])", "", text)
    return re.sub(r"[,\s-]+$", "", text) if text.rstrip().endswith((",", "-")) else text.strip()


def removed_words(row: dict, sents: list[dict], prof: Any) -> set[int]:
    """The stumbles the profile takes out (``cut.fillers``, ``cut.repeats``, ``cut.false_starts``)."""
    keys = {"filler": "cut.fillers", "repeat": "cut.repeats", "false_start": "cut.false_starts"}
    kinds = {k for k, key in keys.items() if prof.get(key, "keep") == "remove"}
    if not kinds or not row["words"] or languages.base(row.get("language")) != "en":
        return set()
    sent_of = {i: s["id"] for s in sents for i in range(s["w0"], s["w1"] + 1)}
    found = trims.detect(row["words"], "en", extra_fillers=list(prof.get("cut.filler_words") or []), sent_of=sent_of)
    return {
        i
        for t in found
        if t["reason"] in kinds and not trims.word_under_filler(row["words"], t)
        for i in range(t["w0"], t["w1"] + 1)
    }


def _split(words: list[dict], idx: list[int], edges: list[float], *most: Any) -> list[list[int]]:
    """A long sentence in clauses: at commas, breaths and turns ("but", "which") and where the picture changes."""
    long = _played(words, idx, *most)[0]
    best = None
    for k in range(1, len(idx)):
        left, right = words[idx[k - 1]], words[idx[k]]
        gap = right["t0"] - left["t1"]
        a, b = _played(words, idx[:k], *most)[0], _played(words, idx[k:], *most)[0]
        if min(a, b) < UNIT_MIN_S or (k + 1 < len(idx) and broll.norm(left["w"]) in _TIE):
            continue
        turn = broll.norm(right["w"]) in _TURN
        clause = bool(_CLAUSE.search(left["w"]))
        if not (clause or turn or gap >= 0.35) and long <= BEAT_GOOD_S:
            continue
        picture = any(left["t1"] - 0.4 <= e <= right["t0"] + 0.4 for e in edges)
        score = 1.2 * clause + min(gap, 0.8) + 0.7 * turn - 1.2 * abs(a - b) / long + 0.8 * picture
        if best is None or score > best[0]:
            best = (score, k, picture)
    if best is None or (long <= UNIT_S and not best[2]):
        return [idx]
    k = best[1]
    return [*_split(words, idx[:k], edges, *most), *_split(words, idx[k:], edges, *most)]


def units_of(look: dict, prof: Any) -> list[dict]:
    """Every part of the material that can be kept, dropped or moved, numbered from 1 in the order of the recordings.
    ``flag`` marks what the rules leave out: a retake, talk to the editor, a pure filler or a line cut off at the end."""
    from .. import speech_text
    from ..stages.retakes import flag_sentences  # noqa: PLC0415
    from ..stages.transcribe import sentences_from_words  # noqa: PLC0415

    out: list[dict] = []
    start = 0.0
    talk = [r for r in look["files"] if r["role"] == "talk"]
    # Just as in the full edit, one uncertain recording protects the whole
    # sequence. Neither a shorter target nor a model may override that.
    preserve = any(languages.base(r.get("language")) != "en" for r in talk)
    # A taste that does not cut by the words leaves nothing out here either: no retake, no stumble, and no sound between
    # the words, which plays on with them.
    cutting = "" if preserve else own_cutting(prof)
    max_pause = float("inf") if preserve else float(prof.get("cut.max_pause", 0.9))
    for r in look["files"]:
        r["start"] = round(start, 3)
        start += float(r["duration"]) or 5.0
    look.pop("pause_limit", None)
    if not preserve and (limit := pace_fit.nearest(prof, lambda x: _pace(talk, x))) is not None:
        max_pause = look["pause_limit"] = limit  # the cut keeps to it once the storyboard is approved
    for r in talk:
        words, most = r["words"], (max_pause, _quiet(r, cutting))
        sents = sentences_from_words(words, float(prof.get("transcribe.sentence_gap", 1.6)), None, r.get("language") or "")
        flags = flag_sentences(
            sents, set(prof.get("retakes.filler_words") or []), prof.get("retakes.editor_phrases") or [],
            int(prof.get("retakes.min_shared_words", 3)),
        ) if not preserve and not cutting and prof.get("retakes.enabled", True) else {}  # fmt: skip
        gone = set() if preserve or cutting else removed_words(r, sents, prof)
        # a recording that stops right after the sentence cuts nothing off: that ending stays, and the page mentions it
        no_start, no_end = (
            {int(k) for k, why in (r.get("edges") or {}).get(side, {}).items() if why != SOURCE_ENDS}
            for side in ("starts", "ends")
        )
        edges = [s["t0"] for s in r["shots"][1:]]
        for s in sents:
            idx = [i for i in range(s["w0"], s["w1"] + 1) if i not in gone]
            if not idx:
                continue
            reasons = flags.get(s["id"]) or []
            if "filler" in reasons and trims.word_under_filler(words, s):
                reasons.remove("filler")
            flag = reasons[0] if reasons else None
            if not preserve and not cutting and s is sents[-1] and not _END.search(words[idx[-1]]["w"]):
                flag = flag or "cut_off"
            whole = [idx] if cutting else _apart(words, idx, r.get("unclear") or [])
            parts = whole if flag else [p for w in whole for p in _split(words, w, edges, *most)]
            for n, part in enumerate(parts):
                played, trimmed = _played(words, part, *most)
                a, b = words[part[0]]["t0"], words[part[-1]]["t1"]
                before = words[part[0] - 1]["t1"] if part[0] else 0.0
                out.append(
                    {
                        "file": r["name"], "t0": round(a, 3), "t1": round(b, 3), "s": played, "idx": part, "trims": trimmed,
                        "text": speech_text.join(words[i] for i in part) if preserve else _clean(words, part),
                        "sentence": (r["name"], s["id"]), "first": n == 0,
                        "last": n == len(parts) - 1, "pause": round(a - before, 2), "flag": flag, "rank": round(r["start"] + a, 3),
                    }
                    | ({"no_start": bad} if (bad := [k for k, i in enumerate(part[:4]) if i in no_start]) else {})
                    | ({"no_end": True} if part[-1] in no_end else {})
                )  # fmt: skip
        said = [u for u in out if u["file"] == r["name"]]
        if cutting and said:
            _with_pauses(said, most[1])
            continue
        out += _loud(r, said)
        out += _unclear(r)
    if speaks(out):
        out.sort(key=lambda u: u["rank"])
    else:
        out = _looks(look, prof)
    for n, u in enumerate(out, 1):
        if preserve:
            u.update(preserve=True, flag=None)
        u["n"] = n
        u["shot"] = shot_at(look, u["file"], u["t0"], u["t1"])
    return out


def _pace(talk: list[dict], limit: float) -> float:
    """Cuts a minute when every pause longer than ``limit`` is one."""
    cuts, seconds = max(0, len(talk) - 1), 0.0
    for r in talk:
        words = r["words"]
        gaps = [max(0.0, b["t0"] - a["t1"]) for a, b in zip(words, words[1:])]
        cuts += sum(g > limit for g in gaps)
        seconds += sum(w["t1"] - w["t0"] for w in words) + sum(min(g, limit) for g in gaps)
    return pace_fit.per_minute(cuts, seconds)


def _with_pauses(said: list[dict], quiet: Quiet) -> None:
    """Each part with what stays of the pause after it, so that the storyboard is as long as the video."""
    for a, b in zip(said, said[1:]):
        t0, t1 = quiet(a["t1"], b["t0"]) if b["t0"] > a["t1"] else (0.0, 0.0)
        a["s"] = round(a["s"] + max(0.0, b["t0"] - a["t1"]) - (t1 - t0 if t1 - t0 > 0.05 else 0.0), 2)
        if t1 - t0 > 0.05:
            a["trims"] = [*a["trims"], [round(t0, 2), round(t1, 2)]]
        a["t1"] = max(a["t1"], b["t0"])


def speaks(units: list[dict]) -> bool:
    """Whether anybody speaks in the material. A part without words may stand among the spoken ones: a loud moment."""
    return any(u["text"] for u in units)


def _loud(r: dict, said: list[dict]) -> list[dict]:
    """The loud moments nobody talks over, each a part of its own; what the cut would not play of them is left out: the rest
    of a long one, and one between two lines (of ``said``) that are left out themselves."""
    out = []
    for m in r.get("loud") or []:
        near = [u for u in said if u["t1"] <= m["kept"][0] + 0.5][-1:] + [u for u in said if u["t0"] >= m["kept"][1] - 0.5][:1]
        around = "around" if near and all(u["flag"] for u in near) else None
        for t0, t1, why in sorted([(*m["kept"], None), *map(tuple, m["rest"])], key=lambda x: x[0]):
            flag = around if why is None else "black" if why == loud_moments.BLACK else "more"
            out.append(
                {
                    "file": r["name"], "t0": round(t0, 3), "t1": round(t1, 3), "s": round(t1 - t0, 2), "idx": [], "trims": [],
                    "text": "", "sentence": None, "first": True, "last": True, "pause": 0.0, "flag": flag, "loud": True,
                    "rank": round(r["start"] + t0, 3),
                }
            )  # fmt: skip
    return out


def _apart(words: list[dict], idx: list[int], unclear: list[list[float]]) -> list[list[int]]:
    """The words of a sentence before and after each stretch nobody understood: it is a part between them, in its place."""
    middles = [(a + b) / 2 for a, b in unclear]
    out: list[list[int]] = [[]]
    for i in idx:
        if out[-1] and any(words[out[-1][-1]]["t0"] < m < words[i]["t1"] for m in middles):
            out.append([])
        out[-1].append(i)
    return out


def _unclear(r: dict) -> list[dict]:
    """Where somebody speaks and no words were understood: a part of its own, left out with the reason, so that it can be
    listened to and brought back. What is a loud moment in it is a part already; what is left around it is a part each."""
    loud = [(float(a), float(b)) for m in r.get("loud") or [] for a, b in (m["kept"], *(x[:2] for x in m["rest"]))]
    left = [s for a, b in r.get("unclear") or [] for s in minus([(a, b)], loud) if s[1] - s[0] >= UNCLEAR_MIN_S]
    return [
        {
            "file": r["name"], "t0": round(a, 3), "t1": round(b, 3), "s": round(b - a, 2), "idx": [], "trims": [], "text": "",
            "sentence": None, "first": True, "last": True, "pause": 0.0, "flag": "unclear", "rank": round(r["start"] + a, 3),
        }
        for a, b in left
    ]  # fmt: skip


def not_understood(r: dict, most: int = 3) -> str:
    """Where in a recording speech was not understood, in words, or nothing."""
    at = [clock_text(a) for a, _ in r.get("unclear") or []]
    more = f" and {len(at) - most} more" if len(at) > most else ""
    return f"Somebody speaks in {r['name']} at {', '.join(at[:most])}{more}, but the words were not understood." if at else ""


def _looks(look: dict, prof: Any) -> list[dict]:
    """No speech: one part per shot worth seeing, its calmest-to-liveliest stretch, 2 to 6 s; where something loud happens
    in the shot, one of its parts is that."""
    out = []
    most = min(LOOK_MAX_S, max(LOOK_MIN_S, float(prof.get("cut.shot_max_s", LOOK_MAX_S))))
    for r in look["files"]:
        if r["role"] not in ("footage", "still", "screen"):
            continue
        for s in r["shots"]:
            still = r["role"] == "still"
            length = 3.0 if still else s["t1"] - s["t0"]
            flag = "empty" if s["empty"] else "short" if length < 1.0 else None
            n = 1 if still or length < 3 * most else min(4, int(length // (3 * most)) + 1)
            part = length / n
            hold = min(part, most) if still or part <= most else most
            starts = [0.0 if still else s["t0"] + k * part + (part - hold) / 2 for k in range(n)]
            event = next((m["kept"][0] for m in r.get("loud") or [] if s["t0"] <= m["kept"][0] < s["t1"] - 1.0), None)
            if event is not None:
                k = min(n - 1, int((event - s["t0"]) / part))
                starts[k] = max(s["t0"], min(event, s["t1"] - hold))
            for a in starts:  # a long shot offers several moments
                out.append(
                    {
                        "file": r["name"], "t0": round(a, 3), "t1": round(a + hold, 3), "s": round(hold, 2), "idx": [],
                        "trims": [], "text": "", "sentence": None, "first": True, "last": True, "pause": 0.0, "flag": flag,
                        "rank": round(r["start"] + a, 3), "motion": s["motion"],
                        **({"loud": True} if event is not None and a <= event + hold / 2 < a + hold else {}),
                    }
                )  # fmt: skip
    return out


def shot_at(look: dict, file: str, t0: float, t1: float) -> int | None:
    """The shot (its number in the whole material, see ``number_shots``) that fills most of a stretch of a file."""
    row = next((r for r in look["files"] if r["name"] == file), None)
    best = max(row["shots"] if row else [], key=lambda s: min(t1, s["t1"]) - max(t0, s["t0"]), default=None)
    return best.get("n") if best else None


def number_shots(look: dict) -> dict[int, dict]:
    """Number every shot of the material from 1; the number is how rules and models name a picture."""
    out: dict[int, dict] = {}
    for r in look["files"]:
        for s in r["shots"]:
            s["n"], s["file"] = len(out) + 1, r["name"]
            s["role"] = r["role"]
            out[s["n"]] = s
    return out


# -------------------------------------------------------------------------------------------------------------- plan
@dataclass
class Plan:
    """What was decided. Units are named by number, a beat by the number of its first unit."""

    drop: dict[int, str] = field(default_factory=dict)  # unit -> why it is left out
    order: list[int] = field(default_factory=list)  # kept units, as they play
    starts: set[int] = field(default_factory=set)  # units where an idea begins
    fixed: bool = False  # ``starts`` are the beats, not only a wish
    notes: dict[int, dict] = field(default_factory=dict)  # beat -> {title, why, seen, join, card, push}
    chapters: dict[int, str] = field(default_factory=dict)
    title: str = ""
    promise: str = ""  # the strongest true thing in the recordings, which title and opening were chosen for
    alternative_titles: list[str] = field(default_factory=list)
    thumbnail: dict | None = None
    openings: list[dict] = field(default_factory=list)  # {first, heard, how, why}: the openings that were compared
    opening: int | None = None  # the part it opens on; with a line that plays twice, where that line is from
    waiting: bool = False
    guess: str = ""
    point: str = ""
    spelling: dict[str, str] = field(default_factory=dict)  # as heard -> as written
    by: str = "rules"
    problem: str = ""

    def copy(self) -> Plan:
        import copy  # noqa: PLC0415

        return copy.deepcopy(self)


def group(units: dict[int, dict], plan: Plan) -> list[list[int]]:
    """The kept units in beats of one idea, 4 to 9 s where the words allow it and never over 12 s: the cheapest way to
    cut the row, where a break is cheap at a sentence end, a pause, another picture or a wished start."""
    row = [n for n in plan.order if n not in plan.drop]
    if not row:
        return []
    if plan.fixed:
        out: list[list[int]] = []
        for n in row:
            if not out or n in plan.starts or _alone(units[n]) or _alone(units[out[-1][-1]]) or _parted(units, out[-1][-1], n):
                out.append([n])
            else:
                out[-1].append(n)
        return [b for g in out for b in _fit(units, g)]
    return _best(units, row, plan.starts)


def _alone(u: dict) -> bool:
    """Without words every part is a beat of its own."""
    return not u["text"]


def _parted(units: dict[int, dict], a: int, b: int) -> bool:
    """Speech that nobody understood lies between two parts: they stay two beats, so that it can come back in its place."""
    return any(units[n]["flag"] == "unclear" for n in range(a + 1, b) if n in units)


def _length(units: dict[int, dict], part: list[int], pause: float = 0.35) -> float:
    return sum(units[n]["s"] for n in part) + sum(
        min(max(0.0, units[b]["t0"] - units[a]["t1"]), float("inf") if units[a].get("preserve") else pause)
        for a, b in zip(part, part[1:])
        if b == a + 1
    )


def _fit(units: dict[int, dict], part: list[int]) -> list[list[int]]:
    return [part] if _length(units, part) <= BEAT_MAX_S or len(part) == 1 else _best(units, part, set())


def _best(units: dict[int, dict], row: list[int], starts: set[int]) -> list[list[int]]:
    cost = [0.0] + [float("inf")] * len(row)
    back = [0] * (len(row) + 1)
    for j in range(1, len(row) + 1):
        for i in range(j - 1, -1, -1):
            part = row[i:j]
            s = _length(units, part)
            if s > BEAT_MAX_S and len(part) > 1:
                break
            if len(part) > 1 and (_alone(units[part[0]]) or _alone(units[part[1]])):
                break
            if any(units[b]["file"] != units[a]["file"] or b < a or _parted(units, a, b) for a, b in zip(part, part[1:])):
                break
            c = cost[i] + max(0.0, BEAT_MIN_S - s) * 0.9 + max(0.0, s - BEAT_LONG_S) * 0.5
            if i:
                a, b = units[row[i - 1]], units[row[i]]
                c += 0.0 if a["last"] else 1.2 if _CLAUSE.search(a["text"]) or first_word(b["text"]) in _TURN else 3.0
                c -= 1.6 * (a["shot"] != b["shot"]) + 0.4 * (b["pause"] > 1.0)
                if starts:
                    c += -1.2 if row[i] in starts else 0.8
            if starts:
                c += 0.8 * sum(n in starts for n in part[1:])
            if c < cost[j]:
                cost[j], back[j] = c, i
    out, j = [], len(row)
    while j:
        out.append(row[back[j] : j])
        j = back[j]
    return out[::-1]


# ---------------------------------------------------------------------------------------------------------- document
def spell(text: str, spelling: dict[str, str]) -> str:
    for heard, write in spelling.items():
        text = re.sub(rf"(?<!\w){re.escape(heard)}(?!\w)", write, text)
    return text


def first_word(text: str) -> str:
    return broll.norm(text.split()[0]) if text.split() else ""


def _opening(text: str, no_start: list[int] | tuple[int, ...] = ()) -> tuple[str, int]:
    """The first line without the small words that lean on something before it, and how many went. ``no_start``: words
    (counted from 0) the voice runs straight into; a small word in front of one stays, so the video can start on it."""
    words = text.split()
    k = 0
    while k < min(3, len(words) - 3) and broll.norm(words[k]) in _LEAD:
        k += 1
    while k and k in no_start:
        k -= 1
    rest = " ".join(words[k:])
    return (rest[:1].upper() + rest[1:], k) if k else (text, 0)


def no_starts(us: list[dict]) -> list[int]:
    """The words the voice runs straight into (``no_start``), counted from the first word of these parts in a row: a small
    word can be a sentence of its own ("So. Today we ...")."""
    bad, at = [], 0
    for u in us:
        bad += [at + k for k in u.get("no_start") or []]
        at += len(u["idx"])
    return bad


def opens(us: list[dict]) -> bool:
    """Whether the video can start on these parts: on the first word, or on the one after the small words. Where the first
    ones of a beat can open it, all of the beat can."""
    bad = no_starts(us)
    return _opening(" ".join(u["text"] for u in us), bad)[1] not in bad


NO_START = "there is no pause before it, so the video cannot start there"
NO_END = "there is no pause after it, so the end would sound cut off"


def _runs_in(by_n: dict[int, dict], first: int) -> list[int]:
    """The small sentences right before the part ``first`` that were left out as empty talk ("And. So."), from the nearest
    one the video can start on; without a sound like "um". The voice runs from them straight into ``first``."""
    u, out = by_n[first], []
    if u.get("again"):
        return []
    while (small := by_n.get(first - 1 - len(out))) and small["file"] == u["file"] and small["flag"] == "filler":
        if any(trims.is_filler(w) for w in small["text"].split()):
            break
        out.insert(0, small["n"])
        if opens([by_n[n] for n in [*out, first]]):
            return out
    return []


def clean_edges(plan: Plan, by_n: dict[int, dict]) -> None:
    """Start on the first sentence the final check accepts and end on the last one that sounds finished
    (``edges.unclean_words``; the check itself lets every approved ending pass). What lies outside goes, unless that is over half of the video or something loud: then the part stays and the page says so."""
    if any(u.get("preserve") for u in by_n.values()):
        return
    row = [n for n in plan.order if n not in plan.drop]
    # what an earlier look at the same plan left out here counts too: half of what is left, again and again, is no limit
    least = 0.5 * sum(by_n[n]["s"] for n in plan.order if plan.drop.get(n) in (None, NO_START, NO_END))

    def leave(gone: list[int], why: str) -> bool:
        stay = sum(by_n[n]["s"] for n in row if n not in gone)
        if not gone or stay < least or any(by_n[n].get("loud") for n in gone):
            return False
        plan.drop.update(dict.fromkeys(gone, why))
        return True

    def fits_first(k: int) -> bool:
        n = row[k]
        if opens([by_n[n]]):
            return True
        rest = replace(plan, drop=plan.drop | dict.fromkeys(row[:k], ""))  # the first beat, as it would then be laid out
        return first_word(by_n[n]["text"]) in _LEAD and opens([by_n[x] for x in group(by_n, rest)[0]])

    if row and by_n[row[0]]["text"] and not fits_first(0) and (small := _runs_in(by_n, row[0])):
        first = row[0]
        plan.drop = {n: why for n, why in plan.drop.items() if n not in small}
        plan.order = [n for n in plan.order if n not in small]
        k = plan.order.index(first)
        plan.order[k:k] = small
        if first in plan.starts:  # they join its beat
            plan.starts = plan.starts - {first} | {small[0]}
        if first in plan.notes:
            plan.notes[small[0]] = plan.notes.pop(first)
        row = [*small, *row]
    if row and by_n[row[0]]["text"] and not fits_first(0):
        k = next((k for k, n in enumerate(row) if k and by_n[n]["text"] and by_n[n]["first"] and fits_first(k)), 0)
        if leave(row[:k], NO_START):
            row = row[k:]
    if row and by_n[row[-1]]["text"] and by_n[row[-1]].get("no_end"):
        fits = lambda u: u["text"] and u["last"] and not u.get("no_end")  # noqa: E731
        k = next((k for k in range(len(row) - 2, -1, -1) if fits(by_n[row[k]])), len(row) - 1)
        leave(row[k + 1 :], NO_END)


def stills(shots: dict[int, dict]) -> dict[int, dict]:
    """The shots a thumbnail can be made of: of the recordings the video is made from, not of what is laid over them."""
    seen = {n: s for n, s in shots.items() if s.get("still") and not s["empty"] and s.get("role") != "still"}
    seen = {n: s for n, s in seen.items() if s.get("still_t") is not None}
    return {n: s for n, s in seen.items() if s.get("role") == "talk"} or seen


def _thumbnail(plan: Plan, shots: dict[int, dict], groups: list[list[int]], by_n: dict) -> dict | None:
    available = stills(shots)
    if not available:
        return None
    choice = plan.thumbnail or {}
    first = next((by_n[n]["shot"] for g in groups for n in g if by_n[n]["shot"] in available), next(iter(available)))
    n = choice.get("shot", first)
    if n not in available:
        n, choice = first, {}
    shot = available[n]
    return {"shot": n, "file": shot["file"], "time": shot["still_t"], "idea": choice.get("idea", "")}


def waiting_question(plan: Plan) -> dict:
    guess = f" My guess, only from the pictures: {_lower(plan.guess.rstrip('.'))}." if plan.guess else ""
    return {"beat": 0, "ask": f"What did you film here, and what is it for?{guess}"}


def visible(shot: dict) -> str:
    """Without words: what the still plainly shows, or what was measured. A guess at what it means stays a guess."""
    if shot.get("shows"):
        sign = shot.get("text", "")
        letters = len(re.findall(r"[^\W\d_]", sign))
        return shot["shows"] + (f', "{sign}" can be read' if letters and letters >= 0.5 * len(sign) else "")
    if shot.get("role") == "still":
        return "A still picture"
    if (shot.get("face") or 0) >= 0.5:
        return "A face"
    return "A calm picture" if shot["motion"] < 0.01 else "A picture with movement"


def lay_out(
    look: dict, units: list[dict], plan: Plan, prof: Any, *, mend: Callable[..., None] | None = None, **extra: Any
) -> dict:
    """The document. ``extra``: ``questions``, ``review``, ``made``. ``mend``: what puts the pictures right once every part has
    its place (``run_on.mend``; given, so that this module needs none of those that read a finished storyboard)."""
    by_n = {u["n"]: u for u in units}
    shots = number_shots(look)
    if units and not speaks(units):
        shots = {n: dict(s, shows=visible(s)) for n, s in shots.items()}
    rows = {r["name"]: r for r in look["files"]}
    beats: list[dict] = []
    clock = 0.0
    groups = group(by_n, plan)
    chapter = None
    for k, part in enumerate(groups):
        note = plan.notes.get(part[0], {})
        us = [by_n[n] for n in part]
        length = round(_length(by_n, part), 2)
        loud = us[0].get("loud") and speaks(units)
        if us[0].get("preserve"):
            from .. import speech_text

            text = speech_text.join(rows[u["file"]]["words"][i] for u in us for i in u["idx"])
            text = spell(text, plan.spelling)
        else:
            text = spell(" ".join(u["text"] for u in us), plan.spelling)
        lead = 0
        if k == 0 and text and not us[0].get("preserve"):
            text, lead = _opening(text, no_starts(us))
            text = text[:1].upper() + text[1:]
        if any(n in plan.chapters for n in part):
            chapter = {"id": decision_key("chapter", [us[0]["file"], ms(us[0]["t0"])]), "title": plan.chapters[
                next(n for n in part if n in plan.chapters)]}  # fmt: skip
        words = rows[us[0]["file"]]["words"]
        idx = [i for u in us for i in u["idx"]][lead:]
        t0 = words[idx[0]]["t0"] if idx else us[0]["t0"]
        at: dict[str, Any] = {"file": us[0]["file"], "t0": round(t0, 2), "t1": round(us[-1]["t1"], 2)}
        if idx:
            at |= {"words": [words[i]["w"] for i in idx[:3]], "end": [words[i]["w"] for i in idx[-2:]]}
        cuts = [t for u in us for t in u["trims"]]
        cuts += [
            [round(a["t1"] + 0.1, 2), round(b["t0"] - 0.1, 2)]
            for a, b in zip(us, us[1:])
            if b["t0"] - a["t1"] > 0.6 and not a.get("preserve")
        ]  # a pause, or a part left out, between two units
        beat: dict[str, Any] = {
            "id": decision_key("beat", [at["file"], ms(at["t0"]), *(["again"] if us[0].get("again") else [])]),
            "units": [u.get("again") or u["n"] for u in us],
            "keep": True,
            "at": at,
            "plays": {"from": round(clock, 2), "s": length},
            "title": note.get("title") or (LOUD_TITLE if loud else ""),
            "heard": {"text": text, "trims": sorted(cuts)},
            "seen": seen(note.get("seen"), us, shots, rows, length),
            "next": None,
            "cards": [c for c in note.get("cards", []) if c],
            "camera": {"kind": "push-in"} if note.get("push") else None,
            "why": note.get("why") or (loud_moments.WHY.capitalize() + ", and nobody speaks." if loud else ""),
            "from": plan.by if note.get("why") or note.get("title") else "rules",
            "open": [],
        }
        if us[0].get("again"):
            beat["again"] = True
        if note.get("long"):
            beat["long"] = note["long"]
        elif length > BEAT_MAX_S:
            beat["long"] = "the loud moment goes on that long" if loud else "one unbroken line: there is no breath to cut at"
        if chapter:
            beat["chapter"] = chapter["id"]
        if note.get("alternatives"):
            beat["alternatives"] = note["alternatives"][:3]
        beats.append(beat)
        clock += length
    _run_on(beats, [*look["files"], *look.get("library", [])])
    _joins(beats, groups, by_n, plan, prof)
    _ranks(beats, groups, by_n)
    place = in_time.settle(beats, look, prof)
    if mend is not None and speaks(units):
        mend(beats, [*look["files"], *look.get("library", [])], place)
    for b in beats:
        if b.get("again"):
            b["why"] = f"{b['why']} It plays first here and again in its own place.".strip()
        elif b.get("moved") and b["heard"]["text"]:
            b["why"] = ("Moved to the start. " if b is beats[0] else "Moved from its original place. ") + b["why"]
            b["why"] = b["why"].strip()
    out = _left_out(units, plan, by_n)
    for b in [*beats, *out]:
        b["rev"] = rev_of({k: v for k, v in b.items() if k not in ("id", "plays", "units", "from")})
    kept_files = {b["at"]["file"] for b in beats} | {b["seen"].get("file") for b in beats}
    doc = {
        "schema": "rushes.storyboard/1",
        "take": Path(rows[units[0]["file"]]["path"]).parent.name if units else "",
        "profile": prof.name,
        "title": plan.title,
        "alternative_titles": plan.alternative_titles,
        "thumbnail": _thumbnail(plan, shots, groups, by_n),
        "waiting": plan.waiting,
        "openings": plan.openings,
        "opening": (by_n[groups[0][0]].get("again") or groups[0][0]) if groups else None,
        "point": plan.point,
        "seconds": round(clock, 2),
        "beats": beats,
        "left_out": out,
        "chapters": [
            {"id": b["chapter"], "beat": b["id"], "title": t}
            for b in beats
            if not b.get("again") and (t := next((plan.chapters[n] for n in b["units"] if n in plan.chapters), None))
        ],
        "music": music(prof),
        "spelling": [{"heard": a, "write": b} for a, b in sorted(plan.spelling.items())],
        "unused": [r["name"] for r in look["files"] if r["name"] not in kept_files and r["role"] not in ("unreadable", "screen")],
        "problems": [m for r in look["files"] for m in (r["problem"], not_understood(r)) if m]
        + ([plan.problem] if plan.problem else []),
        "questions": [],
        "review": [],
        "made": {"by": plan.by},
    }
    if units and not units[0].get("preserve") and speaks(units) and (cutting := own_cutting(prof)):
        doc["cutting"] = cutting  # the cut follows it; a storyboard from before this has none and stays as it was approved
    if look.get("pause_limit"):
        doc["pause_limit"] = look["pause_limit"]
    doc.update(extra)
    if plan.waiting:
        doc["questions"] = [waiting_question(plan)]
    return doc


def seen(choice: dict | None, us: list[dict], shots: dict[int, dict], rows: dict[str, dict], length: float) -> dict:
    """What the beat shows. No choice: the recording itself, and whether that is somebody talking or the scene."""
    main = shots.get(us[0]["shot"] or 0)
    own = max(us, key=lambda u: u["s"])
    main = shots.get(own["shot"] or 0) or main
    if rows[us[0]["file"]]["role"] == "talk":
        picture = rows[us[0]["file"]].get("width")
        talking = main and main["face"] is not None and main["face"] >= 0.5
        filmed = {"kind": "speaker" if talking and picture else "scene" if main or picture else "sound"}
        if picture and (not main or main["face"] is None):
            filmed["shows"] = "The picture has not been checked"
    else:
        filmed = {
            "kind": "still" if rows[us[0]["file"]]["role"] == "still" else "clip",
            "file": us[0]["file"],
            "from": us[0]["t0"],
        }
    if main and main.get("shows"):
        filmed["shows"] = main["shows"]
    elif filmed["kind"] in ("speaker", "scene") and not us[0]["text"]:  # nobody speaks there
        filmed |= {"kind": "scene", "shows": visible(main) if main else "What was filmed there"}
    if main and main.get("still"):
        filmed["shot"] = main["n"]
    turns = [n for n in dict.fromkeys(u["shot"] for u in us) if n in shots]
    if len(turns) > 1 and main and turns[0] != main["n"]:  # told from its beginning, not from its longest part
        us = [u for u in us if u["shot"] == turns[0]]
        return seen(choice, us, shots, rows, length) | ({} if choice else {"then": _views(turns[1:], shots)})
    if len(turns) > 1:
        filmed["then"] = _views(turns[1:], shots)
    if not choice:
        return filmed
    if choice["kind"] == "missing":
        return {**choice, "hold": min(length, choice.get("hold") or 3.0), "until_then": filmed}
    return {**choice, "hold": round(min(length, choice.get("hold") or length), 2), "otherwise": filmed}


def _views(turns: list[int], shots: dict[int, dict]) -> list[str]:
    """Where the camera goes during a beat, in words."""

    def subject(shot: dict) -> str:
        if shot["face"] is None:
            return "another view"
        return "the speaker" if shot["face"] >= 0.5 else "what the speaker talks about"

    return [shots[n].get("shows") or subject(shots[n]) for n in turns]


def _run_on(beats: list[dict], files: list[dict]) -> None:
    """A clip shown over two beats in a row goes on where it was; it does not start again."""
    length = {r["name"]: r["duration"] for r in files}
    for a, b in zip(beats, beats[1:]):
        x, y = (a["seen"], b["seen"])
        if x["kind"] != "clip" or y["kind"] != "clip" or x["file"] != y["file"] or not a["heard"]["text"] or "more" in x:
            continue
        on = round(x["from"] + x.get("hold", 0.0), 2)
        if x["from"] <= y["from"] < on and on + 1.0 <= length.get(x["file"], 0.0):
            y["from"], y["hold"] = on, round(min(y.get("hold", 3.0), length[x["file"]] - on), 2)


def _joins(beats: list[dict], groups: list[list[int]], by_n: dict[int, dict], plan: Plan, prof: Any) -> None:
    """How each beat goes over into the next: only joins the render can make, and what the join has to hide."""
    clip_style = str(prof.get("transitions.style", "dissolve"))
    clip_style = {"none": "cut"}.get(clip_style, clip_style if clip_style in CLIP_JOINS else "dissolve")
    for a, b, ga, gb in zip(beats, beats[1:], groups, groups[1:]):
        ua, ub = by_n[ga[-1]], by_n[gb[0]]
        note = plan.notes.get(ga[0], {}).get("join")
        gap = ub["t0"] - ua["t1"] if ua["file"] == ub["file"] else None
        into = {x["seen"]["kind"] for x in (a, b)} & {"clip", "still", "screen"}
        if a["seen"]["kind"] in ("clip", "still") and "until" in a["seen"]:
            into = {b["seen"]["kind"]} & {"clip", "still", "screen"}
        if ub["text"] and gap is not None and 0 <= gap < 0.6 and ub["n"] == ua["n"] + 1:
            join = {"join": clip_style if into else "none", "why": "runs straight on"}
            if into:
                join["why"] = "the voice runs on"
        elif into:
            join = {"join": clip_style}
        elif gap is not None and gap < 0:
            join = {"join": "cut", "why": "back to the beginning" if a is beats[0] else "back to an earlier moment"}
        elif ua["shot"] != ub["shot"] or gap is None:
            join = {"join": "cut", "why": "another view"}
        else:
            join = {"join": "cut", "hide": True}  # same view, words taken out between: a jump
            taken = f"{gap:.0f} s taken out" if gap and gap >= 1 else "a pause taken out"
            join["why"] = f"{taken}: the picture is a little closer after it, so it does not jump" if b["camera"] else taken
        if note and note in (CLIP_JOINS if into else JOINS):
            join |= {"join": note}
        a["next"] = join
    if beats:
        beats[-1]["next"] = {"join": "end"}


def _ranks(beats: list[dict], groups: list[list[int]], by_n: dict[int, dict]) -> None:
    """A beat's place in the recordings; a moved beat gets a number between its two new neighbours."""
    natural = [by_n[g[0]]["rank"] for g in groups]
    # With two beats either could count as moved. Give the opening the reason.
    offset = int(len(natural) > 1 and natural[0] > natural[1])
    fixed = {i + offset for i in _rising(natural[offset:])}
    for k, b in enumerate(beats):
        if k in fixed:
            b["rank"] = natural[k]
            continue
        lo = next((natural[i] for i in range(k - 1, -1, -1) if i in fixed), 0.0)
        hi = next((natural[i] for i in range(k + 1, len(beats)) if i in fixed), lo + 10.0)
        same = [i for i in range(len(beats)) if i not in fixed and _between(i, k, fixed)]
        b["rank"] = round(lo + (hi - lo) * (same.index(k) + 1) / (len(same) + 1), 3)
        b["moved"] = True


def _between(i: int, k: int, fixed: set[int]) -> bool:
    a, b = sorted((i, k))
    return not any(x in fixed for x in range(a, b + 1))


def _rising(xs: list[float]) -> set[int]:
    """Positions of the longest rising run of values: the beats that did not move."""
    best: list[list[int]] = []
    for i, x in enumerate(xs):
        prev = max((b for b in best if xs[b[-1]] < x), key=len, default=[])
        best.append([*prev, i])
    return set(max(best, key=len, default=[]))


FLAG_WHY = {
    "retake": "said again, better, right after",
    "editor": "talk about the recording itself",
    "filler": "no words in it",
    "fragment": "breaks off",
    "cut_off": "the recording stops in the middle of it",
    "empty": "a black or empty picture",
    "short": "over before anyone can see what it is",
    "unclear": "somebody speaks here, but the words were not understood",
    "around": loud_moments.AROUND_OUT,
    "more": loud_moments.MORE,
    "black": loud_moments.BLACK,
}
LOUD_TITLE = "The loud moment"
UNCLEAR_TITLE = "Speech not understood"


def _left_out(units: list[dict], plan: Plan, by_n: dict[int, dict]) -> list[dict]:
    out: list[dict] = []
    for u in units:
        if u["n"] not in plan.drop or u.get("again"):
            continue
        why = plan.drop[u["n"]]
        if out and out[-1]["units"][-1] == u["n"] - 1 and out[-1]["why"] == why and by_n[u["n"] - 1]["file"] == u["file"]:
            last = out[-1]
            last["units"].append(u["n"])
            last["at"]["t1"] = round(u["t1"], 2)
            last["heard"]["text"] = f"{last['heard']['text']} {spell(u['text'], plan.spelling)}".strip()
            last["s"] = round(last["s"] + u["s"], 2)
            continue
        out.append(
            {
                "id": decision_key("beat", [u["file"], ms(u["t0"])]), "units": [u["n"]], "keep": False,
                "at": {"file": u["file"], "t0": round(u["t0"], 2), "t1": round(u["t1"], 2)}, "rank": u["rank"],
                "heard": {"text": spell(u["text"], plan.spelling), "trims": []}, "s": u["s"], "why": why,
                **({"title": LOUD_TITLE} if u.get("loud") and speaks(units) else {}),
                **({"title": UNCLEAR_TITLE} if u["flag"] == "unclear" else {}),
            }
        )  # fmt: skip
    return out


def music(prof: Any) -> dict | None:
    kind = str(prof.get("sound.music", "none") or "none")
    if kind == "none" and not prof.get("audio.music"):
        return None
    own = prof.get("audio.music") or (kind if kind not in ("auto", "generate") else "")
    mood = str(prof.get("sound.music_mood", "auto"))
    return {"track": Path(str(own)).name if own else "", "mood": "" if mood == "auto" else mood,
            "where": str(prof.get("sound.music_where", "all"))}  # fmt: skip


# -------------------------------------------------------------------------------------------------------------- text
def clock_text(t: float) -> str:
    return f"{int(t + 0.5) // 60}:{int(t + 0.5) % 60:02d}"


def _file_text(name: str) -> str:
    return re.sub(r"[-_]+", " ", Path(name).stem)


def seen_text(s: dict, before: dict | None = None) -> str:
    """What a beat shows, in words; ``before`` is what the beat before it shows, so that nothing is described twice."""
    text = _seen_text(s, before)
    return "\n".join([text, *(f"then the camera turns: {_lower(x)}" for x in s.get("then", []))])


def _seen_text(s: dict, before: dict | None) -> str:
    shows = s.get("shows", "").rstrip(".")
    kind = s["kind"]
    if before and kind in ("speaker", "scene") and before.get("shot") == s.get("shot") and "shot" in s:
        return "The speaker, as before" if kind == "speaker" else "The same view"
    if before and kind == "clip" and before.get("file") == s.get("file") and "start" in s and before["kind"] == "clip":
        return f"Still {_lower(shows or _file_text(s['file']))}"
    if kind == "speaker":
        return "The speaker, on camera" + (f": {shows[:1].lower() + shows[1:]}" if shows else "")
    if kind == "scene":
        return shows or "What the camera is pointed at while the speaker talks"
    if kind == "sound":
        return "No picture yet: this is a sound recording"
    if kind == "missing":
        when = f' (from "{s["start"]["word"]}" on)' if s.get("start") else ""
        return f"SHOT NEEDED: {s['say'].rstrip('.')}{when}\nUntil you have it: {_lower(seen_text(s['until_then'], before))}"
    what = f"{shows} ({s['file']})" if shows else f"{_file_text(s['file'])} ({s['file']})"
    if s.get("runs_on"):
        what += " runs on"
    if word := (s.get("start") or {}).get("word"):
        what += f'\nfrom "{word}" on, for {max(1, round(s["hold"]))} s'
    for m in s.get("more", []):
        word = f' from "{m["start"]["word"]}" on' if m.get("start") else ""
        what += f"\nthen {_file_text(m['file'])} ({m['file']}){word}"
    return what


def _lower(text: str) -> str:
    return text if text[1:2].isupper() else text[:1].lower() + text[1:]


JOIN_TEXT = {"none": "", "cut": "Cut", "dissolve": "Soft blend", "dip": "Dip to black", "whip": "Whip pan", "zoom": "Zoom",
             "slide": "Slide", "end": ""}  # fmt: skip


def show(doc: dict, width: int = 92) -> str:
    """The storyboard as a page to read: per beat what is heard, what is seen and why."""

    def para(label: str, text: str) -> list[str]:
        rows = []
        for k, line in enumerate(text.split("\n")):
            head = f"      {label if not k else '':<7}"
            rows += textwrap.wrap(line, width, initial_indent=head, subsequent_indent=" " * 13)
        return rows

    beats = doc["beats"]
    lines = [doc["title"] or f"Storyboard of {doc['take'] or 'this take'}"]
    lines += ["=" * len(lines[0]), f"{clock_text(doc['seconds'])} long, {len(beats)} beats", ""]
    if line := languages.describe(doc.get("made", {}).get("languages", {})):
        lines += [*textwrap.wrap(line, width), ""]
    if doc.get("waiting"):
        lines += [*textwrap.wrap(doc["questions"][0]["ask"], width)]
        lines += [
            *textwrap.wrap(
                "This waits for your answer. Until then it only puts the views in an order; it tells no story.", width
            ),
            "",
        ]
    if doc["point"]:
        lines += [*textwrap.wrap(doc["point"], width), ""]
    if doc["made"]["by"] == "rules":
        lines += textwrap.wrap(doc["made"].get("note") or RULES_NOTE, width) + [""]
    if m := doc.get("music"):
        track = m["track"] or (f"{m['mood']} music" if m["mood"] else "one that fits")
        voice = any(b["heard"]["text"] for b in beats)
        lines += [f"Music: {track}, {'low under the voice' if voice else 'all the way through'}", ""]
    titles = {c["beat"]: c["title"] for c in doc["chapters"]}
    for k, b in enumerate(beats, 1):
        if b["id"] in titles:
            lines += [f"--- {titles[b['id']]} ---", ""]
        head = f"{k:>3}.  {b['title']}" if b["title"] else f"{k:>3}."
        lines.append(f"{head:<{width - 14}}{clock_text(b['plays']['from']):>6}  {b['plays']['s']:>3.0f} s")
        if b["heard"]["text"]:
            lines += para("Heard", f'"{b["heard"]["text"]}"')
        before = beats[k - 2]["seen"] if k > 1 else None
        lines += para("Seen", seen_text(b["seen"], before["until_then"] if before and before["kind"] == "missing" else before))
        for c in b["cards"]:
            label = {"title-card": "Title", "end-card": "End"}.get(c["kind"], "Text")
            lines += para(label, c["text"] + (f" / {c['sub']}" if c.get("sub") else ""))
        if b["camera"]:
            lines += para("Camera", "moves in slowly")
        if b["why"]:
            lines += para("Why", b["why"])
        if b.get("long"):
            lines += para("Long", b["long"])
        nxt = b["next"] or {}
        if JOIN_TEXT.get(nxt.get("join", "")):
            lines += para("Then", JOIN_TEXT[nxt["join"]] + (f" ({nxt['why']})" if nxt.get("why") else ""))
        lines.append("")
    lines += _promise_text(doc, width)
    if doc["left_out"]:
        lines.append("LEFT OUT")
        rows: dict[tuple[str, str], str] = {}  # without words, one line per file and reason
        for b in doc["left_out"]:
            at = clock_text(b["at"]["t0"])
            if b["heard"]["text"]:
                rows[b["id"], b["why"]] = f'"{b["heard"]["text"]}"'
            elif (key := (b["at"]["file"], b["why"])) in rows:
                rows[key] += f", {at}"
            else:
                rows[key] = f"{b['at']['file']} at {at}"
        for (_, why), said in rows.items():
            lines += textwrap.wrap(f"{said}: {why}", width, initial_indent="  - ", subsequent_indent="    ")
        lines.append("")
    if doc["unused"]:
        lines += [
            "NOT USED YET",
            *textwrap.wrap(", ".join(doc["unused"]), width, initial_indent="  ", subsequent_indent="  "),
            "",
        ]
    asks = [] if doc.get("waiting") else [q["ask"] for q in doc["questions"]]
    from .strategy import told  # noqa: PLC0415 - it is made of storyboards itself

    for head, rows in (
        ("DECIDED FOR YOU", told(doc)),
        ("QUESTIONS FOR YOU", asks),
        ("GOOD TO KNOW", [*doc["problems"], *_spelled(doc)]),
    ):
        if rows:
            lines.append(head)
            for r in rows:
                lines += textwrap.wrap(r, width, initial_indent="  - ", subsequent_indent="    ")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _spelled(doc: dict) -> list[str]:
    pairs = ", ".join(f'"{s["heard"]}" as "{s["write"]}"' for s in doc.get("spelling", []))
    return [f"Heard wrong and written right: {pairs}."] if pairs else []


def _promise_text(doc: dict, width: int) -> list[str]:
    """What else was thought of for the title, the picture and the start."""
    bullet = {"initial_indent": "  - ", "subsequent_indent": "    "}
    lines = []
    if titles := doc.get("alternative_titles"):
        lines += ["OTHER TITLES", *(x for t in titles for x in textwrap.wrap(t, width, **bullet)), ""]
    thumb = doc.get("thumbnail")
    if thumb and thumb["idea"]:
        where = f"{thumb['idea']} ({thumb['file']} at {clock_text(thumb['time'])})"
        lines += ["THUMBNAIL", *textwrap.wrap(where, width, **bullet), ""]
    if others := [o for o in doc.get("openings", []) if o["first"] != doc.get("opening") and o["why"]]:
        lines.append("OTHER WAYS TO OPEN")
        for o in others[:3]:
            said = re.match(r"(?:\S+\s+){4,}?\S*[.!?](?=\s|$)", o["heard"])  # whole sentences, not the start of the next one
            lines += textwrap.wrap(f'"{said[0] if said else o["heard"] + " ..."}": {o["why"]}', width, **bullet)
        lines.append("")
    return lines


RULES_NOTE = "This sketch uses the recordings and your taste. No model chose the cuts."
