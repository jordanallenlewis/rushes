"""What the storyboard shows: always ``proposal + edits``, added up again for every change and never stored as truth.

The proposal (``rushes.storyboard/1``) is what Rushes suggests, the entries are what the edit log adds up to. The page
does the same sum in ``ui/src/lib/storyboard.ts`` so that an edit shows at once; ``tests/data/storyboard-edits.json``
holds the examples both must agree on.

Entries, each one small thing so that every change can be undone on its own, in any order:
``beats/<id>/keep`` {keep}, ``beats/<id>/start`` {t0}, ``beats/<id>/end`` {t1}, ``beats/<id>/camera`` {camera: push-in | still},
``beats/<id>/plugin`` {id, decision, fallback, plus the hashes verified by Rushes for a choice},
``beats/<id>/seen`` {seen: the picture over the part, with the ones after it as ``more``, or ``{kind: filmed}`` for none}, ``beats/<id>/type@<ms>``
{type: a change to the large words from that word on}, ``beats/<id>/fit`` {fit: per clip what decides which part of it shows}
(written with an edit of the part, never by a person; ``rushes.storyboard.in_time``), ``order/<id>`` {rank}, ``title`` text,
``brief`` text, ``scenes/<recording and time>`` {file, t, until, scene}: numbers shown on a part (`numbers`), ``sound`` {music: none | a mood, place: up | down} (what of it was decided), ``strategy/<decision>`` {choice, by} (``rushes.storyboard.strategy``), ``offers/<id>`` {left: true} (a picture that was offered and not taken, ``rushes.storyboard.offers``), and
``storyboard/<profile>`` {rev}: the version of the proposal the person works on, so a better one never moves things
under their hands.

Invariants:
- The page and this module give the same result. Test: tests/test_storyboard_edits.py::test_examples
- A first word the final check would refuse, and a last word that sounds cut off, are named at once, with the nearest better line. Test: tests/test_storyboard_edits.py::test_a_start_the_final_check_would_refuse_is_named
- Undoing every edit gives the proposal's own order, parts and lengths. Test: tests/test_storyboard_edits.py::test_no_edits_is_the_proposal
- A picture chosen by hand replaces the proposal's, and taking it back gives that one again. Test: tests/test_storyboard_steer.py::test_a_picture_is_added_swapped_and_removed
- An edit never reaches outside the part the proposal chose, and at least one part stays. Test: tests/test_storyboard_edits.py::test_refused
- Non-English captions keep the source joins and never invent highlight times. Test: tests/test_storyboard_edits.py::test_caption_language
- A plugin edit names a suggestion on the same part. Test: tests/test_storyboard_plugins.py::test_unsupported_edits
"""

from __future__ import annotations

import math
import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable
from itertools import pairwise
from typing import Any

from .. import languages
from ..clip_time import SENTENCE_S, times
from ..contract import RushesError
from ..edit_log import AUTOMATIC
from .board import STUMBLE_GAP_S, spell
from .run_on import played

LEAD_S, TAIL_S = 0.08, 0.18  # sound kept around the words of a part, where nobody else speaks
PART_MIN_S = 0.5  # a part shorter than this is no part
SPAN_MIN_S = 0.04
EPS = 1e-3
TITLE_MOST = 120
CAPTION_CHARS = 32  # captions.max_chars of the built-in profiles
CAPTION_CHARS_TALL = 18  # and of short-vertical
BRIEF_MOST = 2000
NEAR_WORDS = 6  # of a line that is named
SAME_EDGE_S = 0.02
_SENTENCE = re.compile(r"[.?!…][\"')\]]*$")
PART_FIELDS = {"keep": "keep", "start": "t0", "end": "t1", "camera": "camera", "seen": "seen"}  # beats/<id>/<name>: its value
LARGE = "type@"  # beats/<id>/type@<ms>: a change to the words shown large
PART_KINDS = (*PART_FIELDS, LARGE, "plugin")  # everything that can be changed about one part
PICTURES = ("clip", "still", "screen")  # what can be laid over a part
SECTIONS = ("beats", "order", "title", "storyboard", "brief", "strategy", "sound", "scenes", "offers")


def r3(x: float) -> float:
    """Milliseconds, rounded the way the page rounds them."""
    return math.floor(x * 1000 + 0.5) / 1000


def resolve(doc: dict, words: dict[str, dict], entries: dict[str, Any]) -> dict:
    """The parts in playing order, removed ones among them where they would play.

    ``words``: part id -> ``{"words": [[text, t0, t1], ...], "before": s | None, "after": s | None}``: what is said in the
    part, the end of the word before it and the start of the word after it. ``no_start`` and ``no_end`` in it are the word
    edges with no clean start or end, ``[[time, why], ...]``: ``edges`` in the answer says so for the first and the
    last part (only there when there is something to say)."""
    rows = []
    for b in [*doc["beats"], *doc["left_out"]]:
        key, at = b["id"], b["at"]
        t0 = float((entries.get(f"beats/{key}/start") or {}).get("t0", at["t0"]))
        t1 = float((entries.get(f"beats/{key}/end") or {}).get("t1", at["t1"]))
        t0, t1 = max(at["t0"], min(t0, at["t1"])), min(at["t1"], max(t1, at["t0"]))
        if t1 - t0 < PART_MIN_S:  # a start and an end that were set apart and do not fit together
            t0, t1 = at["t0"], at["t1"]
        spans = _spans(words.get(key), t0, t1, b["heard"]["trims"])
        rows.append(
            {
                "id": key,
                "keep": bool((entries.get(f"beats/{key}/keep") or {}).get("keep", b["keep"])),
                "t0": r3(t0),
                "t1": r3(t1),
                "spans": spans,
                "s": r3(sum(b - a for a, b in spans)),
                "rank": (entries.get(f"order/{key}") or {}).get("rank", b["rank"]),
                "moved": f"order/{key}" in entries,
                "cut": abs(t0 - at["t0"]) > EPS or abs(t1 - at["t1"]) > EPS,
                **(entries.get(f"beats/{key}/camera") or {}),
            }
        )
    rows.sort(key=lambda r: (r["rank"], r["id"]))
    follows = {a["id"]: b["id"] for a, b in zip(doc["beats"], doc["beats"][1:])}
    joins = {b["id"]: (b["next"] or {}).get("join", "cut") for b in doc["beats"]}
    clock, n = 0.0, 0
    kept = [r for r in rows if r["keep"]]
    for r in rows:
        r["from"] = r3(clock)
        if r["keep"]:
            n += 1
            clock += r["s"]
        r["n"] = n if r["keep"] else None
    for a, b in zip(kept, [*kept[1:], None]):
        join = joins.get(a["id"], "cut")
        if b is None:
            join = "end"
        elif join == "end" or (join == "none" and follows.get(a["id"]) != b["id"]):
            join = "cut"  # it ran straight on into a part that is not there any more
        a["join"] = join
    _runs_on(doc, kept)
    known = {r["id"] for r in rows}
    own = (k for k in entries if k.startswith(("beats/", "order/")) and not AUTOMATIC.fullmatch(k))
    lost = sorted(k for k in own if k.split("/")[1] not in known)
    notes = _edge_notes(doc, words, kept)
    more = {"edges": notes} if notes else {}
    return {"title": entries.get("title", doc["title"]), "seconds": r3(clock), "parts": rows, "lost": lost, **more}


def _runs_on(doc: dict, kept: list[dict]) -> None:
    """``on`` for a part whose last picture goes on in the next one (``run_on``): for how many seconds, over every part it
    fills. Its clip is fitted to the words for all of that time (``in_time.fits``), so it never jumps between two parts."""
    if not any((b.get("seen") or {}).get("runs_on") for b in doc["beats"]):
        return
    from .bind import _shown  # noqa: PLC0415 - it reads this module

    pics = {b["id"]: _shown({"seen": b.get("seen") or {"kind": "speaker"}}) for b in [*doc["beats"], *doc["left_out"]]}
    for a, b in reversed(list(zip(kept, kept[1:]))):
        mine, then = pics[a["id"]], pics[b["id"]]
        if not mine or not then or not then[0].get("runs_on") or then[0].get("start") or then[0]["file"] != mine[-1]["file"]:
            continue
        at = lambda r, s: played(r["spans"], s["start"]["t"]) if s.get("start") else 0.0  # noqa: E731
        if at(a, mine[-1]) + float(mine[-1].get("hold") or a["s"]) < a["s"] - 0.05:
            continue  # it ends before its part does
        on = min([b["s"], float(then[0].get("hold") or b["s"]), *(at(b, s) for s in then[1:2])])
        a["on"] = r3(on + (b.get("on", 0.0) if len(then) == 1 and on >= b["s"] - 0.05 else 0.0))


def _why_not(said: dict | None, side: str, t: float) -> str | None:
    """Why there is no clean start or end at a word edge (``rushes.edges.unclean_words``), None where there is."""
    return next((why for x, why in (said or {}).get(f"no_{side}", []) if abs(x - t) < SAME_EDGE_S), None)


def _edge_notes(doc: dict, words: dict[str, dict], kept: list[dict]) -> list[dict]:
    """``{side, id, why, near}`` for a video without a clean start or end by the rule of the final check. ``near``: the
    nearest place that has one (``{id, t}``): a sentence of the same part, else the edge of another part of that recording."""
    beats = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
    out = []
    for side, row in (("start", kept[0]), ("end", kept[-1])) if kept else ():
        own, field, k = beats[row["id"]], "t0" if side == "start" else "t1", 1 if side == "start" else 2
        t, said = row[field], words.get(row["id"])
        if (why := _why_not(said, side, t)) is None:
            continue
        inside = [w for w in said["words"] if not taken_out(w[1], w[2], own["heard"]["trims"])] if said else []
        spots = []
        for i, w in enumerate(inside):
            whole = i == 0 or _SENTENCE.search(inside[i - 1][0]) if side == "start" else _SENTENCE.search(w[0])
            left = row["t1"] - w[1] if side == "start" else w[2] - row["t0"]
            if whole and left >= PART_MIN_S and _why_not(said, side, w[k]) is None:
                spots.append((w[k], row["id"]))
        spots = spots or [
            (b["at"][field], b["id"])
            for b in beats.values()
            if b["id"] != row["id"]
            and b["at"]["file"] == own["at"]["file"]
            and (words.get(b["id"]) or {}).get("words")
            and _why_not(words[b["id"]], side, b["at"][field]) is None
        ]
        near = min(spots, key=lambda s: abs(s[0] - t), default=None)
        out.append({"side": side, "id": row["id"], "why": why, "near": near and {"id": near[1], "t": near[0]}})
    return out


def edge_text(note: dict, words: dict[str, dict]) -> str:
    """A note of ``resolve`` in words, the same as the page says it."""
    start = note["side"] == "start"
    if start:
        said = "The video cannot start here: there is no pause before the first word."
    elif note["why"] == "source_ends":
        said = "The end may sound cut off: the recording stops right after the last word."
    elif note["why"] == "unfinished":
        said = "The end will sound cut off: the sentence is not finished."
    else:  # an approved ending is made as it is: the final check does not stop it
        said = "The end will sound cut off: there is no pause after the last word."
    if (near := note["near"]) is None:
        return said
    line = [w[0] for w in words[near["id"]]["words"] if (w[1] >= near["t"] - EPS if start else w[2] <= near["t"] + EPS)]
    line = [*line[:NEAR_WORDS], "…"] if start and len(line) > NEAR_WORDS else line
    line = ["…", *line[-NEAR_WORDS:]] if not start and len(line) > NEAR_WORDS else line
    return f"{said} The nearest line {'that can' if start else 'with a clean end'}: “{' '.join(line)}”"


def filmed(seen: dict | None) -> dict:
    """What a part shows without a picture laid over it."""
    seen = seen or {"kind": "scene", "shows": "The picture has not been checked"}
    return seen.get("otherwise") or seen.get("until_then") or seen


def over(own: dict, rows: list[dict]) -> dict:
    """What a part shows with these pictures laid over ``own``, or ``own`` without any."""
    first, *more = [{k: v for k, v in s.items() if k not in ("more", "otherwise")} for s in rows] or [None]
    return {**first, "otherwise": own, **({"more": more} if more else {})} if first else own


def pictured(doc: dict, entries: dict[str, Any]) -> dict:
    """The storyboard with the pictures somebody chose by hand in place of the proposed ones, which stay beside them as
    ``proposed``. Works on one that was made with other edits as well."""
    parts = [*doc["beats"], *doc["left_out"]]
    chosen = {k.split("/")[1]: v["seen"] for k, v in entries.items() if k.startswith("beats/") and k.endswith("/seen")}
    if title := entries.get("title"):  # the title card says the new title
        named = lambda c: {**c, "text": title} if c["kind"] == "title-card" else c  # noqa: E731
        titled = lambda b: {**b, "cards": [named(c) for c in b["cards"]]} if b.get("cards") else b  # noqa: E731
        doc = {**doc, "beats": [titled(b) for b in doc["beats"]], "left_out": [titled(b) for b in doc["left_out"]]}
        parts = [*doc["beats"], *doc["left_out"]]
    if not chosen and not any("proposed" in b for b in parts):
        return doc

    def part(b: dict) -> dict:
        first = b.get("proposed", b.get("seen"))
        if (new := chosen.get(b["id"])) is None:
            return {k: v for k, v in b.items() if k != "proposed"} | {"seen": first} if "proposed" in b else b
        own = filmed(first)
        return {**b, "seen": own if new["kind"] == "filmed" else {**new, "otherwise": own}, "proposed": first}

    return {**doc, "beats": [part(b) for b in doc["beats"]], "left_out": [part(b) for b in doc["left_out"]]}


def _spans(said: dict | None, t0: float, t1: float, trims: list[list[float]]) -> list[list[float]]:
    """What is played of a recording between two word edges: with a little air, without the pauses taken out."""
    a, b = t0, t1
    if said and said["words"]:
        before = max([w[2] for w in said["words"] if w[2] <= t0 + EPS], default=said["before"])
        after = min([w[1] for w in said["words"] if w[1] >= t1 - EPS], default=said["after"])
        a -= LEAD_S if before is None else min(LEAD_S, max(0.0, (t0 - before) / 2))
        b += TAIL_S if after is None else min(TAIL_S, max(0.0, (after - t1) / 2))
    out = []
    at = max(0.0, a)
    for x, y in trims:
        if y <= at or x >= b:
            continue
        if x - at >= SPAN_MIN_S:
            out.append([r3(at), r3(x)])
        at = y
    if b - at >= SPAN_MIN_S:
        out.append([r3(at), r3(b)])
    return out


def _no(message: str, fix: str = "Nothing was changed.") -> RushesError:
    return RushesError("usage", message, fix=fix)


def check(doc: dict, words: dict[str, dict], operation: dict) -> None:
    """Refuse an operation the storyboard cannot carry out, in words the page can show."""
    parts = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
    for change in operation.get("set", []):
        section, _, rest = change["entry"].partition("/")
        if section not in SECTIONS:
            raise _no("This change does not belong to the storyboard.")
        value = change.get("to")
        if section == "title":
            if value is not None and len(value) > TITLE_MOST:
                raise _no(f"A title has at most {TITLE_MOST} characters.")
            continue
        if section == "brief" and value is not None and len(value) > BRIEF_MOST:
            raise _no(f"This is longer than {BRIEF_MOST} characters.")
        if section in ("storyboard", "brief", "strategy", "sound", "offers"):
            continue
        if section == "scenes":
            from . import numbers  # noqa: PLC0415

            if value is not None and not numbers.row_ok(value, list(parts.values())):
                raise _no("This picture of numbers does not fit the storyboard.", "Reload the page and make it again.")
            continue
        key, _, what = rest.partition("/")
        if key not in parts:
            raise _no("This part is not in the storyboard any more.", "Reload the page to see the newest storyboard.")
        if section == "order":
            continue
        kind = LARGE if what.startswith(LARGE) and what[len(LARGE) :].isdigit() else what
        if kind not in PART_KINDS and what != "fit":  # ``fit`` is written by Rushes, with a change
            raise _no("This change does not belong to the storyboard.")
        if kind == "plugin":
            from .plugins import valid_decision  # noqa: PLC0415

            offer = parts[key].get("plugin_offer") or parts[key].get("plugin_request") or {}
            if value is not None and (not valid_decision(value) or value["id"] != offer.get("id")):
                raise _no("That plugin is not offered for this part.")
            continue
        if kind == LARGE:
            from .large_type import check as fits  # noqa: PLC0415

            if value is not None and not (set(value) == {"type"} and fits(value["type"])):
                raise _no("This change does not fit the large words.")
            continue
        field = PART_FIELDS.get(what, "fit")
        if value is not None and (set(value) - ({"free"} if what == "fit" else set()) != {field}):
            raise _no("This change does not belong to the storyboard.")
        at = parts[key]["at"]
        if value is not None and field in ("t0", "t1") and not at["t0"] - EPS <= value[field] <= at["t1"] + EPS:
            raise _no("A part can only be shortened inside what Rushes chose.")
        if value is not None and field == "seen" and value["seen"]["kind"] != "filmed":
            _check_pictures(at, [value["seen"], *value["seen"].get("more", [])])


def _check_pictures(at: dict, rows: list[dict]) -> None:
    last = None
    for s in rows:
        start = s.get("start")
        if start and not at["t0"] - EPS <= start["t"] <= at["t1"] + EPS:
            raise _no("A picture starts on a word of its own part.")
        t = start["t"] if start else at["t0"]
        if last is not None and t <= last + EPS:
            raise _no("Two pictures cannot start on the same word.", "Start one of them on another word.")
        last = t


def leans(entries: dict[str, Any], changes: list[dict]) -> list[str]:
    """What the changes of one edit need to mean anything: that the parts they move or shorten, which somebody brought
    back, are still there. Undoing the older edit names this one (``rushes.edit_history``)."""
    own = {c["entry"] for c in changes}
    out = set()
    for c in changes:
        section, _, rest = c["entry"].partition("/")
        back = f"beats/{rest.partition('/')[0]}/keep"
        if "to" in c and section in ("beats", "order") and (entries.get(back) or {}).get("keep"):
            out.add(back)
    return sorted(out - own)


def check_result(doc: dict, words: dict[str, dict], entries: dict[str, Any]) -> None:
    """Refuse a state nobody could play, however it came about (an undo can bring it about as well)."""
    for b in [*doc["beats"], *doc["left_out"]]:
        t0 = (entries.get(f"beats/{b['id']}/start") or {}).get("t0", b["at"]["t0"])
        t1 = (entries.get(f"beats/{b['id']}/end") or {}).get("t1", b["at"]["t1"])
        own = b["at"]["t1"] - b["at"]["t0"]
        if t1 - t0 < min(PART_MIN_S, own) - EPS:
            raise _no("That would leave nothing of this part.", "Remove the part instead.")
    if not any(r["keep"] for r in resolve(doc, words, entries)["parts"]):
        raise _no("At least one part has to stay.")


# ------------------------------------------------------------------------------------------------- words and captions
def words_of(doc: dict, files: dict[str, list[dict]], unclean: dict[str, dict] | None = None) -> dict[str, dict]:
    """``words`` for ``resolve``: per part what is said in it and how close the next voice is, and the ``times`` that are
    named there (``clip_time.times``), where there are any. ``files``: file -> words; ``unclean``: file -> the words without
    a clean start or end (``read.edge_words``)."""
    out: dict[str, dict] = {}
    named: dict[str, list] = {}  # file -> the times that are named in it, and whether that word plays
    ordered: dict[str, tuple[list[float], list[float]]] = {}
    for n in {b["at"]["file"] for b in [*doc["beats"], *doc["left_out"]]}:
        parts = [(b["at"], b["heard"]["trims"]) for b in doc["beats"] if b["at"]["file"] == n]
        rows = files.get(n) or []
        starts, ends = [w["t0"] for w in rows], [w["t1"] for w in rows]
        if all(a <= b for a, b in pairwise(starts)) and all(a <= b for a, b in pairwise(ends)):
            ordered[n] = starts, ends
        marks = times([(w["w"], w["t0"]) for w in rows])
        named[n] = [(m, any(_plays(m[0], at, trims) for at, trims in parts)) for m in marks]
    for b in [*doc["beats"], *doc["left_out"]]:
        at, rows = b["at"], files.get(b["at"]["file"]) or []
        t0, t1 = at["t0"], at["t1"]
        mine: range | list[int]
        if at["file"] in ordered:
            starts, ends = ordered[at["file"]]
            mine = range(bisect_left(starts, t0 - SAME_EDGE_S), bisect_right(ends, t1 + SAME_EDGE_S))
            left, right = bisect_right(ends, t0 + SAME_EDGE_S), bisect_left(starts, t1 - SAME_EDGE_S)
            before = r3(ends[left - 1]) if left else None
            after = r3(starts[right]) if right < len(rows) else None
        else:  # Keep source indices for overlapping or out-of-order words.
            mine = [k for k, w in enumerate(rows) if w["t0"] >= t0 - SAME_EDGE_S and w["t1"] <= t1 + SAME_EDGE_S]
            before = max((r3(w["t1"]) for w in rows if w["t1"] <= t0 + SAME_EDGE_S), default=None)
            after = min((r3(w["t0"]) for w in rows if w["t0"] >= t1 - SAME_EDGE_S), default=None)
        inside = [rows[k] for k in mine]
        bad = (unclean or {}).get(b["at"]["file"]) or {}
        no = {f"no_{side}": [[r3(rows[k][t]), bad[f"{side}s"][str(k)]] for k in mine if str(k) in bad.get(f"{side}s", {})]
              for side, t in (("start", "t0"), ("end", "t1"))}  # fmt: skip
        out[b["id"]] = {
            "words": [[w["w"], r3(w["t0"]), r3(w["t1"])] for w in inside],
            "before": before,
            "after": after,
            **{key: spots for key, spots in no.items() if spots},
        }
        if any("sep" in w or w.get("cue") or w.get("placed") == "spread" for w in inside):
            out[b["id"]]["boundaries"] = [{k: w[k] for k in ("sep", "cue", "placed") if k in w} for w in inside]
        # the times that are named in its sentences, also just outside it, as long as the words are in the video
        own = [
            [r3(x) for x in m]
            for m, plays in named[at["file"]]
            if m[1] <= at["t1"] and m[2] >= at["t0"] and at["t0"] - SENTENCE_S <= m[0] <= at["t1"] + SENTENCE_S
            and (plays or _plays(m[0], at, b["heard"]["trims"]))
        ]  # fmt: skip
        if own:
            out[b["id"]]["times"] = own
    return out


def _plays(t: float, at: dict, trims: list[list[float]]) -> bool:
    return at["t0"] - 0.02 <= t <= at["t1"] and not any(a <= t < b for a, b in trims)


def taken_out(t0: float, t1: float, trims: list[list[float]]) -> bool:
    """Whether a word goes with one of a part's cuts. A cut leaves half of ``STUMBLE_GAP_S`` beside each word that stays, so
    a stumble right after the word before it can lie in that air and not in the cut: it goes too. A word that stays ends
    before the air begins."""
    air = STUMBLE_GAP_S / 2 + 0.005  # the cuts are written in hundredths of a second
    return any(a <= (t0 + t1) / 2 <= b or (a - air <= t0 and t1 <= b + air) for a, b in trims)


def _caption_rows(said: dict, trims: list, tag: str, fits: Callable[[str], bool], fps: float) -> list[list]:
    """Use the same breaks and timed tokens as the export, on the original recording clock."""
    from .. import caption_lines  # noqa: PLC0415

    tokens, source, rows = [], [], []
    boundaries = said.get("boundaries")
    for i, (text, start, end) in enumerate(said.get("words", [])):
        if not taken_out(start, end, trims):
            tokens.append([start, end, text])
            source.append({"w": text, **(boundaries[i] if boundaries else {})})
    pos = 0
    for group in caption_lines.groups(tokens, source, tag, fits, 1, 0.5, 7.0):
        cue = caption_lines.Cue(group, source[pos : pos + len(group)], tag, fits)
        starts = [w[0] for w in group] if caption_lines.can_highlight(cue, languages.base(tag), fps) else []
        rows.append([group[0][0], group[-1][1], "\n".join(cue.lines), starts])
        pos += len(group)
    return rows


def captions_of(
    doc: dict,
    words: dict[str, dict],
    *,
    tall: bool = False,
    fits: dict[str, Callable[[str], bool]] | None = None,
    fps: float = 30,
) -> dict[str, list[list]]:
    """Per part its captions as ``[t0, t1, text, starts]`` in the recording's time: the page only moves them.
    ``starts``: when each word of the text is said, for the word that lights up."""
    spelling = {s["heard"]: s["write"] for s in doc.get("spelling", [])}
    speech = doc.get("made", {}).get("languages", {})
    most, out = CAPTION_CHARS_TALL if tall else CAPTION_CHARS, {}
    for b in [*doc["beats"], *doc["left_out"]]:
        file = b.get("at", {}).get("file")
        if file in speech and languages.base(tag := speech[file].get("confirmed") or "") != "en":
            from ..caption_lines import length  # noqa: PLC0415

            fit = (fits or {}).get(file) or (lambda text: length(text) <= most)
            out[b["id"]] = _caption_rows(words.get(b["id"]) or {}, b["heard"]["trims"], tag, fit, fps)
            continue
        cues: list[list] = []
        for text, t0, t1 in (words.get(b["id"]) or {}).get("words", []):
            if taken_out(t0, t1, b["heard"]["trims"]):
                continue
            last = cues[-1] if cues else None
            if last and len(last[2]) + 1 + len(text) <= most and t0 - last[1] < 0.5 and last[2][-1] not in ".?!":
                last[1], last[2] = t1, f"{last[2]} {text}"
                last[3].append(t0)
            else:
                cues.append([t0, t1, text, [t0]])
        for a, c in zip(cues, cues[1:]):
            if c[0] - a[1] < 0.5:
                a[1] = c[0]  # no flicker between two lines of one breath
        rows = []
        for a, c, text, starts in cues:
            said = spell(text, spelling)
            n = len(said.split())
            if n != len(starts):  # a name written with more or fewer words: share the time evenly
                starts = [r3(a + (c - a) * i / n) for i in range(n)]
            rows.append([a, c, said, starts])
        out[b["id"]] = rows
    return out
