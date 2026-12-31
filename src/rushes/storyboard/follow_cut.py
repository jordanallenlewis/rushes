"""The approved storyboard inside the cut: which words play, in which order, and what became of every part (#849).

``Board`` turns the asks (``work/pins/cut.json``) into what ``stages.cut.build_edl`` already works with: sentence rows, a
playing order per word, and stretches without words. Every run of approved words is a row of its own, so a word that was
taken out is cut speech like any other. Private or damaged words and later edits by the person come before the storyboard.

Invariants:
- Chapter replacements apply to the approved cut. Test: tests/test_storyboard_bind.py::test_review_replaces_only_the_chapters_it_names
- Every retained interval must still play. Test: tests/test_storyboard_bind.py::test_review_allows_only_the_interval_left_out
- A privacy removal cannot quote the part. Test: tests/test_storyboard_bind.py::test_a_partial_privacy_drop_does_not_quote_the_part
- The approved words play, in the approved order, and nothing else. Test: tests/test_storyboard_bind.py::test_the_cut_plays_the_approved_words_in_the_approved_order
- A stretch a person left out or put in in Review wins over the storyboard, and its part says so; without it the approved
  cut is back. Test: tests/test_storyboard_bind.py::test_a_change_by_hand_wins_over_the_storyboard
- A word that may not play is left out and the part says why. Test: tests/test_storyboard_bind.py::test_private_words_are_left_out_and_the_part_says_so
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from .. import cut_spans, word_cuts
from . import pins

HAND = "changed by you in Review"
PRIVATE = "something private is said in it"
PLANNED = "the approved storyboard has it here"  # why a stretch without words is in the edit
CHAPTER_S = 1.5  # a chapter starts this close before the first word of its part
NEAR_S = 0.25  # a stretch without words is as approved when its length is this close


def chapters(
    asks: list[dict],
    parts: list[dict],
    words: list[dict],
    plays: set[int],
    of_word: dict[int, int],
    edl: dict,
    edits: dict,
    off: bool = False,
) -> dict[str, str]:
    """Per approved chapter what a person has to know, "" when it stands at its moment with its title. A list said in Review
    replaces them, and so does ``off``: chapters turned off for this video, which taking out the last one does. One the cut has no place for is left out, and that is said."""
    body, got = [p for p in edl["pieces"] if not p.get("cold_open")], edl.get("chapters") or []
    first = {a["id"]: next((i for i in a["words"] if i in plays), None) for a in parts}
    by_hand = off or bool(edits.get("chapters"))
    said, out = {c["id"]: c["title"] for c in edits.get("chapters") or [] if "id" in c}, {}
    for a in asks:
        i = first.get(a["id"])
        title = said.get(of_word.get(i)) if by_hand else a["title"]
        if title is None:
            out[a["key"]] = HAND
            continue
        mid = (words[i]["t0"] + words[i]["t1"]) / 2 if i is not None else math.inf
        at = next((p["out0"] + mid - p["src0"] for p in body if p["src0"] <= mid < p["src1"]), -1.0)
        near = [
            g["title"] for g in got if g["t"] <= at and (g is got[0] or at - g["t"] < CHAPTER_S)
        ]  # the first starts the video
        why = "nobody speaks in this part" if i is None else "the chapters are too few, too close together or turned off"
        out[a["key"]] = "" if " ".join(title.split()) in near else f'the chapter "{title}" is left out, because {why}'
    return out


class Board:
    def __init__(
        self, asks: list[dict], words: list[dict], sents: list[dict], *, keep: set[int], cut: set[int], private: set[int],
        damaged: Callable[[list[dict]], bool],
    ):  # fmt: skip
        self.asks = asks
        self.parts = [a for a in asks if a["key"].endswith("/words")]
        self.chapters = [a for a in asks if "/chapter:" in a["key"]]
        self.cutting = next((a["cutting"] for a in self.parts if a.get("cutting")), "")  # the taste's own way of cutting
        self.pause_limit = next((a["pause_limit"] for a in self.parts if a.get("pause_limit")), None)
        self.end_card = any(a["key"] == "end" for a in asks)
        self.of_word = {i: s["id"] for s in sents for i in range(s["w0"], s["w1"] + 1)}
        self.private, self.cut, self.keep = private, cut, keep
        self.taken: list[tuple[float, float]] = []  # what a person left out by hand of the stretches without words (seconds)
        self.added: list[tuple[float, float, int]] = []  # what they put in: start, end, the part it plays in or after
        self.shy: list[tuple[float, float]] = []  # loud stretches beside something private
        self.gone: dict[int, str] = {}  # approved word -> why it does not play
        self.sure = {i for a in self.parts for i in a["sure"]}
        others = {i for a in self.parts if not a.get("again") for i in a["words"]}
        first = self.parts[0]
        self.front = first if first.get("again") and first["words"] and set(first["words"]) <= others else None
        self.order: dict[int, int] = {}
        for k, a in enumerate(self.parts):
            if a is not self.front:
                for i in a["words"]:
                    self.order.setdefault(i, k)
        self.back = {i for sid in keep - private for i, s in self.of_word.items() if s == sid} - self.order.keys()
        for i in sorted(self.back):  # put back in Review: with the words before it, or the ones after it at the start
            self.order[i] = self.order.get(i - 1, next((self.order[j] for j in sorted(self.order) if j > i), 0))
        self.rows, self.real = [], {}
        top = max((s["id"] for s in sents), default=0) + 1
        for s in sents:
            wanted = [i for i in range(s["w0"], s["w1"] + 1) if i in self.order]
            why = PRIVATE if s["id"] in private else HAND if s["id"] in cut else ""
            for a, b in _runs(wanted):
                ws = words[a : b + 1]
                reason = why or ("" if s["id"] in keep or not damaged(ws) else "the picture is damaged there")
                if reason:
                    self.gone |= dict.fromkeys(range(a, b + 1), reason)
                    continue
                row = {"id": top + len(self.rows), "w0": a, "w1": b, "t0": ws[0]["t0"], "t1": ws[-1]["t1"]}
                self.rows.append(s | row | {"text": " ".join(w["w"] for w in ws)})
                self.real[row["id"]] = s["id"]
        self.kept_words = {i for r in self.rows for i in range(r["w0"], r["w1"] + 1)}
        self.silent = [(k, a) for k, a in enumerate(self.parts) if a["spans"] and not a["words"] and a is not self.front]
        ks = [self.order[i] for i in sorted(self.kept_words)]
        self.moved = ks != sorted(ks) or bool(self.silent)

    def rows_of(self, sids: set[int]) -> set[int]:
        """The rows that hold the end of one of these sentences."""
        last = {self.real[r["id"]]: r["id"] for r in self.rows}
        return {last[s] for s in sids if s in last}

    @staticmethod
    def runs(idx: set[int]) -> list[tuple[int, int]]:
        return _runs(sorted(idx))

    def drop(self, rows: set[int], why: str) -> None:
        for r in self.rows:
            if r["id"] in rows:
                self.gone |= dict.fromkeys(range(r["w0"], r["w1"] + 1), why)

    def with_silent(
        self, pieces: list[dict], words: list[dict], avoid: list[tuple[float, float]], without: Callable
    ) -> list[dict]:
        """``pieces`` (each inside one part) with the stretches without words in their places."""
        placed = []
        for p in pieces:
            inside = [w["i"] for w in words if w["i"] in self.kept_words and p["src0"] <= (w["t0"] + w["t1"]) / 2 < p["src1"]]
            placed.append((self.order[inside[0]] if inside else placed[-1][0] if placed else 0, p))
        taken = [(p["src0"], p["src1"]) for p in pieces]
        for k, a in self.silent:
            for t0, t1 in a["spans"]:
                new = without([{"src0": t0, "src1": t1, "sids": [], "reason": PLANNED}], sorted([*avoid, *taken]))
                new = [p for p in new if p["src1"] - p["src0"] >= 0.12]
                placed += [(k, p) for p in new]
                taken += [(p["src0"], p["src1"]) for p in new]
        return [p for _, p in sorted(placed, key=lambda x: x[0])]

    def by_hand(
        self, pieces: list[dict], words: list[dict], edits: dict, fps: float, avoid: list[tuple[float, float]], why: str
    ) -> tuple[list[dict], str]:
        """``pieces`` with the stretches a person left out or put in in Review (``edits.json`` ``cut_spans`` and
        ``keep_spans``), and a notice for what they could not change: speech goes by its sentences. A piece keeps its place
        in the approved order; ``why`` is the reason a changed piece carries."""
        silent = lambda p: not self.kept_words or not p.get("sids")  # noqa: E731
        self.taken = _cuts(edits, fps)
        speech = words if self.kept_words else []
        out, notes, added = cut_spans.beside_words(pieces, speech, edits, fps, avoid, why, silent)
        self.added += [(a, b, self._part_of(near, words)) for a, b, near in added]
        return out, "; ".join(notes)

    def _part_of(self, piece: dict, words: list[dict]) -> int:
        """The part a piece plays, by the stretch it shows most of or its first word."""
        a, b = float(piece["src0"]), float(piece["src1"])
        shown = [(sum(max(0.0, min(b, t1) - max(a, t0)) for t0, t1 in s["spans"]), k) for k, s in self.silent]
        if shown and max(shown)[0] > 0 and not piece.get("sids"):
            return max(shown, key=lambda x: x[0])[1]
        said = [w["i"] for w in words if w["i"] in self.kept_words and a <= (w["t0"] + w["t1"]) / 2 < b]
        return self.order[said[0]] if said else max(shown, default=(0.0, 0), key=lambda x: x[0])[1]

    def silent_part(self, pieces: list[dict]) -> list[int | None]:
        """Per piece the part without words it shows, or None."""
        mid = [(p["src0"] + p["src1"]) / 2 for p in pieces]
        return [next((k for k, a in self.silent if any(t0 <= t <= t1 for t0, t1 in a["spans"])), None) for t in mid]

    def chapter_rows(self, words: list[dict], edits: dict) -> list[dict]:
        """The approved chapters as the plan writes them, each at the first word of its part."""
        first = {a["id"]: next((i for i in a["words"] if i in self.kept_words), None) for a in self.parts}
        got = [(first.get(c["id"]), c["title"]) for c in self.chapters]
        rows = [{"id": self.of_word[i], "title": t, "at": words[i]["t0"]} for i, t in got if i is not None]
        if not edits.get("chapters"):
            return rows
        by_id = {c["id"]: c for c in rows}
        return [by_id.get(c["id"], {}) | c for c in edits["chapters"]]

    def record(self, ctx: Any, words: list[dict], edl: dict, removed: set[int], by_hand: set[int], note: str | None) -> None:
        """What became of every part, read from the finished cut. ``by_hand``: the words a person took out."""
        body = [p for p in edl["pieces"] if not p.get("cold_open")]
        mid = lambda w: (w["t0"] + w["t1"]) / 2  # noqa: E731
        plays = {w["i"] for w in words if w["i"] not in removed and any(p["src0"] <= mid(w) < p["src1"] for p in body)}
        edits, why, more = ctx.edits(), {}, {}
        for k, a in enumerate(self.parts):
            put_in = [(t0, t1) for t0, t1, part in self.added if part == k]
            back = {i for i in self.back if self.order[i] == k}
            back |= {w["i"] for w in words if w["i"] in plays and any(t0 <= mid(w) < t1 for t0, t1 in put_in)}
            said = HAND if a is self.front and edits.get("cold_open") is not None else ""
            if not said:
                why[a["key"]], said = self._part(a, k, body, plays, edl, by_hand, note)
            if put_in and a["words"]:
                said = f"{said or HAND}: {sum(t1 - t0 for t0, t1 in put_in):.1f} s are put in after it"
            more[a["key"]] = {**({"note": said} if said else {}), **({"back": sorted(back)} if back else {})}
        off = ctx.own.get("plan.chapters") is False  # said for this video, which taking out the last one does
        for key, said in chapters(self.chapters, self.parts, words, plays, self.of_word, edl, edits, off).items():
            more[key] = {"note": said} if said else {}
        pins.record(ctx, "cut", [*self.parts, *self.chapters, *(a for a in self.asks if a["key"] == "end")], why, more=more)

    def _part(
        self, a: dict, k: int, body: list, plays: set[int], edl: dict, by_hand: set[int], note: str | None
    ) -> tuple[str, str]:  # fmt: skip
        """Why a part does not play as approved, or what a person changed about it."""
        if not a["spans"]:
            return a["why"], ""
        if a is self.front:
            private = any(self.of_word.get(i) in self.private for i in a["words"])
            return ("" if edl.get("cold_open") else PRIVATE if private else note or "the line could not be played twice"), ""
        if not a["words"]:
            left, hand, why = _coverage(a, self.taken, body, edl["fps"])
            more = sum(t1 - t0 for t0, t1, part in self.added if part == k)
            said = [f"{hand:.1f} s are left out"] if hand > 0.02 else []
            said += [f"{more:.1f} s are put in"] if more > 0.02 else []
            if not left and more <= 0.02:
                said = ["this part is left out"]
            if why and any(x < t1 and t0 < y for x, y in self.shy for t0, t1 in a["spans"]):  # left out beside something private
                return PRIVATE, ""
            return why, f"{HAND}: {' and '.join(said)}" if said and not why else ""
        lost = [i for i in a["words"] if (i not in plays or self.order[i] != k) and (i in self.sure or i in self.gone)]
        if not lost:
            return "", f"{HAND}: words are back in it" if any(self.order[i] == k for i in self.back) else ""
        if all(i in by_hand or self.gone.get(i) == HAND for i in lost):  # also where a privacy rule finds the same words
            return "", HAND
        if any(self.of_word.get(i) in self.private for i in lost):
            return PRIVATE, ""
        i = next(i for i in lost if self.gone.get(i) != HAND)
        elsewhere = "its words already play in another part" if self.order[i] != k else "there is no clean cut around its words"
        return self.gone.get(i) or elsewhere, ""


def _cuts(edits: dict, fps: float) -> list[tuple[float, float]]:
    return [(x / fps, y / fps) for x, y in cut_spans.frames(edits, "cut_spans", fps)]


def _coverage(a: dict, taken: list, pieces: list, fps: float) -> tuple[list, float, str]:
    """Only automatic cuts can move to a beat. Review edits stop at their frame boundaries."""
    wanted = cut_spans.minus(a["spans"], taken)
    if taken:
        wanted = [(x, y) for x, y in wanted if round(y * fps) - round(x * fps) >= fps * cut_spans.SHORTEST_S - 1e-6]
    hand = sum(y - x for x, y in a["spans"]) - sum(y - x for x, y in wanted)
    gaps = cut_spans.minus(wanted, [(p["src0"], p["src1"]) for p in pieces if not p.get("cold_open")])
    lost = sum(b - a for a, b in gaps)
    slack = 1 / fps + 0.0001 if hand > 0 else NEAR_S
    why = f"{lost:.1f} s of the approved part are missing" if lost > slack or (wanted and gaps == wanted) else ""
    return wanted, hand, why


def removed_words(docs: dict, words: list[dict]) -> set[int]:
    """Only speech the current Review edit actually leaves out."""
    edits = docs.get("edits") or {}
    cut = set(edits.get("cut") or []) - set(edits.get("keep") or [])
    removed = {i for s in docs.get("sentences") or [] if s["id"] in cut for i in range(s["w0"], s["w1"] + 1)}
    if refs := edits.get("cut_words"):
        hand = (docs.get("trims") or {}).get("hand") or []
        hits, _ = word_cuts.resolve(refs, words, hand)
        removed.update(i for indices in hits.values() for i in indices)
    return removed


def missing_footage(a: dict, edl: dict, edits: dict) -> str:
    """Compare the remaining approved intervals against the final recording spans."""
    taken = _cuts(edits, edl["fps"]) if edits.get("cut_spans") else []
    return _coverage(a, taken, edl["pieces"], edl["fps"])[2]


def _runs(idx: list[int]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for i in idx:
        if out and i == out[-1][1] + 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return [(a, b) for a, b in out]
