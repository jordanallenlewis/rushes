"""Where an approved part plays in the finished cut, and its pictures and camera moves on that clock (#849).

``work/pins/<step>.json`` names a part by its words and its stretches of the recording; the cut decided where those play.
``Clock`` finds them again, so a picture starts on its word whatever was taken out before it. ``pictures`` lays the
approved clips and stills over the voice, as the storyboard page plays them.

Invariants:
- An approved picture starts on its word and stays inside its part. Test: tests/test_storyboard_follow.py::test_pictures_lie_where_the_storyboard_shows_them
- Only to keep the speaker from flashing between two pictures does one run on or start early. Test: tests/test_storyboard_follow.py::test_the_speaker_never_flashes_between_two_pictures
- What could not be done as asked is said with a reason. Test: tests/test_storyboard_follow.py::test_every_reason_is_said_once
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from ..broll import FLASH_S, VETO_TOL, insert_cfg
from ..decision_id import decision_key, ms

HARD = ("none", "cut", "end", "")
EDGE_S = 0.35  # a picture this close to an edge of its part starts or ends with it: no flash of what is under it
HOLD_SLACK_S = 0.5
MIN_S = 0.5  # a picture shown for less is a flash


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


class Clock:
    """Take time of a part -> output frames. ``pieces``: the edl's."""

    def __init__(self, pieces: list[dict], words: list[dict], fps: float):
        self.pieces, self.words, self.fps = pieces, [w | {"i": i} for i, w in enumerate(words)], fps

    def stretches(self, ask: dict) -> list[tuple[float, float, int, int]]:
        """``(src0, src1, f0, f1)`` of the part, in playing order: the pieces it is in, up to the words of its neighbours."""
        front, own, out = bool(ask.get("front")), set(ask["words"]), []
        for p in self.pieces:
            if bool(p.get("cold_open")) != front:
                continue
            a, b = float(p["src0"]), float(p["src1"])
            if not own:
                spans = [(max(a, s0), min(b, s1)) for s0, s1 in ask["spans"]]
                out += [self._row(p, x, y) for x, y in spans if y - x > 0.04]
                continue
            inside = [w for w in self.words if a <= (w["t0"] + w["t1"]) / 2 < b]
            mine = [k for k, w in enumerate(inside) if w["i"] in own]
            for k in mine:
                if k - 1 in mine:
                    continue
                last = k
                while last + 1 in mine:
                    last += 1
                x = a if k == 0 else (inside[k - 1]["t1"] + inside[k]["t0"]) / 2
                y = b if last == len(inside) - 1 else (inside[last]["t1"] + inside[last + 1]["t0"]) / 2
                out.append(self._row(p, x, y))
        return sorted(out, key=lambda r: r[2])

    def _row(self, p: dict, x: float, y: float) -> tuple[float, float, int, int]:
        at = lambda t: min(int(p["f1"]), max(int(p["f0"]), int(p["f0"]) + round((t - float(p["src0"])) * self.fps)))  # noqa: E731
        f1 = int(p["f1"]) if abs(y - float(p["src1"])) < 1e-6 else at(y)
        return (x, y, at(x), f1)

    def frame(self, rows: list[tuple[float, float, int, int]], t: float) -> int:
        """The output frame of take time ``t`` in a part, or of the next moment that plays."""
        for x, y, f0, f1 in rows:
            if x - 1e-6 <= t < y:
                return min(f1, f0 + round((t - x) * self.fps))
        later = [f0 for x, _, f0, _ in rows if x > t]
        return min(later) if later else rows[-1][3]


def pictures(
    asks: list[dict], clock: Clock, frames: dict[str, int], vetoes: list[dict], gaps: list[tuple[int, int]], *, layout: str,
    floor_s: float, settings: Callable[[dict], dict | None] = lambda s: None,
) -> tuple[list[dict], dict[str, tuple[str, str]]]:  # fmt: skip
    """The spans of the approved pictures as ``rushes.broll.plan`` makes them, and per ask what is not as approved
    (key -> (state, reason)). ``frames``: file -> its length in output frames (a still: any). ``vetoes``: what was
    changed in Review (edits.json ``broll``), which comes before the storyboard. ``settings``: what the profile says about a
    clip (``broll.insert_for``); what was decided on the storyboard itself comes before it."""
    fps, spans, odd = clock.fps, [], {}
    stills = {s["file"] for ask in asks for s in ask["shows"] if s["still"]}

    def say(ask: dict, state: str, why: str) -> None:
        odd.setdefault(ask["key"], (state, why))

    for ask in asks:
        rows = clock.stretches(ask)
        if not rows:
            say(ask, "not_possible", "the part is not in the video")
            continue
        start, end = rows[0][2], rows[-1][3]
        edge, shown = round(EDGE_S * fps), []
        for s in ask["shows"]:
            f0 = start if s["at"] is None else clock.frame(rows, s["at"])
            shown.append((start if f0 - start < edge else f0, s))
        for k, (f0, s) in enumerate(shown):
            hold = round(float(s["hold"]) * fps)
            stop = min([end, *(f for f, _ in shown[k + 1 : k + 2]), *(a for a, _ in gaps if f0 < a < end)])
            f1 = min(stop, f0 + hold)
            f1 = stop if stop - f1 < round(HOLD_SLACK_S * fps) else f1
            anchor = s["at"] if s["at"] is not None else rows[0][0]
            v = next((v for v in vetoes if v.get("insert") == s["file"] and abs(float(v["t"]) - anchor) < VETO_TOL), None)
            if v and v.get("hide"):
                say(ask, "adjusted", f"you took {s['file']} out in Review")
                continue
            if v:
                f0 = min(max(start, clock.frame(rows, float(v["time"]))), end - 1) if "time" in v else f0
                f1 = min(end, f0 + (round(float(v["hold"]) * fps) if "hold" in v else f1 - f0))
                say(ask, "adjusted", f"you changed when {s['file']} shows in Review")
            n = frames.get(s["file"])
            if n is None:
                say(ask, "not_possible", f"{s['file']} is not in the project folder")
                continue
            clip_f0 = 0 if s["still"] else round(float(s["from"]) * fps)
            if not s["still"] and 0 < (over := clip_f0 + f1 - f0 - n) <= min(clip_f0, round(HOLD_SLACK_S * fps)):
                clip_f0 -= over  # it was chosen to end with its file: it still does where the part plays a moment longer
            room = f1 - f0 if s["still"] else n - clip_f0
            if room < f1 - f0 - 1:
                if room < round(MIN_S * fps):
                    say(ask, "not_possible", f"{s['file']} ends before the moment you chose")
                    continue
                say(
                    ask, "adjusted", f"the clip is {room / fps:.1f} s, you asked for {(f1 - f0) / fps:.1f} s; the file ends there"
                )
                f1 = f0 + room
            if f1 - f0 < round(MIN_S * fps):
                say(
                    ask,
                    "not_possible",
                    f"there is no time to show {s['file']}: the part is only {(end - start) / fps:.1f} s long",
                )
                continue
            key = [s["file"], ms(anchor)]
            why = "the approved storyboard shows it here"
            raw = settings(s)
            own = insert_cfg(raw) if raw is not None else None
            least = max(floor_s, own["min_s"]) if own else floor_s
            spans.append(
                {"id": decision_key("broll", key), "key": key, "insert": s["file"], "phrase": "", "src": round(anchor, 6),
                 "word_out": round(f0 / fps, 6), "f0": f0, "f1": f1, "out0": round(f0 / fps, 6), "out1": round(f1 / fps, 6),
                 "layout": s.get("layout") or (raw or {}).get("layout") or layout, "playback": "restart", "overrun": "hold",
                 "kind": own["kind"] if own else "footage", "transition_s": own["transition_s"] if own else None,
                 "ease": own["ease"] if own else "linear", "length": why,
                 "min_on_screen_s": round(min(least, (f1 - f0) / fps), 3), "clip_f0": clip_f0,
                 "clip_f1": n, "window": {"mode": "at_s", "reason": why, "clip_f0": clip_f0, "speed": 1.0, "clip_f1": n},
                 "reason": why, "ask": ask["key"], "part": ask["id"], "nth": k,
                 "joins": {"in": ask["in"] if k == 0 else None, "out": ask["out"] if k == len(shown) - 1 else None}}
            )  # fmt: skip
            if f0 == 0:  # the video opens or ends on it
                spans[-1]["joins"]["in"] = "cut"
            if f1 >= int(clock.pieces[-1]["f1"]):
                spans[-1]["joins"]["out"] = "cut"
    spans.sort(key=lambda s: s["f0"])
    rows = [
        {
            "file": s["insert"],
            "still": s["insert"] in stills,
            "from": s["clip_f0"] / fps,
            "at": s["f0"] / fps,
            "end": s["f1"] / fps,
        }
        for s in spans
    ]
    close(rows, {name: n / fps for name, n in frames.items()}, [(x / fps, y / fps) for x, y in gaps])
    for s, row in zip(spans, rows):
        s["f0"], s["f1"] = round(row["at"] * fps), round(row["end"] * fps)
        s["out0"] = s["word_out"] = round(row["at"], 6)
        s["out1"] = round(row["end"], 6)
        if not row["still"]:
            s["clip_f0"] = s["window"]["clip_f0"] = round(row["from"] * fps)
            s["clip_f1"] = s["window"]["clip_f1"] = round(row["to"] * fps)
    for a, b in zip(spans, spans[1:]):
        if a["f1"] == b["f0"]:  # picture to picture is a cut: a fade would show the speaker between them
            a["join_out"], b["join_in"] = b["id"], a["id"]
            style = a["joins"]["out"] or b["joins"]["in"]
            if style not in (*HARD, None):
                odd.setdefault(
                    a["ask"], ("adjusted", f"from one extra picture straight to the next there can only be a cut, not a {style}")
                )
    return spans, odd


def styles(span: dict, default: dict[str, str]) -> dict[str, str]:
    """How a picture comes in and goes out: as approved, else as the profile does it."""
    asked = span.get("joins") or {}
    return {
        side: ("cut" if asked[side] in HARD else asked[side]) if asked.get(side) is not None else default[side]
        for side in ("in", "out")
    }


def pushes(asks: list[dict], clock: Clock) -> dict[str, int]:
    """Ask -> the piece the camera moves in on: the one with most of the part in it."""
    out = {}
    for ask in asks:
        rows = clock.stretches(ask)
        if rows:
            f0 = max(rows, key=lambda r: r[3] - r[2])[2]
            out[ask["key"]] = next(k for k, p in enumerate(clock.pieces) if int(p["f0"]) <= f0 < int(p["f1"]))
    return out


def stills(asks: list[dict], clock: Clock) -> list[int]:
    """The pieces a part that is held still fills for the most part."""
    out: set[int] = set()
    for ask in asks:
        for _, _, f0, f1 in clock.stretches(ask):
            for k, p in enumerate(clock.pieces):
                a, b = int(p["f0"]), int(p["f1"])
                if min(b, f1) - max(a, f0) >= (b - a) / 2:
                    out.add(k)
    return sorted(out)


def dissolves(asks: list[dict], clock: Clock) -> dict[str, int | None]:
    """Ask -> the piece the next part starts with, None where no cut lies between the two parts."""
    out: dict[str, int | None] = {}
    for ask in asks:
        rows = clock.stretches(ask["next"])
        out[ask["key"]] = next((k for k, p in enumerate(clock.pieces) if k and rows and int(p["f0"]) == rows[0][2]), None)
    return out


def spelled(ow: list[list], src: list[int], spelling: list[dict], correct: Callable[..., set[int]]) -> set[int]:
    """The names as they were approved, written into the caption words (``rushes.vocab.correct``)."""
    from ..broll import norm  # noqa: PLC0415

    gone: set[int] = set()
    for s in spelling:
        heard, write = s["heard"].split(), s["write"].split()
        if len(heard) != len(write):
            gone |= correct(ow, src, [s["write"]])
            continue
        want = [norm(h) for h in heard]
        for i in range(len(ow) - len(want) + 1):
            if [norm(w[2]) for w in ow[i : i + len(want)]] == want:
                for w, h, new in zip(ow[i:], heard, write):
                    core = h.strip(".,;:!?\"'")
                    w[2] = w[2].replace(core, new.strip(".,;:!?"), 1) if core in w[2] else _swap(w[2], new)
    return gone


def _swap(old: str, new: str) -> str:
    """``new`` with the punctuation around ``old``."""
    core = old.strip(".,;:!?\"'()")
    return old.replace(core, new, 1) if core else new


def music(ask: dict, rep: dict, own: str) -> tuple[str, str]:
    """What became of the approved music, read from what was mixed."""
    want = ask["music"]
    played = [d for d in (rep.get("sound") or {}).get("decisions") or [] if d.get("kind") == "music" and d.get("chosen")]
    if own or "generated_music" in rep or played:
        names = " ".join(str(d["chosen"]) for d in played) + " " + own
        if want["track"] and want["track"].rsplit(".", 1)[0] not in names:
            return "adjusted", f"another track plays than {want['track']}"
        return "followed", ""
    skipped = (rep.get("sound") or {}).get("skipped") or []
    return "not_possible", "no music plays: " + (str(skipped[0]) if skipped else "nothing in the music folder fits")


def sound(ask: dict, rep: dict) -> tuple[str, str]:
    """What became of a decision about the sound (``audio.soundrun.asked``), read from what was mixed."""
    mixed = rep.get("sound") or {}
    played = [d for d in mixed.get("decisions") or [] if d.get("kind") == "music" and d.get("chosen")]
    if want := ask.get("music"):
        bed = played or "generated_music" in rep or (rep.get("stages") or {}).get("music")
        if want == "none" and bed:
            return "adjusted", "music plays"
        if want != "none" and not played:
            skipped = mixed.get("skipped") or [d["reason"] for d in mixed.get("decisions") or [] if d.get("reason")]
            return "not_possible", "no music plays: " + (str(skipped[0]) if skipped else "nothing in the music folder fits")
        for d in played if want != "none" else []:
            heard = next((c.get("mood") for c in d.get("candidates") or [] if c.get("id") == d["chosen"]), None)
            if (heard or d.get("mood")) != want:
                return "adjusted", f"no {want} music fits; {heard or d.get('mood')} music plays"
    if ask.get("place") and (mixed.get("asked") or {}).get("place") != ask["place"]:
        return "adjusted", "the sound of the place is as the profile has it"
    return ("adjusted", mixed["place"]) if ask.get("place") and mixed.get("place") else ("followed", "")


def answers(asks: list[dict], odd: dict[str, tuple[str, str]], row: Callable[..., dict], **more: Any) -> list[dict]:
    return [row(a, *odd.get(a["key"], ("followed", "")), **more) for a in asks]
