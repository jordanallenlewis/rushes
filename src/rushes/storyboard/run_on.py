"""No flash of the speaker between two pictures of a storyboard (#994).

Two clips whose phrases are said shortly after each other would leave a moment of the speaker between them, which the
last check of the finished video fails (``broll_no_flash``: under ``rushes.broll.FLASH_S``). So the first clip runs on to
the second; where its file ends too soon the second is left out. Either way the part says so (``why``).

``mend`` changes a proposal. ``close`` is the same rule on the times of pictures somebody chose by hand, as the build
lays them (``storyboard.follow.pictures``) and as the page plays them (``ui/src/lib/storyboard.ts``).

Invariants:
- No proposal holds a gap the last check would fail. Test: tests/test_storyboard_no_flash.py::test_no_storyboard_holds_a_gap_the_last_check_fails
- A clip never runs on past the end of its file. Test: tests/test_storyboard_no_flash.py::test_the_second_clip_is_left_out_where_the_first_one_ends
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..broll import FLASH_S

ROUND_S = 0.1  # the build counts in frames and hears the words a little earlier or later than the quick read did
Place = Callable[[int, dict, float, float], float | None]  # (beat, picture, seconds into the part, how long): its start
MOST = 200  # rounds: every one closes a gap or takes a picture out


def window(start: float | Callable[[float], float | None], hold: float, gap: float, length: float) -> tuple[float | None, float]:
    """Clip bounds after filling a short gap. A fixed start stays. A start chosen by the words depends on the whole
    time shown. If the words say nothing, leave the start undecided."""
    shown = min(length, hold + (gap if 0 < gap < FLASH_S - 1e-6 else 0.0))
    first = start if isinstance(start, (int, float)) else start(shown)
    return first, min(length, (first or 0.0) + shown)


def close(shown: list[dict], length: dict[str, float], gaps: list[tuple[float, float]] | None = None) -> list[dict]:
    """Set the output and clip bounds in seconds. A section break keeps its gap. Where the file runs out, the next
    picture starts early for the rest."""
    for i, a in enumerate(shown):
        b = shown[i + 1] if i + 1 < len(shown) else None
        gap = b["at"] - a["end"] if b else 0.0
        if b and any(a["end"] <= x and y <= b["at"] for x, y in gaps or ()):
            gap = 0.0
        seconds = math.inf if a["still"] else length.get(a["file"], a["from"] + a["end"] - a["at"])
        a["from"], a["to"] = window(a["from"], a["end"] - a["at"], gap, seconds)
        if b and 1e-6 < gap < FLASH_S - 1e-6:
            b["at"] = a["end"] = max(a["end"], min(b["at"], a["at"] + a["to"] - a["from"]))
            if not b["still"]:
                room = length.get(b["file"], math.inf) - (b["end"] - b["at"])
                b["from"] = max(0.0, min(b["from"], room))
    return shown


def played(spans: list[list[float]], t: float) -> float:
    """How much of these stretches has played when second ``t`` of the recording is heard."""
    return sum(max(0.0, min(b, t) - a) for a, b in spans)


def _over(b: dict) -> list[dict]:
    from .bind import _shown  # noqa: PLC0415 - the same pictures the build is asked for

    return _shown(b)


def laid(beats: list[dict], rows: list[dict]) -> list[dict]:
    """Every picture over the kept parts on the clock of the video: ``{beat, seen, at, end, early, late}``. ``early`` and
    ``late``: where the build has it, which starts and ends a picture with its part when it is close to that."""
    from .follow import EDGE_S, HOLD_SLACK_S  # noqa: PLC0415

    by_id, out = {b["id"]: k for k, b in enumerate(beats)}, []
    for r in rows:
        if not r["keep"] or r["id"] not in by_id:
            continue
        k = by_id[r["id"]]
        over = _over(beats[k])
        starts = [played(r["spans"], s["start"]["t"]) if s.get("start") else 0.0 for s in over]
        for n, (s, at) in enumerate(zip(over, starts)):
            stop = min([r["s"], *starts[n + 1 : n + 2]])
            end = min(stop, at + float(s.get("hold") or r["s"]))
            if end <= at:
                continue
            early = 0.0 if at < EDGE_S else at
            late = stop if stop - end < HOLD_SLACK_S else end
            out.append({"beat": k, "seen": s, "at": r["from"] + at, "end": r["from"] + end,
                        "early": r["from"] + early, "late": r["from"] + late})  # fmt: skip
    return sorted(out, key=lambda x: x["at"])


def flashes(beats: list[dict], rows: list[dict]) -> list[tuple[dict, dict]]:
    """The pairs of pictures with less of the speaker between them than the last check takes."""
    shown = laid(beats, rows)
    return [(a, b) for a, b in zip(shown, shown[1:]) if b["at"] - a["end"] > 0.005 and b["early"] - a["late"] < FLASH_S + ROUND_S]


def mend(beats: list[dict], files: list[dict], place: Place | None = None) -> None:
    """Close every such gap of a proposal, in place. ``files``: the recordings and the library, with ``duration`` and
    ``words``. ``place``: from where a clip fits the words when it shows for longer (``in_time.settle``)."""
    from . import edits  # noqa: PLC0415 - it reads this package's board

    if len([s for b in beats for s in _over(b)]) < 2:
        return
    length = {r["name"]: float(r["duration"] or 0.0) for r in files}
    doc = {"title": "", "beats": beats, "left_out": []}
    said = edits.words_of(doc, {r["name"]: r.get("words") or [] for r in files})
    for _ in range(MOST):
        rows = edits.resolve(doc, said, {})["parts"]
        found = flashes(beats, rows)
        if not found:
            return
        a, b = found[0]
        if why := _run_on(beats, rows, a, b, length, place):
            _leave_out(beats, a, b, why)


def _run_on(beats: list[dict], rows: list[dict], a: dict, b: dict, length: dict[str, float], place: Place | None = None) -> str:
    """The first picture goes on until the second one starts, also over the start of the next part. Else why not: its file is too
    short, or a shot that is still to be filmed, or a part too short for any picture, lies between. Where only a moment of the next part would be left for it
    (``follow.MIN_S``: the build shows no picture for less), the second picture starts with that part instead."""
    from .follow import MIN_S  # noqa: PLC0415

    first, gap = a["seen"], b["at"] - a["end"]
    begin, row = float(first.get("from") or 0.0), {r["id"]: r for r in rows}
    until, lasts = b["at"], b["at"] - row[beats[b["beat"]]["id"]]["from"]
    if b["beat"] != a["beat"] and 0.005 < lasts < MIN_S:
        until -= lasts  # the second one starts with its part
    if place and (new := place(a["beat"], first, a["at"] - row[beats[a["beat"]]["id"]]["from"], until - a["at"])) is not None:
        begin = new  # a clip the words placed ends where they say, so it starts earlier when it shows for longer
    if first["kind"] != "still" and begin + (until - a["at"]) > length.get(first["file"], 0.0) + 0.005:
        return "that clip is too short to run on until then"
    between = range(a["beat"] + 1, b["beat"] + 1)
    if any(beats[k]["seen"]["kind"] == "missing" for k in between):
        return "a shot that is still to be filmed lies between them"
    if any(0.005 < row[beats[k]["id"]]["s"] < MIN_S for k in between[:-1]):
        return "the part between them is too short to show a picture"
    mine = row[beats[a["beat"]]["id"]]
    moved = {"from": begin} if begin != float(first.get("from") or 0.0) else {}
    _change(beats, a, hold=round(min(mine["from"] + mine["s"], b["at"]) - a["at"], 2), **moved)
    for k in between:
        beat, r = beats[k], row[beats[k]["id"]]
        lasts = min(r["from"] + r["s"], b["at"]) - r["from"]
        if lasts <= 0.005:
            continue
        if k == b["beat"] and lasts < MIN_S:
            second, whole = b["seen"], b["end"] - b["at"] + lasts
            new = place(k, {x: v for x, v in second.items() if x != "start"}, 0.0, whole) if place else None
            begins = float(second.get("from") or 0.0) if new is None else new
            room = length.get(second["file"], 0.0) - begins if second["kind"] != "still" else r["s"]
            moved = {"from": begins} if new is not None else {}
            _change(beats, b, start=None, hold=round(min(whole, max(room, b["end"] - b["at"])), 2), **moved)
            continue
        on = {x: first[x] for x in ("kind", "file", "shows", "shot", "layout", "insert") if x in first}
        on |= {"from": round(begin + r["from"] - a["at"], 2) if first["kind"] != "still" else 0.0, "hold": round(lasts, 2)}
        on["runs_on"] = True
        own = beat["seen"]
        over = _over(beat)
        on["otherwise"] = own.get("otherwise", own) if over else own
        if over:
            on["more"] = [{x: v for x, v in s.items() if x not in ("more", "otherwise")} for s in over]
        beat["seen"] = on
    for k in range(a["beat"], b["beat"]):
        if beats[k].get("next"):
            beats[k]["next"] = {"join": "cut", "why": "the same picture runs on" if _over(beats[k]) else "another view"}
    _say(beats[b["beat"]], f"{_name(first)} runs on until {_name(b['seen'])} comes, so that the speaker is not seen for only "
         f"{gap:.1f} s between them.")  # fmt: skip
    return ""


def _leave_out(beats: list[dict], a: dict, b: dict, why: str) -> None:
    beat, gone = beats[b["beat"]], b["seen"]
    rest = [s for s in _over(beat) if s is not gone]
    own = beat["seen"].get("otherwise") or {"kind": "speaker"}
    if rest:
        first, *more = [{x: v for x, v in s.items() if x not in ("more", "otherwise")} for s in rest]
        beat["seen"] = first | ({"more": more} if more else {}) | {"otherwise": own}
    else:
        beat["seen"] = own
    word = f' at "{gone["start"]["word"]}"' if gone.get("start") else ""
    _say(beat, f"{_name(gone)} is left out{word}: it would come {b['at'] - a['end']:.1f} s after {_name(a['seen'])}, and "
         f"{why}.")  # fmt: skip


def _change(beats: list[dict], shown: dict, **new: Any) -> None:
    """Another length or start for one picture (None: without that entry), without touching the plan the beat was made from."""
    beat, old = beats[shown["beat"]], shown["seen"]
    now = {x: v for x, v in {**old, **new}.items() if x not in new or v is not None}
    if beat["seen"] is old:
        beat["seen"] = now
    else:
        beat["seen"] = {**beat["seen"], "more": [now if s is old else s for s in beat["seen"]["more"]]}


def _name(seen: dict) -> str:
    return Path(str(seen["file"])).name


def _say(beat: dict, what: str) -> None:
    if what not in beat["why"]:
        beat["why"] = f"{beat['why']} {what}".strip()
