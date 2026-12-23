"""The approved storyboard inside the cut: which words play, in which order, and what became of every part (#849).

``Board`` turns the asks (``work/pins/cut.json``) into what ``stages.cut.build_edl`` already works with: sentence rows, a
playing order per word, and stretches without words. Every run of approved words is a row of its own, so a word that was
taken out is cut speech like any other. Private or damaged words and later edits by the person come before the storyboard.

Invariants:
- The approved words play, in the approved order, and nothing else. Test: tests/test_storyboard_bind.py::test_the_cut_plays_the_approved_words_in_the_approved_order
- A word that may not play is left out and the part says why. Test: tests/test_storyboard_bind.py::test_private_words_are_left_out_and_the_part_says_so
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from . import pins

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
                why = "you took the sentence out in Review"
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
                new = without([{"src0": t0, "src1": t1, "sids": []}], sorted([*avoid, *taken]))
                new = [p for p in new if p["src1"] - p["src0"] >= 0.12]
                placed += [(k, p) for p in new]
                taken += [(p["src0"], p["src1"]) for p in new]
        return [p for _, p in sorted(placed, key=lambda x: x[0])]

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
        for k, r in enumerate(done):
            if back := sorted(i for i in self.back if self.order[i] == k):
                r["back"] = back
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
            if abs(want - got) <= NEAR_S:
                return pins.row(a)
            why = "the picture is damaged there, something private is said, or it already plays in another part"
            return pins.row(a, "adjusted" if got > 0.12 else "not_possible", f"{want - got:.1f} s are left out: {why}")
        mine = [i for i in a["words"] if self.order[i] == k]
        lost = [i for i in a["words"] if (i not in plays or self.order[i] != k) and (i in self.sure or i in self.gone)]
        if not lost:
            back = {self.of_word[i] for i in self.back if self.order[i] == k}
            return pins.row(a, "adjusted", "you put words back in Review") if back else pins.row(a)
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
