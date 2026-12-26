"""The Shorts a person chose: ``edits.json`` ``shorts`` (#1074), each a first and a last sentence.

A choice is read in the order of the finished video, not of the recording: a part can be moved, and an opening line
plays in front of the edit as well as in its own place. A sentence that plays twice counts where the passage gets
shortest. What cannot be made says why; it is never another passage.

Invariants:
- A choice is exactly its passage, in the order of the finished video. Test: tests/test_shorts_choice.py::test_a_moved_opening_gets_exactly_the_chosen_passage
- A first or last sentence that is not in the finished video gives a message, never another passage. Test: tests/test_shorts_choice.py::test_a_cut_sentence_says_so_and_makes_no_other_short
- A sentence inside the passage that is not in the finished video is named. Test: tests/test_shorts_choice.py::test_a_cut_sentence_in_the_middle_is_named
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from . import timeline
from .artifacts import read_artifact
from .cache import read_text_shared
from .contract import RushesError
from .stages.captions import caption_skip
from .util import cut_mark

FRAGMENT_S = 0.15  # less of a sentence than this in a piece is the breath around its neighbour, not the sentence
SAID = 60  # characters of a sentence a message quotes
NAMED = 4  # sentences a note names by number


def edited_words(work: Path, edl: dict) -> list[list]:
    """The words of this cut, in playback order: as the captions write them (corrected names, repeats left out) when they
    were made from this very cut, else the transcript's own."""
    try:
        doc = read_artifact(work / "words_out.json", "words_out", unwrap=False)
        if isinstance(doc, dict) and doc.get("cut_hash") == cut_mark(edl) and doc["words"]:
            return [[float(a), float(b), str(w)] for a, b, w in doc["words"]]
    except (OSError, ValueError, KeyError, TypeError, RushesError):
        pass  # the captions come later in this run, or belong to an older one
    source = read_artifact(work / "words.json", "words")
    if (
        not isinstance(edl, dict)
        or not isinstance(source, list)
        or any(
            not isinstance(w, dict)
            or not isinstance(w["w"], str)
            or not (math.isfinite(w["t0"]) and math.isfinite(w["t1"]) and w["t0"] <= w["t1"])
            for w in source
        )
    ):
        raise ValueError("Invalid transcript")
    skip = caption_skip(edl)
    skip.update(w.get("i", k) for k, w in enumerate(source) if w.get("unheard"))
    words = timeline.edited_words(source, edl["pieces"], skip)
    if not words and edl["kept_sentences"]:
        raise ValueError("No words in the cut")
    return words


def text_in(words: list[list], t0: float, t1: float) -> str:
    """Edited words in playback order, using the midpoint as in room() so padding never adds a neighbour."""
    return " ".join(w for a, b, w in words if t0 <= (a + b) / 2 < t1).strip()


def title_of(text: str) -> str:
    end = re.search(r"[.?!]+([\"'”’»)\]]*)(?=\s|$)", text)
    first = (text[: end.start()] + end[1]).strip() if end else text.strip()
    return (first if any(c.isalnum() for c in first) else text.strip())[:90].rstrip()


def verified(item: dict, work: Path) -> bool:
    """Check both the cut that made the clip and the words that would go with it."""
    try:
        text = item["text"]
        if not isinstance(text, str) or not item["title"] or item["title"] != title_of(text):
            return False
        if not isinstance(item["file"], str) or not item["file"].strip():
            return False
        edl = read_artifact(work / "edl.json", "edl")
        words = edited_words(work, edl)
        return item["cut_hash"] == cut_mark(edl) and text == text_in(words, item["t0"], item["t1"])
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RushesError):
        return False


def places(edl: dict, sentences: list[dict], words: list[list] | None = None) -> list[dict]:
    """Every kept sentence where it plays in the finished video, in that order: ``{"id", "t0", "t1", "text",
    "opening"}``. The copy of a line in front of the edit is a place of its own (``opening``)."""
    kept = {int(i) for i in edl["kept_sentences"]}
    front = {int(i) for i in (edl.get("cold_open") or {}).get("sids") or []}
    out = []
    for s in sentences:
        sid = int(s["id"])
        if sid not in kept:
            continue
        for opening in (True, False):
            if opening and sid not in front:
                continue
            parts = []
            for p in edl["pieces"]:
                if bool(p.get("cold_open")) == opening:
                    a, b = max(float(p["src0"]), float(s["t0"])), min(float(p["src1"]), float(s["t1"]))
                    if b > a:
                        at = float(p["out0"]) - float(p["src0"])
                        parts.append((a + at, min(b + at, float(p["out1"]))))
            parts = [x for x in parts if x[1] - x[0] >= FRAGMENT_S] or parts
            if parts:
                t0, t1 = min(a for a, _ in parts), max(b for _, b in parts)
                t0, t1 = round(t0, 3), round(t1, 3)
                text = text_in(words, t0, t1) if words is not None else str(s["text"])
                out.append({"id": sid, "t0": t0, "t1": t1, "text": text, "opening": opening})
    return sorted(out, key=lambda x: (x["t0"], x["t1"]))


def _quoted(sentences: list[dict], sid: int) -> str:
    text = next((" ".join(str(s["text"]).split()) for s in sentences if int(s["id"]) == sid), None)
    if text is None:
        return f"sentence {sid}"
    return f"sentence {sid} (\u201c{text if len(text) <= SAID else text[: SAID - 1].rstrip() + '…'}\u201d)"


def passage(where: list[dict], first: int, last: int) -> tuple[dict, dict] | None:
    """The places of the first and the last sentence that make the shortest passage; None when it runs backwards."""
    pairs = [(a, b) for a in where if a["id"] == first for b in where if b["id"] == last and a["t0"] <= b["t0"] < b["t1"]]
    pairs = [(a, b) for a, b in pairs if first != last or a is b]
    return min(pairs, key=lambda p: p[1]["t1"] - p[0]["t0"]) if pairs else None


def _without(inside: list[dict], there: set[int], sentences: list[dict]) -> str | None:
    """What a passage says about the sentences of the recording that were left out between two of its own."""
    ids = [int(s["id"]) for s in sentences]
    steps = [(a["id"], b["id"]) for a, b in zip(inside, inside[1:]) if a["opening"] == b["opening"]]
    gone = sorted({i for a, b in steps for i in ids if a < i < b and i not in there})
    if not gone:
        return None
    if len(gone) == 1:
        text = _quoted(sentences, gone[0])
        return f"S{text[1:]} is not in the finished video. The Short goes on without it."
    named = [str(i) for i in gone] if len(gone) <= NAMED else [*map(str, gone[: NAMED - 1]), f"{len(gone) - NAMED + 1} more"]
    which = f"{len(gone)} sentences in between ({', '.join(named[:-1])} and {named[-1]})"
    return f"{which} are not in the finished video. The Short goes on without them."


def windows(choices: list[dict], where: list[dict], sentences: list[dict]) -> list[dict]:
    """Each choice, in order: ``{"from", "to", "t0", "t1", "dur", "text", "chosen"}``, with a ``note`` when sentences
    between its first and its last were cut; or with ``message`` and ``fix`` when it cannot be made."""
    out = []
    there, known = {p["id"] for p in where}, {int(s["id"]) for s in sentences}
    for c in choices:
        first, last = int(c["from"]), int(c["to"])
        row: dict[str, Any] = {"from": first, "to": last}
        if unknown := [i for i in dict.fromkeys((first, last)) if i not in known]:
            row["message"] = f"There is no sentence {unknown[0]} in this recording."
            row["fix"] = "choose the first and the last sentence of this Short again"
        elif gone := [i for i in dict.fromkeys((first, last)) if i not in there]:
            row["message"] = f"The Short cannot be made: {_quoted(sentences, gone[0])} is not in the finished video."
            row["fix"] = "choose another sentence for this Short, or bring that sentence back"
        elif (found := passage(where, first, last)) is None:
            a, b = _quoted(sentences, first), _quoted(sentences, last)
            row["message"] = f"The Short cannot be made: in the finished video {a} comes after {b}."
            row["fix"] = "swap the first and the last sentence, or choose others"
        else:
            t0, t1 = found[0]["t0"], found[1]["t1"]
            inside = [p for p in where if p["t0"] >= t0 and p["t1"] <= t1]
            text = " ".join(p["text"] for p in inside)
            row |= {"t0": t0, "t1": t1, "dur": round(t1 - t0, 2), "text": text, "chosen": True}
            if note := _without(inside, there, sentences):
                row["note"] = note
        out.append(row)
    return out


def room(words: list[list], t0: float, t1: float, before: float, after: float) -> tuple[float, float]:
    """The passage with up to ``before`` and ``after`` seconds around it, but never a word of its neighbours."""
    ends = [float(w[1]) for w in words if float(w[0]) < t0 and (float(w[0]) + float(w[1])) / 2 < t0]
    starts = [float(w[0]) for w in words if float(w[1]) > t1 and (float(w[0]) + float(w[1])) / 2 > t1]
    return min(t0, max([t0 - before, *ends])), max(t1, min([t1 + after, *starts]))


def to_say(made: Path) -> list[str]:
    """What ``out/shorts.json`` has to say about the choices: the ones that could not be made, each with what to do, and
    the sentences a Short goes on without; [] without the file."""
    try:
        doc = json.loads(read_text_shared(made))
        lost = [f"{r['message']} Fix: {r['fix']}" for r in doc.get("not_made") or []]
        return lost + [f"Short {r['from']}-{r['to']}: {r['note']}" for r in doc.get("items") or [] if r.get("note")]
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return []
