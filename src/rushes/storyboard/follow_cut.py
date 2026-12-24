"""The approved storyboard inside the cut: which words play, in which order, and what became of every part (#849).

``Board`` turns the asks (``work/pins/cut.json``) into what ``stages.cut.build_edl`` already works with: sentence rows, a
playing order per word, and stretches without words. Every run of approved words is a row of its own, so a word that was
taken out is cut speech like any other. Private or damaged words and later edits by the person come before the storyboard.

Invariants:
- The approved words play, in the approved order, and nothing else. Test: tests/test_storyboard_bind.py::test_the_cut_plays_the_approved_words_in_the_approved_order
- A stretch a person left out or put in in Review wins over the storyboard, and its part says so; without it the approved
  cut is back. Test: tests/test_storyboard_bind.py::test_a_change_by_hand_wins_over_the_storyboard
- A word that may not play is left out and the part says why. Test: tests/test_storyboard_bind.py::test_private_words_are_left_out_and_the_part_says_so
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .. import cut_spans
from . import pins

HAND = "changed by you in Review"
PLANNED = "the approved storyboard has it here"  # why a stretch without words is in the edit
NEAR_S = 0.25  # a stretch without words is as approved when its length is this close


class Board:
    def __init__(
        self, asks: list[dict], words: list[dict], sents: list[dict], *, keep: set[int], cut: set[int], private: set[int],
        damaged: Callable[[list[dict]], bool],
    ):  # fmt: skip
        self.asks = asks
        self.parts = [a for a in asks if a["key"].endswith("/words")]
        self.chapters = next((a for a in asks if a["key"] == "chapters"), None)
        self.end_card = any(a["key"] == "end" for a in asks)
        self.of_word = {i: s["id"] for s in sents for i in range(s["w0"], s["w1"] + 1)}
        self.private, self.cut, self.keep = private, cut, keep
        self.taken: list[list[float]] = []  # what a person left out by hand of the stretches without words (seconds)
        self.added: list[tuple[float, float, int]] = []  # what they put in: start, end, the part it plays in or after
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
            near = self.order.get(i - 1, next((self.order[j] for j in sorted(self.order) if j > i), 0))
            self.order[i] = near
        self.rows, self.real = [], {}
        top = max((s["id"] for s in sents), default=0) + 1
        for s in sents:
            wanted = [i for i in range(s["w0"], s["w1"] + 1) if i in self.order]
            why = ""
            if s["id"] in private:
                why = "something private is said in it"
            elif s["id"] in cut:
                why = HAND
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
        last: dict[int, int] = {}
        for r in self.rows:
            last[self.real[r["id"]]] = r["id"]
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
        f = lambda t: round(float(t) * fps)  # noqa: E731
        at = lambda p: (f(p["src0"]), f(p["src1"]))  # noqa: E731
        silent = lambda p: not self.kept_words or not p.get("sids")  # noqa: E731
        out, notes = [dict(p) for p in pieces], []
        shut = [(int(a * fps), -int(-b * fps // 1)) for a, b in avoid]
        speech = [(int(w["t0"] * fps), -int(-w["t1"] * fps // 1)) for w in words] if self.kept_words else []
        self.taken = cut_spans.seconds(edits, "cut_spans")
        for want in cut_spans.frames(edits, "keep_spans", fps):
            free = cut_spans.minus([want], [*shut, *map(at, out)])
            room = cut_spans.minus(free, speech)
            if room != free:
                notes.append("a part you put in has speech in it: put that back by its sentence")
            for a, b in room:
                grow = next((i for i, p in enumerate(out) if silent(p) and abs(at(p)[1] - a) <= 1), None)
                lead = next((i for i, p in enumerate(out) if silent(p) and abs(at(p)[0] - b) <= 1), None)
                if grow is not None:
                    i, new = grow, {"src1": round(b / fps, 4)}
                elif lead is not None:
                    i, new = lead, {"src0": round(a / fps, 4)}
                else:
                    before = [(at(p)[1], i) for i, p in enumerate(out) if at(p)[1] <= a]
                    i = max(before)[1] + 1 if before else 0
                    out.insert(i, {"src0": round(a / fps, 4), "src1": round(b / fps, 4), "sids": []})
                    new = {}
                out[i] |= new | {"reason": why}
                near = out[i] if new else out[i - 1 if i else min(1, len(out) - 1)]
                self.added.append((a / fps, b / fps, self._part_of(near, words)))
        left: list[dict] = []
        for p in out:
            parts = cut_spans.minus([at(p)], cut := cut_spans.frames(edits, "cut_spans", fps))
            if parts == [at(p)] or not silent(p):
                if parts != [at(p)] and cut:
                    notes.append("a part you left out has speech in it: leave that out by its sentence")
                left.append(p)
                continue
            left += [p | {"src0": round(a / fps, 4), "src1": round(b / fps, 4), "reason": why} for a, b in parts if b - a > 1]
        return left, "; ".join(dict.fromkeys(notes))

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

    def chapter_rows(self, words: list[dict]) -> list[dict]:
        """The approved chapters as the plan writes them, each at the first word of its part."""
        first = {a["id"]: next((i for i in a["words"] if i in self.kept_words), None) for a in self.parts}
        got = [(first.get(c["part"]), c["title"]) for c in (self.chapters or {}).get("chapters", [])]
        return [{"id": self.of_word[i], "title": t, "at": words[i]["t0"]} for i, t in got if i is not None]

    def record(self, ctx: Any, words: list[dict], edl: dict, removed: set[int], note: str | None) -> None:
        """What became of every part, read from the finished cut."""
        body = [p for p in edl["pieces"] if not p.get("cold_open")]
        mid = lambda w: (w["t0"] + w["t1"]) / 2  # noqa: E731
        plays = {w["i"] for w in words if w["i"] not in removed and any(p["src0"] <= mid(w) < p["src1"] for p in body)}
        done = [self._part(a, k, words, body, plays, edl, note) for k, a in enumerate(self.parts)]
        spoken = [bool(a["words"]) for a in self.parts]
        for k, r in enumerate(done):
            put_in = [(t0, t1) for t0, t1, part in self.added if part == k]
            back = {i for i in self.back if self.order[i] == k}
            back |= {w["i"] for w in words if w["i"] in plays and any(t0 <= mid(w) < t1 for t0, t1 in put_in)}
            if back:
                r["back"] = sorted(back)
            if put_in and spoken[k]:
                more = f"{sum(t1 - t0 for t0, t1 in put_in):.1f} s are put in after it"
                r |= (
                    {"state": "adjusted", "why": f"{HAND}: {more}"}
                    if r["state"] == "followed"
                    else {"why": f"{r['why']}; {more}"}
                )
        if self.chapters:
            asked, got = [c["title"] for c in self.chapters["chapters"]], [c["title"] for c in edl["chapters"]]
            if got == asked:
                done.append(pins.row(self.chapters))
            else:
                lost = [t for t in asked if t not in got]
                why = "the video is too short for chapters, or they are too close together" if not got else (
                    f"no room for {', '.join(lost)}: chapters must be some seconds apart")  # fmt: skip
                done.append(pins.row(self.chapters, "adjusted" if got else "not_possible", why))
        done += [pins.row(a) for a in self.asks if a["key"] == "end"]
        pins.record(ctx, "cut", done)

    def _part(self, a: dict, k: int, words: list, body: list, plays: set[int], edl: dict, note: str | None) -> dict:
        if not a["spans"]:
            return pins.row(a, "not_possible", a["why"])
        if a is self.front:
            if edl.get("cold_open"):
                return pins.row(a)
            return pins.row(a, "not_possible", note or "the line could not be played twice")
        if not a["words"]:
            want = sum(t1 - t0 for t0, t1 in a["spans"])
            got = sum(max(0.0, min(t1, p["src1"]) - max(t0, p["src0"])) for t0, t1 in a["spans"] for p in body)
            over = lambda s0, s1: sum(max(0.0, min(s1, t1) - max(s0, t0)) for t0, t1 in a["spans"])  # noqa: E731
            hand = min(max(0.0, want - got), sum(over(s0, s1) for s0, s1 in self.taken))
            more = sum(t1 - t0 for t0, t1, part in self.added if part == k)
            if hand > 0.02 or more > 0.02:  # the storyboard gives way to what the person did after it
                if got <= 0.12 and more <= 0.02:
                    return pins.row(a, "adjusted", f"{HAND}: this part is left out")
                said = [f"{hand:.1f} s are left out"] if hand > 0.02 else []
                said += [f"{more:.1f} s are put in"] if more > 0.02 else []
                return pins.row(a, "adjusted", f"{HAND}: {' and '.join(said)}")
            if abs(want - got) <= NEAR_S:
                return pins.row(a)
            why = "the picture is damaged there, something private is said, or it already plays in another part"
            return pins.row(a, "adjusted" if got > 0.12 else "not_possible", f"{want - got:.1f} s are left out: {why}")
        mine = [i for i in a["words"] if self.order[i] == k]
        lost = [i for i in a["words"] if (i not in plays or self.order[i] != k) and (i in self.sure or i in self.gone)]
        if not lost:
            back = {self.of_word[i] for i in self.back if self.order[i] == k}
            return pins.row(a, "adjusted", f"{HAND}: words are back in it") if back else pins.row(a)
        i = next((i for i in lost if i in self.gone), lost[0])
        why = self.gone.get(i) or (
            "its words already play in another part" if self.order[i] != k else "there is no clean cut around its words"
        )
        said = " ".join(words[j]["w"] for j in lost[:6]) + (" ..." if len(lost) > 6 else "")
        if not any(j in plays for j in mine):
            return pins.row(a, "not_possible", why)
        return pins.row(a, "adjusted", f'"{said}" is left out: {why}')


def _runs(idx: list[int]) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for i in idx:
        if out and i == out[-1][1] + 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return [(a, b) for a, b in out]
