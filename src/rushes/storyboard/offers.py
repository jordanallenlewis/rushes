"""Pictures a storyboard could show and does not (#1088): the style's own that came, changed or moved after it was made,
and new files in the footage folder. Each is offered on its part, to take or to leave; nothing changes by itself.

What an offer sets is one edit of the same kind as any other (``beats/<id>/seen``), so it can be undone and what was
approved stands until somebody approves the change. ``offers/<id>`` remembers that somebody left one: the id is made of the
file, the place and the length, so the same picture is offered again only when the style says something else about it. A
picture somebody takes off a part by hand is remembered the same way, by the file and the part (``taken_off``), whoever put it there.

Invariants:
- A picture the style got after the approval is named by the page and by the report of the run. Test: tests/test_storyboard_offers.py::test_a_picture_added_after_the_approval_is_named
- An offer changes nothing until it is taken, and one that was left stays away. Test: tests/test_storyboard_offers.py::test_an_offer_is_taken_or_left
- What a person took off a part by hand is not offered again. Test: tests/test_storyboard_offers.py::test_what_was_taken_off_by_hand_is_not_offered
"""

from __future__ import annotations

import fnmatch
import json
import re
import unicodedata
from collections.abc import Iterable
from typing import Any

from ..broll import INSERT_DEFAULTS, norm
from ..decision_id import rev_of
from . import edits, in_time
from .bind import _shown

_CAMERA = {
    "vid",
    "img",
    "mov",
    "mvi",
    "dsc",
    "dscf",
    "dscn",
    "pxl",
    "gopr",
    "dji",
    "video",
    "image",
    "clip",
}  # what a camera calls a file
NEAR_S = 0.35  # a picture that starts this close to a word starts on it
MOST = 40


def pictures(beat: dict) -> list[dict]:
    """The pictures laid over a part, each as an edit can hold it."""
    own = ("kind", "file", "from", "hold", "start", "shows", "why", "layout", "insert", "placed", "runs_on")
    rows = _shown({"seen": beat.get("seen") or {"kind": "speaker"}})
    return [{"from": 0.0, "hold": 6.0, **{k: s[k] for k in own if k in s}} for s in rows]


def laid(rows: list[dict]) -> dict:
    """The value of ``beats/<id>/seen`` for these pictures, in the order they start; none: what was filmed."""
    rows = sorted(rows, key=lambda s: (s.get("start") or {"t": -1.0})["t"])
    return {"seen": {**rows[0], **({"more": rows[1:]} if rows[1:] else {})} if rows else {"kind": "filmed"}}


def _named(file: str) -> str:
    """The words in a file's name: "low-water_02.mp4" is "low water", "VID_2024.mp4" has none."""
    words = re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", file.rpartition(".")[0]))
    words = [w for w in words if w.lower() not in _CAMERA]
    long = [k for k, w in enumerate(words) if len(w) > 2]
    return " ".join(words[long[0] : long[-1] + 1]) if long else ""


def off_entry(file: str, part: str) -> str:
    """The entry that remembers that somebody took this file off this part."""
    return f"offers/{rev_of(['taken off', file, part])}"


def taken_off(doc: dict, was: dict[str, Any], entries: dict[str, Any]) -> list[str]:
    """The entries that remember which files an edit took off a part or put another one in the place of. ``was`` and
    ``entries``: before and after it. One that only went to another part is not gone, and what was first proposed can be
    taken back without a trace."""
    files = lambda e: {  # noqa: E731
        b["id"]: {s["file"] for s in pictures(b)} for d in [edits.pictured(doc, e)] for b in [*d["beats"], *d["left_out"]]
    }
    before, after = files(was), files(entries)
    moved = {f for key, there in after.items() for f in there - before[key]}
    gone = [(f, key) for key, there in before.items() if f"beats/{key}/seen" in entries for f in there - after[key] - moved]
    return sorted(e for f, key in gone if (e := off_entry(f, key)) not in entries)


class _Finder:
    def __init__(self, doc: dict, entries: dict[str, Any], said: dict[str, dict], prof: Any, have: list[dict]):
        from .approve import said_in  # noqa: PLC0415

        beats = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
        self.entries, self.prof, self.have, self.made, self.said = entries, prof, have, doc["made"], said
        self.was = (self.made.get("style") or {}).get("broll.inserts") or {}
        self.rows = [r for r in edits.resolve(doc, said, entries)["parts"] if r["keep"]]
        self.words = {r["id"]: said_in(r, said.get(r["id"]), beats[r["id"]]["heard"]["trims"]) for r in self.rows}
        self.beats, self.clips = beats, {c["file"]: c for c in have}
        self.shown = {r["id"]: pictures(beats[r["id"]]) for r in self.rows}
        self.out: list[dict] = []

    def by_hand(self, row: dict) -> bool:
        """Whether somebody chose the pictures of a part: not where only the part of a clip followed a change of the words."""
        key = row["id"]
        if (chosen := self.entries.get(f"beats/{key}/seen")) is None:
            return False
        now, first = pictures(self.beats[key]), pictures({"seen": self.beats[key].get("proposed")})
        what = lambda s: {k: v for k, v in s.items() if k not in ("from", "placed") and v}  # noqa: E731
        if chosen["seen"]["kind"] == "filmed" or [what(s) for s in now] != [what(s) for s in first]:
            return True
        marks = self.said.get(key, {}).get("times") or []
        free = lambda i, s: (
            s.get("placed") == "words"
            or (s.get("runs_on") and not s.get("start"))  # it goes on where the one before stops
            or (  # noqa: E731
                "placed" not in s and in_time.by_itself(row, now, i, self.clips.get(s["file"]), marks)
            )
        )
        return any(a["from"] != b["from"] and not free(i, a) for i, (a, b) in enumerate(zip(now, first)))

    def was_taken_off(self, file: str, parts: Iterable[str]) -> bool:
        """Remembered (``taken_off``), or written down by an earlier version: it was proposed there and is not there now."""
        chosen = [self.beats[k] for k in parts if f"beats/{k}/seen" in self.entries]
        has = lambda b: file in {s["file"] for s in pictures(b)}  # noqa: E731
        gone = any(has({"seen": b.get("proposed")}) and not has(b) for b in chosen)
        return gone or any(off_entry(file, key) in self.entries for key in parts)

    def spots(self, phrases: list[str]) -> list[tuple[dict, str, float]]:
        """Every place in the video where one of these is said: ``(part, the words, their time)``."""
        from .propose import phrases_in  # noqa: PLC0415

        out = []
        for r in self.rows:
            words = self.words[r["id"]]
            out += [(r, text, words[k][1]) for k, text in phrases_in([w[0] for w in words], phrases)]
        return out

    def at(self, row: dict, pic: dict) -> float:
        return (pic.get("start") or {"t": row["t0"]})["t"]

    def covers(self, row: dict, pic: dict, t: float) -> bool:
        """Whether the picture comes in on this word, or came in a little earlier to stay up long enough and still shows."""
        a, b = (in_time.played(row["spans"], x) for x in (self.at(row, pic), t))
        return abs(self.at(row, pic) - t) < NEAR_S or a < b < a + pic["hold"]

    def offer(self, of: str, clip: dict, row: dict | None, word: str = "", t: float = 0.0, **more: Any) -> None:
        """``set``: what taking it changes; empty where it has no place yet (``part`` is None) or no time to be seen."""
        hold, start, gone = more["hold"], more.get("start", 0.0), more.get("gone")
        out = {
            "id": rev_of([clip["file"], row and row["id"], round(t, 2), hold]), "of": of, "file": clip["file"], "kind": clip["kind"],
            "part": row and row["id"], "n": row and row["n"], "word": word, "from": start, "hold": hold, "seconds": hold,
            "instead": "", "set": [],
        }  # fmt: skip
        if f"offers/{out['id']}" in self.entries:
            return
        if row is not None:
            pic = {"kind": clip["kind"], "file": clip["file"], "from": start, "hold": hold, "start": {"word": word, "t": t}}
            there = [p for p in self.shown[row["id"]] if p is not gone]
            old = more.get("replace") or next((p for p in there if abs(self.at(row, p) - t) < edits.PART_MIN_S), None)
            rest = [p for p in there if p is not old]
            chosen = (self.prof.get("broll.inserts") or {}).get(more.get("insert", "")) if self.prof is not None else None
            if chosen and chosen.get("min_s") and clip["kind"] == "clip":  # it comes in earlier where it would be too short
                front = max((p for p in rest if self.at(row, p) < t), key=lambda p: self.at(row, p), default=None)
                after = min((p for p in rest if self.at(row, p) > t), key=lambda p: self.at(row, p), default=None)
                floor = in_time.least_of(front, self.prof, self.clips.get(front["file"], {}).get("seconds")) if front else 0.0
                words = self.words[row["id"]]
                in_time.earlier(pic, float(chosen["min_s"]), row, words, front, floor, after, clip["seconds"])
                word, t, hold = pic["start"]["word"], pic["start"]["t"], pic["hold"]
                out["hold"] = hold
            before = lambda x: sum(max(0.0, min(b, x) - a) for a, b in row["spans"])  # noqa: E731
            ends = [before(self.at(row, p)) for p in rest if self.at(row, p) > t]
            out["seconds"] = edits.r3(max(0.0, min([hold, row["s"] - before(t), *(e - before(t) for e in ends)])))
            pic["from"] = out["from"] = self.starts(clip, row, word, t, out["seconds"], start, more.get("insert", ""))
            pic |= {"insert": more["insert"]} if more.get("insert") else {}
            if chosen:
                pic["layout"] = chosen.get("layout") or INSERT_DEFAULTS["layout"]
            if out["seconds"] >= edits.PART_MIN_S:
                out["instead"] = old["file"] if old and old["file"] != clip["file"] else ""
                out["set"] = [{"entry": f"beats/{row['id']}/seen", "to": laid([*rest, pic])}]
                if gone is not None and (home := more["home"])["id"] != row["id"]:  # its words changed: it leaves the old place
                    left = [p for p in self.shown[home["id"]] if p is not gone]
                    out["set"].append({"entry": f"beats/{home['id']}/seen", "to": laid(left)})
        self.out.append(out)

    def starts(self, clip: dict, row: dict, word: str, t: float, shown: float, start: float, insert: str = "") -> float:
        """The part of the clip that fits what is said over it."""
        if clip["kind"] != "clip":
            return start
        how = in_time.fit_of({"start": {"word": word}, "insert": insert}, clip)
        until = in_time.moment(row["spans"], in_time.played(row["spans"], t) + shown)
        got = in_time.part_of(how, clip["seconds"], shown, self.said.get(row["id"], {}).get("times") or [], t, until)
        return start if got is None else got

    def style(self) -> None:
        """The pictures of the style (``broll.inserts``) whose words are said in the video and that do not show there."""
        from .propose import insert_window  # noqa: PLC0415

        if not self.prof.get("broll.enabled", True):
            return
        for name, raw in sorted((self.prof.get("broll.inserts") or {}).items()):
            cfg, was = raw or {}, self.was.get(name) or {}
            pattern = str(cfg.get("file") or "").lower()
            clip = next((c for c in self.have if pattern and fnmatch.fnmatch(c["file"].lower(), pattern)), None)
            spots = self.spots(cfg.get("phrases") or []) if clip else []
            if clip is None or not spots:
                continue
            start, hold = insert_window(cfg, clip["seconds"])
            same = {k: cfg.get(k) for k in ("file", "phrases")} == {k: was.get(k) for k in ("file", "phrases")}
            mine = [(r, p) for r in self.rows for p in self.shown[r["id"]] if p["file"] == clip["file"]]
            on = next(((r, p, w, t) for r, p in mine for s, w, t in spots if s is r and self.covers(r, p, t)), None)
            if on is not None:
                r, p, w, t = on
                longer = cfg.get("max_s") != was.get("max_s") and abs(p["hold"] - hold) > 0.05
                if same and longer and not self.by_hand(r):
                    self.offer("style", clip, r, w, t, start=start, hold=hold, insert=name, replace=p)
                continue
            if any(self.by_hand(r) for r, _ in mine) or (same and any(self.by_hand(r) for r, _, _ in spots)):
                continue  # somebody moved it, or took it off
            if self.was_taken_off(clip["file"], [r["id"] for r, _, _ in spots]):
                continue
            r, w, t = next((s for s in spots if s[2] + edits.PART_MIN_S < s[0]["t1"]), spots[0])
            home, gone = mine[0] if mine and was and not same else (None, None)
            self.offer("style", clip, r, w, t, start=start, hold=hold, home=home, gone=gone, insert=name)

    def folder(self) -> None:
        """Files that came into the footage folder after the storyboard was made. One whose name is said is offered there."""
        from .propose import insert_window  # noqa: PLC0415

        used = {p["file"] for rows in self.shown.values() for p in rows} | {o["file"] for o in self.out}
        for clip in self.have:
            if clip["of"] == "found footage":
                continue  # the person looked for it: it is among the pictures to choose from, and no news
            known = self.made.get("files" if clip["of"] == "this take" else "clips")
            if clip["of"] == "a page":
                continue
            if known is None or clip["file"] in known or clip["file"] in used or self.was_taken_off(clip["file"], self.beats):
                continue
            _, hold = insert_window({}, clip["seconds"])
            name = _named(clip["file"])
            last = norm(name.rpartition(" ")[2])  # "cat.mp4" is what "cats" says, not what "category" says
            ends = {last + x for x in ("", "s", "es", "'s", "e", "n", "en")} | {norm(name.replace(" ", ""))}
            spot = next((s for s in (self.spots([name]) if name else []) if norm(s[1].split()[-1]) in ends), None)
            self.offer("folder", clip, *(spot or (None,)), hold=hold)


def find(doc: dict, entries: dict[str, Any], said: dict[str, dict], prof: Any, have: list[dict]) -> list[dict]:
    """Every picture to take or to leave. ``have``: the files there are (``serve.storyboard.Boards.pictures``)."""
    if prof is None or not doc["beats"]:
        return []
    f = _Finder(doc, entries, said, prof, have)
    f.style()
    f.folder()
    return f.out[:MOST]


def of_run(ctx: Any, run: Any, got: tuple) -> list[dict]:
    """The style's pictures that the storyboard a run follows leaves out: ``{file, part, title, word}``. ``got``: what
    ``approve.current`` says is there now."""
    from ..serve.storyboard import Boards  # noqa: PLC0415 - the page and this look at the same files

    doc, _, entries, said, _ = got
    boards = Boards()
    have = boards.pictures(ctx.take, run, ctx.profile, boards.files(ctx.take, ctx.profile.name))
    titles = {b["id"]: b.get("title") or "" for b in [*doc["beats"], *doc["left_out"]]}
    rows = [o for o in find(doc, entries, said, ctx.profile, have) if o["of"] == "style"]
    return [{"file": o["file"], "part": o["n"], "title": titles.get(o["part"], ""), "word": o["word"]} for o in rows]


def say(rows: list[dict]) -> str:
    """What the run says about them."""

    def name(file: str) -> str:
        # The studio reads the part numbers from this list. Quote names that could look like another entry.
        return json.dumps(file, ensure_ascii=False) if " (part " in file or '"' in file else file

    n = len(rows)
    names = ", ".join(f"{name(r['file'])} (part {r['part']})" for r in rows[:6]) + (f" and {n - 6} more" if n > 6 else "")
    return f"{n} picture{'s' if n > 1 else ''} of your taste {'are' if n > 1 else 'is'} not in the approved storyboard: {names}"
