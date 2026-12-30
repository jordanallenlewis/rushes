"""Data pictures (#1098): charts and maps from a file, as a kind of scene (docs/design/data-pictures.md).

`plans` turns the rows of ``edits.json`` that hold one into scenes on the words that are still in the video; `make` gives
the checked score, which the storyboard plays and the render paints like any other scene's.

Invariants:
- A picture follows its words when the cut changes. Test: tests/test_numbers_make.py::test_the_picture_follows_its_words
- The finished picture stands long enough to read, or there is none. Test: tests/test_numbers_make.py::test_the_end_can_be_read
- The same document, file and words give the same score. Test: tests/test_numbers_make.py::test_same_words_same_score
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from .. import plan
from .. import say as Y
from ..style import Style
from . import base, check, places, series
from . import doc as D
from . import table as T

BUILD: dict[str, base.Builder] = {
    "bars": series.bars,
    "record": series.record,
    "averages": series.averages,
    "lines": series.lines,
    "map": places.flat,
    "globe": places.globe,
}
NEAR_S = 0.25  # a word that was heard again may have moved so far
SAME_S = 0.03  # and one that was not, so far
AFTER_S = 0.1  # the picture stays this long after its last word

__all__ = ["BUILD", "D", "T", "build", "clock", "is_one", "moments", "place", "read"]


def is_one(scene: object) -> bool:
    return isinstance(scene, dict) and "data" in scene


def clock(row: dict, add: float) -> dict:
    """A row with all its times moved by ``add``: from the clock of its recording to the one of the take."""
    if not add:
        return row
    out = {**row, "t": row["t"] + add, **({"until": row["until"] + add} if "until" in row else {})}
    if is_one(row.get("scene")):

        def later(d: object) -> object:
            if isinstance(d, dict):
                return {k: v + add if k == "t" else later(v) for k, v in d.items()}
            return [later(v) for v in d] if isinstance(d, list) else d

        out["scene"] = later(row["scene"])
    return out


def read(take: Path | None, doc: dict) -> T.Table:
    """The document's file. ``BadTable`` says why it cannot be used."""
    if take is None:
        raise T.BadTable("there is no project to read the file from")
    return T.read(take, str(doc.get("file") or ""))


def moments(doc: dict) -> list[dict]:
    """What of a document happens on a word of its own, in the order it is written."""
    return [*([doc["start"]] if "start" in doc else []), *doc.get("marks", []), *doc.get("groups", [])]


def place(
    row: dict, words: Sequence[Y.Word], took: Sequence[float], take: Path | None, by: str, stop: float
) -> tuple[plan.Scene | None, str]:
    """The scene of one row on the words that are left of it, or why there is none. ``stop``: when something else needs
    the picture."""
    doc = row["scene"]["data"]
    until = float(row.get("until", row["t"]))
    inside = [k for k, t in enumerate(took) if float(row["t"]) - SAME_S <= t <= until + SAME_S]
    if "opening_end" in row:
        inside = [k for k in inside if (words[k].t0 < row["opening_end"]) == row["front"]]
    if not inside:
        return None, "the words it is shown on are not in the video any more"
    runs: list[list[int]] = [[inside[0]]]
    for a, b in zip(inside, inside[1:]):  # parts can be moved apart: the picture stays with most of its words
        if b == a + 1 and took[b] >= took[a]:
            runs[-1].append(b)
        else:
            runs.append([b])
    run = max(runs, key=len)
    part = words[run[0] : run[-1] + 1]
    try:
        table = read(take, doc)
    except T.BadTable as e:
        return None, str(e)
    if wrong := D.problems(doc, table, part):
        return None, "; ".join(wrong)

    def on(m: dict) -> int:
        """The word a moment falls on: its own, or, when that was cut, the next one that is still there. Somebody who
        speaks fast says three words in half a second: the word before is not close enough."""
        if "t" not in m:
            return 0
        t, said = float(m["t"]), Y.bare(str(m.get("word", "")))
        near = [
            (abs(took[k] - t), n)
            for n, k in enumerate(run)
            if said and abs(took[k] - t) <= NEAR_S and Y.bare(words[k].text) == said
        ]
        if near:
            return min(near)[1]
        return next((n for n, k in enumerate(run) if took[k] >= t - SAME_S), len(run) - 1)

    at = [on(m) for m in moments(doc)]
    last = max([*at, 0])
    rows = D.resolve(doc, table)
    told = [len(f"{m.get('label', '')} {rows.names[m['k']]}".split()) for m in rows.marks]
    told += [len(f"{g['label']} average {g['names'][0]} to {g['names'][1]}".split()) for g in rows.groups]
    label = max(told, default=4)
    need = part[last].t0 + base.SETTLE_S + check.rest(label) + (0.0 if at else 2.0)
    t1 = max(part[-1].t1 + AFTER_S, min(need, stop))
    return plan.Scene(part[0].t0, t1, run[0], run[-1], {"data": doc, "on": at}, 0.0, by), ""


def build(
    s: plan.Scene, part: Sequence[Y.Word], f0: int, f1: int, fps: float, style: Style, size: tuple[int, int], area: base.Box,
    text_px: float, take: Path | None,
) -> dict:  # fmt: skip
    """The checked score. ``ValueError`` says in words what is wrong."""
    doc, at = s.doc["data"], list(s.doc["on"])
    table = read(take, doc)
    if wrong := D.problems(doc, table, part):
        raise ValueError("; ".join(wrong))
    rows = D.resolve(doc, table)

    def frame(n: int) -> float:
        return float(max(0, round(part[n].t0 * fps) - f0))

    start = frame(at.pop(0)) if "start" in doc else 0.0
    frames, on = [frame(n) for n in at], [*([s.doc["on"][0]] if "start" in doc else [0]), *at]
    if frames != sorted(frames):
        raise ValueError("what is pointed out has to come in the order it is said")
    when = base.When(f1 - f0, fps, max(start, 1.0), frames, frame(len(part) - 1))
    page = base.Page(doc, rows, when, style, size, area)
    BUILD[doc["kind"]](page)
    score = page.score()
    for fact, n in zip(score["facts"], on):
        fact["word"] = n
    again = D.resolve(doc, T.fresh(take, table.name))
    if again.table.sha256 != table.sha256:
        raise ValueError(f"{table.name} was changed just now")
    if wrong := check.problems(score, rows, again, text_px):
        raise ValueError("; ".join(wrong))
    done = check.last_change(score)
    late = [len(n["_text"].split()) for n in score["nodes"] if "_text" in n and n["on"][0] >= max(1, done - fps)]  # came last
    words = max(late, default=2)
    if (left := (score["frames"] - done) / fps) < check.rest(words) - 0.35:
        raise ValueError(
            f"the finished picture would stand for {max(0.0, left):.1f} s, too short to read. End it on a later word, or point out sooner"
        )
    return score
