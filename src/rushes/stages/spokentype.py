"""spokentype: the spoken words as large type beside the speaker (#1047), off by default (``graphics.type.where``).

Runs after the pictures and cards are planned and before the captions. It chooses sentences (`chosen`), groups their
words and decides sizes and lines (`rushes.bigtype.words`), finds how the speaker is framed and where each block stands
(`rushes.bigtype.place`), and draws one transparent clip per scene: the light falling off behind the speaker, and the
words (`rushes.bigtype.draw`). ``work/type.json`` records every word's text, size, place and frame; the render reads the
framing from it (``views``), the captions leave out what it shows, qa measures it on the finished picture.

A sentence is left to the captions, with the reason in ``skipped``, where a card, a drawn scene, a screen recording or a full camera
beat is on screen, or where no place is clear of the people in the picture.

Invariants:
- A repeated opening has its own approved blocks. Test: tests/test_storyboard_large_type.py::test_repeated_opening_has_its_own_large_words
- Only the block removed in Review can be absent. Test: tests/test_storyboard_large_type.py::test_review_changes_only_the_named_large_words
- Only confirmed English can replace captions with large words. Test: tests/test_spokentype_stage.py::test_keep_other_languages_in_captions
- Off writes an empty record and no clip. Test: tests/test_spokentype_stage.py::test_off_draws_nothing
- A drawn scene has the picture to itself. Test: tests/test_spokentype_stage.py::test_a_drawn_scene_has_the_picture_to_itself
- Blocks never share a frame. Test: tests/test_spokentype_stage.py::test_close_sentences_never_share_a_frame
- A word shows within two frames of being said. Test: tests/test_spokentype_stage.py::test_words_come_on_time
- The shade keeps its depth over a cut inside one picture. Test: tests/test_spokentype_stage.py::test_the_shade_keeps_its_depth_where_the_picture_goes_on
- The shade has no hole round text in the footage. Test: tests/test_spokentype_stage.py::test_the_shade_runs_evenly_over_text_in_the_footage
- Somebody whose face is not found is still kept clear, in the recording and in B-roll. Test: tests/test_spokentype_stage.py::test_somebody_whose_face_is_not_found_is_kept_clear
- Between two people with room between them the words stand there. Test: tests/test_spokentype_stage.py::test_the_words_take_the_gap_between_two_people
- A rejected place follows the footage. Test: tests/test_spokentype_stage.py::test_rejection_follows_the_footage
- An edited block moves or keeps its words in captions. Test: tests/test_storyboard_large_type.py::test_an_edited_block_moves_after_rejection_or_keeps_its_words_in_captions
- What the final check found over somebody in an automatic block goes to the captions. Test: tests/test_spokentype_stage.py::test_a_block_the_final_check_refused_goes_to_the_captions
- A sentence without a clear place stays with the captions. Test: tests/test_spokentype_stage.py::test_no_room_leaves_the_captions
"""

from __future__ import annotations

import json
import math
import os
import shutil
import threading
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageFilter

from .. import languages, overlays
from ..artifacts import read_artifact, write_artifact
from ..bigtype import check
from ..bigtype import draw as D
from ..bigtype import place as P
from ..bigtype import words as W
from ..bigtype.saved import is_on
from ..broll import opaque_frames
from ..cache import read_text_shared
from ..caption_scrim import contrast
from ..decision_id import near, rev_of, reviewed
from ..engines.face import FaceReq
from ..engines.matte import MatteReq, decode_range, display_size, read_alpha
from ..engines.ports import EngineError
from ..ffpipe import Pipe
from ..made_facts import sha256_of
from ..media import count_frames, fps_rational
from ..pipeline import Ctx, StageFailed, stage
from ..render.camera import ease, moved_box, rect, transform_at
from ..render.moves_io import load_segments
from ..storyboard import follow, pins
from ..thumbs import burned
from ..timeline import Piece, from_dicts, output_fps, video_offset_s, video_tail_clone_frames
from ..util import log, put_in_place, vhash
from ..vocab import correct, names_in

DIR = "spokentype"
UNDER = ("broll", "cards", "camoverlay", "graphics", "chapterstrip", "scenes")  # the steps before whose pictures count
Z = 7  # over B-roll (5) and a full camera beat (6), under the camera card (10) and cards
LEAD_S = 0.7  # the framing and the shade go over before the first word
TAIL_S = 0.8  # and back after the last
SAME = 6.0  # two pictures either side of a cut differ by less than this (of 255) on average: the same shot goes on
HOLD_S = 0.75  # a block stays this long after its last word, when nothing follows
JOIN_S = 1.4  # chosen sentences closer than this share a scene
JOIN_WIDE_S = 4.0  # in a wide frame longer pauses too: the framing stays and only the light comes back
NEAR_CUT = 9  # frames: a scene starts or ends at a cut this close instead of gliding
KEY_SCORE = 0.35  # ``where = "key"``: a sentence below this never becomes type
KEY_SHARE = 3  # and at most one sentence in this many does
NO_ROOM = "no place is clear of the people in the picture"
IN_CAPTIONS = "There is no clear place for your words, so the captions show them."
REFUSED = {  # what the final check found in the last render (``fault`` in ``work/qa-heal.json``)
    "face": "it stood over a face in the finished video",
    "hand": "it stood over a hand or an arm in the finished video",
    "text": "it stood over text of the footage in the finished video",
    "faint": "it did not stand out enough in the finished video",
    "small": "it was too small for a phone in the finished video",
}
SHORTEST_S = 0.35  # a block that shows for less cannot be read
LATE = 2  # frames a word may come after it is said
WORD_S = 0.16  # and so can a word
ROOMY = 0.8  # a block smaller than this share of the usual size is tried as two
PINNED = 0.02  # an approved block keeps its place while no more of it than this is taken
HAND = {"big", "lines", "size", "place"}  # changes that set a block anew
CUTTER = "matte/mediapipe"  # finds people where the profile makes no cut-out
CUT_W = 640
LOOK_W = 216  # the square the quick cutter gets
CLOSER = 4  # how often a shot is looked at again, enlarged, for faces the first look missed
FACES_AT_ONCE = 96  # pictures held in memory for the face finder
GAP = 0.2  # two people with this much of the frame's width between them have the words there
ROUND = np.ones((3, 3), np.uint8)  # it is a coarse one
READ_S = 0.7  # and neither half may show for less than this
BUSIER = 0.25  # and so much deeper at most over a restless picture
LIGHTEST = 0.45  # the shade over footage starts here and deepens until the words read
ALSO_BIG = 0.7  # a sentence has one big word, and another only for a figure or a word that is set against another
PAUSE_S = 1.2  # no block for longer than this: the light starts to come back
OPEN_S = 3.0  # and in a pause this long it is all back
EASE_IN_S, EASE_OUT_S = 0.9, 1.2  # how slowly the light goes and comes back
DARK = 0.85  # the shade beside a speaker: some of the room stays visible
DEEPEST = 0.96  # as deep as it may get where the words need it
SOFTER = 0.75  # words this much smaller are taken to keep the softer shade
WASH_S = 0.3  # it moves from one block to the next over this long
LIT, LIT_SOFT = 0.75, 0.055  # over a shot with no framed speaker this much light stays on people, falling off this softly
GONE = 0.85  # of the shade: whoever stands deeper in it is not seen any more
SKIN = 0.24  # how much of the shade falls on the person's own dark side
INK = (247, 245, 240)
SHADE = (17, 16, 15)
MARGIN = 0.055
CONTRAST = 6.6  # leave room for the detail lost in encoding
SMALLEST = {False: 0.058, True: 0.055}  # base size: share of a wide frame's height, of a tall frame's width
LARGEST = {False: 0.1, True: 0.118}


def settings(ctx: Ctx) -> dict[str, Any]:
    """``graphics.type`` with the defaults this stage adds (a profile that names none of them reads as it always did)."""
    t = dict(ctx.p("graphics.type") or {})
    return {
        "where": str(t.get("where", "off")),
        "fonts": str(t.get("fonts", "editorial")),
        "size": float(t.get("size", 1.0)),
        "side": str(t.get("side", "auto")),
        "dark": float(t.get("dark", DARK)),
        "zoom": float(t.get("max_zoom", P.MAX_ZOOM)),
        "ink": str(t.get("colour", "") or ""),
        "entrance": str(t.get("entrance", "words")),
    }


@dataclass
class Said:
    """One spoken sentence on the output timeline."""

    sid: int
    words: list[W.Word]
    f0: int = 0
    f1: int = 0
    pins: dict[W.Word, dict] = field(default_factory=dict)


def stutters(ws: list[W.Word]) -> list[W.Word]:
    """Without the false starts the voice still has: "we're, we're still, we're still on" is set as "we're still on"."""
    out = _without_hesitations(ws)
    k = 0
    while k < len(out):
        for n in (4, 3, 2, 1):
            a, b = out[k : k + n], out[k + n : k + 2 * n]
            if len(b) == n and [W.bare(x.text) for x in a] == [W.bare(x.text) for x in b]:
                started = a[-1].text.endswith("-") or a[-1].text.endswith(",") and W.is_function(W.bare(a[0].text))
                if (
                    n > 1 or started or W.bare(a[0].text) in ("the", "a", "i", "to", "and", "of", "we")
                ):  # "location, location" is meant
                    del out[k : k + n]
                    k = max(0, k - 4) - 1
                    break
        k += 1
    return _capitalized(ws, out)


def _without_hesitations(ws: list[W.Word]) -> list[W.Word]:
    out = [w for w in ws if not re_cut(w.text)]
    if len(out) > 3 and W.bare(out[-1].text) in ("right", "okay", "ok", "yeah") and out[-2].text.endswith(","):
        out = [*out[:-2], replace(out[-2], text=out[-2].text.rstrip(","))]  # "..., right?" is a habit, not the thought
    return out


def _capitalized(ws: list[W.Word], out: list[W.Word]) -> list[W.Word]:
    if out and out[0].i != ws[0].i and ws[0].text[:1].isupper():
        out[0] = replace(out[0], text=out[0].text[:1].upper() + out[0].text[1:])
    return out


def re_cut(text: str) -> bool:
    return text.endswith(("-", "\u2014")) and len(text) > 1


def spoken(ctx: Ctx, *, batch: bool = False) -> list[Said]:
    """The kept sentences with their words in output time, spelled as the captions spell them."""
    from ..trims import is_filler  # noqa: PLC0415
    from .captions import caption_stream, remove_pause_commas, sentence_starts, settle_capitals  # noqa: PLC0415
    from .transcribe import listed_names, run_names  # noqa: PLC0415

    edl = read_artifact(ctx.w("edl.json"), "edl")
    words = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
    sents = read_artifact(ctx.w("sentences.json"), "sentences") if ctx.w("sentences.json").exists() else []
    items = read_artifact(ctx.w("trims.json"), "trims")["items"] if ctx.w("trims.json").exists() else []
    names = pins.asks(ctx, "captions")
    ow, src, _ = caption_stream(words, edl, items, names=names)
    listed, seen = listed_names(ctx), [*run_names(ctx), *names_in(str(edl.get("topic") or ""))]
    correct(ow, src, listed, seen)
    settle_capitals(ow, sentence_starts(src, sents), [*listed, *seen])
    remove_pause_commas(ow)
    follow.spelled(ow, src, names, edl)
    owner = {i: s["id"] for s in sents for i in range(int(s["w0"]), int(s["w1"]) + 1)}
    out: list[Said] = []
    last = -1
    for (t0, t1, text), i in zip(ow, src):
        sid = owner.get(i, -1)
        if not W.bare(str(text)) or is_filler(W.bare(str(text))):
            continue
        if not out or out[-1].sid != sid or i <= last:
            out.append(Said(sid, []))
        before = out[-1].words
        if before and i - before[-1].i > 1 and before[-1].text.endswith(","):  # the comma of a hesitation left out
            before[-1] = replace(before[-1], text=before[-1].text.rstrip(","))
        before.append(W.Word(int(i), float(t0), float(t1), str(text)))
        last = i
    fps = output_fps(edl, read_artifact(ctx.w("ingest.json"), "ingest"))
    for s in out:
        s.f0, s.f1 = round(s.words[0].t0 * fps), round(s.words[-1].t1 * fps)
    if batch:
        from ..native.cards import type_stutters
        from ..native.exact import pick

        grouped_words = pick(
            "type_stutters", lambda: type_stutters([s.words for s in out]), lambda: [stutters(s.words) for s in out], strict=True
        )
        for s, ws in zip(out, grouped_words, strict=True):
            s.words = ws
    else:
        for s in out:
            s.words = stutters(s.words)
    return [s for s in out if s.words]


def chosen(ctx: Ctx, *, batch: bool = False) -> list[Said]:
    """The sentences ``graphics.type.where`` asks for: all of them, or (``key``) the most telling third."""
    where = settings(ctx)["where"]
    sentences = spoken(ctx, batch=True) if batch else spoken(ctx)
    rows = [s for s in sentences if len(s.words) > 1 or W.is_number(s.words[0].text)]
    if where != "off" and (asks := pins.asks(ctx, "spokentype")):
        pieces = read_artifact(ctx.w("edl.json"), "edl")["pieces"]
        front = max((p["f1"] for p in pieces if p.get("cold_open")), default=0)
        index = _anchors(ctx, asks)
        asked = {(bool(a.get("front")), index[a["key"]]): a for a in asks if a["key"] in index}
        for s in rows:
            s.pins = {w: a for w in s.words if (a := asked.get((s.f0 < front, w.i)))}
        return [s for s in rows if s.pins]
    if where == "all" or where == "off":
        return rows if where == "all" else []
    f = ctx.w("salience.json")
    score = {r["id"]: float(r["score"]) for r in read_artifact(f, "salience")["sentences"]} if f.exists() else {}
    told = [s for s in rows if 3 <= len(s.words) <= 28]
    order = sorted(told, key=lambda s: (-score.get(s.sid, 0), s.f0))
    order = [s for s in order if score.get(s.sid, 0) >= KEY_SCORE] or order[:1]  # plain talk: its best sentence
    keep = {id(s) for s in order[: max(1, len(rows) // KEY_SHARE)]}
    return [s for s in told if id(s) in keep]


def look_key(ctx: Ctx) -> str:
    """The settings a block's place and light come from: what the final check refused under others says nothing now."""
    return rev_of([settings(ctx), ctx.p("render.width"), ctx.p("render.height"), bool(ctx.p("matte.enabled", False))])


def clips_over(spans: list[dict], f0: int, f1: int, memo: dict[Path, str] | None = None) -> list[str] | None:
    """The source files, starting frames and contents behind the words, or None if unknown."""
    if memo is None:
        memo = {}
    out = []
    for s in spans:
        if not s.get("clip") or int(s["f0"]) >= f1 or f0 >= int(s["f1"]):
            continue
        path = Path(s.get("file") or "")
        digest = s.get("sha256") or s.get("checksum")
        if not digest:
            try:
                if path not in memo:
                    memo[path] = sha256_of(path)
                digest = memo[path]
            except OSError:
                log("I could not check which footage was here, so I left the words in place.")
                return None
        out.append(vhash([str(path), int(s.get("clip_f0") or 0), digest]))
    return out


def _anchors(ctx: Ctx, asks: list[dict]) -> dict[str, int]:
    """The first word of each requested block, including any suppressed in Review."""
    if not asks or not ctx.w("words.json").exists():
        return {}
    took = {int(w.get("i", k)): float(w["t0"]) for k, w in enumerate(read_artifact(ctx.w("words.json"), "words"))}
    return {a["key"]: i for a in asks if "at" in a for i in by_word([{"t": a["at"]}], took)}


def changes(asks: list[dict], edits: dict) -> dict[str, dict]:
    """What Review says about each approved block."""
    items = {a["key"]: a["at"] for a in asks if "at" in a}
    return reviewed(edits.get("type") or [], items, lambda e, at: near(e, at, 0.15))


UNHEARD = "its words are not in the video as they were heard"


def lost(ctx: Ctx, rows: list[dict], skipped: list[dict]) -> dict[str, str]:
    """Why each approved block that Review did not turn off is not among ``rows``."""
    asked = pins.asks(ctx, "spokentype")
    at, review = _anchors(ctx, asked) if skipped else {}, changes(asked, ctx.edits()) if asked else {}
    why, shown = {s["w0"]: s["why"] for s in reversed(skipped)}, {r["id"] for r in rows}
    if not asked:
        return {}
    clock = follow.Clock(read_artifact(ctx.w("edl.json"), "edl")["pieces"], read_artifact(ctx.w("words.json"), "words"), 1)
    left = [a for a in asked if a["key"] not in shown | {"only"} and not clock.out(a)]
    gone = {a["key"]: why.get(at.get(a["key"], -1), "") for a in left}
    said = {k: w if w in ("", IN_CAPTIONS) else f"The captions show it because {w}." for k, w in gone.items()}
    return {k: w for k, w in said.items() if not review.get(k, {}).get("off")}


def answer(ctx: Ctx, gone: dict[str, str]) -> None:
    pins.record(ctx, "spokentype", pins.asks(ctx, "spokentype"), {key: said or UNHEARD for key, said in gone.items()})


def matte_ranges(ctx: Ctx, placed: list) -> list[dict]:
    """The pieces whose cut-out this stage uses, for the matte stage."""
    said = chosen(ctx)
    fps = output_fps(read_artifact(ctx.w("edl.json"), "edl"), read_artifact(ctx.w("ingest.json"), "ingest"))
    lead, tail = round(LEAD_S * fps), round((HOLD_S + TAIL_S) * fps)
    return [
        {"piece": k, "f0": p.f0, "f1": p.f1, "consumer": "spokentype"}
        for k, (p, _, _) in enumerate(placed)
        if any(s.f0 - lead < p.f1 and p.f0 < s.f1 + tail for s in said)
    ]


# ------------------------------------------------------------------------------------------------ the picture under it
@dataclass
class Shot:
    """Consecutive output frames of one view of the recording."""

    f0: int
    f1: int
    piece: int
    face: tuple[float, float, float, float] | None  # the median face in the frame, after the camera moves
    faces: int  # how many people the shot shows (median)
    yaw: float | None
    side: int = 0
    view: P.View = P.WHOLE

    @property
    def speaker(self) -> bool:
        return self.face is not None and self.faces == 1 and self.face[3] >= 0.09


@dataclass
class Scene:
    f0: int
    f1: int
    said: list[Said]
    lead: int = 0
    tail: int = 0
    shots: list[Shot] = field(default_factory=list)


@dataclass(frozen=True)
class Fit:
    """How the source picture lies in the frame (``picture.fit``): frame share = ``a`` + ``b`` x source share."""

    ax: float
    bx: float
    ay: float
    by: float

    @classmethod
    def of(cls, src: tuple[int, int], out: tuple[int, int], how: str) -> Fit:
        rx, ry = out[0] / src[0], out[1] / src[1]
        k = max(rx, ry) if how == "crop" else min(rx, ry)
        bx, by = k / rx, k / ry
        return cls((1 - bx) / 2, bx, (1 - by) / 2, by)

    def box(self, b: Any) -> tuple[float, float, float, float]:
        return self.ax + b[0] * self.bx, self.ay + b[1] * self.by, b[2] * self.bx, b[3] * self.by


def shots_of(
    pieces: list[Piece], track: dict, fit: Fit, segs: list, fps: float, off: float, *, batch: bool = False
) -> list[Shot]:
    """The pieces, split again where the recording itself cuts, each with its median face."""
    faces = track.get("faces") or [] if track.get("face_engine") else []
    cuts = [float(s["t"]) for s in track.get("scenes") or []]
    spans = []
    for k, p in enumerate(pieces):
        inner = sorted({p.f0 + round((t - p.src0) * fps) for t in cuts if p.src0 < t < p.src1})
        edges = [p.f0, *[f for f in inner if p.f0 + 2 < f < p.f1 - 2], p.f1]
        for a, b in zip(edges, edges[1:]):
            t0, t1 = p.src0 + (a - p.f0) / fps, p.src0 + (b - p.f0) / fps
            spans.append((a, b, k, t0, t1))

    def samples() -> list[list[dict]]:
        selected = []
        for _, _, _, t0, t1 in spans:
            rows = [s for s in faces if t0 - 0.1 <= float(s["t"]) <= t1 + 0.1]
            if not rows and faces:
                rows = [min(faces, key=lambda s: abs(float(s["t"]) - (t0 + t1) / 2))]
            selected.append(rows)
        return selected

    if batch and faces and spans:
        from ..native.cards import face_windows
        from ..native.exact import pick

        chosen_rows = pick(
            "shot_faces", lambda: face_windows(faces, [(a, b) for _, _, _, a, b in spans], None), samples, strict=True
        )
    else:
        chosen_rows = samples()
    out = []
    for (a, b, k, _, _), rows in zip(spans, chosen_rows, strict=True):
        p = pieces[k]
        seen = [s for s in rows if s.get("box")]
        boxes = []
        for s in seen:
            m = moved_box(s["box"], segs, min(b - 1, max(a, p.f0 + round((float(s["t"]) - p.src0) * fps))))
            if m:
                boxes.append(fit.box(m))
        many = [int(s.get("n") or (1 if s.get("box") else 0)) for s in rows]
        yaws = [float(s["yaw"]) for s in seen if s.get("yaw") is not None]
        ok = len(boxes) >= max(1, 0.5 * len(rows))
        face = tuple(float(v) for v in np.median(np.array(boxes), axis=0)) if ok else None
        out.append(Shot(a, b, k, face, int(np.median(many)) if many else 0, float(np.median(yaws)) if yaws else None))
    return out


def look_closer(ctx: Ctx, under: Under, shots: list[Shot], said: list[Said]) -> None:
    """Look again, enlarged, for faces in the shots these sentences are said in. The first look takes the whole picture
    small and misses a face that is far away: then the speaker would not be framed, and two people would count as one. A
    face found this way counts only on somebody's cut-out and on more than one look."""
    w0, h0 = under.src
    k = CUT_W / max(w0, h0)
    whole = (max(2, round(w0 * k / 2) * 2), max(2, round(h0 * k / 2) * 2))
    before: Shot | None = None  # as the last shot looked at was before, and how many it has
    many = 0
    for s in shots:  # one at a time: a long video has hundreds, mostly one picture with pauses cut out of it
        if before is not None and s.face and before.face and s.faces == before.faces and alike(before, s):
            s.faces = max(s.faces, many)
        elif s.faces < 2 and any(x.f0 < s.f1 and s.f0 < x.f1 for x in said) and under.covered((s.f0 + s.f1) // 2) < 0.5:
            before = replace(s)
            _closer(ctx, under, s, whole)
            many = s.faces


def _closer(ctx: Ctx, under: Under, s: Shot, whole: tuple[int, int]) -> None:
    big, (w, h) = (2 * whole[0], 2 * whole[1]), whole  # a window is half as wide and high as the picture
    at_frames = sorted({s.f0 + int((k + 0.5) * (s.f1 - s.f0) / CLOSER) for k in range(CLOSER)})
    seen = [(f, rgb) for f in at_frames for _, rgb in under.colours(f, f + 1, big)]
    small = (cv2.resize(rgb, whole, interpolation=cv2.INTER_AREA) for _, rgb in seen)
    masks = cut_frames(ctx, small, len(seen), whole, under.fps) if seen else None
    if masks is None or not any(m.any() for m in masks):
        return
    at = [(x * w // 2, y * h // 2) for y in range(3) for x in range(3)]
    tiles = [(k * len(at) + j, rgb[y : y + h, x : x + w]) for k, (_, rgb) in enumerate(seen) for j, (x, y) in enumerate(at)]
    looks: list[list[tuple[float, float, float, float]]] = [[] for _ in seen]
    for n, b in faces_at(ctx, tiles) or []:
        (x, y), k = at[n % len(at)], n // len(at)
        box = ((x + b[0] * w) / big[0], (y + b[1] * h) / big[1], b[2] / 2, b[3] / 2)
        m = masks[k]
        rows = slice(int(box[1] * m.shape[0]), math.ceil((box[1] + box[3]) * m.shape[0]))
        part = _unit(m[rows, int(box[0] * m.shape[1]) : math.ceil((box[0] + box[2]) * m.shape[1])])
        if part.size and float(part.mean()) > 0.6 and (moved := moved_box(box, under.segs, seen[k][0])):
            looks[k].append(under.fit.box(moved))
    there = one_each([b for boxes in looks for b in boxes], len(looks))
    if s.face:
        there = [s.face, *(b for b in there if not _meets(b, s.face))]
    there = sorted((b for b in there if 0 < b[0] + b[2] / 2 < 1), key=lambda b: -b[3])
    if there:
        s.face = s.face or there[0]
        s.faces = max(s.faces, sum(b[3] >= max(0.06, there[0][3] / 3) for b in there), 1)


def _unit(m: np.ndarray) -> np.ndarray:
    """A mask as 0..1, whether it is kept as bytes or as shares."""
    return m.astype(np.float32) / 255 if m.dtype == np.uint8 else m


def one_each(boxes: list[tuple[float, float, float, float]], looks: int) -> list[tuple[float, float, float, float]]:
    """The faces that ``boxes`` from several looks show, one box each; what only one of the looks saw is left out."""
    groups: list[list[tuple[float, float, float, float]]] = []
    for b in boxes:
        g = next((g for g in groups if _meets(b, g[0])), None)
        if g is None:
            groups.append([b])
        else:
            g.append(b)
    out = []
    for g in groups:
        if len(g) >= min(2, looks):
            x, y, w, h = (float(v) for v in np.median(np.array(g), axis=0))
            out.append((x, y, w, h))
    return out


def _meets(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    """The same face on two looks: the middle of one lies on the other."""
    on = lambda p, q: q[0] < p[0] + p[2] / 2 < q[0] + q[2] and q[1] < p[1] + p[3] / 2 < q[1] + q[3]  # noqa: E731
    return on(a, b) or on(b, a)


def alike(a: Shot, b: Shot) -> bool:
    """The same person in the same framing: one side for both."""
    if not (a.speaker and b.speaker) or a.face is None or b.face is None:
        return a.speaker == b.speaker
    dx = abs(a.face[0] + a.face[2] / 2 - b.face[0] - b.face[2] / 2)
    return dx < 0.17 and 0.6 < a.face[3] / b.face[3] < 1.67


def frame_shots(shots: list[Shot], cfg: dict, tall: bool, aspect: float, asked: list[tuple[int, int]] | None = None) -> None:
    """The side and the view of every speaker shot; like shots in a row take the same side, size and place."""
    k = 0
    while k < len(shots):
        j = k + 1
        while j < len(shots) and alike(shots[j - 1], shots[j]):
            j += 1
        run = shots[k:j]
        if run[0].speaker:
            n = [s.f1 - s.f0 for s in run]
            yaw = [s.yaw for s in run for _ in range(max(1, s.f1 - s.f0)) if s.yaw is not None]
            mid = np.average(np.array([s.face for s in run]), axis=0, weights=n)
            side = P.side_for(mid, float(np.median(yaw)) if yaw else None, cfg["side"])
            side = next((s for f, s in asked or [] if s and run[0].f0 <= f < run[-1].f1), side)
            whole = P.frame_for(mid, side, tall, aspect, cfg["zoom"])
            for s in run:
                same = (s.face[0] + (s.face[2] - mid[2]) / 2, s.face[1], mid[2], mid[3])  # type: ignore[index]
                s.side, s.view = side, replace(P.frame_for(same, side, tall, aspect, cfg["zoom"]), s=whole.s)
        k = j


# ------------------------------------------------------------------------------------------------ one pass over a scene
class Under:
    """What lies under a scene: the base picture and the cut-out as the frame shows them, one output frame at a time."""

    def __init__(self, ctx: Ctx, pieces: list[Piece], ing: dict, fit: Fit, segs: list, fps: float, src: tuple[int, int]):
        self.pieces, self.fit, self.segs, self.fps, self.src = pieces, fit, segs, fps, src
        self.rush = Path(str(ing["main"]))
        self.off = video_offset_s(ing, "main")
        self.tail = video_tail_clone_frames(ing, "main", fps)
        self.spans = [s for s in _broll(ctx) if s.get("clip")]
        self.matte: dict[int, tuple[Path, int, int]] = {}
        self.lit: dict[str, np.ndarray] = {}  # block -> where people stand while it shows (map size, 0..1, soft)
        f = ctx.w("matte.json")
        if f.exists() and ctx.p("matte.enabled", False):
            doc = read_artifact(f, "matte")
            if doc.get("role") == "main":
                for name, rec in (doc.get("pieces") or {}).items():
                    path = ctx.w("matte") / f"{name}.mkv"
                    if path.exists() and not rec.get("skipped"):
                        a, b = rec.get("out") or (pieces[int(rec["piece"])].f0, pieces[int(rec["piece"])].f1)
                        self.matte[int(rec["piece"])] = (path, int(a), int(b))

    def covered(self, f: int) -> float:
        """How much of the frame B-roll hides at output frame ``f``."""
        for s in self.spans:
            if int(s["f0"]) <= f < int(s["f1"]):
                solid = opaque_frames(s, self.fps)
                if solid is None or f < solid[0]:
                    top = solid[0] if solid else (int(s["f0"]) + int(s["f1"])) // 2
                    return min(1.0, (f - int(s["f0"]) + 1) / max(1, top - int(s["f0"]) + 1))
                return 1.0 if f < solid[1] else max(0.0, (int(s["f1"]) - f) / max(1, int(s["f1"]) - solid[1] + 1))
        return 0.0

    def warp(self, img: np.ndarray, f: int, view: P.View, size: tuple[int, int], soft: bool = True) -> np.ndarray:
        """A source picture where output frame ``f`` shows it: camera move, fit, then the framing."""
        h, w = img.shape[:2]
        x0, y0, rw, rh = rect(*transform_at(self.segs, f))
        # frame share u -> before the framing (view) -> source share after the move -> source share
        bx, by = 1 / (view.s * self.fit.bx), 1 / (view.s * self.fit.by)
        ax, ay = (view.x - self.fit.ax) / self.fit.bx, (view.y - self.fit.ay) / self.fit.by
        m = np.array([[bx * rw * w / size[0], 0, (x0 + ax * rw) * w], [0, by * rh * h / size[1], (y0 + ay * rh) * h]], np.float64)
        shrink = m[0, 0] > 1.6
        flags = (cv2.INTER_AREA if shrink else cv2.INTER_LINEAR) | cv2.WARP_INVERSE_MAP
        mode = cv2.BORDER_REPLICATE if soft else cv2.BORDER_CONSTANT
        return cv2.warpAffine(img, m, size, flags=flags, borderMode=mode)

    def alphas(self, f0: int, f1: int) -> Iterator[np.ndarray | None]:
        """The cut-out of the frames ``[f0, f1)`` at the source's size, None where a piece has none."""
        for k, p in enumerate(self.pieces):
            a, b = max(f0, p.f0), min(f1, p.f1)
            if b <= a:
                continue
            rec = self.matte.get(k)
            if rec is None or rec[1] > a or rec[2] < b:
                yield from (None for _ in range(a, b))
                continue
            it = read_alpha(rec[0])
            for n, frame in enumerate(it):
                if n >= b - rec[1]:
                    break
                if n >= a - rec[1]:
                    yield frame
            it.close()  # type: ignore[attr-defined]

    def pictures(self, f0: int, f1: int, width: int) -> Iterator[np.ndarray]:
        """The recording's frames ``[f0, f1)``, small and grey."""
        size = (width, max(2, round(width * self.src[1] / self.src[0] / 2) * 2))
        yield from (cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) for _, rgb in self.colours(f0, f1, size))

    def colours(self, f0: int, f1: int, size: tuple[int, int]) -> Iterator[tuple[int, np.ndarray]]:
        """The recording's frames ``[f0, f1)`` with their output frame, as RGB of ``size``."""
        for p in self.pieces:
            a, b = max(f0, p.f0), min(f1, p.f1)
            if b <= a:
                continue
            s0 = max(0, round((p.src0 + self.off) * self.fps)) + a - p.f0
            got, last = 0, np.zeros((size[1], size[0], 3), np.uint8)
            for last in decode_range(self.rush, s0, s0 + b - a, self.fps, tail_clone=self.tail, size=size):
                yield a + got, last
                got += 1
            yield from ((a + k, last) for k in range(got, b - a))

    def footage(self, f0: int, f1: int, size: tuple[int, int], grey: bool = True) -> dict[int, np.ndarray]:
        """The B-roll frames that hide the recording there, small and (``grey``) without colour, by output frame."""
        out: dict[int, np.ndarray] = {}
        for s in self.spans:
            a, b = max(f0, int(s["f0"])), min(f1, int(s["f1"]))
            if b <= a:
                continue
            k = a - int(s["f0"])
            for n, rgb in enumerate(decode_range(Path(s["clip"]), k, k + b - a, self.fps, size=size)):
                out[a + n] = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY) if grey else rgb
        return out


def _broll(ctx: Ctx) -> list[dict]:
    from .broll import load_spans  # noqa: PLC0415

    return load_spans(ctx)


@dataclass
class Maps:
    """Every frame of a scene at map size: who is in the way, and how bright the picture is."""

    people: np.ndarray  # frames x h x w, uint8 0..255
    grey: np.ndarray  # frames x h x w, uint8
    cut: list[bool]  # a cut-out exists on that frame
    stand: np.ndarray  # frames x h x w, uint8: the people alone, without text and labels the words also keep off

    def lit(self, a: int, b: int) -> np.ndarray:
        """Where people stand on frames ``[a, b)``, soft: the light stays on them. Text in the picture is no person: the
        shade runs evenly over it, a hole there reads as a glow."""
        return cv2.GaussianBlur(self.stand[a:b].max(axis=0).astype(np.float32) / 255, (0, 0), LIT_SOFT * P.MAP_W)


def look(ctx: Ctx, under: Under, sc: Scene, size: tuple[int, int]) -> Maps:
    """The scene at map size, with the framing on: the cut-outs, else a person's outline guessed from the face and from
    what moves in a still shot; faces found in the B-roll; and every card or label already on screen."""
    w, h = size
    n = sc.f1 - sc.f0
    people, grey, cut = np.zeros((n, h, w), np.uint8), np.zeros((n, h, w), np.uint8), [False] * n
    shot_at = lambda f: next((s for s in sc.shots if s.f0 <= f < s.f1), sc.shots[-1])  # noqa: E731
    for f, img in zip(range(sc.f0, sc.f1), under.pictures(sc.f0, sc.f1, 2 * w)):
        grey[f - sc.f0] = under.warp(img, f, shot_at(f).view, size)
    small = (w * 2, max(2, round(w * 2 * under.src[1] / under.src[0])))
    for f, a in zip(range(sc.f0, sc.f1), under.alphas(sc.f0, sc.f1)):
        if a is not None:
            m = cv2.resize(a, small, interpolation=cv2.INTER_AREA)
            people[f - sc.f0] = np.clip(under.warp(m, f, shot_at(f).view, size, soft=False) * 255, 0, 255)
            cut[f - sc.f0] = True
    known = list(cut)
    if not all(c or under.covered(sc.f0 + k) >= 0.5 for k, c in enumerate(cut)):  # also where no face was found: who looks
        for k, m in enumerate(quick_people(ctx, under, sc) or []):  # away or stands far off has one all the same
            if not cut[k]:
                f = sc.f0 + k
                seen = np.clip(under.warp(_unit(m), f, shot_at(f).view, size, soft=False) * 255, 0, 255).astype(np.uint8)
                people[k], known[k] = cv2.dilate(not_in_the_dark(seen, shot_at(f), size), ROUND), True
    for s in sc.shots:
        a, b = max(s.f0, sc.f0) - sc.f0, min(s.f1, sc.f1) - sc.f0
        if b <= a or all(cut[a:b]) or not s.face:
            continue
        guess = outline(s.view.box(s.face), w, h, not all(known[a:b]))
        if not all(known[a:b]):
            guess = np.maximum(guess, movement(grey[a:b]))
        people[a:b] = np.maximum(people[a:b], guess[None])
    for f, img in under.footage(sc.f0, sc.f1, size).items():
        if under.covered(f) >= 0.5:
            grey[f - sc.f0], people[f - sc.f0], cut[f - sc.f0] = img, 0, False
    for f, m in quick_footage(ctx, under, sc):
        if under.covered(f) >= 0.5:
            seen = cv2.resize(np.clip(_unit(m) * 255, 0, 255).astype(np.uint8), size, interpolation=cv2.INTER_AREA)
            people[f - sc.f0] = cv2.dilate(seen, ROUND)
    everybody = people_faces(ctx, under, sc)  # not only the largest face, and where it is on each look
    if everybody is None:  # nobody can say where the others are: such a shot takes no words
        for s in (s for s in sc.shots if s.faces > 1):
            people[max(0, s.f0 - sc.f0) : max(0, s.f1 - sc.f0)] = 255
    for f, box in everybody or []:
        s = shot_at(f)
        b = moved_box(box, under.segs, f)
        if b and under.covered(f) < 0.5:
            a, z = max(s.f0, f - 4, sc.f0) - sc.f0, min(s.f1, f + 9, sc.f1) - sc.f0
            mask = outline(s.view.box(under.fit.box(b)), w, h, not all(known[a:z]))
            people[a:z] = np.maximum(people[a:z], mask[None])
    for a, b, box in broll_faces(ctx, under, sc):
        _mark(people[max(0, a - sc.f0) : b - sc.f0], box)
    stand = people.copy()
    for a, b, box in burned_text(under, sc.f0, sc.f1, shot_at):
        _mark(people[a - sc.f0 : b - sc.f0], box)
    for o in _others(ctx):
        a, b = round(o["out0"] * under.fps) - 3, round(o["out1"] * under.fps) + 3
        if a < sc.f1 and sc.f0 < b:
            box = o.get("content") or o["box"]
            for m in (people, stand) if o.get("owner") == "camoverlay" else (people,):  # that one shows a person
                _mark(m[max(0, a - sc.f0) : max(0, b - sc.f0)], (box["x"], box["y"], box["w"], box["h"]))
    return Maps(people, grey, cut, stand)


def not_in_the_dark(seen: np.ndarray, s: Shot, size: tuple[int, int]) -> np.ndarray:
    """Who is in the way beside a framed speaker (a mask of bytes, map size): the speaker with every arm, and others where
    the light still falls. Passers-by who are gone in the shade leave its side free. The speaker's is what hangs together
    with the head, and what lies within a face's width of that: a mask may tear an arm off. Where the mask misses the
    head nobody can tell, and all of it stays in the way."""
    if not s.speaker:
        return seen
    w, h = size
    face = s.view.box(s.face)  # type: ignore[arg-type]
    _, parts, _, _ = cv2.connectedComponentsWithStats((seen > 76).astype(np.uint8), connectivity=8)
    head = set(np.unique(parts[outline(face, w, h, False) > 0])) - {0}
    if not head:
        return seen
    reach = 2 * max(1, round(face[2] * w)) + 1
    near = cv2.dilate(np.isin(parts, list(head)).astype(np.uint8), np.ones((reach, reach), np.uint8)) > 0
    own = np.isin(parts, list(set(np.unique(parts[near])) - {0}))
    dark = P.falloff(w, h, face, s.side, h > w, s.view, False) > GONE
    return np.where(dark & ~own, 0, seen).astype(np.uint8)


def quick_cut(ctx: Ctx, clip: Path, frames: int, fps: float) -> Path | None:
    """A coarse cut-out of the people in a small clip: good enough to keep words off them, never for the light. None
    where the engine is not installed."""
    try:
        return Path(ctx.engines.select("matte", remote="off", choice=CUTTER).run(MatteReq(clip, 0, frames, fps), ctx).alpha)
    except (EngineError, OSError) as e:
        log(f"spokentype: people are found by their faces and by what moves ({str(e)[:160]})")
        return None


def quick_people(ctx: Ctx, under: Under, sc: Scene) -> list[np.ndarray] | None:
    """`quick_cut` of a scene's frames of the recording."""
    size = (CUT_W, max(2, round(CUT_W * under.src[1] / under.src[0] / 2) * 2))
    return cut_frames(ctx, (rgb for _, rgb in under.colours(sc.f0, sc.f1, size)), sc.f1 - sc.f0, size, under.fps)


def quick_footage(ctx: Ctx, under: Under, sc: Scene) -> Iterator[tuple[int, np.ndarray]]:
    """`quick_cut` of the B-roll in a scene: (output frame, who stands there). A person in it is kept clear like the
    speaker, hands too."""
    for s in under.spans:
        a, b = max(sc.f0, int(s["f0"])), min(sc.f1, int(s["f1"]))
        if b <= a:
            continue
        w, h = display_size(Path(s["clip"]))
        k, c = CUT_W / max(w, h), a - int(s["f0"])
        size = (max(2, round(w * k / 2) * 2), max(2, round(h * k / 2) * 2))
        frames = decode_range(Path(s["clip"]), c, c + b - a, under.fps, size=size)
        yield from zip(range(a, b), cut_frames(ctx, frames, b - a, size, under.fps) or [])


def lifted(rgb: np.ndarray) -> np.ndarray:
    """A dark picture as bright as an ordinary one."""
    mid = max(8.0, float(rgb.mean())) / 255
    gamma = float(np.clip(math.log(0.43) / math.log(min(0.9, mid)), 0.35, 1.0))
    return rgb if gamma >= 1 else (255 * (np.arange(256) / 255) ** gamma).astype(np.uint8)[rgb]


def _inside_the_square(size: tuple[int, int]) -> tuple[int, int, int, int]:
    """Where a picture of ``size`` stands in the square the cutter gets: row, column, height, width."""
    k = LOOK_W / max(size)
    w, h = max(1, round(size[0] * k)), max(1, round(size[1] * k))
    return (LOOK_W - h) // 2, (LOOK_W - w) // 2, h, w


def for_the_cutter(rgb: np.ndarray) -> np.ndarray:
    """A picture as the cutter sees people best: lifted when it is dark, small and smoothed so that snow, rain and grain are
    gone, and whole in a square, because the model squashes any other shape."""
    y, x, h, w = _inside_the_square((rgb.shape[1], rgb.shape[0]))
    small = cv2.resize(lifted(rgb), (w, h), interpolation=cv2.INTER_AREA)
    small = np.asarray(Image.fromarray(small).filter(ImageFilter.MedianFilter(5)))
    out = np.full((LOOK_W, LOOK_W, 3), np.uint8(small.mean()), np.uint8)
    out[y : y + h, x : x + w] = small
    return out


def cut_frames(ctx: Ctx, frames: Iterable[np.ndarray], n: int, size: tuple[int, int], fps: float) -> list[np.ndarray] | None:
    """`quick_cut` of these ``n`` RGB pictures of ``size``, each small, as bytes. The cutter gets them as `for_the_cutter`
    makes them: it finds people in dark clothes, in snow and at the edge of the picture then, which it misses as shot."""
    clip = ctx.w("scratch") / f"spokentype-people-{os.getpid()}-{threading.get_ident()}.mkv"
    clip.parent.mkdir(parents=True, exist_ok=True)
    r = fps_rational(fps)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{LOOK_W}x{LOOK_W}"]
    cmd += ["-framerate", f"{r.numerator}/{r.denominator}", "-i", "-", "-c:v", "ffv1", "-pix_fmt", "bgr0", str(clip)]
    proc = Pipe(cmd, stdin=True)
    try:
        for rgb in frames:
            proc.stdin.write(for_the_cutter(rgb).tobytes())  # type: ignore[union-attr]
        if proc.finish()[0] != 0:
            return None
        alpha = quick_cut(ctx, clip, n, fps)
        small = (P.MAP_W * 2, max(2, round(P.MAP_W * 2 * size[1] / size[0])))
        y, x, h, w = _inside_the_square(size)
        masks = (
            (cv2.resize(a[y : y + h, x : x + w], small, interpolation=cv2.INTER_AREA) for a in read_alpha(alpha)) if alpha else ()
        )
        got = [np.clip(a * 255, 0, 255).astype(np.uint8) for a in masks]
        return got[:n] if len(got) >= n else None
    finally:
        clip.unlink(missing_ok=True)


def burned_text(
    under: Under, f0: int, f1: int, shot_at: Callable[[int], Shot], every_s: float = 1.0
) -> list[tuple[int, int, tuple[float, float, float, float]]]:
    """Text the footage itself shows on ``[f0, f1)`` (a clock, a counter, a sign), as frames and a box of the frame:
    what is text on neighbouring looks of one picture (`thumbs.burned`)."""
    cuts = {f0, f1, *(p.f0 for p in under.pieces)}
    cuts |= {int(s[k]) for s in under.spans for k in ("f0", "f1")}
    edges = sorted(c for c in cuts if f0 <= c <= f1)
    size = (burned.WIDTH, max(2, round(burned.WIDTH * under.src[1] / under.src[0] / 2) * 2))
    out = []
    for a, b in zip(edges, edges[1:]):
        n = max(min(burned.LOOKS, b - a), math.ceil((b - a) / (every_s * under.fps)))
        at = [a + int((k + 0.5) * (b - a) / n) for k in range(n)]
        looks = []
        for f in at:
            over = under.covered(f) >= 0.5
            if over:
                rgb = under.footage(f, f + 1, size, grey=False)[f]
            else:
                rgb = next(under.colours(f, f + 1, size))[1]
            looks.append(
                [
                    box
                    for x, y, w, h in burned.text_boxes(rgb)
                    if (box := _shown_at(under, f, (x / size[0], y / size[1], w / size[0], h / size[1]), over, shot_at))
                ]
            )
        for k in range(n):
            text = burned.steady(looks[max(0, k - 1) : k + 2])
            start, end = at[k - 1] if k else a, at[k + 1] if k + 1 < n else b
            out += [(start, end, box) for box in looks[k] if box in text]
    return out


def _shown_at(
    under: Under, f: int, box: tuple[float, float, float, float], over: bool, shot_at: Callable[[int], Shot]
) -> tuple[float, float, float, float] | None:
    """Where the frame shows a box of the picture on output frame ``f``; None outside of it."""
    if not over:
        moved = moved_box(box, under.segs, f)
        if moved is None:
            return None
        box = shot_at(f).view.box(under.fit.box(moved))
    return box if box[0] < 1 and box[1] < 1 and box[0] + box[2] > 0 and box[1] + box[3] > 0 else None


def text_under(ctx: Ctx, doc: dict) -> list[tuple[int, tuple[float, float, float, float]]]:
    """For the check of the finished video: text in the footage while a block shows, as an output frame and a box. It is
    looked for at other moments than when the places were chosen."""
    ing, edl = read_artifact(ctx.w("ingest.json"), "ingest"), read_artifact(ctx.w("edl.json"), "edl")
    pic = read_artifact(ctx.w("picture.json"), "picture") if ctx.w("picture.json").exists() else {}

    src, fps = display_size(Path(str(ing["main"]))), float(doc["fps"])
    fit = Fit.of(src, (int(doc["width"]), int(doc["height"])), str(pic.get("fit", "pad")))
    under = Under(ctx, from_dicts(edl["pieces"], fps), ing, fit, load_segments(ctx), fps, src)
    out = []
    for sc in doc["scenes"]:
        shots = [Shot(s["f0"], s["f1"], 0, None, 0, None, 0, P.View(*s["view"])) for s in sc["shots"]]
        for g in (g for g in doc["groups"] if g["scene"] == sc["id"]):
            at = lambda f, shots=shots: next((s for s in shots if s.f0 <= f < s.f1), shots[-1])  # noqa: E731
            for a, b, box in burned_text(under, g["f0"], g["f1"], at, 0.5):
                out.append(((a + b) // 2, box))
                out.append((b - 1, box))
    return out


def _mark(m: np.ndarray, box: Any) -> None:
    h, w = m.shape[1:]
    x0, y0 = max(0, math.floor(box[0] * w)), max(0, math.floor(box[1] * h))
    m[:, y0 : max(y0, math.ceil((box[1] + box[3]) * h)), x0 : max(x0, math.ceil((box[0] + box[2]) * w))] = 255


def outline(face: tuple[float, float, float, float], w: int, h: int, body: bool = True) -> np.ndarray:
    """A head and shoulders round a face box: what a person is sure to cover when there is no cut-out. ``body`` off: the
    head alone, where a cut-out shows the rest."""
    x, y, fw, fh = face
    out = np.zeros((h, w), np.uint8)
    cx = (x + fw / 2) * w
    cv2.ellipse(
        out,
        (round(cx), round((y + 0.42 * fh) * h)),
        (max(1, round(0.85 * fw * w)), max(1, round(0.85 * fh * h))),
        0,
        0,
        360,
        255,
        -1,
    )
    if not body:
        return out
    top, wide = min(h, (y + 1.05 * fh) * h), 1.75 * fw * w
    low = min(h, top + 0.6 * fh * h)
    body = [
        [cx - wide * 0.45, top],
        [cx + wide * 0.45, top],
        [cx + wide, low],
        [cx + wide * 1.15, h],
        [cx - wide * 1.15, h],
        [cx - wide, low],
    ]
    cv2.fillConvexPoly(out, np.round(np.array(body)).astype(np.int32), 255)
    return out  # fmt: skip


def movement(grey: np.ndarray) -> np.ndarray:
    """Where a still camera sees something move at any time (hands, mostly); empty when the camera itself moves."""
    step = max(1, len(grey) // 60)
    part = grey[::step].astype(np.int16)
    if len(part) < 3:
        return np.zeros(grey.shape[1:], np.uint8)
    away = np.abs(part - np.median(part, axis=0).astype(np.int16)) > 26
    if float(np.median(away.mean(axis=(1, 2)))) > 0.2:
        return np.zeros(grey.shape[1:], np.uint8)
    hit = (away.sum(axis=0) >= 2).astype(np.uint8) * 255
    hit = cv2.morphologyEx(hit, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return cv2.dilate(hit, np.ones((5, 5), np.uint8))


def _others(ctx: Ctx) -> list[dict]:
    """What other steps already put over the picture."""
    return [o for o in overlays.floating(overlays.load(ctx)) if o.get("owner") not in ("spokentype", "captions") and o.get("box")]


def people_faces(ctx: Ctx, under: Under, sc: Scene) -> list[tuple[int, tuple[float, float, float, float]]] | None:
    """Every face in a scene's own picture (output frame and box in the source): analyze keeps the largest one only, as it
    stands on average, and the final check measures against every one of them. None when no face finder runs here."""
    if all(under.covered(f) >= 0.5 for f in range(sc.f0, sc.f1)):
        return []
    step = max(1, round(under.fps / 5))
    size = (640, max(2, round(640 * under.src[1] / under.src[0] / 2) * 2))
    kept: list[tuple[int, np.ndarray]] = []
    out: list[tuple[int, tuple[float, float, float, float]]] = []
    for f, rgb in under.colours(sc.f0, sc.f1, size):  # a stretch at a time: a scene can be the whole video
        if (f - sc.f0) % step == 0:
            kept.append((f, rgb))
        if len(kept) >= FACES_AT_ONCE or f == sc.f1 - 1:
            got = faces_at(ctx, kept)
            if got is None:
                return None
            out += got
            kept = []
    return out


def faces_at(ctx: Ctx, frames: list[tuple[int, np.ndarray]]) -> list[tuple[int, tuple[float, float, float, float]]] | None:
    """Every face on these frames (a number and an RGB picture each); None when no face finder runs here."""
    if not frames:
        return []
    h, w = frames[0][1].shape[:2]
    clip = ctx.w("scratch") / f"spokentype-look-{os.getpid()}-{threading.get_ident()}.mkv"
    clip.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-framerate", "5"]
    proc = Pipe([*cmd, "-i", "-", "-c:v", "ffv1", "-pix_fmt", "bgr0", str(clip)], stdin=True)
    try:
        for _, rgb in frames:
            proc.stdin.write(rgb.tobytes())  # type: ignore[union-attr]
    except BaseException:
        proc.abort()
        raise
    code, err = proc.finish()
    if code != 0:
        log(f"spokentype: the frames for the face check could not be written: {err[-200:]}")
        return None
    rows = _face_rows(ctx, clip, 5.0)  # never remembered: other pictures may have the same numbers
    clip.unlink(missing_ok=True)
    if rows is None:
        return None
    at = [(frames[k][0], r["boxes"]) for r in rows if (k := round(r["t"] * 5)) < len(frames)]
    return [(f, tuple(b[:4])) for f, boxes in at for b in boxes]


def broll_faces(ctx: Ctx, under: Under, sc: Scene) -> list[tuple[int, int, tuple[float, float, float, float]]]:
    """Faces in the B-roll of a scene (output frames and box), when this machine has a face finder."""
    spans = [s for s in under.spans if int(s["f0"]) < sc.f1 and sc.f0 < int(s["f1"])]
    out: list[tuple[int, int, tuple[float, float, float, float]]] = []
    for s in spans:
        for row in _faces_in(ctx, Path(s["clip"]), 4.0, f"{s['clip']} {Path(s['clip']).stat().st_mtime_ns}") or []:
            f = int(s["f0"]) + round(float(row["t"]) * under.fps)
            for b in row.get("boxes") or []:
                grown = (b[0] - 0.25 * b[2], b[1] - 0.35 * b[3], 1.5 * b[2], 1.6 * b[3])
                out.append((f - 8, f + 9, grown))
    return out


def _faces_in(ctx: Ctx, clip: Path, fps: float, name: str) -> list[dict] | None:
    memo = ctx._shared.setdefault("spokentype_faces", {})
    if name not in memo:
        memo[name] = _face_rows(ctx, clip, fps)
    return memo[name]


def _face_rows(ctx: Ctx, clip: Path, fps: float) -> list[dict] | None:
    try:
        res = ctx.engines.select("face").run(FaceReq(rush=clip, fps=fps, width=640), ctx)
        rows = [json.loads(x) for x in Path(res.path).read_text("utf-8").splitlines() if x.strip()]
        return [r for r in rows if "boxes" in r]
    except Exception as e:  # noqa: BLE001 - without a face finder the calmest place still holds
        log(f"spokentype: no face check of {clip.name} ({type(e).__name__}: {e})")
        return None


# ------------------------------------------------------------------------------------------------ planning
def scenes_of(said: list[Said], shots: list[Shot], fps: float, total: int, join: float = JOIN_S) -> list[Scene]:
    """Neighbouring sentences share a scene: the framing goes over once, not at every full stop."""
    out: list[Scene] = []
    for s in said:
        if out and s.f0 - out[-1].said[-1].f1 <= join * fps:
            out[-1].said.append(s)
        else:
            out.append(Scene(0, 0, [s]))
    for k, sc in enumerate(out):
        room = out[k + 1].said[0].f0 - round(LEAD_S * fps) if k + 1 < len(out) else total
        span(
            sc,
            sc.said[0].f0,
            sc.said[-1].f1 + round(HOLD_S * fps),
            out[k - 1].f1 if k else 0,
            room,
            shots,
            fps,
            total,
            round(HOLD_S * fps) - 2,
        )
    return out


def span(sc: Scene, a: int, b: int, low: int, high: int, shots: list[Shot], fps: float, total: int, early: int = 0) -> None:
    """Set a scene's frames round its words ``[a, b)``, inside ``[low, high)``: it starts and ends at a cut of the picture
    when one is near, else it glides over and back. ``early``: how many of the last frames a cut may take away."""
    cuts = sorted({s.f0 for s in shots} | {total})
    lead, tail = round(LEAD_S * fps), round(TAIL_S * fps)
    cut = max((c for c in cuts if c <= a + 1), default=0)
    if cut >= low and a - cut <= lead + NEAR_CUT:
        sc.f0, sc.lead = cut, 0
    else:
        sc.f0 = max(low, a - lead)
        sc.lead = max(0, a - sc.f0)
    b = min(b, max(high, a + 2))
    cut = min((c for c in cuts if c >= b - early and c > a), default=total)
    if cut <= b + tail and cut <= max(high, b):
        sc.f1, sc.tail = cut, 0
    else:
        sc.f1 = max(b, min(high, b + tail))
        sc.tail = sc.f1 - b
    sc.shots = [s for s in shots if s.f0 < sc.f1 and sc.f0 < s.f1]


def _edit(edits: dict, w: W.Word) -> dict:
    """Approved blocks use the word's occurrence on the output timeline, other edits its source index."""
    return edits.get(w) or edits.get(w.i) or {}


def grouped(sc: Scene, said: Said, edits: dict, late: float = 0.0) -> list[list[W.Word]]:
    """A sentence's groups; one never runs across a cut to somebody who stands on the other side. A word said within
    ``late`` seconds before such a cut belongs to the picture after it: before it nobody could read it."""
    rows = _turns(sc, said, late)
    out = []
    for row in rows:
        k = 0
        while k < len(row):  # a group the person measured out by hand comes first, the rest is split again
            at = next((j for j in range(k, len(row)) if _edit(edits, row[j]).get("words")), None)
            stop = len(row) if at is None else at
            if stop > k and not any("pin" in e for e in edits.values()):  # an approved storyboard shows its own blocks only
                out += W.split_groups(row[k:stop])
            if at is None:
                break
            e = _edit(edits, row[at])
            n = int(e["words"])
            if "pin" in e:  # the full transcript may hear a word more or less than the quick one did
                room = next((j for j in range(at + 1, len(row)) if "pin" in _edit(edits, row[j])), len(row)) - at
                n = room if not e.get("counted") and abs(room - n) <= 2 else min(room, n)
            out.append(row[at : at + n])
            k = at + n
    return out


def _turns(sc: Scene, said: Said, late: float) -> list[list[W.Word]]:
    turns = [b.f0 for a, b in zip(sc.shots, sc.shots[1:]) if a.side != b.side]
    rows: list[list[W.Word]] = [[]]
    fps_cut = sorted(turns)
    for w in said.words:
        f = w.t0
        if rows[-1] and any(rows[-1][-1].t0 < c - late <= f for c in fps_cut):
            rows.append([])
        rows[-1].append(w)
    return rows


def by_word(edits: list[dict], took: dict[int, float]) -> dict[int, dict]:
    """The hand's changes by the index of the word they start on (an edit names its take time)."""
    out = {}
    for e in edits:
        i = min(took, key=lambda k: abs(took[k] - float(e["t"])), default=None)
        if i is not None and abs(took[i] - float(e["t"])) <= 0.15:
            out[i] = e
    return out


def shifted(ws: list[W.Word], by: float, low: float, high: float) -> list[W.Word]:
    """The words moved in time by hand, as far as there is room: not into the block before (``low``), and early enough
    to be read before the next one (``high``)."""
    if not by:
        return ws
    asked = by
    by = max(by, min(0.0, low - ws[0].t0)) if by < 0 else min(by, max(0.0, high - WORD_S - 0.05 - ws[-1].t0))
    if abs(by - asked) > 0.02:
        log(
            f'spokentype: "{" ".join(w.text for w in ws)[:40]}" moves by {by:.2f} s, not {asked:g} s: the blocks beside it leave no more room'
        )
    return [replace(w, t0=w.t0 + by, t1=w.t1 + by) for w in ws]


def edited(ws: list[W.Word], e: dict) -> list[W.Word]:
    """A group with the hand's text and big word: new words share the time of the old ones, in order."""
    if str(e.get("text") or "").strip():
        new = str(e["text"]).split()
        n, m = len(ws), len(new)
        out = []
        for k, text in enumerate(new):
            a, b = ws[min(n - 1, k * n // m)], ws[min(n - 1, max(k * n // m, ((k + 1) * n - 1) // m))]
            u = (k * n / m) % 1 if m > n else 0.0
            out.append(W.Word(a.i, a.t0 + u * (a.t1 - a.t0), b.t1, text))
        ws = out
    return ws


@dataclass
class Block:
    words: list[W.Word]
    base: float  # pixels
    box: tuple[float, float, float, float]
    centre: tuple[float, float]
    clear: float


def area_for(shots: list[Shot], tall: bool) -> tuple[list[float], tuple[float, float]]:
    """Where a block may stand (x, y, w, h), and where it would like its centre."""
    sp = [s for s in shots if s.speaker]
    if not sp or len(sp) < len(shots) and sum(s.f1 - s.f0 for s in sp) < 0.5 * sum(s.f1 - s.f0 for s in shots):
        return ([0.07, 0.09, 0.86, 0.78], (0.5, 0.40)) if not tall else ([0.08, 0.10, 0.84, 0.70], (0.5, 0.36))
    s = max(sp, key=lambda s: s.f1 - s.f0)
    x, y, w, _h = s.view.box(s.face)
    if tall:
        bottom = y - 0.10
        return [0.075, 0.075, 0.85, max(0.05, bottom - 0.075)], (0.5, 0.075 + 0.52 * max(0.05, bottom - 0.075))
    if s.side < 0:
        wide = x - 0.03 - MARGIN
        return [MARGIN, 0.09, wide, 0.80], (MARGIN + wide * 0.47, 0.44)
    left = x + w + 0.03
    wide = 1 - MARGIN - left
    return [left, 0.09, wide, 0.80], (left + wide * 0.53, 0.44)


def gap_in(people: np.ndarray) -> tuple[float, float] | None:
    """The widest stretch of the frame's width between two people, from side to side; None where there is none to speak
    of. ``people``: the map of who is in the way over the words' frames."""
    h, w = people.shape
    full = (people > 0.5).mean(axis=0) > 0.12
    edges = np.flatnonzero(np.diff(np.concatenate(([0], full.astype(np.int8), [0]))))
    runs = list(zip(edges[::2], edges[1::2]))  # the columns somebody takes
    gaps = [(b, c) for (_, b), (c, _) in zip(runs, runs[1:]) if c - b >= GAP * w]
    return max(((a / w + 0.012, b / w - 0.012) for a, b in gaps), key=lambda g: g[1] - g[0], default=None)


def _rooms(area: list[float], size: tuple[int, int], large: float) -> tuple:
    width, height = size
    return tuple(
        (area[2] * share * width, min(area[3] * deep, 1.0 if height > width else 0.62) * height, large)
        for share in (1.0, 0.86, 0.72, 0.6, 0.48, 0.38)
        for deep in (1.0, 0.6)
    )


def place_block(
    ws: list[W.Word], cfg: dict, size: tuple[int, int], people: np.ndarray, busy: np.ndarray, area: list[float],
    want: tuple[float, float], e: dict, cap: float | None = None, layouts: dict | None = None,
) -> Block | None:  # fmt: skip
    """The largest way to set the group that has a clear place; None when nothing readable fits."""
    Wd, H = size
    tall = H > Wd
    unit = Wd if tall else H
    small, large = SMALLEST[tall] * unit, LARGEST[tall] * unit * cfg["size"] * float(e.get("size", 1.0))
    if cap is not None and not e.get("size"):
        large = max(small, min(large, cap))
    pair = cfg["fonts"]
    if e.get("place"):
        want = (float(e["place"][0]), float(e["place"][1]))
    best: tuple[float, Block] | None = None
    rooms = _rooms(area, size, large)
    choices = layouts[tuple(ws), rooms] if layouts is not None and not e.get("lines") else None
    for trial, (width, height, _) in enumerate(rooms):
        if choices:
            _, wide, high, *ends = choices[trial]
            base = min(large, width / wide, height / high)  # a NumPy number stays one: it rounds in its own way
            laid = [replace(w, line=q) for q, (a, b) in enumerate(zip([0, *ends], ends)) for w in ws[a:b]]
        elif e.get("lines"):
            laid, base = by_hand(ws, e["lines"], pair, (width, height), large)
        else:
            laid, base = W.set_lines(ws, lambda ln: D.line_width(pair, ln), (width, height), large)
        base = min(base, large)
        if base < small:
            continue
        for shrink in (1.0, 0.86, 0.74):
            b = base * shrink
            if b < small:
                break
            box = (0.0, 0.0, wide * b / Wd, high * b / H) if choices else block_box(laid, pair, b, (0.0, 0.0), size)
            spot = P.free_spot(people, busy, (box[2], box[3]), area, want)
            if e.get("place"):  # the hand decides, inside the frame
                x = min(max(0.02, want[0] - box[2] / 2), 0.98 - box[2])
                y = min(max(0.02, want[1] - box[3] / 2), 0.98 - box[3])
                spot = P.Spot((x, y, box[2], box[3]), 0.0)
            if spot is None:
                continue
            c = (spot.box[0] + box[2] / 2, spot.box[1] + box[3] / 2)
            off = 1.3 * abs(c[0] - want[0]) + 0.9 * abs(c[1] - want[1])
            cost = -2.4 * math.log(b / large) + off + 25 * spot.clear
            if best is None or cost < best[0]:
                best = (cost, Block(laid, b, (*spot.box[:2], box[2], box[3]), c, spot.clear))
            break
    return best[1] if best else None


def as_shown(ws: list[W.Word], cfg: dict, size: tuple[int, int], people: np.ndarray, pin: dict) -> Block | None:
    """The block as the approved storyboard showed it; None when the full picture has something in that place."""
    if sum(pin["lines"]) != len(ws):
        return None
    base, centre = float(pin["base"]) * size[1], (float(pin["place"][0]), float(pin["place"][1]))
    laid, base = by_hand(ws, pin["lines"], cfg["fonts"], (math.inf, math.inf), base)
    box = block_box(laid, cfg["fonts"], base, centre, size)
    mh, mw = people.shape
    under = people[
        max(0, int(box[1] * mh)) : math.ceil((box[1] + box[3]) * mh), max(0, int(box[0] * mw)) : math.ceil((box[0] + box[2]) * mw)
    ]
    clear = float((under > 0.5).mean()) if under.size else 1.0
    return Block(laid, base, box, centre, clear) if clear <= PINNED or pin.get("fixed") else None


def by_hand(
    ws: list[W.Word], counts: list[int], pair: str, room: tuple[float, float], large: float
) -> tuple[list[W.Word], float]:
    lines, k = [], 0
    for q, n in enumerate(counts):
        lines.append([replace(w, line=q) for w in ws[k : k + int(n)]])
        k += int(n)
    if k < len(ws):
        lines.append([replace(w, line=len(lines)) for w in ws[k:]])
    lines = [ln for ln in lines if ln]
    wide = max(D.line_width(pair, ln) for ln in lines)
    return [w for ln in lines for w in ln], min(large, room[0] / wide, room[1] / W.block_height(W.heights(lines)))


def block_box(
    ws: list[W.Word], pair: str, base: float, centre: tuple[float, float], size: tuple[int, int]
) -> tuple[float, float, float, float]:
    lines = [[w for w in ws if w.line == q] for q in range(ws[-1].line + 1)]
    wide = max(D.line_width(pair, ln) for ln in lines) * base / size[0]
    high = W.block_height(W.heights(lines)) * base / size[1]
    return centre[0] - wide / 2, centre[1] - high / 2, wide, high


def _blocked(ctx: Ctx, fps: float) -> list[tuple[int, int, str]]:
    """Output frames the type stays away from, with the reason."""
    out = [
        (round(o["out0"] * fps), round(o["out1"] * fps), "a card is on screen")
        for o in _others(ctx)
        if o.get("owner") in ("graphics", "cards") and o.get("kind") != "credit"
    ]
    out += [
        (round(o["out0"] * fps), round(o["out1"] * fps), "a drawn scene fills the frame")
        for o in overlays.load(ctx, owners={"scenes"})
    ]
    f = ctx.w("layout.json")
    if f.exists():
        out += [
            (int(a["f0"]), int(a["f1"]), "the camera fills the frame")
            for a in read_artifact(f, "layout").get("appearances") or []
        ]
    f = ctx.w("screen.json")
    if f.exists():
        out += [
            (int(d["f0"]), int(d["f1"]), "a screen recording is on screen")
            for d in read_artifact(f, "screen").get("segments") or []
            if "f0" in d and "f1" in d
        ]
    return out


def ink_of(cfg: dict) -> tuple[int, int, int]:
    h = cfg["ink"].lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)) if len(h) >= 6 else INK


# ------------------------------------------------------------------------------------------------ the stage
_INPUT_DOCS = (
    "ingest", "edl", "words", "transcribe", "sentences", "trims", "salience", "analysis",
    "picture", "moves", "screen", "broll", "layout", "matte", "qa-heal",
)  # fmt: skip


def _needs(profile: Any) -> list[str]:
    if not is_on(profile):
        return []
    out = [f"work/{n}.json" for n in _INPUT_DOCS] + ["work/matte/**", "work/broll/**"]
    return out + [f"work/overlays/{o}.json" for o in UNDER]


def _inputs(ctx: Ctx) -> list[Path]:
    if not is_on(ctx.profile):
        return []
    paths = [ctx.w(f"{n}.json") for n in _INPUT_DOCS]
    others = [p for p in overlays.files(ctx) if p.stem in UNDER]
    pair = D.PAIRS.get(settings(ctx)["fonts"])
    # listed also while it is missing: its own key tells nothing in force from a change, by section
    return (
        [ctx.take / "edits.json", *(p for p in paths if p.exists())]
        + others
        + ([D.FONTS / pair.small, D.FONTS / pair.big] if pair else [])
    )


def _empty(ctx: Ctx, reason: str, where: str, skipped: list[dict] | None = None) -> None:
    """No large words, and why."""
    shutil.rmtree(ctx.w(DIR), ignore_errors=True)
    overlays.clear(ctx, "spokentype")
    doc = {"where": where, "reason": reason, "scenes": [], "groups": [], "skipped": skipped or []}
    write_artifact(ctx.w("type.json"), "type", doc)
    answer(ctx, lost(ctx, [], skipped or []))
    log(IN_CAPTIONS if any(s["why"] == IN_CAPTIONS for s in skipped or []) else f"spokentype: {reason}")


@stage(
    "spokentype",
    pins=["captions"],
    edits=("type",),
    reads=["graphics.type", "render.width", "render.height", "matte.enabled", "transcribe.language", "transcribe.vocabulary",
           "lint.proper", "graphics.lower_third", "graphics.title_card", "graphics.end_card", "graphics.callouts",
           "broll.inserts", "package.title", "stages.skip", "face"],
    inputs=_inputs,
    outputs=["work/type.json"],
    needs=_needs,
    writes=[f"work/{DIR}/**", "work/overlays/spokentype.json", "work/followed/spokentype.json"],
    tool="ffmpeg",
    mem_gb=2.0,
    cpu_cost=4,
)  # fmt: skip
def spokentype(ctx: Ctx) -> None:
    """The spoken words as large type beside the speaker, with the light falling off behind them."""
    cfg = settings(ctx)
    if cfg["where"] == "off":
        _empty(ctx, 'graphics.type.where = "off"', "off")
        return
    if languages.base(languages.confirmed(ctx)) != "en":
        _empty(ctx, "These words stay in the captions.", "off")
        return
    if cfg["fonts"] not in D.PAIRS:
        raise StageFailed(
            f"graphics.type.fonts {cfg['fonts']!r} is unknown",
            fix=f"use one of {', '.join(D.PAIRS)}",
            detail="Choose one of the font pairs for the large words.",
        )
    ing, edl = read_artifact(ctx.w("ingest.json"), "ingest"), read_artifact(ctx.w("edl.json"), "edl")
    pic = read_artifact(ctx.w("picture.json"), "picture") if ctx.w("picture.json").exists() else {}
    if (heal := ctx.w("qa-heal.json")).exists():
        refusals = json.loads(read_text_shared(heal)).get("type") or []
        cfg["refused"] = [x for x in refusals if x.get("look") in (None, look_key(ctx))]  # another look is tried anew
    fps = output_fps(edl, ing)
    size = (int(ctx.p("render.width")), int(ctx.p("render.height")))
    tall = size[1] > size[0]

    src = display_size(Path(str(ing["main"])))
    pieces, segs = from_dicts(edl["pieces"], fps), load_segments(ctx)
    total = max((p.f1 for p in pieces), default=0)
    fit = Fit.of(src, size, str(pic.get("fit", "pad")))
    an = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else {}
    shots = shots_of(pieces, (an.get("rushes") or {}).get("main") or {}, fit, segs, fps, 0.0, batch=True)
    words = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
    took = {int(w.get("i", k)): float(w["t0"]) for k, w in enumerate(words)}
    selected = chosen(ctx, batch=True)
    asked = {w: a for s in selected for w, a in s.pins.items()}
    under = Under(ctx, pieces, ing, fit, segs, fps, src)
    if asked:
        review = changes(pins.asks(ctx, "spokentype"), ctx.edits())
        edits = {
            w: {**a["edit"], "words": a["shown"]["n"], "pin": a["shown"], "key": a["key"],
                "hand": bool(a.get("hand") or a["edit"] or a["shown"].get("fixed") or a["key"] in review),
                "counted": "words" in review.get(a["key"], {}), **review.get(a["key"], {})} for w, a in asked.items()
        }  # fmt: skip
    else:
        changes_here = [e for e in ctx.edits().get("type") or [] if "ask" not in e]
        edits = {i: {**e, "hand": True} for i, e in by_word(changes_here, took).items()}
    skipped: list[dict] = []
    said = []
    bad = _blocked(ctx, fps)
    for s in selected:
        why = next((w for a, b, w in bad if a < s.f1 and s.f0 < b), None)
        if why:
            changed = [
                to_captions(s.sid, g, e, IN_CAPTIONS)
                for g in grouped(Scene(0, total, [s]), s, edits)
                if (e := _edit(edits, g[0])).get("hand") and not e.get("off")
            ]
            skipped.extend(changed or [{"sentence": s.sid, "w0": s.words[0].i, "why": why}])
        else:
            said.append(s)
    if not said:
        _empty(ctx, "no sentence was chosen", cfg["where"], skipped)
        return
    look_closer(ctx, under, shots, said)
    frame_shots(shots, cfg, tall, size[0] / size[1], [(round(w.t0 * fps), int(a["shown"]["side"])) for w, a in asked.items()])
    join = JOIN_S if tall or bad else JOIN_WIDE_S  # a card in between was placed for the whole picture
    scenes = scenes_of(said, shots, fps, total, join)
    shutil.rmtree(ctx.w(DIR), ignore_errors=True)
    overlays.clear(ctx, "spokentype")
    ctx.w(DIR).mkdir(parents=True, exist_ok=True)
    ink = ink_of(cfg)
    doc_scenes, doc_groups = [], []
    frames_all = sum(sc.f1 - sc.f0 for sc in scenes)
    done = 0
    parts: list[tuple[Scene, Maps, list[dict]]] = []
    from ..native.exact import mode

    batch = mode() != "off" and not edits and not cfg.get("refused")
    observed = []
    for sc in scenes:
        ctx.events.progress(fraction=0.3 * done / max(1, frames_all))
        maps = look(ctx, under, sc, (P.MAP_W, max(2, round(P.MAP_W * size[1] / size[0]))))
        if batch:
            observed.append((sc, maps))
        else:
            rows = plan_scene(sc, maps, cfg, size, fps, edits, skipped, under, took)
            parts += trimmed(sc, maps, rows, shots, fps, total, join)
        done += sc.f1 - sc.f0
    planned = _plan_scenes(observed, cfg, size, fps, edits, under, took) if observed else []
    for (sc, maps), (rows, missing) in zip(observed, planned, strict=True):
        skipped.extend(missing)
        parts += trimmed(sc, maps, rows, shots, fps, total, join)
    observed.clear()
    done, frames_all = 0, sum(sc.f1 - sc.f0 for sc, _, _ in parts)
    for n, (sc, maps, rows) in enumerate(parts):
        for r in rows:
            under.lit[r["id"]] = maps.lit(r["f0"] - sc.f0, r["f1"] - sc.f0)
        shade, low = shade_for(sc, rows, maps, cfg, size, ink, under)
        clip = ctx.w(DIR) / f"scene-{n:02d}.mkv"
        draw_scene(ctx, total, clip, sc, rows, cfg, size, fps, ink, shade, under, (done, frames_all))
        done += sc.f1 - sc.f0
        boxes = np.array([r["box"] for r in rows])
        x0, y0 = boxes[:, 0].min(), boxes[:, 1].min()
        x1, y1 = (boxes[:, 0] + boxes[:, 2]).max(), (boxes[:, 1] + boxes[:, 3]).max()
        overlays.register(
            ctx, f"spoken-type-{n:02d}", "spoken-type", sc.f0 / fps, sc.f1 / fps, (0.0, 0.0, 1.0, 1.0), clip, Z,
            content=(float(x0), float(y0), float(x1 - x0), float(y1 - y0)), layer="base",
            text_px=round(min(w["size"] for r in rows for w in r["words"]) * size[1], 1),
        )  # fmt: skip
        doc_scenes.append(
            {
                "id": f"spoken-type-{n:02d}", "f0": sc.f0, "f1": sc.f1, "lead": sc.lead, "tail": sc.tail,
                "clip": f"work/{DIR}/{clip.name}", "dark": round(shade.side, 4), "contrast": round(low, 2),
                "cut_out": all(maps.cut),
                "shots": [
                    {"f0": max(s.f0, sc.f0), "f1": min(s.f1, sc.f1), "side": {-1: "left", 1: "right"}.get(s.side, "none"),
                     "view": [round(v, 6) for v in (s.view.x, s.view.y, s.view.s)],
                     **({"face": [round(v, 5) for v in s.view.box(s.face)]} if s.speaker else {})}
                    for s in sc.shots
                ],
            }
        )  # fmt: skip
        doc_groups += [{**r, "scene": f"spoken-type-{n:02d}"} for r in rows]
    if not doc_groups:
        _empty(ctx, "no chosen sentence has a place clear of the people in the picture", cfg["where"], skipped)
        return
    if any(s["why"] == IN_CAPTIONS for s in skipped):
        log(IN_CAPTIONS)
    pair = D.PAIRS[cfg["fonts"]]
    answer(ctx, lost(ctx, doc_groups, skipped))
    write_artifact(
        ctx.w("type.json"),
        "type",
        {
            "where": cfg["where"], "reason": None, "width": size[0], "height": size[1], "fps": fps,
            "fonts": {"pair": cfg["fonts"], "small": pair.small, "big": pair.big, "tracking": D.TRACKING},
            "ink": "#{:02x}{:02x}{:02x}".format(*ink), "shade": "#{:02x}{:02x}{:02x}".format(*SHADE),
            "appear_s": D.APPEAR_S, "leave_s": D.LEAVE_S, "blur_em": D.BLUR,
            "scenes": doc_scenes, "groups": doc_groups, "skipped": skipped,
        },
    )  # fmt: skip
    log(f"spokentype: {len(doc_groups)} blocks in {len(doc_scenes)} scenes, {len(skipped)} left to the captions")


def to_captions(sid: int, g: list[W.Word], edit: dict, why: str) -> dict:
    item = {"sentence": sid, "w0": g[0].i, "why": why}
    if edit.get("hand") and str(edit.get("text") or "").strip():
        item.update(w1=g[-1].i, caption=[[w.i, w.t0, w.t1, w.text] for w in edited(g, edit)])
    return item


def plan_scene(
    sc: Scene,
    maps: Maps,
    cfg: dict,
    size: tuple[int, int],
    fps: float,
    edits: dict,
    skipped: list[dict],
    under: Under,
    took: dict[int, float],
) -> list[dict]:
    """The scene's blocks: words, sizes, lines, places and frames."""
    every, top = _groups(sc, fps, edits)
    rows, missing = lay_scene(sc, maps, cfg, size, fps, edits, under, took, list(every), top, None)
    if len(rows) > 1:  # one size and one axis for the whole scene, as far as the people allow
        house = _house(rows, size)
        rows, missing = lay_scene(sc, maps, cfg, size, fps, edits, under, took, list(every), top, house)
    skipped += missing
    return rows


def _groups(sc: Scene, fps: float, edits: dict, prepared: dict | None = None) -> tuple[list, dict]:
    every: list[tuple[Said, list[W.Word], dict[int, float]]] = []
    for s in sc.said:
        score = prepared[id(s)][1] if prepared is not None else W.weights(s.words, [False] * (len(s.words) - 1) + [True])
        at = {id(w): score[k] for k, w in enumerate(s.words)}
        groups = prepared[id(s)][0] if prepared is not None else grouped(_seconds_scene(sc, fps), s, edits, LATE / fps)
        for g in groups:
            every.append((s, g, {k: at.get(id(w), 0.0) for k, w in enumerate(g)}))
    top = {s.sid: max((W.leading(g, list(q.values())) for t, g, q in every if t is s), default=0.0) for s in sc.said}
    return every, top


def _seconds_scene(sc: Scene, fps: float) -> Scene:
    return replace(sc, shots=[replace(x, f0=x.f0 / fps) for x in sc.shots])  # type: ignore[arg-type]


def _house(rows: list[dict], size: tuple[int, int]) -> tuple[float, float]:
    sizes = [w["size"] / W.SIZES[w["level"]] for r in rows for w in r["words"][:1]]
    middle = [r["box"][0] + r["box"][2] / 2 for r in rows]
    return (1.12 * float(np.median(sizes)) * size[1], float(np.median(middle)))


def _plan_scenes(
    observed: list[tuple[Scene, Maps]],
    cfg: dict,
    size: tuple[int, int],
    fps: float,
    edits: dict,
    under: Under,
    took: dict,
) -> list[tuple[list[dict], list[dict]]]:
    """Batch the measured groups across scenes, then repeat only for scenes needing a common size and axis."""
    from ..native.cards import type_groups, type_layout
    from ..native.exact import pick

    def python() -> list:
        result = []
        for sc, maps in observed:
            missing = []
            result.append((plan_scene(sc, maps, cfg, size, fps, edits, missing, under, took), missing))
        return result

    def compiled() -> list | None:
        scenes = [_seconds_scene(sc, fps) for sc, _ in observed]
        sentences = [s for sc in scenes for s in sc.said]
        rows_by_sentence = [(s, row) for sc in scenes for s in sc.said for row in _turns(sc, s, LATE / fps)]
        data = type_groups([row for _, row in rows_by_sentence], [s.words for s in sentences])
        if data is None:
            return None
        breaks, scores = data
        prepared: dict = {id(s): ([], score) for s, score in zip(sentences, scores, strict=True)}
        for (s, _), parts in zip(rows_by_sentence, breaks, strict=True):
            prepared[id(s)][0].extend(parts)
        groups = [_groups(sc, fps, edits, prepared) for sc, _ in observed]
        result: list = [None] * len(groups)
        houses: dict = dict.fromkeys(range(len(groups)))
        layouts: dict = {}
        for _ in range(2):
            if not houses:
                break
            jobs: dict = {}
            for i, house in houses.items():
                lay_scene(*observed[i], cfg, size, fps, edits, under, took, *groups[i], house, collect=jobs)
            requests = [job for job in jobs if job not in layouts]
            if requests:
                answers = type_layout(requests, cfg["fonts"])
                if answers is None:
                    return None
                layouts.update(zip(requests, answers, strict=True))
            retry = {}
            for i, house in houses.items():
                result[i] = lay_scene(*observed[i], cfg, size, fps, edits, under, took, *groups[i], house, layouts=layouts)
                rows = result[i][0]
                if house is None and len(rows) > 1:
                    retry[i] = _house(rows, size)
            houses = retry
        return result

    if edits or cfg.get("refused"):
        return python()
    return pick("type_layout", compiled, python, strict=True)


def lay_scene(
    sc: Scene, maps: Maps, cfg: dict, size: tuple[int, int], fps: float, edits: dict, under: Under, took: dict[int, float],
    every: list[tuple[Said, list[W.Word], dict[int, float]]], top: dict[int, float], house: tuple[float, float] | None,
    *, layouts: dict | None = None, collect: dict | None = None,
) -> tuple[list[dict], list[dict]]:  # fmt: skip
    """The blocks of a scene and the groups left out. ``house``: the scene's largest base size and its middle line."""
    tall = size[1] > size[0]
    usual = LARGEST[tall] * (size[0] if tall else size[1]) * cfg["size"]
    shades = sorted({cfg["dark"], max(cfg["dark"], DEEPEST)})
    checksums: dict[Path, str] = {}

    def fit(
        g: list[W.Word],
        q: list[float],
        sid: int,
        after: int,
        want: tuple[float, float] | None,
        before: int = 0,
        avoid: list[dict] | None = None,
        coverage: float = 1.0,
    ) -> tuple[dict | None, tuple[float, float] | None, float]:
        """The block of one group that ends by frame ``after``: its record, its centre and its base size."""
        e = _edit(edits, g[0])
        turned = min(
            (x.f0 for x in sc.shots if x.f0 > round(g[0].t0 * fps) and x.side != _shot(sc, round(g[0].t0 * fps)).side),
            default=sc.f1,
        )
        ws = shifted(edited(g, e), float(e.get("shift") or 0), before / fps, min(after, turned, sc.f1) / fps)
        first = max(sc.f0, round(ws[0].t0 * fps))
        here = _shot(sc, first).side
        first = next((x.f0 for x in sc.shots if first < x.f0 <= first + LATE and x.side != here), first)  # with the cut
        score = q if len(ws) == len(g) else W.weights(ws)
        ws = W.levels(ws, score, big=(lead := W.leading(ws, score)) >= ALSO_BIG or lead >= top[sid] - 1e-9)
        pin = e.get("pin") if not HAND & set(e) else None
        if pin and len(pin["levels"]) == len(ws):
            ws = [replace(w, level=v) for w, v in zip(ws, pin["levels"])]
        if e.get("big") is not None:
            at = int(e["big"])
            ws = [replace(w, level="big" if k == at else "plain" if w.level == "big" else w.level) for k, w in enumerate(ws)]
        ws = W.shown(ws)
        turn = min((x.f0 for x in sc.shots if x.f0 > first and x.side != _shot(sc, first).side), default=sc.f1)
        stop = min(after, round((ws[-1].t1 + HOLD_S) * fps), sc.f1, max(turn, round((ws[-1].t0 + WORD_S) * fps) + 1))
        if stop - first < 4:
            return None, want, 0.0
        a, b = first - sc.f0, stop - sc.f0
        people = maps.people[a:b].max(axis=0).astype(np.float32) / 255
        people = cv2.dilate((people > 0.3).astype(np.float32), np.ones((3, 3), np.uint8))
        shots = [
            x
            for x in sc.shots
            if x.f0 < min(stop, turn) and first < x.f1 and under.covered((max(x.f0, first) + min(x.f1, stop)) // 2) < 0.5
        ]
        area, wish = area_for(shots, tall)
        if any(x.faces > 1 for x in shots) and (gap := gap_in(people)):  # between the two of them, not over one's shoulder
            area, wish = [gap[0], area[1], gap[1] - gap[0], area[3]], ((gap[0] + gap[1]) / 2, wish[1])
        if collect is not None:
            large = max(SMALLEST[tall] * min(size), min(usual, house[0])) if house else usual
            rooms = _rooms(area, size, large)
            collect[tuple(ws), rooms] = None
            if any(w.level == "big" for w in ws):
                collect[tuple(replace(w, level="strong") if w.level == "big" else w for w in ws), rooms] = None
            return None, want, 0.0
        if house is not None and shots and _inside((house[1], wish[1]), area):
            wish = (house[1], wish[1])
        if want is not None and _inside(want, area):  # blocks of a scene follow each other in the same place
            wish = (wish[0] if any(x.speaker for x in shots) else want[0], 0.4 * wish[1] + 0.6 * want[1])
        busy, cap = restless(maps.grey[a:b]) * (1 - shaded(sc, maps, first, stop, size, cfg)), house[0] if house else None
        # where the style's own shade is enough for the words, else where the deepest one is
        taken = [np.maximum(people, too_bright(sc, maps, first, stop, size, under, cfg, d, coverage)) for d in shades]
        if avoid:
            e = {k: v for k, v in e.items() if k != "place"}
            if pin:
                e["lines"] = pin["lines"]
                cap = float(pin["base"]) * size[1]
            for mask in taken:
                for bad in avoid:
                    _mark(mask[None], bad["box"])
        block = as_shown(ws, cfg, size, taken[-1], pin) if pin and not avoid else None
        if pin and block is None:
            wish = (float(pin["place"][0]), float(pin["place"][1]))
        block = block or place_block(ws, cfg, size, taken[0], busy, area, wish, e, cap, layouts)
        if len(taken) > 1 and (block is None or block.base < SOFTER * (cap or usual)):
            deeper = place_block(ws, cfg, size, taken[1], busy, area, wish, e, cap, layouts)
            if deeper and (block is None or block.base < SOFTER * deeper.base):
                block = deeper
        if block is None and e.get("big") is None and any(w.level == "big" for w in ws):  # a tight shot: less large
            calm = [replace(w, level="strong" if w.level == "big" else w.level) for w in ws]
            block = place_block(calm, cfg, size, taken[-1], busy, area, wish, e, cap, layouts)
        if block is None:
            return None, want, 0.0
        laid = D.lay_words(block.words, cfg["fonts"], block.base, (block.centre[0] * size[0], block.centre[1] * size[1]))
        on = [max(first, min(stop - 1, round(w.t0 * fps))) if cfg["entrance"] == "words" else first for w in block.words]
        row = {
            "id": e.get("key") or f"type:{g[0].i}", "sentence": sid, "w0": g[0].i, "w1": g[-1].i, "f0": first, "f1": stop,
            "t0": round(g[0].t0, 4), "t1": round(g[-1].t1, 4), "at": round(took.get(g[0].i, 0.0), 4),
            "box": [round(v, 5) for v in block.box], "clear": round(block.clear, 4),
            "words": [
                {"w": w.i, "text": w.text, "f": f, "level": w.level, "line": w.line,
                 "x": round(p["x"] / size[0], 6), "y": round(p["y"] / size[1], 6),
                 "width": round(p["w"] / size[0], 6), "size": round(p["size"] / size[1], 6)}
                for w, f, p in zip(block.words, on, laid)
            ],
            **({"edited": True} if e.get("hand") else {}),
        }  # fmt: skip
        if coverage == 1 and not pin and not e.get("place") and any(s.speaker for s in shots):
            glyphs = phone_letters([row], cfg, size, fps)
            faintest = min((float(np.median(g.alpha[g.ink])) / 255 for g in glyphs), default=1.0)
            if faintest < 1:
                other = fit(g, q, sid, after, want, before, avoid, faintest)
                if other[0] and other[2] >= block.base:
                    return other
        return row, block.centre, block.base

    def best(
        g: list[W.Word], q: list[float], sid: int, after: int, want: tuple[float, float] | None, before: int = 0
    ) -> tuple[list[dict], tuple[float, float] | None, float, list[dict]]:
        """The group as one block, or as two in a row where fewer words at a time stand clear, or clearly larger."""
        if _edit(edits, g[0]).get("off"):
            return [], want, 0.0, [{"sentence": sid, "w0": g[0].i, "why": "turned off by hand"}]
        row, at, base = fit(g, q, sid, after, want, before)
        whole = ([row], at, base, []) if row else None
        by_hand = any(_edit(edits, w) for w in g)
        if not by_hand and len(g) >= 4 and (whole is None or base < ROOMY * usual):
            k = W.halfway(g) or len(g)  # one long name is not parted
            cut = round(g[k].t0 * fps) if k < len(g) else 0
            long = min(cut - round(g[0].t0 * fps), min(after, round((g[-1].t1 + HOLD_S) * fps)) - cut) >= READ_S * fps
            if k < len(g) and (whole is None or (long and min(k, len(g) - k) >= 3)):
                one = best(g[:k], q[:k], sid, cut, want)
                two = best(g[k:], q[k:], sid, after, one[1])
                if whole is None or (one[0] and two[0] and not one[3] and not two[3] and min(one[2], two[2]) >= 1.2 * base):
                    small = min((v for v in (one[2], two[2]) if v), default=0.0)
                    return one[0] + two[0], two[1], small, one[3] + two[3]
        e = _edit(edits, g[0])
        why = NO_ROOM
        if row and cfg.get("refused"):
            over = clips_over(under.spans, row["f0"], row["f1"], checksums)
            faults = [
                x
                for x in cfg["refused"]
                if over is not None and x.get("over", []) == over and row["w0"] <= x["w1"] and x["w0"] <= row["w1"]
            ]
            if why := refused(row, faults):
                row = None
                if e.get("hand"):
                    row, at, base = fit(g, q, sid, after, want, before, faults)
        if row:
            return [row], at, base, []
        return [], want, 0.0, [to_captions(sid, g, e, why)]

    out: list[dict] = []
    skipped: list[dict] = []
    want: tuple[float, float] | None = None
    for n, (s, g, q) in enumerate(every):
        after = sc.f1
        if n + 1 < len(every):  # a block that a person sets earlier takes the time from the one before
            then = every[n + 1][1][0]
            next_frame = round(then.t0 * fps)
            requested = round((then.t0 + float(_edit(edits, then).get("shift") or 0)) * fps)
            after = min(next_frame, max(round((g[-1].t0 + WORD_S) * fps) + 1, requested))
        rows, want, _, left = best(g, [q[k] for k in range(len(g))], s.sid, after, want, out[-1]["f1"] if out else sc.f0)
        out += rows
        skipped += left
    # a sentence is shown whole or not at all: half of it large and half of it in the captions reads as a mistake
    broken = {x["sentence"] for x in skipped if x["why"] in (NO_ROOM, *REFUSED.values())}
    starts = {r["f0"] for r in out}
    broken |= {r["sentence"] for r in out if r["f1"] - r["f0"] < SHORTEST_S * fps or brief(r, fps) and r["f1"] not in starts}
    for sid in sorted(
        {r["sentence"] for r in out} & broken - {x["sentence"] for x in skipped if x["why"] in (NO_ROOM, *REFUSED.values())}
    ):
        skipped.append(
            {"sentence": sid, "w0": next(r["w0"] for r in out if r["sentence"] == sid), "why": "it is said too fast to read"}
        )
    hand = {w.i for s in sc.said for w in s.words if _edit(edits, w).get("hand")}
    for item in skipped:
        if item["w0"] in hand and item["why"] != "turned off by hand":
            item["why"] = IN_CAPTIONS
    return [r for r in out if r["sentence"] not in broken or r.get("edited")], skipped


def brief(row: dict, fps: float) -> bool:
    """Whether a word of the block is gone before it was there: under a sixth of a second, a flash."""
    return row["f1"] - max(w["f"] for w in row["words"]) < round(WORD_S * fps)


def refused(row: dict, rows: list[dict]) -> str:
    """What fault the final check of the last render found with this block in this place, "" for none (``work/qa-heal.json``). Other
    words, another look or another place are tried anew."""
    a = row["box"]
    for x in rows:
        b = x["box"]
        if a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]:
            return REFUSED.get(str(x.get("fault")), REFUSED["face"])
    return ""


def trimmed(
    sc: Scene, maps: Maps, rows: list[dict], shots: list[Shot], fps: float, total: int, join: float = JOIN_S
) -> list[tuple[Scene, Maps, list[dict]]]:
    """The scene cut down to the blocks it really shows: no shade over a stretch whose words stay with the captions."""
    runs: list[list[dict]] = []
    for r in rows:
        if runs and r["f0"] - runs[-1][-1]["f1"] <= join * fps:
            runs[-1].append(r)
        else:
            runs.append([r])
    out = []
    for k, run in enumerate(runs):
        one = Scene(0, 0, sc.said)
        high = runs[k + 1][0]["f0"] - round(LEAD_S * fps) if k + 1 < len(runs) else sc.f1
        span(one, run[0]["f0"], run[-1]["f1"], out[-1][0].f1 if out else sc.f0, high, shots, fps, total)
        one.f1 = min(one.f1, sc.f1)
        a, b = one.f0 - sc.f0, one.f1 - sc.f0
        out.append((one, Maps(maps.people[a:b], maps.grey[a:b], maps.cut[a:b], maps.stand[a:b]), run))
    return out


def _shot(sc: Scene, f: int) -> Shot:
    return next((s for s in sc.shots if s.f0 <= f < s.f1), sc.shots[-1])


def shaded(sc: Scene, maps: Maps, f0: int, f1: int, size: tuple[int, int], cfg: dict) -> np.ndarray:
    """How much of the picture the light beside a speaker takes away, 0..1: what is in the dark is not restless."""
    h, w = maps.grey.shape[1:]
    out = np.zeros((h, w), np.float32)
    s = max(sc.shots, key=lambda s: min(f1, s.f1) - max(f0, s.f0))
    if s.speaker:
        cut = maps.cut[min(max(f0, s.f0), s.f1 - 1) - sc.f0]
        out = P.falloff(w, h, s.view.box(s.face), s.side, size[1] > size[0], s.view, cut) * cfg["dark"]  # type: ignore[arg-type]
    return out


def too_bright(
    sc: Scene, maps: Maps, f0: int, f1: int, size: tuple[int, int], under: Under, cfg: dict, dark: float, coverage: float
) -> np.ndarray:
    """1 where the picture beside a speaker stays too light for the words on any of the frames, shade included: a block
    never reaches out of the shade. Over footage the shade follows the block instead (`shade_for`)."""
    h, w = maps.grey.shape[1:]
    out = np.zeros((h, w), np.float32)
    limit = brightest(float(np.dot(ink_of(cfg), (0.2126, 0.7152, 0.0722))), coverage)
    for s in sc.shots:
        a, b = max(f0, s.f0), min(f1, s.f1)
        if b <= a or not s.speaker or under.covered((a + b) // 2) >= 0.5:
            continue
        cut = all(maps.cut[a - sc.f0 : b - sc.f0])
        shade = P.falloff(w, h, s.view.box(s.face), s.side, size[1] > size[0], s.view, cut) * dark  # type: ignore[arg-type]
        top = maps.grey[a - sc.f0 : b - sc.f0].max(axis=0).astype(np.float32)
        out = np.maximum(out, (top * (1 - shade) + float(np.mean(SHADE)) * shade > limit).astype(np.float32))
    return cv2.dilate(out, ROUND)  # a letter's end reaches a little further than its box on this small map


def brightest(ink: float, coverage: float) -> float:
    """The lightest grey that still gives the planned contrast with ``ink``."""
    return float(next((g for g in range(255) if contrast(g + coverage * (ink - g), g) < CONTRAST), 255))


def _inside(p: tuple[float, float], a: list[float]) -> bool:
    return a[0] <= p[0] <= a[0] + a[2] and a[1] <= p[1] <= a[1] + a[3]


def restless(grey: np.ndarray) -> np.ndarray:
    """How much detail, light and movement each cell has over the frames, 0..1."""
    part = grey[:: max(1, len(grey) // 12)].astype(np.float32) / 255
    mid = part.mean(axis=0)
    gx, gy = cv2.Sobel(mid, cv2.CV_32F, 1, 0), cv2.Sobel(mid, cv2.CV_32F, 0, 1)
    detail = cv2.GaussianBlur(np.abs(gx) + np.abs(gy), (0, 0), 3)
    return np.clip(0.9 * detail + 0.7 * part.max(axis=0) ** 2 + 2.0 * part.std(axis=0), 0, 1)


@dataclass
class Shade:
    """How deep a scene's shade is: beside the speaker, and behind each block over footage."""

    side: float
    wash: dict[tuple[str, int], float]  # by block and shot: a dark shot is not darkened for the bright one after it


def depth_at(sc: Scene, rows: list[dict], f: int, fps: float) -> float:
    """How much of its shade a scene has on frame ``f``: all of it while words stand there and in a short pause, less in a
    long one. The light comes back slowly, and hardly at all when the pause is just long enough, so it never pumps."""
    before = max((r["f1"] for r in rows if r["f0"] <= f), default=None)
    after = min((r["f0"] for r in rows if r["f0"] > f), default=None)
    if before is not None and f < before:
        return 1.0
    ramp = lambda d, s: ease("ease-in-out", min(1.0, max(0.0, 1 - d / (s * fps))))  # noqa: E731
    back = ramp(f - before + 1, EASE_OUT_S) if before is not None else 0.0
    down = ramp(after - f, EASE_IN_S) if after is not None else 0.0
    if before is None:
        return down if not sc.lead else 1.0  # with a lead the whole scene glides over
    if after is None:
        return back if not sc.tail else 1.0
    pause = (after - before) / fps
    return 1 - min(1.0, max(0.0, (pause - PAUSE_S) / (OPEN_S - PAUSE_S))) * (1 - max(back, down))


def darkness(
    sc: Scene, f: int, rows: list[dict], size: tuple[int, int], under: Under, soft: bool, memo: dict, deep: Shade
) -> np.ndarray:
    """How dark each pixel becomes on output frame ``f`` before the cut-out: the light falling off behind the speaker, a
    wash from the side of the frame over footage, a mix of both while one fades into the other."""
    s = _shot(sc, f)
    share = under.covered(f)
    tall = size[1] > size[0]
    out = np.zeros((size[1], size[0]), np.float32)
    now_deep = depth_at(sc, rows, f, under.fps) if rows else 1.0
    if share < 1 and s.speaker:
        key = ("side", s.f0, soft)
        if key not in memo:
            face = s.view.box(s.face)  # type: ignore[arg-type]
            memo[key] = P.slope(*size, face, s.side, tall, s.view, soft), P.border(*size, face, s.view)
        beside, edge = memo[key]  # the picture's own border stays hidden whatever the light does
        out = (1 - share) * P.both(now_deep * deep.side * beside, edge)
    else:
        share = 1.0
    if share <= 0 or not rows:
        return out

    def behind(r: dict) -> np.ndarray:
        key = ("wash", r["id"], soft)
        if key not in memo:
            memo[key] = P.wash(*size, r["box"], tall)
            if (lit := under.lit.get(r["id"])) is not None and not soft:  # the light stays on the people
                light = cv2.resize(lit, size, interpolation=cv2.INTER_CUBIC).clip(0, 1)
                memo[key] = memo[key] * (1 - LIT * light * (1 - _behind(size, r["box"])))  # but not behind the words
        return deep.wash[r["id"], s.f0] * memo[key]

    over = round(WASH_S * under.fps)
    now = np.zeros_like(out)
    for r, after in zip(rows, [*rows[1:], None]):  # full from just before its first word until the next block is there
        gone = after["f0"] if after else f + 1
        away = max(r["f0"] - f, f - gone + 1, 0)
        near = f < rows[0]["f0"] and r is rows[0]
        if near or away <= over:
            now = np.maximum(now, behind(r) * (1.0 if near else 1 - away / (over + 1)))
    return out + share * now_deep * now


def past_edge(sc: Scene, f: int, under: Under, memo: dict) -> np.ndarray | float:
    """The dark that hides the recording's own border, also over the person: a hand that reaches out of the picture
    goes into the dark instead of being cut off upright. Read after `darkness` made the shapes."""
    s = _shot(sc, f)
    there = memo.get(("side", s.f0, True))
    return (1 - under.covered(f)) * there[1] if there else 0.0


def _behind(size: tuple[int, int], box: list[float]) -> np.ndarray:
    """1 behind a block, falling off softly round it."""
    w, h = size
    out = np.zeros((h, w), np.float32)
    x, y, bw, bh = box
    pad = 0.02
    out[
        max(0, int((y - pad) * h)) : math.ceil((y + bh + pad) * h), max(0, int((x - pad) * w)) : math.ceil((x + bw + pad) * w)
    ] = 1
    soft: np.ndarray = cv2.GaussianBlur(out, (0, 0), 0.02 * w)
    return np.maximum(soft, np.clip(2 * soft - 0.8, 0, 1))


def same_picture(sc: Scene, maps: Maps) -> list[list[Shot]]:
    """The scene's shots, in runs that go on showing the same picture: a pause cut out of a still shot is no new one."""
    runs: list[list[Shot]] = []
    for s in sc.shots:
        a, b = (maps.grey[max(0, min(len(maps.grey) - 1, f - sc.f0))].astype(np.float32) for f in (s.f0 - 1, s.f0))
        if runs and float(np.abs(a - b).mean()) < SAME:
            runs[-1].append(s)
        else:
            runs.append([s])
    return runs


def phone_letters(rows: list[dict], cfg: dict, size: tuple[int, int], fps: float, total: int | None = None) -> list[check.Glyphs]:
    doc = {"fps": fps, "fonts": {"pair": cfg["fonts"]}, "appear_s": D.APPEAR_S, "leave_s": D.LEAVE_S, "groups": rows}
    return check.glyphs(doc, check.phone_size(size), drawn=size, total=total)


def shade_for(
    sc: Scene, rows: list[dict], maps: Maps, cfg: dict, size: tuple[int, int], ink: Any, under: Under
) -> tuple[Shade, float]:
    """(how deep the shade is, the lowest contrast it leaves behind any word). Beside a speaker it is the style's; over
    footage only as deep as the words need, because there the picture is what is being shown."""
    mh, mw = maps.grey.shape[1:]
    grey_ink, grey_shade = float(np.dot(ink, (0.2126, 0.7152, 0.0722))), float(np.mean(SHADE))
    deep = Shade(min(1.0, cfg["dark"]), {(r["id"], s.f0): min(LIGHTEST, cfg["dark"]) for r in rows for s in sc.shots})
    memo: dict = {}
    phone = check.phone_size(size)
    words = phone_letters(rows, cfg, size, under.fps, under.pieces[-1].f1)

    most = max(cfg["dark"], DEEPEST)

    def can_deepen(r: dict, s: Shot) -> bool:
        return deep.side < most if s.speaker else deep.wash[r["id"], s.f0] < 1

    def lowest(r: dict, s: Shot) -> float:
        a0, a1 = max(r["f0"], s.f0), min(r["f1"], s.f1)
        low = 21.0
        mine = [g for g in words if g.group == r["id"]]
        for f in range(a0, a1):
            a = darkness(sc, f, [r], (mw, mh), under, maps.cut[f - sc.f0], memo, deep)
            ground = cv2.resize(maps.grey[f - sc.f0] * (1 - a) + grey_shade * a, phone, interpolation=cv2.INTER_LINEAR)
            for g in mine:
                if g.f0 <= f < g.f1:
                    low = min(low, check.contrast_of(ground, g, grey_ink))
                    if low < CONTRAST and can_deepen(r, s):
                        return low
        return low

    low = 21.0
    for r, s in ((r, s) for r in rows for s in sc.shots if s.f0 < r["f1"] and r["f0"] < s.f1):
        key = (r["id"], s.f0)
        x, y, w, h = r["box"]
        ground = maps.grey[max(r["f0"], s.f0) - sc.f0][
            int(max(0, y) * mh) : math.ceil((y + h) * mh), int(max(0, x) * mw) : math.ceil((x + w) * mw)
        ]
        # words need more over flags and shelves than over sky
        deep.wash[key] = min(cfg["dark"], deep.wash[key] + min(BUSIER, 1.6 * float(np.std(ground)) / 255))
        got = lowest(r, s)
        while got < CONTRAST and can_deepen(r, s):
            deep.wash[key] = min(1.0, deep.wash[key] + 0.04)
            if s.speaker:
                deep.side = min(most, deep.side + 0.01)
            got = lowest(r, s)
        low = min(low, got)
    for run in same_picture(sc, maps):  # one depth for a picture: the light does not pump from block to block, nor at a cut in it
        mine = [(r["id"], s.f0) for s in run for r in rows if s.f0 < r["f1"] and r["f0"] < s.f1]
        deepest = max((deep.wash[k] for k in mine), default=0.0)
        deep.wash.update(dict.fromkeys(mine, deepest))
    return deep, low


def draw_scene(
    ctx: Ctx, total: int, clip: Path, sc: Scene, rows: list[dict], cfg: dict, size: tuple[int, int], fps: float, ink: Any, amount: Shade,
    under: Under, progress: tuple[int, int],
) -> None:  # fmt: skip
    """The scene's transparent clip: exactly its frames, lossless."""
    Wd, H = size
    sprites = []
    for r in rows:
        gone = r["f1"] + (999 if r["f1"] >= total else 0)  # the last picture may be held: the words stay on it
        leave = check.leave_s(r, fps)
        for w in r["words"]:
            face = D.face(cfg["fonts"], w["level"], w["text"])
            px = w["size"] * H
            sprites.append((D.sprite(face, w["text"], w["x"] * Wd, w["y"] * H, px), w["f"], gone, px, leave))
    memo: dict = {}
    still = np.random.default_rng(7).random((H, Wd), np.float32)  # breaks up the steps of a long gradient

    def one(f: int, alpha: np.ndarray | None) -> bytes:
        s = _shot(sc, f)
        u = P.glide(f, sc.f0, sc.f1, sc.lead, sc.tail)
        view = P.between(P.WHOLE, s.view, u)
        hold = None
        if alpha is not None and under.covered(f) < 1:
            m = under.warp(alpha, f, view, size, soft=False)
            hold = D.smooth((m - 0.22) / 0.74) * (1 - under.covered(f))  # a hair inside the edge: no bright rim
        a = darkness(sc, f, rows, size, under, hold is not None, memo, amount) * u
        if hold is not None:
            a = np.maximum(a * (1 - hold * (1 - SKIN)), past_edge(sc, f, under, memo) * u)
        rgba = np.empty((H, Wd, 4), np.uint8)
        rgba[..., :3] = SHADE
        rgba[..., 3] = np.floor(a * 255 + still)
        for sp, on, off, px, leave in sprites:
            o, blur = D.strength(f, on, off, fps, leave)
            if o > 0:
                D.paint(rgba, sp, o, blur * px, ink, hold)
        return rgba.tobytes()

    r = fps_rational(fps)
    tmp = clip.with_name(clip.stem + ".part.mkv")
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{Wd}x{H}"]
    cmd += ["-framerate", f"{r.numerator}/{r.denominator}", "-i", "-", "-c:v", "ffv1", "-level", "3", "-g", "1", "-slices", "16"]
    cmd += ["-pix_fmt", "bgra", str(tmp)]
    proc = Pipe(cmd, stdin=True)
    n = sc.f1 - sc.f0
    try:
        with ThreadPoolExecutor(3) as pool:
            alphas = under.alphas(sc.f0, sc.f1)
            waiting: deque = deque()
            # the shapes are made once, before the threads share them
            for f in (sc.f0, *[s.f0 for s in sc.shots if s.f0 > sc.f0], *[r["f0"] for r in rows]):
                for soft in (False, True):
                    darkness(sc, f, rows, size, under, soft, memo, amount)
            for k in range(n):
                waiting.append(pool.submit(one, sc.f0 + k, next(alphas, None)))
                if len(waiting) >= 4:
                    proc.stdin.write(waiting.popleft().result())  # type: ignore[union-attr]
                if k % 15 == 0:
                    ctx.events.progress(fraction=0.3 + 0.7 * (progress[0] + k) / max(1, progress[1]))
            while waiting:
                proc.stdin.write(waiting.popleft().result())  # type: ignore[union-attr]
    except BaseException:
        proc.abort()
        tmp.unlink(missing_ok=True)
        raise
    code, err = proc.finish()
    if code != 0 or count_frames(tmp) != n:
        tmp.unlink(missing_ok=True)
        raise StageFailed(
            f"spokentype: {clip.name} could not be written: {err[-300:]}", detail="The large words could not be drawn."
        )
    put_in_place(tmp, clip)
