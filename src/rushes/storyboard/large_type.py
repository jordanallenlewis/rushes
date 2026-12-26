"""The spoken words as large type in the storyboard (#1047): the same words, sizes, lines and places, before a render.

The words, their sizes and their places come from the functions the ``spokentype`` step uses, fed with the light copies
instead of the recording. The page plays the result; approving freezes it (``approve``) and pins every block for the
step, which keeps it where it was shown unless the full picture has somebody standing there.

``plan`` gives, per part of the storyboard, its blocks with times in the recording. It is made in the background and kept
in ``work/storyboard/type.json`` for the state of the storyboard it belongs to.

Invariants:
- A profile without large type reads and writes nothing here. Test: tests/test_storyboard_large_type.py::test_off_is_nothing
- The step puts an approved block where the storyboard showed it. Test:
  tests/test_storyboard_large_type.py::test_the_render_stands_where_the_storyboard_did
"""

from __future__ import annotations

import itertools
import json
import math
import shutil
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cv2
import numpy as np

from ..bigtype import place as P
from ..bigtype import words as W
from ..cache import atomic_write
from ..decision_id import rev_of
from ..engines.matte import decode_range, read_alpha
from ..media import format_duration, probe
from ..stages import spokentype as T
from ..util import log
from . import edits, read
from .board import spell

FILE = "type.json"
FPS = 15.0  # the light copies are looked at this often
EDIT = "type@"  # ``beats/<id>/type@<ms of the first word in the recording>`` {type: what the hand changed}
RULES = 2  # raised when the same storyboard gives other sizes or places: what was kept is then made anew
KEYS = {"text", "words", "big", "lines", "size", "place", "shift", "off"}
_LOCK = threading.Lock()


def edits_of(entries: dict[str, Any], part: str) -> list[dict]:
    """The hand's changes to the blocks of one part, each with the time ``t`` of its first word."""
    head = f"beats/{part}/{EDIT}"
    return [{**v["type"], "t": int(k[len(head) :]) / 1000} for k, v in sorted(entries.items()) if k.startswith(head) and v]


def state_of(doc: dict, said: dict, entries: dict, files: dict) -> tuple[str, list[dict]]:
    """(what the blocks depend on, the parts that play)."""
    parts = [p for p in edits.resolve(doc, said, entries)["parts"] if p["keep"]]
    seen = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
    rows = [[p["id"], p["spans"], edits_of(entries, p["id"]), seen[p["id"]].get("seen")] for p in parts]
    drawings = sorted([k, v] for k, v in entries.items() if k.startswith("scenes/"))
    if drawings:
        rows.append(drawings)
    return rev_of([rows, doc.get("spelling"), {n: [f["key"], f.get("light")] for n, f in files.items()}]), parts


def kept(run: Path, state: str, look: str | None = None) -> dict | None:
    """The blocks made for this state of the storyboard (and these settings), or None."""
    try:
        got = json.loads((run / "work" / "storyboard" / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if got.get("state") == state and look in (None, got.get("look")) else None


def attach(said: dict[str, dict], got: dict | None) -> dict[str, dict]:
    """The words of the parts with their blocks (``type``): what the page draws and what is approved."""
    if got is None:
        return said
    return {k: {**v, "type": got["parts"][k]} if k in got["parts"] else v for k, v in said.items()}


def placed(take: Path, run: Path, profile: Any, doc: dict, rev: str, entries: dict, said: dict) -> dict[str, dict]:  # noqa: PLR0913
    """The words with their blocks as they are approved: made now when the page has not had the time."""
    from ..serve.storyboard import Boards  # noqa: PLC0415

    bare = {k: {n: x for n, x in v.items() if n != "type"} for k, v in said.items()}
    if not T.is_on(profile):
        return bare
    files = Boards().files(take, profile.name)
    got = kept(run, state_of(doc, bare, entries, files)[0], look_of(profile))
    try:
        return attach(bare, got or make(take, run, profile, doc, bare, entries, files))
    except NotSeen as e:  # nothing is asked of the step then: it places the words by the same rules
        log(f"storyboard: {e}")
        return bare


def look_of(profile: Any) -> str:
    keys = ("graphics.type", "render.width", "render.height", "picture.fit", "stages.skip")
    drawings = [profile.section("scenes"), profile.get("brand_values.accent_color")] if profile.get("scenes.enabled") else None
    return rev_of([RULES, T.settings(_ctx(profile)), *(profile.get(k) for k in keys), drawings])


def _ctx(profile: Any) -> Any:
    return SimpleNamespace(p=lambda key, default=None: v if (v := profile.get(key)) is not None else default)


class NotSeen(RuntimeError):
    """The light copies cannot say where people are."""


class Maker:
    """Makes the blocks in the background, one storyboard at a time."""

    def __init__(self) -> None:
        self._busy: set[tuple[str, str]] = set()
        self._failed: dict[tuple[str, str], str] = {}

    def view(
        self, take: Path, run: Path, profile: Any, doc: dict, said: dict, entries: dict, files: dict
    ) -> tuple[dict | None, dict]:
        """(what the page needs beside the blocks, the words with their blocks). None: this profile has no large type."""
        if profile is None or not T.is_on(profile):
            return None, said
        state, look = state_of(doc, said, entries, files)[0], look_of(profile)
        got = kept(run, state, look)
        if got is not None:
            return {**got["style"], "making": False}, attach(said, got)
        used = {b["at"]["file"] for b in doc["beats"]} & set(files)
        if not all(all(files[n].get("light") or [False]) for n in used):
            return {"making": True}, said  # the light copies come first
        spot = (str(run), rev_of([state, look]))
        making = spot not in self._failed
        with _LOCK:
            start = making and not any(b[0] == spot[0] for b in self._busy)
            if start:
                self._busy.add(spot)
        if start:
            threading.Thread(target=self._make, args=(spot, take, run, profile, doc, said, entries, files), daemon=True).start()
        return {"making": making, **({} if making else {"problem": self._failed[spot]})}, said

    def _make(self, spot: tuple[str, str], take: Path, run: Path, profile: Any, *rest: Any) -> None:
        try:
            make(take, run, profile, *rest)
        except Exception as e:  # noqa: BLE001 - the storyboard plays without them, and the page says so
            log(f"storyboard: the large words could not be placed ({type(e).__name__}: {e})")
            self._failed[spot] = "The large words could not be placed in this sketch. The finished video places them itself."
        finally:
            with _LOCK:
                self._busy.discard(spot)


def make(take: Path, run: Path, profile: Any, doc: dict, said: dict, entries: dict, files: dict) -> dict:
    """Plan the blocks for this state of the storyboard and keep them."""
    from ..pipeline import Ctx  # noqa: PLC0415

    state, parts = state_of(doc, said, entries, files)
    ctx = Ctx(take=take, outdir=run / "work" / "storyboard", profile=profile)
    ctx.stage = "storyboard"
    cfg = T.settings(ctx)
    size = (int(ctx.p("render.width")), int(ctx.p("render.height")))
    ink = T.ink_of(cfg)
    out = {
        "state": state,
        "look": look_of(profile),
        "style": {
            "width": size[0], "height": size[1], "fonts": cfg["fonts"], "tracking": T.D.TRACKING,
            "ink": "#{:02x}{:02x}{:02x}".format(*ink), "shade": "#{:02x}{:02x}{:02x}".format(*T.SHADE),
            "appear_s": T.D.APPEAR_S, "leave_s": T.D.LEAVE_S, "blur_em": T.D.BLUR,
            "pause_s": T.PAUSE_S, "open_s": T.OPEN_S, "ease_in_s": T.EASE_IN_S, "ease_out_s": T.EASE_OUT_S,
            "lead_s": T.LEAD_S, "tail_s": T.TAIL_S,
            "join_s": T.JOIN_S if size[1] > size[0] else T.JOIN_WIDE_S,
        },
        **dict(zip(("parts", "keys"), plan(ctx, cfg, size, doc, said, entries, files, parts, _before(run, profile)))),
    }  # fmt: skip
    dst = run / "work" / "storyboard" / FILE
    dst.parent.mkdir(parents=True, exist_ok=True)
    with atomic_write(dst) as tmp:
        tmp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def _before(run: Path, profile: Any) -> dict[str, list[dict]]:
    """The parts placed last time with these settings, by what each depends on: a change to one part leaves the others."""
    try:
        got = json.loads((run / "work" / "storyboard" / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {got["keys"][k]: v for k, v in got["parts"].items() if k in got["keys"]} if got.get("look") == look_of(profile) else {}


def plan(  # noqa: PLR0913
    ctx: Any, cfg: dict, size: tuple[int, int], doc: dict, said: dict, entries: dict, files: dict, parts: list[dict], before: dict
) -> tuple[dict[str, list[dict]], dict[str, str]]:
    beats = {b["id"]: b for b in [*doc["beats"], *doc["left_out"]]}
    spelling = {s["heard"]: s["write"] for s in doc.get("spelling", [])}
    told = {}
    for p in parts:
        trims = beats[p["id"]]["heard"]["trims"]
        words = [w for w in said[p["id"]]["words"] if p["t0"] - 0.02 <= w[1] and w[2] <= p["t1"] + 0.02]
        words = [w for w in words if not any(a <= (w[1] + w[2]) / 2 <= b for a, b in trims)]
        told[p["id"]] = sentences(words, p["spans"], spelling)
    pick = chosen(cfg["where"], [s for rows in told.values() for s in rows])
    drawn = drawings(ctx.profile, doc, said, entries, files, parts)
    for p in parts:  # a drawn scene has the picture to itself, as in the finished video
        taken = [(a - p["from"], b - p["from"]) for a, b in drawn]
        told[p["id"]] = [s for s in told[p["id"]] if not any(a < s.words[-1].t1 and s.words[0].t0 < b for a, b in taken)]
    out: dict[str, list[dict]] = {}
    keys: dict[str, str] = {}
    for p in parts:
        mine = edits_of(entries, p["id"])
        by_hand = [e["t"] for e in mine if not e.get("off")]
        on = [on_clock(t, p["spans"]) for t in by_hand]
        rows = [s for s in told[p["id"]] if id(s) in pick or any(abs(w.t0 - t) < 0.05 for w in s.words for t in on)]
        file = files.get(beats[p["id"]]["at"]["file"])
        told_ = [[w.i, w.t0, w.t1, w.text] for s in rows for w in s.words]
        key = rev_of([told_, p["spans"], mine, beats[p["id"]].get("seen"), file and [file["key"], file.get("light")]])
        keys[p["id"]] = key
        if key in before:
            out[p["id"]] = before[key]
        else:
            there = rows and file
            if there and not all(file.get("light") or [False]):
                raise NotSeen("the light copies are still being made; the finished video places the large words itself")
            out[p["id"]] = part(ctx, cfg, size, p, beats[p["id"]], rows, mine, file) if there else []
    return out, keys


def drawings(profile: Any, doc: dict, said: dict, entries: dict, files: dict, parts: list[dict]) -> list[tuple[float, float]]:
    """When the sketch shows a drawn scene, in its own time."""
    from .drawn import scenes_of  # noqa: PLC0415

    first = files.get(next((b["at"]["file"] for b in doc["beats"] if parts and b["id"] == parts[0]["id"]), "")) or {}
    start = {p["id"]: p["from"] for p in parts}
    shown = scenes_of(doc, said, entries, profile, first, True)
    return [(start[s["part"]] + s["at"], start[s["part"]] + s["at"] + s["dur"]) for s in shown]


def sentences(words: list[list], spans: list[list[float]], spelling: dict[str, str]) -> list[T.Said]:
    """The sentences of a part on the part's own clock, as the step hears them: without fillers and false starts."""
    from ..stages.captions import _punctuate as punctuate  # noqa: PLC0415
    from ..trims import is_filler  # noqa: PLC0415

    rows = [[i, t0, t1, spell(text, spelling)] for i, (text, t0, t1) in enumerate(words)]
    rows = [r for r in rows if W.bare(r[3]) and not is_filler(W.bare(r[3]))]
    said = punctuate([[t0, t1, text] for _, t0, t1, text in rows])  # a capital after "Um,", as the captions write it
    out: list[T.Said] = []
    for (i, *_), (t0, t1, text) in zip(rows, said):
        if not out or W.ends_sentence(out[-1].words[-1].text):
            out.append(T.Said(len(out), []))
        a = on_clock(t0, spans)
        out[-1].words.append(W.Word(i, a, max(a + 0.02, on_clock(t1, spans)), text))
    for s in out:
        s.words = T.stutters(s.words)
    return [s for s in out if len(s.words) > 1 or s.words and W.is_number(s.words[0].text)]


def on_clock(t: float, spans: list[list[float]]) -> float:
    """A moment of the recording on the clock of the part that plays these stretches of it."""
    s = 0.0
    for a, b in spans:
        if t <= b:
            return s + max(0.0, t - a)
        s += b - a
    return s


def chosen(where: str, rows: list[T.Said]) -> set[int]:
    """Which sentences become type: all, or the most telling third by the rules that also pick the large word."""
    if where == "all":
        return {id(s) for s in rows}
    told = [s for s in rows if 3 <= len(s.words) <= 28]
    order = sorted(told, key=lambda s: -max(W.weights(s.words)))
    return {id(s) for s in order[: max(1, len(rows) // T.KEY_SHARE)]} if told else set()


class Sketch(T.Under):
    """The light copies of one part as the step's planner looks at a scene (`stages.spokentype.Under`)."""

    def __init__(self, folder: Path, src: tuple[int, int], fit: T.Fit, spans: list[list[float]], over: list[tuple[float, float]]):
        self.folder, self.src, self.fit, self.fps, self.stretches = folder, src, fit, FPS, spans
        self.people: dict[int, Path] = {}
        self.segs, self.spans, self.matte, self.lit = [], [], {}, {}
        self.over = [(round(a * FPS), round(b * FPS)) for a, b in over]
        self.pieces, s = [], 0.0
        for a, b in spans:
            f0 = round(s * FPS)
            s += b - a
            self.pieces.append(SimpleNamespace(f0=f0, f1=max(f0 + 1, round(s * FPS)), src0=a))

    def covered(self, f: int) -> float:
        return float(any(a <= f < b for a, b in self.over))

    def alphas(self, f0: int, f1: int) -> Iterator[np.ndarray | None]:
        for p in self.pieces:
            f, b = max(f0, p.f0), min(f1, p.f1)
            while f < b:
                at = p.src0 + (f - p.f0) / FPS
                n = int(at // read.PIECE_S)
                k = round((at - n * read.PIECE_S) * FPS)
                m, got = min(b - f, max(1, round(read.PIECE_S * FPS) - k)), 0
                if n in self.people:
                    for a in itertools.islice(read_alpha(self.people[n]), k, k + m):
                        yield a
                        got += 1
                yield from (None for _ in range(got, m))
                f += m

    def colours(self, f0: int, f1: int, size: tuple[int, int]) -> Iterator[tuple[int, np.ndarray]]:
        for p in self.pieces:
            a, b = max(f0, p.f0), min(f1, p.f1)
            last, f = np.zeros((size[1], size[0], 3), np.uint8), a
            while f < b:  # from one 30 s copy into the next
                at = p.src0 + (f - p.f0) / FPS
                n = int(at // read.PIECE_S)
                k = round((at - n * read.PIECE_S) * FPS)
                m = min(b - f, max(1, round(read.PIECE_S * FPS) - k))
                clip, got = self.folder / "light" / f"{n:03d}.mp4", 0
                if clip.is_file():
                    for last in decode_range(clip, k, k + m, FPS, size=size):
                        yield f + got, last
                        got += 1
                yield from ((f + g, last) for g in range(got, m))
                f += m


def part(
    ctx: Any, cfg: dict, size: tuple[int, int], p: dict, beat: dict, rows: list[T.Said], mine: list[dict], file: dict
) -> list[dict]:
    """The blocks of one part."""
    folder = ctx.take / "_rushes" / read.LOOK_DIR / file["key"]
    src = (int(file["width"]), int(file["height"]))
    fit = T.Fit.of(src, size, "crop")
    under = Sketch(folder, src, fit, p["spans"], covers(beat, p["spans"], p["s"]))
    total = under.pieces[-1].f1
    seen = faces(ctx, folder, len(file["light"]))
    if seen is None:
        raise NotSeen("nothing here finds the faces in the light copies; the finished video places the large words itself")
    shots = []
    for k, q in enumerate(under.pieces):
        a, b = q.src0, q.src0 + (q.f1 - q.f0) / FPS
        there = [boxes for t, boxes, *_ in seen if a - 0.1 <= t < b + 0.1]
        yaw = [y[0] for t, _, *y in seen if a - 0.1 <= t < b + 0.1 and y and y[0] is not None]
        first = [x[0] for x in there if x]
        face = None
        if first and len(first) >= 0.5 * len(there):
            x, y, w, h = (float(v) for v in np.median(np.array(first), axis=0))
            face = fit.box((x, y, w, h))
        many = round(float(np.median([len(x) for x in there]))) if there else 0
        shots.append(T.Shot(q.f0, q.f1, k, face, many, float(np.median(yaw)) if yaw else None))  # they look into the words
    rows = [s for s in rows if not any(under.covered(f) for f in (round(s.words[0].t0 * FPS), round(s.words[-1].t1 * FPS)))]
    if not rows:
        return []
    for s in rows:
        s.f0, s.f1 = round(s.words[0].t0 * FPS), round(s.words[-1].t1 * FPS)
    T.look_closer(ctx, under, shots, rows)
    T.frame_shots(shots, cfg, size[1] > size[0], size[0] / size[1])
    sc = T.Scene(0, total, rows, 0, 0, shots)
    under.people = cutouts(ctx, folder, under.pieces)
    maps = look(bool(ctx.p("matte.enabled", False)), under, sc, (P.MAP_W, max(2, round(P.MAP_W * size[1] / size[0]))), seen)
    back = {}  # word -> the moment the recording says it
    for w in (w for s in rows for w in s.words):
        back[w.i] = off_clock(w.t0, p["spans"]), off_clock(w.t1, p["spans"])
    took = {i: a for i, (a, _) in back.items()}
    laid = T.plan_scene(sc, maps, cfg, size, FPS, T.by_word(mine, took), [], under, took)
    if not laid:
        return []
    for r in laid:
        under.lit[r["id"]] = maps.lit(r["f0"], r["f1"])
    deep, _ = T.shade_for(sc, laid, maps, cfg, size, T.ink_of(cfg), under)
    return [block(r, sc, deep, back, mine) for r in laid]


def block(r: dict, sc: T.Scene, deep: T.Shade, back: dict, mine: list[dict]) -> dict:
    """One block as the page draws it and the approval keeps it. Times: ``t`` in the recording, the rest after it."""
    s = T._shot(sc, r["f0"])
    start, words = r["f0"] / FPS, r["words"]
    lines = [sum(w["line"] == n for w in words) for n in range(words[-1]["line"] + 1)]
    own = next((e for e in mine if abs(e["t"] - back[r["w0"]][0]) <= 0.15), None)
    return {
        "t": round(back[r["w0"]][0], 3), "t1": round(back[r["w1"]][1], 3), "dur": round((r["f1"] - r["f0"]) / FPS, 3),
        "n": r["w1"] - r["w0"] + 1, "text": " ".join(w["text"] for w in words),
        "big": next((k for k, w in enumerate(words) if w["level"] == "big"), -1), "lines": lines,
        "levels": [w["level"] for w in words],
        "base": round(words[0]["size"] / W.SIZES[words[0]["level"]], 6),
        "box": r["box"], "place": [round(r["box"][0] + r["box"][2] / 2, 5), round(r["box"][1] + r["box"][3] / 2, 5)],
        "words": [
            {"text": w["text"], "d": round(max(0.0, w["f"] / FPS - start), 3), "level": w["level"],
             "x": w["x"], "y": w["y"], "width": w["width"], "size": w["size"]}
            for w in words
        ],
        "side": s.side if s.speaker else 0, "view": [round(v, 5) for v in (s.view.x, s.view.y, s.view.s)],
        "face": [round(v, 5) for v in s.view.box(s.face)] if s.speaker else None,  # type: ignore[arg-type]
        "dark": round(deep.side if s.speaker else deep.wash[r["id"], s.f0], 3),
        **({"edit": {k: v for k, v in own.items() if k != "t"}} if own else {}),
        **({"late": round(start - r["t0"], 3)} if own and own.get("shift") else {}),  # moved in time by hand
    }  # fmt: skip


def off_clock(s: float, spans: list[list[float]]) -> float:
    """The moment of the recording that plays ``s`` seconds into the part."""
    for a, b in spans:
        if s <= b - a + 1e-6:
            return a + s
        s -= b - a
    return spans[-1][1]


def covers(beat: dict, spans: list[list[float]], end: float) -> list[tuple[float, float]]:
    """When another picture lies over this part: its words stay with the captions there."""
    from .bind import _shown  # noqa: PLC0415

    out = []
    for s in _shown({"seen": beat.get("seen") or {"kind": "speaker"}}):
        a = on_clock(s["start"]["t"], spans) if s.get("start") else 0.0
        out.append((a, min(end, a + float(s["hold"])) if s.get("hold") else end))
    return out


def look(soft: bool, under: Sketch, sc: T.Scene, size: tuple[int, int], seen: list) -> T.Maps:
    """``soft``: the finished video has a real cut-out. What `stages.spokentype.look` gives, from the light copies: people by the quick cut-out, or by the outline round a
    face and what moves where there is none."""
    w, h = size
    n = sc.f1 - sc.f0
    people, grey, cut = np.zeros((n, h, w), np.uint8), np.zeros((n, h, w), np.uint8), [False] * n
    known = list(cut)
    for f, img in zip(range(sc.f0, sc.f1), under.pictures(sc.f0, sc.f1, 2 * w)):
        grey[f] = under.warp(img, f, T._shot(sc, f).view, size)
    small = (w * 2, max(2, round(w * 2 * under.src[1] / under.src[0])))
    for f, a in zip(range(sc.f0, sc.f1), under.alphas(sc.f0, sc.f1)):
        if a is not None:
            m = under.warp(cv2.resize(a, small, interpolation=cv2.INTER_AREA), f, T._shot(sc, f).view, size, soft=False)
            known[f] = True
            people[f], cut[f] = cv2.dilate(np.clip(m * 255, 0, 255).astype(np.uint8), T.ROUND), soft
    for s in sc.shots:
        if s.face and not all(cut[s.f0 : s.f1]):
            guess = T.outline(s.view.box(s.face), w, h, not all(known[s.f0 : s.f1]))
            if not all(known[s.f0 : s.f1]):
                guess = np.maximum(guess, T.movement(grey[s.f0 : s.f1]))
            people[s.f0 : s.f1] = np.maximum(people[s.f0 : s.f1], guess[None])
    for q, s in zip(under.pieces, sc.shots):
        for t, boxes, *_ in seen:
            f = q.f0 + round((t - q.src0) * FPS)
            if q.f0 <= f < q.f1:
                for b in boxes:
                    a, z = max(q.f0, f - 2), min(q.f1, f + 4)
                    mask = T.outline(s.view.box(under.fit.box(b)), w, h, not all(known[a:z]))
                    people[a:z] = np.maximum(people[a:z], mask[None])
    stand = people.copy()
    for a, b, box in T.burned_text(under, sc.f0, sc.f1, lambda f: T._shot(sc, f)):
        T._mark(people[a:b], box)
    return T.Maps(people, grey, cut, stand)


def cutouts(ctx: Any, folder: Path, pieces: list) -> dict[int, Path]:
    """The quick cut-out of the people in the light copies these stretches use, kept beside them."""
    out = {}
    last = lambda p: p.src0 + (p.f1 - p.f0) / FPS  # noqa: E731
    for n in sorted({k for p in pieces for k in range(int(p.src0 // read.PIECE_S), int(last(p) // read.PIECE_S) + 1)}):
        clip, there = folder / "light" / f"{n:03d}.mp4", folder / "light" / f"{n:03d}-people.mkv"
        if not there.is_file() and clip.is_file():
            got = T.quick_cut(ctx, clip, max(1, math.ceil(format_duration(probe(clip), clip) * FPS)), FPS)
            if got is None:
                return out
            with atomic_write(there) as tmp:
                shutil.copyfile(got, tmp)
        if there.is_file():
            out[n] = there
    return out


def faces(ctx: Any, folder: Path, pieces: int) -> list[tuple[float, list[list[float]], float | None]] | None:
    """Every face of a recording, 5 looks a second, from its light copies, and where the largest one looks (its yaw); kept
    beside them. None without a face finder."""
    out = []
    for n in range(pieces):
        note = folder / "light" / f"{n:03d}-looks.json"
        rows = read._load(note)
        if rows is None:
            try:
                got = ctx.engines.select("face").run(
                    T.FaceReq(folder / "light" / f"{n:03d}.mp4", read.FACE_FPS, read.FACE_WIDTH), ctx
                )
                lines = [json.loads(x) for x in Path(got.path).read_text(encoding="utf-8").splitlines() if x.strip()]
            except Exception as e:  # noqa: BLE001 - said in the log; the words then stay with the captions
                log(f"storyboard: no face check of the light copies ({type(e).__name__}: {str(e)[:200]})")
                return None
            rows = [
                [r["t"], [[round(float(v), 4) for v in b[:4]] for b in r["boxes"]], r.get("yaw")] for r in lines if "boxes" in r
            ]
            read._store(note, rows)
        out += [(n * read.PIECE_S + t, boxes, yaw) for t, boxes, yaw in rows]
    return out


# ------------------------------------------------------------------------------------------------ what the step is asked
def asks(part_: dict, words: list[int], at: dict[float, float], where: dict) -> list[dict]:
    """The pins of one approved part: every block by the full transcript's time of its first word."""
    out = []
    for n, g in enumerate(part_["type"]):
        own = {k: g["edit"][k] for k in ("text", "shift") if k in g.get("edit", {})}
        if "shift" in own and "late" in g:  # as far as it moved in the sketch: not out of its part
            own["shift"] = g["late"]
        keep = {k: g[k] for k in ("n", "levels", "lines", "base", "place", "side")}
        if "place" in g.get("edit", {}):
            keep["fixed"] = True  # the hand put it there
        out.append({"key": f"{part_['id']}/type{n}", **where, "at": at.get(g["t"], g["t"]), "shown": keep, "edit": own})
    return out


def check(value: Any) -> bool:
    """Whether a change to a block is one the step understands (the rules of ``type`` in ``edits.json``)."""
    if not isinstance(value, dict) or set(value) - KEYS or not value:
        return False
    whole = lambda v, a, b: isinstance(v, int) and not isinstance(v, bool) and a <= v <= b  # noqa: E731
    real = lambda v, a, b: isinstance(v, int | float) and not isinstance(v, bool) and a <= v <= b  # noqa: E731
    rules = {
        "text": lambda v: isinstance(v, str) and 0 < len(v.strip()) and len(v) <= 160,
        "words": lambda v: whole(v, 1, 12),
        "big": lambda v: whole(v, -1, 40),
        "lines": lambda v: isinstance(v, list) and 0 < len(v) <= 6 and all(whole(x, 1, 40) for x in v),
        "size": lambda v: real(v, 0.4, 2),
        "place": lambda v: isinstance(v, list) and len(v) == 2 and all(real(x, 0, 1) for x in v),
        "shift": lambda v: real(v, -5, 5),
        "off": lambda v: v is True,
    }
    return all(rules[k](v) for k, v in value.items())
