"""Where an approved part plays in the finished cut, and its pictures and camera moves on that clock (#849).

``work/pins/<step>.json`` names a part by its words and its stretches of the recording; the cut decided where those play.
``Clock`` finds them again, so a picture starts on its word whatever was taken out before it. ``pictures`` lays the
approved clips and stills over the voice, as the storyboard page plays them.

Invariants:
- Closing a gap never extends a whole clip beyond its source. Test: tests/test_clips_in_time.py::test_a_short_gap_must_not_extend_a_whole_clip
- A word is indexed once for every use of the clock. Test: tests/test_approved_pictures.py::test_twenty_minutes_word_index_budget
- Each showing has its own Review decision. Test: tests/test_approved_pictures.py::test_reject_only_the_repeated_opening
- An approved picture starts on its word and stays inside its part. Test: tests/test_storyboard_follow.py::test_pictures_lie_where_the_storyboard_shows_them
- Only to keep the speaker from flashing between two pictures does one run on or start early. Test: tests/test_storyboard_follow.py::test_the_speaker_never_flashes_between_two_pictures
- What could not be done as asked is said with a reason. Test: tests/test_storyboard_follow.py::test_every_reason_is_said_once
"""

from __future__ import annotations

import math
from bisect import bisect_left
from collections import defaultdict
from collections.abc import Callable
from itertools import groupby
from pathlib import Path

from ..broll import FLASH_S, insert_cfg
from ..decision_id import decision_key, ms, near
from ..decision_id import reviewed as by_review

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
        # A word can play both in the opening and the body, or in two overlapping pieces.
        ordered = sorted(((w["t0"] + w["t1"]) / 2, i) for i, w in enumerate(words))
        self.kept: dict[bool, set[int]] = {False: set(), True: set()}
        self._pieces: dict[int, list[int]] = defaultdict(list)
        self._inside: list[list[dict]] = []
        for k, p in enumerate(pieces):
            lo, hi = (bisect_left(ordered, (float(p[t]),)) for t in ("src0", "src1"))
            ids = sorted(i for _, i in ordered[lo:hi])
            self._inside.append([self.words[i] for i in ids])
            self.kept[bool(p.get("cold_open"))].update(ids)
            for i in ids:
                self._pieces[i].append(k)

    def gaps(self) -> list[tuple[int, int]]:
        return [(a["f1"], b["f0"]) for a, b in zip(self.pieces, self.pieces[1:]) if b["f0"] > a["f1"]]

    def stretches(self, ask: dict) -> list[tuple[float, float, int, int]]:
        """``(src0, src1, f0, f1)`` of the part, in playing order: the pieces it is in, up to the words of its neighbours."""
        front, own, out = bool(ask.get("front")), set(ask["words"]), []
        indices = {k for i in own for k in self._pieces.get(i, [])} if own else range(len(self.pieces))
        for j in indices:
            p = self.pieces[j]
            if bool(p.get("cold_open")) != front:
                continue
            a, b = float(p["src0"]), float(p["src1"])
            if not own:
                spans = [(max(a, s0), min(b, s1)) for s0, s1 in ask["spans"]]
                out += [self._row(p, x, y) for x, y in spans if y - x > 0.04]
                continue
            inside = self._inside[j]
            mine = {k for k, w in enumerate(inside) if w["i"] in own}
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

    def out(self, ask: dict) -> bool:
        """Whether the part of this ask, or the one it goes over into, does not play. The cut answers for that."""
        return "spans" in ask and not all(self.stretches(a) for a in (ask, ask.get("next", ask)))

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


def bounds(
    start: float, at: float, hold: float, stop: float, length: float | None, *, edited: bool = False
) -> tuple[float, float]:
    """Seconds on the preview or final clock. An explicit Review change overrides the edge rule."""
    if not edited and at - start < EDGE_S:
        at = start
    end = min(stop, at + hold)
    # Filling a short tail is optional. It must never ask for more than the entire source.
    if not edited and length is not None and stop - end < HOLD_SLACK_S and stop - at <= length + 1e-6:
        end = stop
    return at, end


def clip_start(offset: float, hold: float, length: float, spare: float = 0) -> float:
    """A clip that ends with its file starts up to ``HOLD_SLACK_S`` earlier when the part plays a moment longer."""
    over = offset + hold - length
    return max(0.0, length - hold, offset - HOLD_SLACK_S) if 0 < over <= 2 * HOLD_SLACK_S - spare else offset


def pictures(
    asks: list[dict], clock: Clock, frames: dict[str, int], vetoes: list[dict], gaps: list[tuple[int, int]], *, layout: str,
    floor_s: float, settings: Callable[[dict], dict | None] = lambda s: None, spare: float = 0,
) -> tuple[list[dict], dict[str, str], dict[str, str]]:  # fmt: skip
    """The spans of the approved pictures as ``rushes.broll.plan`` makes them, per ask why it cannot be as approved, and per
    ask what Review made of it. ``frames``: file -> its length in output frames (a still: any). ``vetoes``: what was
    changed in Review (edits.json ``broll``), which comes before the storyboard. ``settings``: what the profile says about a
    clip (``broll.insert_for``); what was decided on the storyboard itself comes before it. The storyboard asks the same
    before the approval (``as_made``), with ``spare`` seconds to be on the safe side."""
    fps, spans, wrong, by_person, few = clock.fps, [], {}, {}, round(MIN_S * clock.fps)
    stills = {a["show"]["file"] for a in asks if a["show"]["still"]}
    first = {a["id"]: r[0][0] for a in asks if (r := clock.stretches(a))}
    moments = {
        a["key"]: (a["show"]["file"], a["show"]["at"] if a["show"]["at"] is not None else first.get(a["id"], 0.0)) for a in asks
    }
    free = {a["key"] for a in asks if a["show"]["at"] is None}  # it starts with its part, wherever the cut starts that
    said = by_review(vetoes, moments, lambda v, m: v["insert"] == m[0] and (v.get("ask") in free or near(v, m[1])))

    for _, group in groupby(asks, key=lambda a: a["id"]):
        part = list(group)
        rows = clock.stretches(part[0])
        if not rows:
            continue
        start, end = rows[0][2], rows[-1][3]
        shown = []
        for ask in part:
            s = ask["show"]
            anchor, v = moments[ask["key"]][1], said.get(ask["key"], {})
            if v:
                what = f"took {s['file']} out" if v.get("hide") else f"changed when {s['file']} shows"
                by_person[ask["key"]] = f"you {what} in Review"
                if v.get("hide"):
                    continue
            f0 = min(max(start, clock.frame(rows, v.get("time", anchor))), end - 1)
            shown.append((f0, ask, anchor, v))
        shown.sort(key=lambda row: row[0])
        for k, (f0, ask, anchor, v) in enumerate(shown):
            s = ask["show"]
            stop = min([end, *(f for f, *_ in shown[k + 1 : k + 2]), *(a for a, _ in gaps if f0 < a < end)])
            n = frames.get(s["file"])
            if n is None:
                wrong[ask["key"]] = f"{s['file']} is not in the project folder"
                continue
            length = math.inf if s["still"] else n / fps
            at, until = bounds(start / fps, f0 / fps, float(v.get("hold", s["hold"])), stop / fps, length, edited=bool(v))
            # before the approval nobody knows whether it starts with its part
            room = stop - f0 - round(spare * fps) if spare else few
            f0, f1 = round(at * fps), round(until * fps)
            f1 -= not s["still"] and f1 - f0 == n + 1  # the whole file, rounded at both ends
            clip_f0 = 0 if s["still"] else round(clip_start(float(s["from"]), (f1 - f0) / fps, n / fps, spare) * fps)
            left = f1 - f0 if s["still"] else n - clip_f0
            if left < f1 - f0 - 1:
                if left < few:
                    wrong[ask["key"]] = f"{s['file']} ends before the moment you chose"
                    continue
                if f1 - f0 - left > (HOLD_SLACK_S - spare) * fps:
                    wanted = f"it was to show for {(f1 - f0) / fps:.1f} s"
                    wrong[ask["key"]] = f"{s['file']} ends after {left / fps:.1f} s there, and {wanted}"
                f1 = f0 + left
            if min(f1 - f0, room) < few:
                wrong[ask["key"]] = f"there is no time to show {s['file']}: only {(f1 - f0) / fps:.1f} s are left for it"
                continue
            key = [s["file"], ms(anchor), ask["key"]]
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
                 "reason": why, "ask": ask["key"], "part": ask["id"], "joins": {"in": ask["in"], "out": ask["out"]}}
            )  # fmt: skip
            if f0 == 0:  # the video opens or ends on it
                spans[-1]["joins"]["in"] = "cut"
            if f1 >= int(clock.pieces[-1]["f1"]):
                spans[-1]["joins"]["out"] = "cut"
    spans.sort(key=lambda s: s["f0"])
    seconds = lambda s: {"from": s["clip_f0"] / fps, "at": s["f0"] / fps, "end": s["f1"] / fps}  # noqa: E731
    rows = [{"file": s["insert"], "still": s["insert"] in stills, **seconds(s)} for s in spans]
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
    return spans, wrong, by_person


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
    pieces, rows = [(int(p["f0"]), int(p["f1"])) for p in clock.pieces], [r for ask in asks for r in clock.stretches(ask)]
    return [k for k, (a, b) in enumerate(pieces) if any(min(b, f1) - max(a, f0) >= (b - a) / 2 for *_, f0, f1 in rows)]


def dissolves(asks: list[dict], clock: Clock) -> dict[str, int | None]:
    """Ask -> the piece the next part starts with, None where no cut lies between the two parts."""
    out: dict[str, int | None] = {}
    for ask in asks:
        rows = clock.stretches(ask["next"])
        near = lambda k: abs(int(clock.pieces[k]["f0"]) - rows[0][2])  # noqa: B023, E731 - a part may begin a frame beside its cut
        k = min(range(1, len(clock.pieces)), key=near, default=None) if rows else None
        out[ask["key"]] = k if k and near(k) <= 1 else None
    return out


def occurrence(ow: list[list], src: list[int], ask: dict, edl: dict) -> list[int]:
    """The places in the captions of what is left of one approved name."""
    opening = max((p["out1"] for p in edl["pieces"] if p.get("cold_open")), default=0)
    own = set(ask["indices"])
    return [k for k, (w, i) in enumerate(zip(ow, src)) if i in own and (w[0] < opening) == ask["front"]]


def spelled(ow: list[list], src: list[int], asks: list[dict], edl: dict) -> set[int]:
    """Write each approved name where its own words are. From the end, so earlier places stay valid."""
    gone: set[int] = set()
    found = [(ks, a["write"]) for a in asks if (ks := occurrence(ow, src, a, edl))]
    for ks, write in sorted(found, reverse=True):
        i, end, parts = ks[0], ks[-1] + 1, write.split()
        if len(parts) != end - i:
            parts = [write]
            ow[i][1:] = ow[end - 1][1], " ".join(w[2] for w in ow[i:end])
            gone.update(src[i + 1 : end])
            del ow[i + 1 : end], src[i + 1 : end]
        for j, part in enumerate(parts, i):
            ow[j][2] = _swap(ow[j][2], part)
    return gone


def _swap(old: str, new: str) -> str:
    """``new`` with the punctuation around ``old``."""
    core = old.strip(".,;:!?\"'()")
    return old.replace(core, new, 1) if core else new


def sound(ask: dict, rep: dict, own: str = "") -> str:
    """Why an approved choice about the sound was not followed, "" when it was, read from what was mixed. ``own``: the profile's music file."""
    from ..audio.soundrun import has_music  # noqa: PLC0415
    from ..audio.soundscape import AUDIO_EXT, slug  # noqa: PLC0415

    mixed, want = rep.get("sound") or {}, ask.get("music")
    if ask.get("place"):
        if (mixed.get("asked") or {}).get("place") != ask["place"]:
            return "the sound of the place is as the taste has it"
        return mixed.get("place") or ""
    want = {"track": "", "mood": want} if isinstance(want, str) else want
    track, mood, bed = want.get("track") or "", want.get("mood") or "", has_music(rep)
    if mood == "none":
        return "music plays" if bed else ""
    picks = [d for d in mixed.get("decisions") or [] if d.get("kind") == "music"]
    if not bed:
        if picks and want.get("where") == "bookends" and all(d.get("section") == "body" for d in picks):
            return ""  # music at both ends was approved, and this video is too short to have them
        skipped = mixed.get("skipped") or [d["reason"] for d in picks if d.get("reason")]
        return "no music plays: " + (str(skipped[0]) if skipped else "nothing in the music folder fits")
    played = [d for d in picks if d.get("chosen")]
    names = {track, slug(Path(track).stem)} if Path(track).suffix.lower() in AUDIO_EXT else {track}
    if track and not ({str(d["chosen"]) for d in played} or {own}) <= names:
        return f"another track plays than {track}"
    for d in played if mood not in ("", "auto") and not track else []:
        heard = next((c.get("mood") for c in d.get("candidates") or [] if c.get("id") == d["chosen"]), None) or d.get("mood")
        if heard != mood:
            return f"no {mood} music fits; {heard} music plays"
    return ""
