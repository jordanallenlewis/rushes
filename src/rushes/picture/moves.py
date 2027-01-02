"""Plan the camera moves on the base picture (DESIGN 10.10b; PF1 hide jump cuts). Pure: no files, no ffmpeg.

Two kinds, all on the output frame grid, rendered by ``rushes.render.camera``, each placed only on a moment the
speaker stresses (intentional, driven by the content, and few). A moment is a sentence whose salience
(``work/salience.json``) plus up to ``prosody.LIFT_WEIGHT`` for how it is said (a pause before it, a loudness or pitch
peak: ``rushes.picture.prosody``) reaches the style's ``min_salience``:

- **punch-in** (cut-in, PF1): a salient sentence starts within ``OPEN_S`` of a jump cut (a piece start): that piece is
  framed tight (a style scale, the larger for a strong moment) and the cut back to wide is covered by the same change.
  Two punch-ins are never neighbours; a chapter start skips the punch. A cut after a retake / filler / false start with
  nothing salient is still covered, ranked after every real moment.
- **push-in**: on a face piece long enough for it, a slow eased push (``ease-in-out``) toward the face that starts at
  least ``PUSH_LEAD_S`` before a salient sentence and ends on the piece's last frame. Its end
  scale stays ``MIN_STEP`` below the next punch-in, so the cut after it still changes framing.

A screen piece gets none of these: a screen recording stays whole and still (``rushes.stages.moves.screen_plan`` decides
the close-ups it needs).

With ``moves.flow`` the face pieces no moment took get the **flow** (``_plan_flow``): one slow continuous eased path of
push-ins, drifts and pull-outs (kinds ``push-in`` / ``drift`` / ``pull-out``, ``flow`` true), so the frame is never still
for longer than ``Style.idle_s``; it counts in ``max_per_min`` / ``min_gap_s`` after the moments' moves. A hard punch
(punch-in, static cover, the cut back to wide) is at most ``1 + HARD_MAX`` and a cut that steps ``SOFT_FROM`` or more
can get a short soft dissolve (``_soften``); qa's ``moves_cut_step`` fails a cut that steps more than ``MAX_CUT_STEP``.

With ``moves.close_up`` above 1 (off by default, #1043) the punch-in is a **close-up** instead (``close`` true): the
sentence's piece is held in a deliberate closer framing, whether or not the face jumps at the cut, and the next cut goes
back to wide. Each of its steps is at least ``moves.min_cut_step``, never softened, and the framing beside it stays
within ``HARD_MAX`` of wide and that step below it; one that cannot have clear steps is not placed (``_unclear``).

A jump cut no move changes the framing across gets a **cut cover** (the quiet category, ``COVER_KINDS``, id prefix
``cover:``; never animated, no SFX, outside ``max_per_min`` and ``min_gap_s``). A visible face jump gets a static
reframe or a clean cut. Only closely matching face boxes may dissolve on the same rush, and only where the body did
not move (``cfg["join_motion"]``, ``pose_distance`` over ``POSE_MATCH``, and ``cfg["join_hands"]``, ``hand_distance``
from ``HAND_MATCH`` on, #1000): there the piece is shown a clear step closer when nothing else moves the camera and the
source has the pixels, else it is a straight cut. A big pose jump
(``POSE_JUMP``) gets the static reframe like a big face jump (#695). Cuts between two moments of
one screen never move the picture: a small, scattered change gets a short dissolve, anything else a plain cut
(``screen_distance``).
A jump the face does not make (under ``SEE_PX``) stays as it is, with the reason in ``cuts``. qa's
``moves_jump_cuts`` only checks cuts with no exemption and no dissolve. Each move's ``reason`` quotes the moment
("punch-in on a key point: 'The key thing to take away...'", "push-in before the number '1.5 degrees'") and carries a
``moment`` record. Energetic region and reaction punch-ins can use local motion or a loudness peak on a tracked face
without salience. Screen-main cut coverage does not need a face engine.

The subject is the piece's median face box (analyze track, main rush, Take time); the crop puts the eye line on the
upper third of the crop, clamped inside the picture. Moves are accepted best first (highest moment score) while every
60 s window holds at most ``max_per_min`` of them (all kinds) and starts are at least ``min_gap_s`` apart.

Headroom = source pixels per output pixel. Effective upscale = scale / headroom. ``over_headroom = "cap"`` limits the
scale to ``headroom x max_upscale``; ``"warn"`` keeps it (qa then fails above ``max_upscale``). Every move gets an R2
decision id ``move:<hash>`` over its Take-time anchor (``review_pack.assign_ids``).

Invariants:
- A reviewed push answers only its own part. Test: tests/test_storyboard_follow.py::test_review_on_an_approved_push
- A dissolve between two views of the speaker needs the whole person in the same place in every frame it mixes; without
  that measure there is none. Test: tests/test_blend_whole_person.py::test_moving_hands_at_the_cut_do_not_choose_the_blend
- An approved dissolve to another picture or a screen is not judged by hands and body. Test: tests/test_blend_whole_person.py::test_an_approved_blend_without_one_person_on_both_sides_passes_the_last_check
- A short still before a push holds the previous framing across a visible face cut below moves.min_cut_step.
  Test: tests/test_moves_flow.py::test_short_tail_before_a_push_holds_the_framing_across_a_chapter_cut
- A close-up's steps are at least moves.min_cut_step, every other step at most MAX_CUT_STEP, also after a review veto.
  Test: tests/test_moves_close_up.py::test_no_step_between_seven_percent_and_min_cut_step_on_random_edits
- No cut steps more than MAX_CUT_STEP beside a source card or after an approved move either; an edit without such a step
  keeps its plan. Test: tests/test_moves_beside_card.py::test_no_cut_jumps_on_random_edits_with_cards
- Without face tracking, leave presenter shots still and warn why. Test: tests/test_moves.py::test_no_face_engine_places_nothing_and_says_why
- Move IDs must be unique within a plan and stable across identical plans. Test: tests/test_moves.py::test_ids_are_r2_decision_ids_and_stable
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection
from dataclasses import dataclass, field

from ..render.camera import Seg, clamp_centre, ease, move_segments, sample, transform_at, zoom_box
from .prosody import LIFT_WEIGHT, SAL_FLOOR, Z_FULL
from .review_moves import VETO_TOL, _round, move_edit, name_edits, reframe, scale_cap, shows_push  # noqa: F401

MIN_STEP = 0.04  # the smallest scale change that reads as a new framing at a jump cut
NO_COVER = "no room for a cut cover here"  # a visible jump nothing could cover (a one-frame piece, no neighbour room)
COVER_KINDS = ("cut-cover", "dissolve")  # the quiet category: never animated, no SFX, outside max_per_min / min_gap_s
SEE_PX = 6.0  # a face that moves less than this across a cut (px at 1080p) makes an invisible jump: left as it is
STATIC_PX = 30.0  # from this much a jump gets a static reframe when possible
MATCH_PX = 8.0  # maximum displacement of any face box edge at 1080p for a dissolve
DISSOLVE_FRAMES = 2  # the two frames around the cut are mixed (a morph cut): no frame is added or lost
EDGE_S = 1.0  # the face is compared over this long before and after the cut
SOFT_EDGE_S = 0.25  # a soft cut's dissolve mixes the frames at the join, so its poses are compared this close to the cut
JOIN_REACH_S = SOFT_EDGE_S  # a join is measured only from face samples this close to it (#440: no stale sample counts)
OPEN_S = 2.5  # a cut-in lands on a salient sentence that starts within this many seconds of the piece start
PUSH_LEAD_S = 1.0  # a push-in starts at least this long before the salient sentence it builds toward
STRONG = 0.75  # a moment at least this strong takes the larger punch-in scale
PUNCH_GAP = 0.02  # two punch-in scales differ by at least this
EYE_LINE = 0.4  # eyes sit this far down the face box
THIRD = 1 / 3  # where the eye line lands in the crop
JITTER_RATIO = 0.5  # largest second difference / largest first difference of a smooth path
MAX_RATE = 0.005  # largest scale or crop-centre change per frame of a smooth camera move (15 %/s at 30 fps; #538)
WINDOW_S = 60.0
CUT_FLAGS = {"retake", "other_take", "filler", "false_start", "fragment"}
# hard punches and the per-cut scale step (qa ``moves_cut_step``)
HARD_MAX = 0.06  # the largest instant scale step the planner makes at a cut: a hard punch is at most 1.06x
SOFT_FROM = 0.055  # a cut that steps the scale this much or more is softened by a short dissolve
SOFT_FRAMES = 4  # that dissolve's frames (2 when a piece beside the cut is too short)
MORPH_MAX_PX = MATCH_PX  # above this face jump a plain crossfade ghosts two faces: no morph (a cover or a clean cut instead)
MORPH_PER_MIN = 6  # at most this many morph cuts in any 60 s of the edit, so a minute of A-roll never shimmers throughout
MORPH_FRAMES = 8  # a morph cut: the frames around a visible jump nothing else covers are blended over this many
# the body across a cut (#695, ``cfg["join_motion"]``: ``pose_distance`` of the frames either side of the join): a
# dissolve mixes them, so where the hands, arms or shoulders moved it shows two poses at once (ghosted hands)
POSE_STEP = 24  # a pixel whose luma (0..255, small gray frames) changes by more than this has moved
POSE_MATCH = 0.03  # over this share of the picture moved, no dissolve: a straight cut is cleaner
SCREEN_SAME = 0.002  # a screen that changes less than this across a cut looks the same: nothing to cover
HAND_STEP = 14  # a hand is often close in brightness to the shirt behind it: any colour channel that changes by more counts
HAND_AREA = 20  # hands are looked for in squares this many times narrower than the picture: 96 px of 1920
MOUTH = (0.28, 0.66, 0.72, 0.94)  # left, top, right, bottom of the mouth in a face box: lips that move are no hand
MOUTH_SPILL = 0.25  # a change with more than this share of it outside the mouth is no lips: a hand that passes over it
HAND_MATCH = 0.4  # from this share of one such square on, a hand, an arm or a shoulder is in another place: no dissolve
POSE_JUMP = 0.08  # from this share on the pose visibly jumps: a deliberate punch-in (static reframe) when there is room
MIN_GLIDE_S = 1.5  # a framing change that is not deliberate is a slow move over at least this long, never a step
DELIBERATE_STEP = 0.12  # qa report: a scale step under this at a visible jump reads as an accident, not a new shot
MAX_CUT_STEP = 0.07  # qa: a larger instant scale step at a cut reads as a jolt (the old 1.10x punch stepped 0.10)
CLOSE_MIN_S = 1.0  # a close-up (``moves.close_up``) held for less than this flashes by: none
# flow (``moves.flow``): slow continuous push-ins, pull-outs and drifts on the face pieces no other move takes
FLOW_STEP = 0.05  # the scale step a flow move makes at a visible jump cut (at least MIN_STEP, under SOFT_FROM)
TURN_HOLD_S = 0.5  # hold the scale before reversing a slow zoom
FLOW_MIN_S = 3.0  # the shortest flow move
FLOW_SCORE = 0.3  # a flow move's score: below every moment, it never takes a slot from one
FLOW_ROOM = 0.02  # a flow needs a scale cap at least this far above 1.0
SNAP_S = 2.0  # a flow move ends on a cut with a big face jump this close to its planned end
EASE_FRAMES = 8  # a part shorter than this moves linearly (an eased curve over fewer frames reads as stepped)
DRIFT = 0.25  # a drift pans this share of the crop's free room (1 - 1/scale), horizontally
EDGE = 2e-6  # flow centres keep this far inside the crop bounds (moves.json rounds to 6 decimals)
DRIFT_MIN = 0.004  # a drift the face leaves less room for than this (8 px at 1080p) is a pull-out instead
FLOW_KINDS = ("push-in", "pull-out", "drift")
# region punch-in (#412, moves.style "energetic"): a quick eased zoom onto the box where something happens on screen
REGION = "region-punch-in"
REACTION = "reaction-punch-in"
BOX_PUNCHES = (REGION, REACTION)
REGION_EASE_S = 0.4  # the eased zoom in, and back out
REGION_HOLD_S = 1.0  # it holds at least this long, and until the event ends (plus REGION_TAIL_S)
REGION_TAIL_S = 0.5
REGION_MIN = 1.15  # a smaller zoom does not read as a punch-in onto the box: none
REGION_MARGIN = 1.3  # the box spans at most 1 / REGION_MARGIN of the crop on each axis
REGION_MAX_RATE = 0.08  # the quick zoom changes the scale at most this per frame (its own cap, not MAX_RATE)
REGION_SCORE = 0.6  # an event's score at strength 0; up to 0.9 at strength 1 (it ranks with the moments)
MIN_CROP_LINES = 720  # qa ``moves_region_resolution``: a region punch keeps at least this many source lines
# a screen-reframe hold this long whose view holds content on under this share (``fill``) gets a qa notice (#484)
SPARSE_FILL = 0.05
SPARSE_HOLD_S = 8.0


@dataclass(frozen=True)
class Style:
    push: tuple[float, float]  # push-in end scale range
    push_dur: tuple[float, float]  # push-in length range, seconds (shorter pieces get no push)
    punch: tuple[float, float]  # the two punch-in scales (smaller, larger)
    max_per_min: float  # moves (all kinds) per 60 s window
    min_gap_s: float  # least seconds between the starts of two moves
    min_salience: float  # least salience (plus delivery lift) a moment needs to get a move
    max_upscale: float  # effective upscale allowed past the headroom
    cover: float = 1.06  # the static reframe of a cut cover (alternates with 1.00): a hard punch, at most 1 + HARD_MAX
    idle_s: float = 8.0  # flow: the longest a face piece stays still, and the planned length of one flow move
    region: float = 1.0  # region punch-in (#412): the largest scale on an on-screen event box; 1.0 = none

    @property
    def slow_rate(self) -> float:
        """Maximum scale change per output second for an automatic slow zoom."""
        return (self.push[1] - 1.0) / self.push_dur[0]


STYLES: dict[str, Style] = {
    "subtle": Style(
        push=(1.06, 1.08),
        push_dur=(6.0, 12.0),
        punch=(1.04, 1.06),
        max_per_min=8,
        min_gap_s=6.0,
        min_salience=0.5,
        max_upscale=1.10,
        idle_s=8.0,
    ),
    "energetic": Style(
        push=(1.06, 1.10),
        push_dur=(4.0, 8.0),
        punch=(1.04, 1.06),
        max_per_min=10,
        min_gap_s=4.0,
        min_salience=0.4,
        max_upscale=1.15,
        idle_s=6.0,
        region=1.5,
    ),
}


@dataclass
class Plan:
    style: str
    cfg: dict
    fps: float
    frames: int
    moves: list[dict] = field(default_factory=list)
    cuts: list[dict] = field(default_factory=list)
    considered: list[dict] = field(default_factory=list)  # agent-mind records (``considering`` / ``decided``)
    warnings: list[str] = field(default_factory=list)
    dissolves: list[dict] = field(default_factory=list)  # cut covers by a short dissolve (applied by render)
    odd: dict[str, str] = field(default_factory=dict)  # approved moves and dissolves that cannot be made: why
    off: set[str] = field(default_factory=set)  # approved keys turned off in Review

    def doc(self) -> dict:
        """The body of ``work/moves.json`` (``rushes.moves/1``)."""
        c = self.cfg
        return {
            "style": self.style,
            "over_headroom": c.get("over_headroom", "cap"),
            "max_upscale": float(c.get("_max_upscale", 1.0)),
            "max_per_min": float(c.get("_max_per_min", 0.0)),
            "min_gap_s": float(c.get("_min_gap_s", 0.0)),
            "min_salience": float(c.get("_min_salience", 0.0)),
            "flow": bool(c.get("_flow", False)),
            "idle_s": float(c.get("_idle_s", 0.0)),
            "headroom": round(float(c.get("headroom", 1.0)), 6),
            "fps": self.fps,
            "frames": self.frames,
            "moves": self.moves,
            "cuts": self.cuts,
            "dissolves": self.dissolves,
            "warnings": self.warnings,
            **({"close_up": c["_close_up"], "min_cut_step": c["_close_step"]} if c.get("_close_up") else {}),
            **(
                {"source_size": list(c["source_size"])}
                if c.get("source_size") and any(m["kind"] in BOX_PUNCHES for m in self.moves)
                else {}
            ),
        }


# ------------------------------------------------------------------------------------------------ helpers


def headroom(src: tuple[int, int], out: tuple[int, int], fit: str) -> float:
    """Source pixels per output pixel through the picture fit (``crop`` fills, the others fit inside)."""
    sw, sh = src
    W, H = out
    if not (sw and sh and W and H):
        return 1.0
    s = max(W / sw, H / sh) if fit == "crop" else min(W / sw, H / sh)
    return 1.0 / s


def _face(faces: list[dict], t0: float, t1: float) -> tuple[list[float] | None, float]:
    """Median face box over ``[t0, t1)`` (Take time) when most samples have one, and the frontal share."""
    inside = [s for s in faces if t0 <= float(s["t"]) < t1]
    if not inside and faces:
        inside = [min(faces, key=lambda s: abs(float(s["t"]) - (t0 + t1) / 2))]
    boxes = [s["box"] for s in inside if s.get("box")]
    if not inside or 2 * len(boxes) <= len(inside):
        return None, 0.0
    med = [sorted(b[i] for b in boxes)[len(boxes) // 2] for i in range(4)]
    frontal = sum(bool(s.get("frontal")) for s in inside if s.get("box")) / len(boxes)
    return med, frontal


def _target(box: list[float] | None) -> tuple[float, float]:
    """Crop centre that puts the eye line on the upper third (before clamping); the picture centre without a face."""
    if not box:
        return 0.5, 0.5
    x, y, w, h = box
    return x + w / 2, y + EYE_LINE * h


def _centre(box: list[float] | None, s: float) -> tuple[float, float]:
    cx, eye = _target(box)
    return clamp_centre((cx, eye + (0.5 - THIRD) / s), s)


# ------------------------------------------------------------------------------------------------ planning


def plan(
    pieces: list[dict],
    words: list[dict],
    faces: list[dict] | None,
    fps: float,
    cfg: dict,
    *,
    chapters: list[dict] | None = None,
    flags: dict | None = None,
    sentences: list[dict] | None = None,
    cut_sids: list[int] | None = None,
    salience: list[dict] | None = None,
    prosody: dict | None = None,
    _compiled: bool = False,
    screen_moves: list[dict] | None = None,
) -> Plan:
    """Plan the moves of one edit. ``cfg``: ``style``, ``max_per_min`` (0 = style), ``max_upscale`` (0 = style),
    ``over_headroom``, ``headroom``, ``min_gap_s`` / ``min_salience`` (None = style), ``screen_views`` (``[f0, f1, piece]``
    of the screen views the stage lays over this plan: qa measures no step beside one). ``salience`` is work/salience.json's sentences, ``prosody`` the delivery cues
    per sentence id (``rushes.picture.prosody``)."""
    from ..review_pack import assign_ids, ms, rev_of  # noqa: PLC0415 (ids follow R2's decision-id scheme)

    style = str(cfg.get("style", "subtle"))
    frames = int(pieces[-1]["f1"]) if pieces else 0
    out = Plan(style, dict(cfg), fps, frames)
    if not pieces or (style == "off" and not (cfg.get("cover_screen_cuts", True) and cfg.get("screen_main"))):
        off = "camera moves are switched off in this taste (moves.style)"
        out.odd = dict.fromkeys((*cfg.get("asked_push", {}), *cfg.get("asked_dissolve", {})), off)
        return out
    # ``off`` disables decorative moves. Screen cut coverage has its own switch and uses the quiet subtle framing.
    S = STYLES["subtle"] if style == "off" else STYLES[style]
    per_min = float(cfg.get("max_per_min") or 0) or S.max_per_min
    max_up = float(cfg.get("max_upscale") or 0) or S.max_upscale
    gap_s = S.min_gap_s if cfg.get("min_gap_s") is None else float(cfg["min_gap_s"])
    thr = S.min_salience if cfg.get("min_salience") is None else float(cfg["min_salience"])
    out.cfg["_max_per_min"], out.cfg["_max_upscale"] = per_min, max_up
    out.cfg["_min_gap_s"], out.cfg["_min_salience"] = gap_s, thr
    flow = bool(cfg.get("flow", False)) and style != "off"
    out.cfg["_flow"] = flow
    out.cfg["_idle_s"] = float(cfg.get("idle_s") or 0) or S.idle_s
    # floored to the 6 decimals moves.json stores: the gate sees the same cap, and it never exceeds the true headroom
    head = math.floor(float(cfg.get("headroom") or 1.0) * 1e6) / 1e6
    out.cfg["headroom"] = head
    cap = scale_cap(head, max_up, cfg.get("over_headroom", "cap"))
    if faces is None and not (cfg.get("cover_screen_cuts", True) and cfg.get("screen_main")):
        out.warnings.append("no face track (no face engine): no subject is known, so no moves were placed")
        out.cuts = [
            {"f": int(p["f0"]), "out": _round(p["out0"]), "exempt": "no face track (no face engine)"} for p in pieces[1:]
        ]  # every cut keeps a recorded reason
        blind = "nothing on this computer can find the face to move in on"
        out.odd = dict.fromkeys((*cfg.get("asked_push", {}), *cfg.get("asked_dissolve", {})), blind)
        return out
    if faces is None:
        out.warnings.append(
            "no face track (no face engine): decorative subject moves were skipped; screen cuts are still covered"
        )
        faces = []
    # face tracks by rush id: a join is measured only where both sides have a track of their own (cfg ``rush_faces``
    # adds the other rushes' tracks; today the stage supplies the main rush's only)
    tracks = {r: t for r, t in {"main": faces, **(cfg.get("rush_faces") or {})}.items() if t}
    if salience is None and S.region <= 1.0:
        out.warnings.append(
            "no salience (work/salience.json): moves follow what is said, so none were placed"
            + ("; the flow still keeps the camera moving" if cfg.get("flow") and style != "off" else "")
        )
    sal = {int(x["id"]): x for x in salience or []} if style != "off" else {}
    pro = {int(k): v for k, v in (prosody or {}).items()}

    def capped(s: float) -> float:
        return min(s, cap)

    # the two punch-in scales after the headroom cap, kept apart; none when they cannot be told apart from wide
    lo_p, hi_p = capped(S.punch[0]), capped(S.punch[1])
    if hi_p - lo_p < PUNCH_GAP:
        lo_p = hi_p - PUNCH_GAP
    punch_ok = lo_p >= 1.0 + MIN_STEP - 1e-9
    if not punch_ok:
        out.warnings.append(f"no headroom for punch-ins (scale cap {cap:.3f})")
    # A hard punch steps at most HARD_MAX at its cuts; under moves.min_cut_step ``_no_small_steps`` would drop it after
    # selection, when it had already taken its piece and a budget slot from the push-ins and the flow (#452).
    min_step = float(cfg.get("min_cut_step") or 0.0)
    small_punch = punch_ok and min_step > HARD_MAX + 1e-9
    close, close_step, close_warn = _close_scale(cfg, cap, min_step) if style != "off" else (0.0, 0.0, [])
    beside = min(1.0 + HARD_MAX, close - close_step)  # the most a framing beside a close-up may be scaled
    if close:
        out.cfg["_close_up"], out.cfg["_close_step"] = _round(close), _round(close_step)

    # edits.json moves: review rejects (hide) and framings (a crop centre and / or scale a reviewer set in the studio)
    vetoes = [(str(v["kind"]), float(v["t"])) for v in cfg.get("vetoes") or [] if v.get("hide") and not v.get("ask")]
    framings = [v for v in cfg.get("vetoes") or [] if not v.get("hide") and ("centre" in v or "scale" in v)]

    def vetoed(kind: str, src: float) -> bool:
        return any(k == kind and abs(t - src) < VETO_TOL for k, t in vetoes)

    chap_t = sorted(float(c["t"]) for c in chapters or [])
    flags = {int(k): set(v) for k, v in (flags or {}).items()}
    S_of = {int(s["id"]): s for s in sentences or []}
    cut = [int(x) for x in cut_sids or []]
    W = sorted(words or [], key=lambda w: float(w["t0"]))

    # Older callers supplied only face tracks. The stage always supplies an explicit set, even when empty.
    screens = set(cfg["screen_pieces"]) if "screen_pieces" in cfg else None
    motion = {int(k): v for k, v in (cfg.get("join_motion") or {}).items() if v is not None}  # #695, by piece index
    hands = {int(k): float(v) for k, v in (cfg.get("join_hands") or {}).items() if v is not None}  # #1000, likewise
    info = []
    for k, p in enumerate(pieces):
        a, b = float(p["src0"]), float(p["src1"])
        box, frontal = _face(faces, a, b)
        screen = k in screens if screens is not None else not box
        kind = "screen" if screen else "face" if box else "camera"
        edge0 = _face(faces, a, min(b, a + EDGE_S))[0] or box  # the face just after the cut / just before the next one
        edge1 = _face(faces, max(a, b - EDGE_S), b)[0] or box
        pw = [w for w in W if a - 1e-6 <= float(w["t0"]) < b]
        after = None
        if k > 0:
            gap0, gap1 = float(pieces[k - 1]["src1"]), a
            for sid in cut:
                s = S_of.get(sid)
                if s and gap0 - 1e-6 <= float(s["t0"]) and float(s["t1"]) <= gap1 + 1e-6 and flags.get(sid, set()) & CUT_FLAGS:
                    after = sorted(flags[sid] & CUT_FLAGS)[0].replace("_", " ")
                    break
        o0, o1 = float(p["out0"]), float(p["out1"])
        chapter = k > 0 and any(o0 - 1e-6 <= t < o1 for t in chap_t)
        info.append({"k": k, "box": box, "frontal": frontal, "kind": kind, "after": after, "chapter": chapter, "words": pw,
                     "a": a, "b": b, "o0": o0, "o1": o1, "edge0": edge0, "edge1": edge1, "body": motion.get(k), "hands": hands.get(k),
                     "blind": "join_motion" in cfg and motion.get(k) is None})  # fmt: skip

    # what is said (salience) and how (prosody): every scored sentence is a moment; the salient ones drive the moves
    moments = _moments(S_of, sal, pro)
    salient = [m for m in moments if m["score"] >= thr]

    def opening(i: dict) -> dict | None:  # a salient sentence the cut lands on: it starts within OPEN_S of the piece start
        c = [m for m in salient if m["t0"] <= i["a"] + OPEN_S and m["t1"] > i["a"] + 0.3 and m["t0"] < i["b"]]
        return max(c, key=lambda m: m["score"], default=None)

    def inside(i: dict) -> dict | None:  # a salient sentence that starts inside the piece, early enough to build toward
        c = [m for m in salient if i["a"] - 1e-6 <= m["t0"] < i["b"] - 1.0]
        return max(c, key=lambda m: m["score"], default=None)

    # candidates, one per piece and kind
    cands: list[dict] = []
    for k, i in enumerate(info):
        p = pieces[k]
        dur = i["o1"] - i["o0"]
        if i["kind"] == "face":
            if close and k > 0 and not i["chapter"] and info[k - 1]["kind"] == "face":
                mo = opening(i)
                why = (cfg.get("_unclear") or {}).get(k)
                if mo and not why and dur < CLOSE_MIN_S - 1e-9:
                    why = f"{dur:.1f} s is too short to hold a close-up"
                if mo and not why and str(p.get("rush", "main")) not in tracks:
                    why = "no face track for this recording to frame a close-up on"
                if mo and why:
                    out.considered.append(_skip(p, "punch-in", why))
                elif mo:
                    cands.append({"kind": "punch-in", "k": k, "score": mo["score"], "mo": mo, "t": i["o0"], "close": True})
            elif not close and k > 0 and not i["chapter"] and punch_ok and info[k - 1]["kind"] == "face":
                mo = opening(i)
                jump = _face_jump(info[k - 1]["edge1"], i["edge0"])
                if mo and flow and jump < SEE_PX and not i["after"]:  # a hard punch only covers a jump cut
                    out.considered.append(_skip(p, "punch-in", f"no visible jump to cover ({jump:.0f} px): the flow carries it"))
                elif mo and small_punch:
                    out.considered.append(
                        _skip(p, "punch-in", f"a hard punch steps at most {HARD_MAX:.0%}, under moves.min_cut_step "
                              f"({min_step:g}): the piece is left to a push-in or the flow")
                    )  # fmt: skip
                elif mo:
                    cands.append({"kind": "punch-in", "k": k, "score": mo["score"], "mo": mo, "t": i["o0"]})
            mo = inside(i)
            if mo and dur >= S.push_dur[0]:
                t_m = i["o0"] + (mo["t0"] - i["a"])
                length = max(S.push_dur[0], min(dur, i["o1"] - (t_m - PUSH_LEAD_S)))
                if length > S.push_dur[1] + 1e-9:
                    out.considered.append(
                        _skip(
                            p, "push-in", f"the point ({_quote(mo['text'])}) comes more than {S.push_dur[1]:g} s before the cut"
                        )
                    )
                else:
                    cands.append({"kind": "push-in", "k": k, "score": mo["score"], "mo": mo, "t": i["o1"] - length,
                                  "length": length})  # fmt: skip
        if S.region > 1.0 and i["kind"] in ("camera", "face") and p.get("rush", "main") == "main":
            events = cfg.get("region_events") or []
            kind = REGION
            if i["kind"] == "face":
                kind = REACTION
                events = []
                for signal in pro.values():
                    if signal.get("energy_z", 0) < Z_FULL or "peak_t" not in signal:
                        continue
                    peak = signal["peak_t"]
                    if not i["a"] <= peak < i["b"]:
                        continue
                    # Require a live detection near the peak, never a distant fallback from the piece.
                    nearby = [f for f in faces if max(i["a"], peak - 0.25) <= f["t"] < min(i["b"], peak + 0.25)]
                    target, _ = _face(nearby, peak - 0.25, peak + 0.25)
                    if target:
                        events.append({"t0": peak, "t1": peak, "box": target, "strength": 1.0, "reason": "a loudness peak"})
            ev = max(
                (e for e in events if i["a"] - 1e-6 <= float(e["t0"]) < i["b"]),
                key=lambda e: (float(e.get("strength", 0.0)), -float(e["t0"])),
                default=None,
            )
            if ev is not None:
                score = round(REGION_SCORE + 0.3 * min(1.0, max(0.0, float(ev.get("strength", 0.0)))), 3)
                candidate = {"kind": kind, "k": k, "score": score, "mo": None, "ev": ev}
                # An infeasible punch must not consume the piece or a rate-limit slot.
                if move := _region_move(out, k, p, i, candidate, fps, S, head, cfg):
                    cands.append(candidate | {"move": move, "t": move["out0"]})

    # accepted best first under: moves.max_per_min in any 60 s, the minimum gap, one move per piece, no two punch-ins
    # side by side (a punch-in is covered back to wide by the next cut), a push-in keeps room under the next punch-in
    taken: list[float] = []
    chosen: dict[int, dict] = {}
    used: set[int] = set()  # one move per moment
    still = set(cfg.get("asked_still") or ())  # approved: here only a cut cover may change the framing
    push_room = S.push[0] <= (beside if close else lo_p - MIN_STEP) + 1e-9
    for ask, k in (cfg.get("asked_push") or {}).items():  # approved: no budget or gap turns it down
        i = info[k]
        length = i["o1"] - i["o0"]
        if i["kind"] != "screen":  # on a screen it starts from the view that is held there, so it takes the whole shot
            length = min(length, S.push_dur[1])
        if style != "off":
            chosen[k] = {
                "kind": "push-in",
                "k": k,
                "score": 1.0,
                "mo": None,
                "t": i["o1"] - length,
                "length": length,
                "asked": ask,
            }
            taken.append(chosen[k]["t"])
    for c in sorted(cands, key=lambda c: (-c["score"], c["t"])):
        k, kd = c["k"], c["kind"]
        why = None
        trial = sorted([*taken, c["t"]])
        if k in still:
            why = "the approved storyboard holds the picture still"
        elif k in chosen:
            why = "another move already covers this piece"
        elif kd == "punch-in" and any(j in chosen and chosen[j]["kind"] == "punch-in" for j in (k - 1, k + 1)):
            why = "a punch-in right next to it already covers the cut"
        elif (
            kd == "punch-in"
            and k - 1 in chosen
            and chosen[k - 1]["kind"] == "push-in"
            and not (push_room or (close and chosen[k - 1].get("asked") and close - close_step >= 1.01 - 1e-9))
        ):
            why = "no room for a push-in before the punch-in"
        elif kd == "push-in" and k + 1 in chosen and chosen[k + 1]["kind"] == "punch-in" and not push_room:
            why = "no room for a push-in before the next punch-in"
        elif c["mo"] is not None and c["mo"]["sid"] in used:
            why = "that moment already has a move"
        elif any(abs(c["t"] - u) < gap_s - 1e-9 for u in taken):
            why = f"closer than {gap_s:g} s to another move"
        elif not all(sum(a <= b < a + WINDOW_S for b in trial) <= per_min for a in trial):
            why = f"over moves.max_per_min ({per_min:g} per minute)"
        if why:
            if c["mo"] is not None or c.get("ev") is not None:
                out.considered.append(_skip(pieces[k], kd, why))
            continue
        taken = trial
        chosen[k] = c
        if c["mo"] is not None:
            used.add(c["mo"]["sid"])

    # framing per piece: a punch scale on the chosen punch-in pieces, wide elsewhere
    scale = [1.0] * len(pieces)
    last_tight = None
    for k in sorted(chosen):
        c = chosen[k]
        if c["kind"] != "punch-in":
            continue
        if c.get("close"):
            scale[k] = close
            continue
        want = hi_p if (c["score"] >= STRONG or info[k]["after"]) else lo_p
        alt = lo_p if want == hi_p else hi_p
        scale[k] = want if last_tight is None or abs(want - last_tight) > 1e-9 else alt
        last_tight = scale[k]

    moves: list[dict] = []
    for k in sorted(chosen):
        c, i, p = chosen[k], info[k], pieces[k]
        mo = c["mo"]
        dur = i["o1"] - i["o0"]
        f1 = int(p["f1"])
        span = (dur - S.push_dur[0]) / max(1e-9, S.push_dur[1] - S.push_dur[0])
        if c["kind"] == "punch-in":
            ctr = _centre(i["box"], scale[k])
            why = _say("close-up" if c.get("close") else "punch-in", mo, W)
            if c.get("close"):
                why += f"; held at {close:.2f}x until the next cut"
            m = _move("punch-in", k, p, int(p["f0"]), f1, scale[k], scale[k], ctr, ctr, "hold", why, c["score"], head)
            m["cands"] = [{"scale": round(lo_p, 4), "score": round(1 - c["score"], 3)}, {"scale": round(hi_p, 4), "score": round(c["score"], 3)}]  # fmt: skip
            if c.get("close"):
                m["close"] = True
                m["cands"] = [{"scale": 1.0, "score": round(1 - c["score"], 3)}, {"scale": round(close, 4), "score": round(c["score"], 3)}]  # fmt: skip
        elif c["kind"] == "push-in":
            f0 = max(int(p["f0"]), f1 - round(c["length"] * fps))
            nxt = scale[k + 1] if k + 1 < len(pieces) and scale[k + 1] > 1.0 else math.inf  # room under a next punch-in
            if close and nxt < math.inf:
                nxt = (close - close_step if c.get("asked") else beside) + MIN_STEP  # a clear step under a close-up
            # the cut back to wide after it steps at most HARD_MAX (qa moves_cut_step)
            s1 = min(S.push[0] + (S.push[1] - S.push[0]) * min(1.0, span), nxt - MIN_STEP, capped(S.push[1]), 1.0 + HARD_MAX)
            least = S.push[0]
            if c.get("asked"):  # an approved move in a short shot goes less far, never faster
                far = 1.0 + S.slow_rate * (f1 - f0) / fps
                s1, least = (
                    min(
                        max(S.push[0], S.push[0] + (S.push[1] - S.push[0]) * min(1.0, span)),
                        far,
                        nxt - (MIN_STEP if close else 0.0),
                        capped(S.push[1]),
                    ),
                    1.01,
                )
            if s1 < least - 1e-9:
                out.considered.append(_skip(p, "push-in", f"no room for a push-in (scale cap {min(cap, nxt - MIN_STEP):.3f})"))
                continue
            c0, c1, s0 = _centre(i["box"], 1.0), _centre(i["box"], s1), 1.0
            if c.get("asked") and i["kind"] == "screen":  # the approved move wins over the whole, still screen (#912)
                s0, centre = (cfg.get("asked_view") or {}).get(k, (1.0, (0.5, 0.5)))
                c0 = c1 = (float(centre[0]), float(centre[1]))
                s1 = min(s1 * s0, max(s0, capped(s1 * s0)))
                if s1 < s0 * least - 1e-9:
                    out.considered.append(_skip(p, "push-in", f"no spare pixels past the view held there ({s0:.2f}x)"))
                    continue
            why = "the approved storyboard moves in here" if c.get("asked") else _say("push-in", mo, W, (f1 - f0) / fps, s1)
            m = _move("push-in", k, p, f0, f1, s0, s1, c0, c1, "ease-in-out", why, c["score"], head)
            if c.get("asked"):
                m["ask"] = c["asked"]
        else:  # BOX_PUNCHES
            m = c["move"]
        if mo:
            m["moment"] = {key: mo[key] for key in ("sid", "score", "reason", "cues", "text", "delivery", "source")}
        moves.append(m)

    if flow:
        moves += _plan_flow(out, pieces, info, moves, set(chosen) | still, fps, S, cap, head, taken, per_min, gap_s, vetoed, S_of,
                            beside=beside)  # fmt: skip
    covers, dissolves, seen = _plan_covers(out, pieces, info, moves, fps, frames, S, cap, head, beside)
    moves += covers
    moves.sort(key=lambda m: m["f0"])
    for m in moves:
        _move_anchor(m, pieces[m["piece"]], fps, ms)
        m["_ord"] = [m["f0"]]
    for d in dissolves:
        _anchor(d, pieces[d["piece"]], fps, rev_of, ms)
    # Covered ranges come off after selection, so alternation, end scales and per-minute slots stay as planned. B-roll
    # and face beats remove a wholly hidden move; source-card crossings split it while preserving its sampled path.
    opaque = opaque_ranges(cfg.get("covered") or [])
    visible = []
    for m in moves:
        under = next((i for a, b, i in opaque if not i.startswith("card:") and a < m["f0"] and m["f1"] < b), None)
        if under is not None:
            what = "a face beat" if under.startswith("layout:") else "a B-roll span"
            out.considered.append(_skip(pieces[m["piece"]], m["kind"], f"under {what} ({under})"))
            continue
        parts = split_around_cards(m, opaque, fps)
        if not parts:
            card = next((i for a, b, i in opaque if i.startswith("card:") and a < m["f1"] and m["f0"] < b), "card")
            out.considered.append(_skip(pieces[m["piece"]], m["kind"], f"under a source card ({card})"))
            continue
        for part in parts:
            _move_anchor(part, pieces[part["piece"]], fps, ms)
        visible.extend(parts)
    moves = visible
    if close:
        _review_close(moves, framings, vetoes, frames, cap, head, close_step, cfg.get("_full") or {})
    for m in moves:
        fr = None if m.get("close") else move_edit(framings, m.get("ask"), m["kind"], m["src0"]) or None
        if fr is not None and m["kind"] in BOX_PUNCHES:
            # Preserve the ease and the wide endpoints, even when a card split the sampled path.
            old = max(q[1] for q in m["path"])
            peak = min(_box_scale_limit(S, cfg["source_size"][1]), max(1.0, fr.get("scale", old)))
            centre = clamp_centre(tuple(fr.get("centre", m["centre"][1])), peak)
            for q in m["path"]:
                q[1:] = [_round(1 + (q[1] - 1) * (peak - 1) / max(old - 1, 1e-9)), *map(_round, centre)]
            m["scale0"], m["scale1"] = m["path"][0][1], m["path"][-1][1]
            m["centre"] = [m["path"][0][2:], m["path"][-1][2:]]
            m["upscale"] = _round(peak / head)
            m["reason"] += f"; framed in review at {peak:.2f}x"
        elif fr is not None and m["kind"] not in COVER_KINDS and not m.get("flow"):
            up = next((q["scale0"] for q in moves if q.get("close") and q["f0"] == m["f1"]), math.inf)
            reframe(m, fr, min(cap, up - close_step), head)  # a clear step under a close-up it leads into
        elif m.get("path") and _slow_rate(m) > S.slow_rate + 1e-9:
            # A source card can expose just the fastest part of an ease. Hold the
            # end away from the card so the adjoining visible shot stays continuous.
            edge = 0 if m["_ord"][0] == m["f0"] else -1
            _, scale_at_edge, x, y = m.pop("path")[edge]
            m["scale0"] = m["scale1"] = scale_at_edge
            m["centre"] = [[x, y], [x, y]]
            m["ease"], m["upscale"] = "hold", _round(scale_at_edge / head)
            m["reason"] += "; holds framing because the visible part would zoom too fast"
        m["rev"] = rev_of([m["scale0"], m["scale1"], m["ease"], m["f1"] - m["f0"], m["centre"], m.get("path")])
    assign_ids([m for m in moves if m["kind"] not in COVER_KINDS], lambda m: "move")
    assign_ids([m for m in moves if m["kind"] in COVER_KINDS], lambda m: "cover")
    assign_ids(dissolves, lambda m: "cover")

    # Review vetoes come off last: the plan and all other deterministic ids stay unchanged.
    kept = []
    vetoed_punch: set[int] = set()
    vetoed_dissolve: set[int] = set()
    for m in moves:
        off = vetoed(m["kind"], m["src0"])
        if key := m.get("ask"):
            edit = move_edit(cfg.get("vetoes") or [], key, m["kind"], m["src0"])
            off = edit.get("hide") or edit.get("scale") == 1
            if off:
                out.off.add(key)
        if m.get("flow") or not off:  # a vetoed flow move was never planned (_plan_flow)
            kept.append(m)
            continue
        out.considered.append(_skip(pieces[m["piece"]], m["kind"], f"vetoed in review ({m['id']})"))
        if m["kind"] in ("punch-in", "cut-cover"):  # the vetoed piece shows wide, and so does the next: no cut reframes
            vetoed_punch.add(m["piece"])
    # Both face medians have already been measured. Only a missing median needs a fresh look at the join.
    shown_as_screen = {i["k"] for i in info if i["kind"] == "screen"}
    twice = set()
    for k in range(1, len(pieces)):
        if info[k]["kind"] == info[k - 1]["kind"] == "face":
            if all(str(p.get("rush", "main")) == "main" for p in pieces[k - 1 : k + 1]):
                twice.add(k)
        elif person_on_both_sides(pieces, faces, k, shown_as_screen):
            twice.add(k)
    path = Framing(
        pieces,
        info,
        kept,
        fps,
        frames,
        opaque,
        head,
        min_step,
        S.slow_rate,
        close_step if close else DELIBERATE_STEP,
        twice,
        framings,
        cfg,
        screen_moves or [],
    )
    if _compiled and (kept or screen_moves):
        from ..native.camera import camera_path
        from ..native.exact import pick

        result = pick("camera_path", lambda: camera_path(path), path.solve, strict=path.supported())
    else:
        result = path.solve()
    moves, notes, unclear, renamed, steps, clean_frames, choices, screen_changes = result
    clean = set(clean_frames)
    out.considered.extend(notes)
    if close:
        gone = {m["piece"] for m in kept if m.get("close")} - {m["piece"] for m in moves if m.get("close")}
        unclear = unclear | {k: NO_CLEAR_STEP for k in gone}
        for j in (cfg.get("asked_push") or {}).values():  # an approved move is never given up for a close-up
            if j + 1 in {m["piece"] for m in moves if m.get("close")} and not any(
                m["piece"] == j and m["scale1"] > m["scale0"] + 1e-6 for m in moves
            ):
                unclear[j + 1] = "the approved storyboard moves in right before it"
        full = {
            int(m["piece"]): close
            for m in kept
            if m.get("close") and m.get("reviewed") and m["piece"] in unclear and m["piece"] not in (cfg.get("_full") or {})
        }  # a reviewer's smaller scale that lost its clear step goes back to the planned one before it is given up
        if full:
            unclear = {k: why for k, why in unclear.items() if k not in full}
        if unclear or full:  # plan the edit without these close-ups, so what is beside them gets its ordinary framing
            again = {**cfg, "_unclear": (cfg.get("_unclear") or {}) | unclear, "_full": (cfg.get("_full") or {}) | full}
            return plan(pieces, words, faces, fps, again, chapters=chapters, flags=flags, sentences=sentences,
                        cut_sids=cut_sids, salience=salience, prosody=prosody, _compiled=_compiled, screen_moves=screen_moves)  # fmt: skip
    if cfg.get("_jolts"):  # this plan had a step too big for a cut: see the end of this function
        known = cfg.get("vetoes") or []
        aka = [{"kind": was, "t": t, "hide": True} for was, now, t in renamed if vetoed(now, t) and not vetoed(was, t)]
        if aka:  # a reviewer turned down a move under the name the repair gave it
            return plan(pieces, words, faces, fps, {**cfg, "vetoes": [*known, *aka]}, chapters=chapters, flags=flags,
                        sentences=sentences, cut_sids=cut_sids, salience=salience, prosody=prosody, _compiled=_compiled, screen_moves=screen_moves)  # fmt: skip
    close_cuts = {f for m in moves if m.get("close") for f in (int(m["f0"]), int(m["f1"]))}
    opaque_cut = lambda f: hidden_cut(opaque, f)  # noqa: E731
    face_cuts = {int(pieces[k]["f0"]) for k in range(1, len(pieces)) if info[k]["kind"] == info[k - 1]["kind"] == "face"}
    requested = set((cfg.get("asked_dissolve") or {}).values()) - {None}
    kept_d = []
    for d in dissolves:
        if d["piece"] in requested:
            continue  # the approved join replaces automatic covers here, even when taken out in Review
        hid = opaque_cut(d["f"])
        if hid is not None:
            owner = (
                "a source card" if hid.startswith("card:") else "a face beat" if hid.startswith("layout:") else "a B-roll span"
            )
            out.considered.append(_skip(pieces[d["piece"]], "dissolve", f"under {owner} ({hid})"))
        elif vetoed("dissolve", d["src0"]):
            out.considered.append(_skip(pieces[d["piece"]], "dissolve", f"vetoed in review ({d['id']})"))
            vetoed_dissolve.add(d["piece"])
        elif d["f"] in clean:
            seen[d["piece"]] = "clean cut to avoid mixing displaced faces"
        else:
            kept_d.append(d)
    unread = {int(pieces[k]["f0"]) for k in twice if info[k]["blind"]}
    dissolves = kept_d + _asked_dissolves(out, pieces, cfg, clean, opaque, fps, close_cuts & face_cuts, unread)
    vetoed_dissolve.update(k for key, k in (cfg.get("asked_dissolve") or {}).items() if key in out.off)
    if min_step > 0:
        dissolves += _morph_cuts(out, pieces, info, tracks, dissolves, fps, vetoed, vetoed_dissolve, rev_of, ms, choices)
    dis_at = {d["f"] for d in dissolves}
    screen_cuts = {int(pieces[k]["f0"]) for k in range(1, len(pieces)) if info[k]["kind"] == info[k - 1]["kind"] == "screen"}
    skip = dis_at | screen_cuts | clean | {int(pieces[k]["f0"]) for k in vetoed_dissolve}
    soft = _soften(out, pieces, tracks, moves, skip, fps, frames, opaque, vetoed, rev_of, ms, steps=steps, choices=choices)
    soft_at = {d["f"]: d["frames"] for d in soft}
    dissolves += soft

    # the jump cuts: covered when the framing changes by MIN_STEP across the cut (qa's moves_jump_cuts), else the
    # reason it is left as it is. Most cuts have nothing salient to land on; that is by design, not a failure.
    starts = {int(m["f0"]) for m in moves if m["kind"] == "punch-in"}
    for k in range(1, len(pieces)):
        i, prev, f = info[k], info[k - 1], int(pieces[k]["f0"])
        step = steps[k]
        why = None
        screen_cut = i["kind"] == "screen" and prev["kind"] == "screen"
        hidden = hidden_cut(opaque, f)
        morphed = any(d["f"] == f and d.get("morph") for d in dissolves)
        if i["chapter"] and not screen_cut and not morphed and f not in close_cuts:
            why = "chapter start"
        elif k in vetoed_punch:
            why = "vetoed in review"
        elif k - 1 in vetoed_punch:
            why = "after a vetoed punch-in"
        elif k in vetoed_dissolve:
            why = "vetoed in review"
        elif hidden is not None and f not in starts:  # never seen; a kept punch-in covers its own
            owner = (
                "a source card"
                if hidden.startswith("card:")
                else "a face beat"
                if hidden.startswith("layout:")
                else "a B-roll span"
            )
            why = f"hidden under {owner} ({hidden})"
        elif f in dis_at:
            pass  # a dissolve covers it
        elif screen_cut and not cfg.get("cover_screen_cuts", True):
            why = "screen cut coverage disabled"
        elif screen_cut:
            why = seen.get(k, NO_COVER) if step < MIN_STEP - 1e-9 else None
        elif i["kind"] != "face" or prev["kind"] != "face":
            why = "no face"
        elif step < MIN_STEP - 1e-9:
            moved = _moved(info, k)
            why = seen.get(k) or (f"clean cut: {moved}; no room for a clearly closer picture" if moved else NO_COVER)
        cut = {"f": f, "out": _round(pieces[k]["out0"]), "exempt": why, **({"screen": True} if screen_cut else {})}
        if i["kind"] == "face" and prev["kind"] == "face":
            cut["jump_px"] = round(choices[k][0], 1)
            if _body(info, k) is not None:
                cut["pose"] = round(float(_body(info, k)), 4)  # the measured body move that picked the treatment
            if info[k]["hands"] is not None:
                cut["hands"] = round(info[k]["hands"], 4)
        if f in dis_at and why is None:
            cut["cover"] = "dissolve"
            cut["coverage"] = "crossfade" if screen_cut else "dissolve"
        elif why is None:
            cut["coverage"] = "framing-change"
        if f in soft_at and why is None:
            cut["soft"] = soft_at[f]  # the framing change is softened by a short dissolve
        card = next((str(c[2]) for c in cfg.get("cards") or [] if int(c[0]) < f < int(c[1])), None)
        if card and why is None and f not in clean:
            cut["card"] = card  # the presenter card shows the A-roll here, without the camera moves: camoverlay dissolves it
        out.cuts.append(cut)
        if why is not None and why != NO_COVER and k not in seen:
            _record_uncovered(out, pieces[k], why, lo_p)
    for m in moves:
        m.pop("_ord", None)
        crit = (
            ["what is said at the cut (salience)", "how it is said (pause, loudness, pitch)", "minimum gap and per-minute cap",
             "a clear step from the framing beside it" if m.get("close") else "differs from the previous punch-in", "within the headroom cap"]
            if m["kind"] == "punch-in"
            else ["the face jumps across the cut", "room for a static reframe (neighbouring framing)", "headroom cap", "B-roll opaque part"]
            if m["kind"] == "cut-cover"
            else ["longest still stretch (moves.idle_s)", "per-minute cap and minimum gap", "headroom cap",
                  "scale step at the cuts (at most 0.06)", "the face stays in the crop"]
            if m.get("flow")
            else ["a loudness peak on a tracked face" if m["kind"] == REACTION else "an on-screen event (motion box)", "the box fits the crop", "at least 720 source lines after the zoom",
                  "per-minute cap and minimum gap"]
            if m["kind"] in BOX_PUNCHES
            else ["what is said (salience)", "how it is said (pause, loudness, pitch)", "per-minute cap and minimum gap",
                  "headroom / legibility cap"]
        )  # fmt: skip
        cands_ = m.pop("cands", None) or [
            {"scale": 1.0, "score": round(1 - m["score"], 3)},
            {"scale": m["scale1"], "score": m["score"]},
        ]
        out.considered.append(
            {
                "subject": f"{m['kind']} at {m['out0']:.2f} s",
                "candidates": cands_,
                "criteria": crit,
                "scores": [x["score"] for x in cands_],
                "chosen": {"kind": m["kind"], "scale0": m["scale0"], "scale1": m["scale1"]},
                "reason": m["reason"],
                "rejected": [x for x in cands_ if abs(x["scale"] - m["scale1"]) > 1e-9],
                "confidence": round(min(1.0, 0.5 + m["score"] / 2), 3),
                "decision_id": m["id"],
            }
        )
    for d in dissolves:
        for key in ("_ord",):
            d.pop(key, None)
        out.considered.append(
            {
                "subject": f"dissolve at {d['out0']:.2f} s",
                "candidates": [{"scale": 1.0, "score": 0.0}, {"scale": 1.0, "score": round(d["score"], 3)}],
                "criteria": ["the scale step at the cut", "the frames beside the cut", "B-roll opaque part", "review vetoes"]
                if d.get("soften")
                else [
                    "how much of the screen changes at the cut",
                    "the picture stays still",
                    "B-roll opaque part",
                    "review vetoes",
                ]
                if d.get("screen")
                else [
                    "the face jumps across the cut",
                    "no room for a static reframe",
                    "B-roll opaque part",
                    "review vetoes",
                ],
                "scores": [0.0, round(d["score"], 3)],
                "chosen": {"kind": "dissolve", "frames": d["frames"]},
                "reason": d["reason"],
                "rejected": [{"kind": "instant cut"}] if d.get("soften") else [{"kind": "static reframe"}],
                "confidence": round(min(1.0, 0.5 + d["score"] / 2), 3),
                "decision_id": d["id"],
            }
        )
    for d in dissolves:  # what the last check holds the picture against, where one person could be seen twice
        if d["piece"] in twice and _body(info, d["piece"]) is not None:
            d["pose"] = round(float(_body(info, d["piece"])), 4)
            if info[d["piece"]]["hands"] is not None:
                d["hands"] = round(info[d["piece"]]["hands"], 4)
    out.moves = moves
    out.dissolves = dissolves
    _judge_pushes(out, pieces, cfg)
    _say_why_empty(out, info, moves, S, thr, flow)
    if close and not close_cuts and not vetoed_punch and any(i["kind"] == "face" for i in info):
        why = sorted({c["reason"].split(": ", 1)[-1] for c in out.considered if c["subject"].startswith("punch-in")})
        close_warn.append(
            "moves.close_up: no close-up was placed ("
            + ("; ".join(why[:3]) or f"no sentence reaches moves.min_salience {thr:g} right after a cut") + ")"
        )  # fmt: skip
    out.warnings += close_warn
    # The steps are planned with every move in place. A source card then takes a part of the camera's path away, and an
    # approved move may end further in than a hard punch: what is left can step too far at a cut (#1054). Only then the
    # edit is planned once more, with the closer side of those cuts let out; every other plan stays as it is.
    tried = set(cfg.get("_jolts") or ())
    jolts: set[int] = set()
    if any(step > MAX_CUT_STEP + 1e-9 for step in steps):
        jolts = set(gates(out.doc())[1]["moves"]["jarring_cuts"])
        views = [v for v in cfg.get("screen_views") or [] if v[2] not in {m["piece"] for m in moves}]
        jolts = {f for f in jolts if not any(a <= f <= b for a, b, _k in views)}
    if jolts - tried:
        return plan(pieces, words, faces, fps, {**cfg, "_jolts": sorted(jolts | tried)}, chapters=chapters, flags=flags,
                    sentences=sentences, cut_sids=cut_sids, salience=salience, prosody=prosody, _compiled=_compiled, screen_moves=screen_moves)  # fmt: skip
    # Screen views are added after the independent gate. A soft cut alone does not cover a screen join.
    if screen_moves:
        pushed = {m["piece"] for m in moves if m["piece"] in (cfg.get("asked_view") or {})}
        if any(m["piece"] not in pushed for m in screen_moves):
            dissolved = {int(d["f"]) for d in dissolves if not d.get("soften")}
            changed = set(screen_changes)
            for cut in out.cuts:
                if not cut.get("screen") or cut["f"] in dissolved:
                    continue
                if cut["f"] in changed:
                    cut["exempt"] = None
                    cut["coverage"] = "screen-reframe"
                else:
                    cut["exempt"] = cut["exempt"] or "the screen keeps the same view across this cut"
                    cut.pop("coverage", None)
    return out


NO_CLEAR_STEP = "the framing beside it leaves no clear step to a close-up"


def _close_scale(cfg: dict, cap: float, min_step: float) -> tuple[float, float, list[str]]:
    """``moves.close_up``: the scale of a close-up under the headroom cap (0.0 = none), the least step it may make at a
    cut (``moves.min_cut_step``; ``DELIBERATE_STEP`` when that is off or inside what qa allows any cut), and a
    warning when the wish cannot be met."""
    want = float(cfg.get("close_up") or 1.0)
    step = min_step if min_step > MAX_CUT_STEP else DELIBERATE_STEP
    if want <= 1.0 + 1e-9:
        return 0.0, step, []
    least, got = 1.0 + step, min(want, cap)
    if want < least - 1e-9:
        why = f"moves.close_up: {want:.2f}x is under the smallest clear step ({least:.2f}x, moves.min_cut_step): no close-ups"
        return 0.0, step, [why]
    if got < least - 1e-9:
        why = f"moves.close_up: no room for close-ups: the recording allows {max(got, 0.0):.2f}x and a clear step needs {least:.2f}x"
        return 0.0, step, [why]
    if got < want - 1e-9:
        return got, step, [f"moves.close_up: close-ups at {got:.2f}x instead of {want:.2f}x, the most the recording allows"]
    return got, step, []


def _review_close(moves, framings, vetoes, frames, cap, head, step, full) -> None:  # noqa: ANN001, PLR0913
    """A reviewer's framing on a close-up, in place: its centre as asked, its scale kept a clear step above the framing
    beside it (``full``: pieces where only the planned scale leaves one). One pulled out to the whole picture is a veto."""
    sc, _, _ = sample(segments(moves), max([frames, *(g.f1 for g in segments(moves))]) + 1)
    for m in [m for m in moves if m.get("close")]:
        fr = next((v for v in framings if v["kind"] == m["kind"] and abs(float(v["t"]) - m["src0"]) < VETO_TOL), None)
        if fr is None:
            continue
        asked = float(fr.get("scale", m["scale1"]))
        if asked < 1.0 + MIN_STEP:
            vetoes.append((m["kind"], float(m["src0"])))
            continue
        least = max(sc[max(0, m["f0"] - 1)], sc[m["f1"]] if m["f1"] < frames else 1.0) + step
        least = max(least, full.get(m["piece"], 0.0))
        reframe(m, {**fr, "scale": max(asked, least)}, cap, head)
        if asked < least - 1e-9:
            m["reason"] += f" at {m['scale1']:.2f}x, not {asked:.2f}x: a smaller step reads as an accident"


def _unclear(pieces: list[dict], moves: list[dict], frames: int, opaque: list, step: float) -> dict[int, str]:
    """The close-ups whose step in or out, on the final camera path, is under ``step`` (piece -> why)."""
    sc, _, _ = sample(segments(moves), max([frames, *(g.f1 for g in segments(moves))]))
    cuts = {int(p["f0"]) for p in pieces[1:]}
    return {
        int(m["piece"]): NO_CLEAR_STEP
        for m in moves
        if m.get("close")
        and any(f in cuts and hidden_cut(opaque, f) is None and abs(sc[f] - sc[f - 1]) < step - 1e-6 for f in (m["f0"], m["f1"]))
    }


def _say_why_empty(out: Plan, info: list[dict], moves: list[dict], S: Style, thr: float, flow: bool) -> None:
    """An empty plan always says why (#452): with face pieces, no camera move and no planning warning already
    explaining it, one warning sums up the refused candidates (their reasons are in ``considered``) or, when none was
    tried, what every piece lacked."""
    if out.style == "off" or out.warnings or any(m["kind"] not in COVER_KINDS for m in moves):
        return
    if not any(i["kind"] == "face" for i in info):
        return
    quiet = ("dissolve", *COVER_KINDS, "jump cut")
    refused = [c for c in out.considered if c.get("chosen") is None and not c["subject"].startswith(quiet)]
    if refused:
        why = sorted({str(c["reason"]).split(": ", 1)[-1] for c in refused})
        out.warnings.append(f"no camera moves: {len(refused)} candidate(s) refused ({'; '.join(why[:3])})")
    else:
        out.warnings.append(
            f"no camera moves: none was tried (no sentence reaches moves.min_salience {thr:g} where a move fits, no face "
            f"piece of {S.push_dur[0]:g} s for a push-in" + (")" if flow else ", and moves.flow is off)")
        )


def _box_scale_limit(style: Style, lines: float) -> float:
    """Round down at artifact precision so even the saved peak keeps 720 lines."""
    return min(style.region, math.floor(lines * 1e6 / MIN_CROP_LINES) / 1e6)


def _region_move(out: Plan, k: int, p: dict, i: dict, c: dict, fps: float, S: Style, head: float, cfg: dict) -> dict | None:
    """A region punch-in (#412) on the event box ``c["ev"]`` (``t0``/``t1`` Take time, ``box`` source-normalised): a
    quick eased zoom in (``REGION_EASE_S``) that lands as the event starts, a hold while it lasts (at least
    ``REGION_HOLD_S``) and the same zoom back out, all inside the piece (the cuts stay wide). The scale fits the box
    with ``REGION_MARGIN`` around it, up to ``S.region``, and keeps ``MIN_CROP_LINES`` source lines; the crop is clamped
    inside the picture. The path is sampled per frame (``path``). None, with the reason in ``considered``, when it does
    not fit."""
    ev = c["ev"]
    x, y, w, h = (float(v) for v in ev["box"])
    src = cfg.get("source_size") or [0, 0]
    lines = float(src[1]) if len(src) > 1 else 0.0
    fit = 1.0 / (REGION_MARGIN * max(w, h, 1e-6))
    res = lines / MIN_CROP_LINES if lines else 0.0
    s = min(_box_scale_limit(S, lines), fit)
    if s < REGION_MIN - 1e-9:
        why = (
            "the source size is unknown, so its resolution after the zoom is too" if not lines
            else f"a {s:.2f}x zoom does not read as a punch-in (the box needs {fit:.2f}x, the {int(lines)}-line source "
            f"allows {res:.2f}x)"
        )  # fmt: skip
        out.considered.append(_skip(p, c["kind"], why))
        return None
    f0p, f1p = int(p["f0"]), int(p["f1"])
    # The cosine ease has peak slope pi/2. Leave room for a reviewer to raise the scale to the preset maximum.
    steps = math.ceil((S.region - 1) * math.pi / (2 * REGION_MAX_RATE))
    e = max(EASE_FRAMES, steps + 1, round(REGION_EASE_S * fps))
    at = f0p + round((max(float(ev["t0"]), i["a"]) - i["a"]) * fps)  # the event's first frame
    end = f0p + round((min(float(ev["t1"]), i["b"]) - i["a"] + REGION_TAIL_S) * fps)
    a = max(f0p, at - e)
    hold_end = min(f1p - e, max(end, a + e + round(REGION_HOLD_S * fps)))
    if hold_end - a < e + round(REGION_HOLD_S * fps):
        out.considered.append(_skip(p, c["kind"], "the piece is too short to zoom in, hold and zoom back out inside it"))
        return None
    b = hold_end + e
    ctr = clamp_centre((x + w / 2, y + h / 2), s)
    path = []
    for f in range(a, b):
        u = ease("ease-in-out", (f - a) / (e - 1)) if f < a + e else 1.0 if f < hold_end else 1.0 - ease("ease-in-out", (f - hold_end) / (e - 1))  # fmt: skip
        path.append([f, _round(1.0 + (s - 1.0) * u), _round(ctr[0]), _round(ctr[1])])
    secs = (hold_end - a - e) / fps
    label = "reaction" if c["kind"] == REACTION else "region"
    why = (
        f"{label} punch-in {s:.2f}x on {ev.get('reason') or 'the on-screen event'} at {float(ev['t0']):.2f} s; holds {secs:.1f} s"
    )
    m = _move(c["kind"], k, p, a, b, 1.0, 1.0, ctr, ctr, "linear", why, c["score"], head)
    m["path"], m["upscale"] = path, _round(s / head)
    m["box"] = [_round(v) for v in (x, y, w, h)]
    return m


# ------------------------------------------------------------------------------------------------ flow


def _flow_centre(box: list[float] | None, s: float, off: float) -> tuple[float, float]:
    """The crop centre of a flow move at scale ``s``: the face framing (``_centre``) moved ``off`` sideways, kept so the
    whole face box stays inside the crop and the crop inside the picture."""
    cx, cy = _centre(box, s)
    h = 0.5 / max(1.0, s)
    # EDGE inside the bounds: rounded to moves.json's 6 decimals a centre still lies inside them, so the renderer's
    # clamp never bends a pull-out's path (whose bounds narrow) back the other way on its last frames
    lo, hi = h + EDGE, 1.0 - h - EDGE
    y = min(hi, max(lo, cy)) if lo <= hi else cy
    if box:
        lo, hi = max(lo, box[0] + box[2] - h), min(hi, box[0] + h)
    x = cx + off
    return (min(hi, max(lo, x)) if lo <= hi else cx), y


def _plan_flow(out, pieces, info, moves, chosen, fps, S, cap, head, taken, per_min, gap_s, vetoed, S_of, beside=1.0):  # noqa: ANN001, ANN202, PLR0913, C901, PLR0912, PLR0915
    """Flow (``moves.flow``): the face pieces no moment took get one continuous, slowly eased camera path, so the frame
    is never still for long. The path is cut into moves of about ``Style.idle_s`` (at least ``min_gap_s``, inside
    ``max_per_min`` with the moments' moves): a slow push-in (up to ``Style.push[1]``, at most ``push[1] - 1`` per
    ``push_dur[0]`` seconds), then a gentle sideways drift at that scale, then a slow pull-out, and again. One move runs
    on across cuts where the face does not visibly jump (a part per piece: ``ease-in``, ``linear``, ``ease-out``, so
    the speed carries across the cut; ``stroke`` = ``[part, parts]``). A move ends on a cut with a big face jump near
    its planned end and the next one starts ``FLOW_STEP`` tighter or wider there (the jump cut's cover); never two
    hard steps in a row, so other visible jumps inside the flow get the cut covers' dissolve. Where the flow meets a
    piece it does not plan, the scale steps at most ``HARD_MAX``; into a close-up it ends at most at ``beside`` and after
    one it starts wide. A move the budget or a review veto refuses leaves the
    previous one running longer (or the piece wide). Returns the moves (``flow`` true)."""
    smax = min(S.push[1], cap)
    if smax < 1.0 + FLOW_ROOM - 1e-9:
        out.warnings.append(f"no headroom for flow moves (scale cap {cap:.3f})")
        return []
    idle = float(out.cfg["_idle_s"])
    n = len(pieces)
    tight = {m["piece"] for m in moves if m.get("close")}
    fixed = segments(moves) if moves else []  # the moments' moves, then each planned flow region (entries look back)

    def fixed_at(f: int) -> float:
        return transform_at(fixed, f)[0] if fixed else 1.0

    def jump(k: int) -> tuple[bool, bool]:  # (visible, big) face jump at the cut into piece k
        if k < 1 or info[k - 1]["kind"] != "face" or info[k]["kind"] != "face":
            return False, False
        d = _face_jump(info[k - 1]["edge1"], info[k]["edge0"])
        forced = bool(info[k]["after"]) or (_body(info, k) or 0.0) >= POSE_JUMP  # a big pose jump counts too (#695)
        return d >= SEE_PX or forced, d >= STATIC_PX or forced

    def step_at(f: int) -> float:
        return abs(fixed_at(f) - fixed_at(f - 1)) if f > 0 else 0.0

    free = [
        info[k]["kind"] == "face" and k not in chosen and int(pieces[k]["f1"]) - int(pieces[k]["f0"]) >= EASE_FRAMES
        for k in range(n)
    ]
    regions: list[list[int]] = []
    for k in range(n):
        if not free[k]:
            continue
        if regions and regions[-1][-1] == k - 1 and not info[k]["chapter"]:
            regions[-1].append(k)
        else:
            regions.append([k])

    L = round(max(idle, gap_s, FLOW_MIN_S) * fps)
    Lmin = round(max(FLOW_MIN_S, gap_s) * fps)
    snap = round(SNAP_S * fps)
    out_moves: list[dict] = []
    drift_sign = 1.0
    for R in regions:
        k0, k1 = R[0], R[-1]
        A, B = int(pieces[k0]["f0"]), int(pieces[k1]["f1"])
        starts = [int(pieces[k]["f0"]) for k in R]
        e = fixed_at(A - 1) if k0 > 0 else 1.0
        vis, _big = jump(k0)
        prev_hard = k0 > 1 and step_at(int(pieces[k0 - 1]["f0"])) >= MIN_STEP - 1e-9
        s_in = min(e, smax)
        if k0 == 0 or info[k0]["chapter"] or k0 - 1 in tight:
            s_in = 1.0
        elif vis and not prev_hard:
            if e - 1.0 >= MIN_STEP - 1e-9:
                s_in = 1.0
            else:
                alt = [x for x in (e + FLOW_STEP, e - FLOW_STEP) if 1.0 - 1e-9 <= x <= smax + 1e-9]
                s_in = alt[0] if alt else s_in
        last_hard = A if k0 > 0 and abs(s_in - e) >= MIN_STEP - 1e-9 else None
        exit_ = None
        if k1 + 1 < n:  # meet the next piece within HARD_MAX; across a visible jump, change the framing by MIN_STEP
            nf = fixed_at(B)
            exit_ = (max(1.0, nf - HARD_MAX), nf + HARD_MAX, nf if jump(k1 + 1)[0] else None)
            if k1 + 1 in tight:
                exit_ = (1.0, max(1.0, beside), None)
        big_cuts = {int(pieces[k]["f0"]) for k in R[1:] if jump(k)[1]}

        strokes: list[dict] = []
        t, s, off, last_kind, pending = A, s_in, 0.0, None, False
        while t < B:
            b = t + L
            if B - b < Lmin:
                b = B
            near = [c for c in big_cuts if c - t >= Lmin and B - c >= Lmin and abs(c - b) <= snap]
            snapped = bool(near)
            if near:
                b = min(near, key=lambda c: (abs(c - b), c))
            s0, hard = s, False
            if pending and last_hard != max(c for c in [A, *starts] if c < t):
                alt = s - FLOW_STEP if s - FLOW_STEP >= 1.0 - 1e-9 else s + FLOW_STEP
                if alt <= smax + 1e-9:
                    s0, hard = alt, True
            amt = S.slow_rate * (b - t) / fps
            if s0 < 1.0 + (smax - 1.0) / 2 - 1e-9:
                kind, s1 = "push-in", min(smax, s0 + amt)
            else:
                kind, s1 = "pull-out", max(1.0, s0 - amt)
            off0 = off if not hard else 0.0
            off1 = 0.0
            if last_kind == "push-in" and not hard and kind == "pull-out":  # a drift first, where the face leaves room
                box = info[next(k for k in R if int(pieces[k]["f1"]) > t)]["box"]
                want = drift_sign * DRIFT * (1.0 - 1.0 / s0)
                if abs(_flow_centre(box, s0, want)[0] - _flow_centre(box, s0, off0)[0]) >= DRIFT_MIN:
                    kind, s1, off1 = "drift", s0, want
            if b == B and exit_:
                s1 = _meet(s1, exit_, smax)
            if abs(s1 - s0) > 1e-9:
                kind = "push-in" if s1 > s0 else "pull-out"
            st = {"a": t, "b": b, "s0": s0, "s1": s1, "kind": kind, "off0": off0, "off1": off1, "hard": hard, "prev": s}
            parts = _stroke_parts(st, pieces, R, fps, S.slow_rate, strokes[-1] if strokes else None)
            out_t = _out_at(pieces[parts[0]["k"]], t)  # the move's out0 exactly, as the budget and the record see it
            trial = sorted([*taken, out_t])
            why = None
            if any(vetoed(kind, q["src0"]) for q in parts):
                why = "vetoed in review"
            elif any(abs(out_t - u) < gap_s - 1e-9 for u in taken):
                why = f"closer than {gap_s:g} s to another move"
            elif not all(sum(a <= x < a + WINDOW_S for x in trial) <= per_min for a in trial):
                why = f"over moves.max_per_min ({per_min:g} per minute)"
            elif not all(smoothness(m)[0] for m in _stroke_moves(st, parts, pieces, info, fps, head, idle, S_of)):
                why = f"{b - t} frames is too short to move smoothly (moves_smooth)"  # #604: the gate would reject it
            if why:
                out.considered.append(_skip(pieces[parts[0]["k"]], kind, f"flow at {out_t:.2f} s: {why}"))
                if strokes:
                    strokes[-1]["b"] = b  # the move before runs on, slower
                else:
                    s, off = 1.0, 0.0  # nothing moves yet: the region starts wide
                    if why.startswith("closer"):  # start as soon as the gap allows, when a move still fits
                        f_ok = _frame_at(max(u + gap_s for u in taken if abs(out_t - u) < gap_s - 1e-9), pieces, R, fps)
                        if f_ok is not None and t < f_ok <= B - round(FLOW_MIN_S * fps):
                            t, pending = f_ok, False
                            continue
                t, pending = b, snapped
                continue
            taken[:] = trial
            if kind == "drift":
                drift_sign = -drift_sign
            if hard:
                last_hard = t
            strokes.append(st)
            s, off, last_kind, t, pending = st["s1"], off1, kind, b, snapped
        if strokes and strokes[-1]["b"] == B and exit_:  # a stretched last move still meets the next piece
            st = strokes[-1]
            st["s1"] = _meet(st["s1"], exit_, smax)
            if abs(st["s1"] - st["s0"]) > 1e-9:
                st["kind"] = "push-in" if st["s1"] > st["s0"] else "pull-out"
        planned = []
        for j, st in enumerate(strokes):
            # A veto or the budget may have stretched the stroke across more cuts.
            parts = _stroke_parts(st, pieces, R, fps, S.slow_rate, strokes[j - 1] if j else None)
            planned.extend(_stroke_moves(st, parts, pieces, info, fps, head, idle, S_of))
        out_moves += planned
        fixed += segments(planned)
    return out_moves


def _short(m: dict) -> str:
    """Why a move that would take a cut's step is left out (#538): the reason a held clean cut is recorded with."""
    n = int(m["f1"]) - int(m["f0"])
    return f"{n} frame{'s' * (n != 1)} is too short to change the framing smoothly (moves_smooth): a clean cut instead"


def _frame_at(t: float, pieces: list[dict], R: list[int], fps: float) -> int | None:
    """The first output frame at or after output time ``t`` inside the pieces ``R`` (None past their end)."""
    for k in R:
        p = pieces[k]
        if t < float(p["out1"]) - 1e-9:
            return int(p["f0"]) + max(0, math.ceil((t - float(p["out0"])) * fps - 1e-6))
    return None


def _meet(s1: float, exit_: tuple, smax: float) -> float:
    """The end scale of a flow that meets a piece it does not plan: within ``HARD_MAX`` of that piece's first scale and,
    across a visible jump (``exit_[2]``, that scale), at least ``MIN_STEP`` from it, the nearer side, when one fits."""
    lo, hi, nf = exit_
    x = min(max(s1, lo), hi, smax)
    if nf is not None and abs(x - nf) < MIN_STEP - 1e-9:
        bands = [(lo, nf - MIN_STEP), (nf + MIN_STEP, min(hi, smax))]
        fits = [min(max(x, a), b) for a, b in bands if a <= b + 1e-12 and a >= 1.0 - 1e-9]
        if fits:
            x = min(fits, key=lambda y: abs(y - s1))
    return max(1.0, x)


def _stroke_parts(st: dict, pieces: list[dict], R: list[int], fps: float, rate: float, prev: dict | None) -> list[dict]:
    """Split a stroke at cuts and after any hold. Limit its end scale in place to what the parts can reach.
    Eased ends normally get half weight so the speed carries across the cuts."""
    reverse = prev and not st["hard"] and (prev["s1"] - prev["s0"]) * (st["s1"] - st["s0"]) < 0
    start = st["a"] + (round(TURN_HOLD_S * fps) if reverse else 0)
    holds, parts = [], []
    for k in R:
        f0, f1 = int(pieces[k]["f0"]), int(pieces[k]["f1"])
        a, b = max(st["a"], f0), min(st["b"], f1)
        if a < min(start, b):
            holds.append(
                {
                    "k": k,
                    "f0": a,
                    "f1": min(start, b),
                    "src0": float(pieces[k]["src0"]) + (a - f0) / fps,
                    "ease": "hold",
                    "p0": 0.0,
                    "p1": 0.0,
                }
            )
            a = start
        if b > a:
            parts.append({"k": k, "f0": a, "f1": b, "src0": float(pieces[k]["src0"]) + (a - f0) / fps})
    m = len(parts)
    for j, q in enumerate(parts):
        d = q["f1"] - q["f0"]
        p = pieces[q["k"]]
        seconds = _out_at(p, q["f1"]) - _out_at(p, q["f0"])
        # Round down to the scale precision of moves.json.
        q["room"] = max(0, math.floor(rate * seconds * 1e6 + 1e-8)) / 1e6
        long = d >= EASE_FRAMES
        if m == 1:
            q["ease"], q["w"] = ("ease-in-out" if long else "linear"), 1.0
        elif j == 0:
            q["ease"], q["w"] = ("ease-in", d / 2) if long else ("linear", d)
        elif j == m - 1:
            q["ease"], q["w"] = ("ease-out", d / 2) if long else ("linear", d)
        else:
            q["ease"], q["w"] = "linear", d
    # Half-weight eased ends can force a short middle piece over the limit. In that case
    # share the distance by available output time, shortening the zoom if even that won't fit.
    tot = sum(q["w"] for q in parts)
    delta = st["s1"] - st["s0"]
    if any(abs(delta) * q["w"] > q["room"] * tot + 1e-12 for q in parts):
        tot = sum(q["room"] for q in parts)
        for q in parts:
            q["w"] = q["room"]
        st["s1"] = st["s0"] + math.copysign(min(abs(delta), tot), delta)
    tot = tot or 1.0
    acc = 0.0
    for q in parts:
        q["p0"] = acc / tot
        acc += q["w"]
        q["p1"] = acc / tot
    return holds + parts


def _stroke_moves(st, parts, pieces, info, fps, head, idle, S_of) -> list[dict]:  # noqa: ANN001
    s0, s1, o0, o1 = st["s0"], st["s1"], st["off0"], st["off1"]
    secs = (st["b"] - st["a"]) / fps
    p = pieces[parts[0]["k"]]
    src = float(p["src0"]) + (st["a"] - int(p["f0"])) / fps
    said = next((x for x in sorted(S_of.values(), key=lambda x: float(x["t0"])) if float(x["t1"]) > src), None)
    if st["kind"] == "push-in":
        what = f"slow push-in {s0:.2f}x to {s1:.2f}x over {secs:.1f} s"
    elif st["kind"] == "pull-out":
        what = f"slow pull-out {s0:.2f}x to {s1:.2f}x over {secs:.1f} s"
    else:
        what = f"gentle drift at {s0:.2f}x over {secs:.1f} s"
    why = f"{what} (flow: the frame is never still for more than {idle:g} s)"
    if said and str(said.get("text") or "").strip():
        why += f" during '{_quote(str(said['text']))}'"
    if st["hard"]:
        side = "tighter" if s0 > st["prev"] else "wider"
        why += f"; starts {FLOW_STEP * 100:.0f}% {side} at the cut to cover the face jump"
    out = []
    for j, q in enumerate(parts):
        a, b = s0 + (s1 - s0) * q["p0"], s0 + (s1 - s0) * q["p1"]
        fa, fb = o0 + (o1 - o0) * q["p0"], o0 + (o1 - o0) * q["p1"]
        box = info[q["k"]]["box"]
        c0, c1 = _flow_centre(box, a, fa), _flow_centre(box, b, fb)
        reason = why + (f"; part {j + 1}/{len(parts)} of one move across the cuts" if len(parts) > 1 else "")
        m = _move(st["kind"], q["k"], pieces[q["k"]], q["f0"], q["f1"], a, b, c0, c1, q["ease"], reason, FLOW_SCORE, head)
        m["flow"], m["stroke"] = True, [j, len(parts)]
        out.append(m)
    return out


def _soft_side(step: float, room: int) -> int:
    if step < SOFT_FROM - 1e-9:
        return 0
    return SOFT_FRAMES // 2 if room >= 3 * (SOFT_FRAMES // 2) else 1 if room >= 3 else 0


def _soften(out, pieces, tracks, moves, skip, fps, frames, opaque, vetoed, rev_of, ms, *, steps=None, choices=None) -> list[dict]:  # noqa: ANN001, PLR0913
    """Soft cuts: a cut whose framing steps ``SOFT_FROM`` or more (a hard punch in or back out, a static cut cover)
    gets a short dissolve (``SOFT_FRAMES``, 2 beside a short piece) so the scale change mixes over a few frames instead
    of landing on one. The framing change still covers the jump cut; the dissolve only softens it, so a review veto
    removes the dissolve and leaves the cut covered. Cuts in ``skip`` (a dissolve already, screen cuts) or hidden under
    B-roll get none (a face cut ``clean`` kept hard is in ``skip``). Only where the subject's pose matches across the
    cut (#426): a dissolve mixes the frames either side, so where the face box differs by more than ``MATCH_PX``
    (measured within ``SOFT_EDGE_S`` of the join, the way ``_morph_cuts`` gates on a match) the scale change lands as a
    clean hard cut and the reason goes in ``considered``. A kept dissolve records ``pose_px`` (qa's ``moves_soft_pose``
    re-checks it)."""
    if not moves:
        return []
    if steps is None:
        steps = _cut_steps(pieces, moves, frames)
    have = set(skip)
    soft: list[dict] = []
    for k in range(1, len(pieces)):
        f = int(pieces[k]["f0"])
        if f in have or hidden_cut(opaque, f) is not None:
            continue
        step = steps[k]
        if choices is None:
            room = min(f - int(pieces[k - 1]["f0"]), int(pieces[k]["f1"]) - f)
            side = _soft_side(step, room)
        else:
            side = choices[k][2]
        if not side:
            continue
        gap = _join_gap(pieces, tracks, k)
        if gap is None or gap > MATCH_PX:
            why = (
                "the pose across the cut is unmeasured (no face on a side, or a piece of another rush)" if gap is None
                else f"the pose differs across the cut (the face box moves {gap:.0f} px at 1080p, over the "
                f"{MATCH_PX:.0f} px a dissolve can hide)"
            )  # fmt: skip
            out.considered.append(
                _skip(pieces[k], "dissolve", f"clean cut: {why}, so the {step * 100:.0f}% scale change lands as a hard cut")
            )
            continue
        o = float(pieces[k]["out0"])
        d = {"kind": "dissolve", "piece": k, "f": f, "f0": f - side, "f1": f + side, "frames": 2 * side,
             "out0": _round(o - side / fps), "out1": _round(o + side / fps), "score": 1.0, "soften": True,
             "reason": f"{2 * side}-frame soft cut: the framing steps {step * 100:.0f}% at the cut (a hard punch), mixed "
             "over a few frames instead of one"}  # fmt: skip
        d["pose_px"] = round(gap, 1)
        d["reason"] += f"; the pose matches across the cut (face box within {gap:.0f} px)"
        _anchor(d, pieces[k], fps, rev_of, ms)
        soft.append(d)
    from ..review_pack import assign_ids  # noqa: PLC0415

    assign_ids(soft, lambda m: "cover")
    kept = []
    for d in soft:
        d.pop("_ord", None)
        if vetoed("dissolve", d["src0"]):
            out.considered.append(_skip(pieces[d["piece"]], "dissolve", f"vetoed in review ({d['id']})"))
        else:
            kept.append(d)
    return kept


# ------------------------------------------------------------------------------------------------ cut covers


def pose_distance(a, b) -> float | None:  # noqa: ANN001 - two (h, w) gray uint8 frames
    """How far the speaker's pose moves across a join (#695): the share of the picture whose luma changes by more than
    ``POSE_STEP`` between the last frame before the cut ``a`` and the first after it ``b`` (small gray frames of a
    fixed camera, so what moves is the speaker: hands, arms, head). None when the two cannot be compared."""
    import numpy as np  # noqa: PLC0415

    x, y = np.asarray(a, dtype=np.int16), np.asarray(b, dtype=np.int16)
    if x.shape != y.shape or x.ndim != 2 or not x.size:
        return None
    return round(float((np.abs(x - y) > POSE_STEP).mean()), 4)


def hand_distance(before: list, after: list, faces: list | None = None) -> float | None:
    """How much the busiest hand-sized square of the picture differs across a join (#1000), at worst over every frame a
    dissolve there can mix. ``before``, ``after``: small RGB frames of a fixed camera, the last ones before the cut and
    the first ones after it. ``pose_distance`` is a share of the whole picture, which a hand in a wide shot hardly
    moves, and it sees no hand as bright as the shirt behind it. A change of light over the whole picture is no movement,
    and neither are lips that move: a change that lies in the mouth is left out (``faces``: boxes in shares of the picture),
    one that reaches out of it is a hand in front of it. None when no two frames can be compared."""
    import numpy as np  # noqa: PLC0415
    import scipy.ndimage as ndi  # noqa: PLC0415

    worst = None
    for a in before:
        for b in after:
            x, y = np.asarray(a, dtype=np.int16), np.asarray(b, dtype=np.int16)
            if x.shape != y.shape or x.ndim != 3 or not x.size:
                continue
            d = x - y
            d = d - np.median(d.reshape(-1, d.shape[2]), axis=0)
            moved = (np.abs(d) > HAND_STEP).any(axis=2)
            h, w = moved.shape
            if faces and moved.any():
                patch, count = ndi.label(moved, np.ones((3, 3)))  # lips change inside the mouth, a hand reaches out of it
                size = np.bincount(patch.ravel(), minlength=count + 1)
                for u, v, r, s in faces:
                    rows = slice(max(0, int((v + MOUTH[1] * s) * h)), max(0, math.ceil((v + MOUTH[3] * s) * h)))
                    cols = slice(max(0, int((u + MOUTH[0] * r) * w)), max(0, math.ceil((u + MOUTH[2] * r) * w)))
                    inside = np.bincount(patch[rows, cols].ravel(), minlength=count + 1)
                    lips = inside >= (1 - MOUTH_SPILL) * np.maximum(size, 1)
                    lips[0] = False
                    moved &= ~lips[patch]
            side = max(3, x.shape[1] // HAND_AREA)
            part = (min(side, moved.shape[0]), min(side, moved.shape[1]))
            share = float(ndi.uniform_filter(moved.astype(np.float64), part, mode="constant").max())
            worst = share if worst is None else max(worst, share)
    return None if worst is None else round(worst, 4)


def screen_distance(a, b) -> float | None:  # noqa: ANN001 - two (h, w) gray uint8 frames
    """How much a screen changes across a join: ``pose_distance`` of the whole, or of its busiest part (a quarter as wide
    and high) when that part alone changes too much to dissolve. A presenter's picture in the corner is a small share of
    the screen, and a dissolve would still ghost the face."""
    import numpy as np  # noqa: PLC0415
    import scipy.ndimage as ndi  # noqa: PLC0415

    whole = pose_distance(a, b)
    if whole is None:
        return None
    moved = np.abs(np.asarray(a, dtype=np.int16) - np.asarray(b, dtype=np.int16)) > POSE_STEP
    part = tuple(max(1, n // 4) for n in moved.shape)
    busiest = round(float(ndi.uniform_filter(moved.astype(np.float64), part, mode="constant").max()), 4)
    return busiest if busiest > POSE_MATCH else whole


def _body(info: list[dict], k: int) -> float | None:
    """The measured pose distance at the cut into piece ``k`` (``pose_distance``), None when unmeasured."""
    v = info[k].get("body")
    return None if v is None else float(v)


def person_on_both_sides(pieces: list[dict], faces: list[dict] | None, k: int, screens: Collection[int] = ()) -> bool:
    """Whether the cut into piece ``k`` lies between two views of the speaker, in the main rush: both pieces show a face, or
    both do right at the cut. Only there can a dissolve show one person twice, so only there are the hands and the body
    judged, by the planner and by qa alike. Between a speaker and a landscape or a screen everything changes, and that is
    what such a dissolve is for. A piece that mostly shows a face counts also where none is found beside the cut: the
    detector loses a face that turns away, and one person seen twice is worse than a cut."""
    pair = pieces[k - 1 : k + 1]
    if not faces or {k - 1, k} & set(screens) or any(str(p.get("rush", "main")) != "main" for p in pair):
        return False
    spans = [(float(p["src0"]), float(p["src1"])) for p in pair]
    if all(_face(faces, a, b)[0] for a, b in spans):
        return True
    return all(_near_box(faces, a, b, at) for (a, b), at in zip(spans, (spans[0][1], spans[1][0])))


def _moved(info: list[dict], k: int) -> str | None:
    """Why no dissolve may mix the two sides of the cut into piece ``k``: the body or a hand is in another place, or nobody
    could look. None when the whole person is where it was (or the caller measured no pose at all)."""
    body, hands = _body(info, k), info[k].get("hands")
    if body is not None and body > POSE_MATCH:
        return f"the body moves at the cut ({body:.0%} of the picture changes), so a dissolve would ghost two poses"
    if hands is not None and hands >= HAND_MATCH:
        return "a hand or an arm is in another place after the cut, so a dissolve would show it twice"
    if info[k].get("blind"):
        return "the frames beside the cut could not be compared, so nobody knows whether the hands moved"
    return None


def _box_gap(a: list[float], b: list[float]) -> float:
    """The largest displacement of any of the four edges of two face boxes, in pixels at 1080p."""
    x, y, w, h = a
    u, v, r, s = b
    return max(abs(x - u) * 1920, abs(y - v) * 1080, abs(x + w - u - r) * 1920, abs(y + h - v - s) * 1080)


def _boxes_match(a: list[float], b: list[float]) -> bool:
    """All four edges must nearly coincide, including changes of height or width."""
    return _box_gap(a, b) <= MATCH_PX


def _near_box(track: list[dict], t0: float, t1: float, at: float) -> list[float] | None:
    """The median face box of the samples of ``track`` inside ``[t0, t1)`` and within ``SOFT_EDGE_S`` of the join at
    ``at`` (a strict window: ``_face`` falls back to the nearest sample anywhere, and a sample further from the cut is
    no measurement of the frames a dissolve mixes, #440); ``None`` without a sample there, or without a face in most."""
    close = [s for s in track if t0 <= float(s["t"]) < t1 and abs(float(s["t"]) - at) <= SOFT_EDGE_S + 1e-9]
    return _face(close, t0, t1)[0] if close else None


def _join_gap(pieces, tracks: dict[str, list[dict]], k: int) -> float | None:  # noqa: ANN001
    """The one place that decides whether the join at cut ``k`` is measurable, and how far the subject's face box
    differs across it (px at 1080p, the largest move of any of the four edges), within ``SOFT_EDGE_S`` of the join where
    a dissolve mixes the frames. ``tracks`` maps a rush id to that rush's own face track. Each side is looked up in the
    track of ITS OWN rush; a side whose rush has no track, or has no face at that moment, makes the join unmeasured
    (``None``). Every dissolve needs this measure: unmeasured means no dissolve (a clean cut), never 0 px."""
    p0, p1 = pieces[k - 1], pieces[k]
    left_t, right_t = tracks.get(str(p0.get("rush", "main"))), tracks.get(str(p1.get("rush", "main")))
    if not left_t or not right_t:
        return None
    a0, b0 = float(p0["src1"]), float(p1["src0"])
    left = _near_box(left_t, max(float(p0["src0"]), a0 - JOIN_REACH_S), a0, a0)
    right = _near_box(right_t, b0, min(float(p1["src1"]), b0 + JOIN_REACH_S), b0)
    return None if left is None or right is None else _box_gap(left, right)


def _face_jump(a: list[float] | None, b: list[float] | None) -> float:
    """How far the face moves across a cut, in pixels at 1080p (the largest of the eye-line position, the horizontal
    centre and the width change); 0 without a face on both sides."""
    if not a or not b:
        return 0.0
    (ax, ay), (bx, by) = _target(a), _target(b)
    return max(abs(ax - bx) * 1920, abs(ay - by) * 1080, abs(a[2] - b[2]) * 1920)


def _anchor(d: dict, p: dict, fps: float, rev_of, ms) -> None:  # noqa: ANN001
    """The R2 anchor of a dissolve: its kind and the Take time of the cut frame."""
    src = float(p["src0"])
    d["rush"] = str(p.get("rush", "main"))
    d["src0"] = _round(src)
    d["key"] = [d["kind"], d["rush"], ms(src)] + ([d["ask"]] if "ask" in d else [])
    d["rev"] = rev_of([d["kind"], d["frames"], d["f"]])
    d["_ord"] = [d["f0"]]


def _move_anchor(d: dict, p: dict, fps: float, ms) -> None:  # noqa: ANN001
    """Anchor a move or source-card fragment on the Take time of its first output frame."""
    src = float(p["src0"]) + (int(d["f0"]) - int(p["f0"])) / fps
    d["rush"] = str(p.get("rush", "main"))
    d["src0"] = _round(src)
    d["key"] = [d["kind"], d["rush"], ms(src)] + ([d["ask"]] if "ask" in d else [])


def _slow_rate(m: dict) -> float:
    """Mean scale change per output second, excluding deliberate fast moves and review edits."""
    if m.get("kind") not in ("push-in", "pull-out") or m.get("reviewed"):
        return 0.0
    path = m.get("path")
    delta = path[-1][1] - path[0][1] if path else m["scale1"] - m["scale0"]
    return abs(delta) * fps_of(m) / max(1, m["f1"] - m["f0"])


def _cut_steps(pieces: list[dict], moves: list[dict], frames: int) -> list[float]:
    curves = segments(moves)
    sc = sample(curves, max([frames, *(g.f1 for g in curves)]))[0]
    return [abs(sc[f] - sc[f - 1]) if 0 < (f := int(p["f0"])) < len(sc) else 0.0 for p in pieces]


@dataclass
class Framing:
    """One take after editorial proposals, opaque spans and review vetoes, before the independent gates."""

    pieces: list[dict]
    info: list[dict]
    moves: list[dict]
    fps: float
    frames: int
    opaque: list
    head: float
    minimum: float
    rate: float
    clear: float
    twice: set[int]
    framings: list
    cfg: dict
    screens: list[dict] = field(default_factory=list)

    def supported(self) -> bool:
        return (
            len(self.pieces) <= 10000
            and self.frames <= 20000000
            and len(self.moves) <= 100000
            and len(self.screens) <= 100000
            and (
                len(self.moves)
                + len(self.screens)
                + len(self.pieces)
                + len(self.opaque)
                + sum(len(m.get("path") or ()) for m in self.moves)
            )
            * len(self.pieces)
            <= 100000000
            and all(p["f1"] > p["f0"] and float(p["out1"]) - float(p["out0"]) > 1e-9 for p in self.pieces)
        )

    def repairs(self, moves: list[dict]) -> tuple[set[int], dict]:
        active = {m["piece"] for m in moves}
        views = [v for v in self.cfg.get("screen_views") or [] if v[2] not in active]
        skip = {int(p["f0"]) for p in self.pieces if any(a <= int(p["f0"]) <= b for a, b, _ in views)}
        view = self.cfg.get("asked_view") or {}
        into = {k: float(view[k][0]) if k in view else 1.0 for k in (self.cfg.get("asked_push") or {}).values()}
        return skip, into

    def shown(self, moves: list[dict]) -> list[dict]:
        if not self.screens:
            return moves
        pushed = {m["piece"] for m in moves if m["piece"] in (self.cfg.get("asked_view") or {})}
        shown = moves + [m for m in self.screens if m["piece"] not in pushed]
        return sorted(shown, key=lambda m: (int(m["f0"]), int(m["f1"]), str(m["kind"])))

    def solve(self) -> tuple:
        from ..review_pack import ms, rev_of

        out = Plan("", {}, self.fps, self.frames)
        moves = [dict(m) for m in self.moves]
        if self.minimum > 0:
            moves = _no_small_steps(
                out,
                self.pieces,
                self.info,
                moves,
                self.fps,
                self.frames,
                self.opaque,
                self.head,
                rev_of,
                ms,
                self.minimum,
                self.rate,
            )
        unclear = _unclear(self.pieces, moves, self.frames, self.opaque, self.clear) if any(m.get("close") for m in moves) else {}
        renamed = []
        if self.cfg.get("_jolts"):
            skip, into = self.repairs(moves)
            moves, renamed = _calm(
                self.pieces,
                self.info,
                moves,
                self.frames,
                self.opaque,
                set(self.cfg["_jolts"]),
                skip,
                self.framings,
                into,
                self.clear,
                self.head,
                self.rate,
                self.fps,
                rev_of,
                ms,
            )
        curves = segments(moves)
        sc, cx, cy = sample(curves, max([self.frames, *(g.f1 for g in curves)]))
        close_cuts = {f for m in moves if m.get("close") for f in (m["f0"], m["f1"])}
        clean, screen = [], []
        choices = [(0.0, 0, 0)]
        screen_steps = _cut_steps(self.pieces, self.shown(moves), self.frames) if self.screens else []
        steps = [0.0]
        for k in range(1, len(self.pieces)):
            f = int(self.pieces[k]["f0"])
            steps.append(abs(sc[f] - sc[f - 1]) if 0 < f < len(sc) else 0.0)
            prev, cur = self.info[k - 1], self.info[k]
            face = prev["kind"] == cur["kind"] == "face"
            hidden = hidden_cut(self.opaque, f) is not None
            room = min(f - int(self.pieces[k - 1]["f0"]), int(self.pieces[k]["f1"]) - f)
            delta = _face_jump(prev["edge1"], cur["edge0"]) if face else 0.0
            morph = 0
            if face and not hidden and steps[k] < self.minimum - 1e-9 and (delta >= SEE_PX or cur.get("after")):
                morph = min(MORPH_FRAMES // 2, room // 3) if room >= 6 else -1
            choices.append((delta, morph, 0 if hidden else _soft_side(steps[k], room)))
            if screen_steps and prev["kind"] == cur["kind"] == "screen" and screen_steps[k] >= MIN_STEP - 1e-9:
                screen.append(f)
            if (face and f in close_cuts) or (k in self.twice and _moved(self.info, k)):
                clean.append(f)
            elif k in self.twice and face:
                a, b = prev["edge1"], cur["edge0"]
                left = zoom_box(a, sc[f - 1], cx[f - 1], cy[f - 1])
                right = zoom_box(b, sc[f], cx[f], cy[f])
                if not (_boxes_match(a, b) and _boxes_match(left, right)):
                    clean.append(f)
        return moves, out.considered, unclear, renamed, steps, clean, choices, screen


def _no_small_steps(out, pieces, info, moves, fps, frames, opaque, head, rev_of, ms, min_step, rate) -> list[dict]:  # noqa: ANN001, PLR0913
    """No framing step too small to read as deliberate (#195): an instant scale change at a face cut under
    ``min_step`` (``moves.min_cut_step``; the 4-6% hard punches, a push-in's reset to wide) reads as an accident, not a new shot. Such a
    step becomes no step: a held punch-in or static cut cover that makes it is left out; a move that starts on the cut
    starts from the scale and centre the frame before it ends on and eases to its own end (a slow push-in or
    pull-out); a still piece after it gets a slow pull-out back to its framing over at least ``MIN_GLIDE_S`` or
    holds the previous framing until the next move. Jump cuts this leaves bare get a morph cut (``_morph_cuts``). Screen cuts keep
    their plan; under B-roll or a card only a held punch is left out (it would still step where the speaker returns)."""
    from ..review_pack import assign_ids  # noqa: PLC0415

    def set_rev(m: dict) -> None:  # before assign_ids, which breaks a full tie on rev
        m["rev"] = rev_of([m["scale0"], m["scale1"], m["ease"], m["f1"] - m["f0"], m["centre"], m.get("path")])

    moves = list(moves)
    for k in range(1, len(pieces)):
        if info[k]["kind"] != "face" or info[k - 1]["kind"] != "face":
            continue
        f = int(pieces[k]["f0"])
        hidden = hidden_cut(opaque, f) is not None  # a punch held past the B-roll still steps where the speaker returns
        for _ in range(3):  # leaving a hold out can expose the step of what lies under it
            # Only these three frames matter to the cut. Later edits may change them on the next pass.
            curves = segments(moves)
            left, x, y = transform_at(curves, f - 1)
            right, rx, ry = transform_at(curves, f)
            step = abs(right - left)
            if step < 1e-4 or step >= min_step - 1e-9:
                break
            at = [m for m in moves if int(m["f0"]) == f]
            held = [m for m in at if m["kind"] in ("punch-in", "cut-cover") and m.get("ease") == "hold" and not m.get("path")]
            why = f"a {step * 100:.0f}% step at the cut reads as an accident, not a new shot"
            if hidden and not held:
                break
            if held:
                for m in held:
                    moves.remove(m)
                    out.considered.append(_skip(pieces[k], m["kind"], why))
                continue
            p = pieces[k]
            gap = None
            move = at[0] if at else None
            if not move:
                stop = int(p["f1"])
                nxt = min((m for m in moves if f < m["f0"] < stop), key=lambda m: m["f0"], default=None)
                start = nxt["f0"] if nxt else stop
                grid = fps_of(p)
                rest = round(TURN_HOLD_S * grid)
                end = start - rest if nxt else start
                length = math.ceil(max(MIN_GLIDE_S, step / rate) * grid - 1e-9)
                centre = (x, y)
                kind = "pull-out" if left > right else "push-in"
                if f + length <= end:
                    gap = _move(kind, k, p, f, f + length, left, right, centre, (rx, ry),
                                "ease-out", f"slow {kind} back to the piece's framing ({why})", FLOW_SCORE, head)  # fmt: skip
                if not gap or not smoothness(gap)[0] or _slow_rate(gap) > rate + 1e-9:
                    # A rushed glide would recreate the step. Carry the framing into the next move.
                    move = nxt
                    incoming = left - transform_at(curves, f - 2)[0] if f > 1 else 0.0
                    if move and incoming * (move["scale1"] - left) < 0:
                        start = max(start, f + rest)
                        if start >= move["f1"]:
                            break
                    gap = _move(move["kind"] if move else kind, k, p, f, start, left, left, centre, centre,
                                "hold", f"hold the framing before the cut ({why})", FLOW_SCORE, head)  # fmt: skip
            if move:
                m = move.copy()
                if m.get("reviewed") or m.get("path") or m["ease"] == "hold":
                    break
                if gap:
                    # Keep the original review anchor when the rest delays the zoom.
                    m["f0"], m["out0"] = gap["f1"], gap["out1"]
                m["scale0"], m["centre"] = _round(left), [[_round(x), _round(y)], m["centre"][1]]
                if abs(m["scale1"] - m["scale0"]) > 1e-9:
                    m["kind"] = "push-in" if m["scale1"] > m["scale0"] else "pull-out"
                m["upscale"] = _round(max(m["scale0"], m["scale1"]) / head)
                m["reason"] += f"; starts at the framing before the cut ({why})"
                if not smoothness(m)[0]:  # too short to take the step smoothly (#538): it keeps its plan, the cut stays
                    out.considered.append(_skip(p, move["kind"], f"{why}, but {_short(m)}"))
                    break
                turns = any(
                    n["piece"] == k and n["f0"] == m["f1"] and (n["scale1"] - n["scale0"]) * (m["scale1"] - m["scale0"]) < 0
                    for n in moves
                )
                if _slow_rate(m) > rate + 1e-9 or turns:
                    out.considered.append(_skip(p, move["kind"], f"{why}, but no room for a slow zoom: a clean cut instead"))
                    break
                set_rev(m)
                move.update(m)
            if gap:
                _move_anchor(gap, p, fps, ms)
                gap["_ord"] = [gap["f0"]]
                set_rev(gap)
                assign_ids([gap], lambda _m: "move")
                gap.pop("_ord", None)
                moves.append(gap)
    moves.sort(key=lambda m: m["f0"])
    return moves


def _calm(
    pieces, info, moves, frames, opaque, jolts, unmeasured, framings, into, clear, head, rate, fps, rev_of, ms
) -> tuple[list[dict], list[tuple[str, str, float]]]:  # noqa: ANN001, PLR0913
    """Every cut that steps the scale more than ``MAX_CUT_STEP`` steps at most ``HARD_MAX`` (#1054): the move on its closer
    side ends (or starts) less far in, and what runs into that move in the same shot follows it. Scales only go down, so
    this ends. A close-up, a hard punch and a scale a reviewer chose stay; beside a planned closer view the other side goes
    down to a ``clear`` step instead. ``jolts``: the cuts the check named; ``unmeasured``: cuts it leaves out. ``into``: the
    shots an approved move plays in, with the widest view it may start from. Returns the moves and what got another kind:
    ``(kind before, kind now, take time)``."""
    from ..review_pack import assign_ids  # noqa: PLC0415

    before, moves = moves, [dict(m) for m in moves]

    def held(m: dict) -> bool:
        by_hand = m.get("reviewed") and "scale" in move_edit(framings, m.get("ask"), m["kind"], m["src0"])
        return bool(by_hand or m.get("close") or m.get("closer") or m["kind"] not in FLOW_KINDS)

    def at(f: int) -> dict | None:
        return next((m for m in reversed(moves) if m["f0"] <= f < m["f1"]), None)

    def ends(m: dict) -> list[tuple[float, list[float]]]:
        if m.get("path"):
            return [(q[1], list(q[2:])) for q in (m["path"][0], m["path"][-1])]
        return [(m["scale0"], m["centre"][0]), (m["scale1"], m["centre"][1])]

    def let_out(f: int, step: int, most: float, across: bool) -> bool:
        """The picture at frame ``f`` at most ``most`` close, and what runs into it: backwards from a cut (``step`` -1) or
        on from it (1), to where the camera is as it was, at the latest to the end of the shot. ``across``: also what is
        left of the same move on the other side of a source card."""
        p = next(q for q in pieces if q["f0"] <= f < q["f1"])
        near, far = (1, 0) if step < 0 else (0, 1)
        while int(p["f0"]) <= f < int(p["f1"]):
            m = at(f)
            card = next((c for c in opaque if c[2].startswith("card:") and c[0] <= f < c[1]), None)
            if m is None and card and across:
                f = card[0] - 1 if step < 0 else card[1]
                continue
            old = ends(m) if m else []
            if m is None or old[near][0] <= most + 1e-9:
                return True
            if held(m) or f != (m["f1"] - 1 if step < 0 else m["f0"]):
                return False
            room = math.floor(rate * (m["f1"] - m["f0"]) / fps_of(m) * 1e6) / 1e6
            goes = old[1][0] - old[0][0]
            push = m["piece"] in into and goes > 1e-6  # an approved move in still moves in, if need be from further out
            tries = [old[far][0], min(old[far][0], most + room), min(old[far][0], most)]
            tries += [max(into[m["piece"]], most - goes)] if push and step < 0 else []
            for reach in tries:
                scales = [_round(reach), _round(most)] if step < 0 else [_round(most), _round(reach)]
                got = _between(m, scales, [c for _s, c in old], head)
                if push and scales[1] - scales[0] < min(0.01, goes) - 2e-6:
                    continue
                if smoothness(got)[0] and _slow_rate(got) <= rate + 1e-9:
                    break
            else:
                return False
            m.pop("path", None)
            m.update(got)
            if reach == old[far][0]:
                return True
            most, f = scales[far], (m["f0"] - 1 if step < 0 else m["f1"])
        return True

    given_up = set(unmeasured)
    for _ in range(4 * len(pieces) + 4):
        sc = sample(segments(moves), max([frames, *(g.f1 for g in segments(moves))]))[0]
        closer = {int(f) for m in moves if m.get("close") or m.get("closer") for f in (m["f0"], m["f1"])}
        f = next(
            (
                f
                for k in range(1, len(pieces))
                if (f := int(pieces[k]["f0"])) not in given_up
                and 0 < f < len(sc)
                and abs(sc[f] - sc[f - 1]) > MAX_CUT_STEP + 1e-9
                and not (f in closer and abs(sc[f] - sc[f - 1]) >= max(clear, MAX_CUT_STEP) - 1e-6)
                and not info[k]["kind"] == info[k - 1]["kind"] == "screen"
                and (f in jolts or hidden_cut(opaque, f) is None)
            ),
            None,
        )
        if f is None:
            break
        hi, lo = (f - 1, f) if sc[f - 1] > sc[f] else (f, f - 1)
        kept = moves
        sides = [(hi, sc[lo] + HARD_MAX)]
        if f in closer and sc[hi] - clear >= 1.0 - 1e-9:
            sides.append((lo, sc[hi] - clear))
        for (g, most), across in ((x, y) for x in sides for y in (True, False)):
            moves = [dict(m) for m in kept]
            if let_out(g, 1 if g == f else -1, most, across):
                break
        else:
            moves = kept
            given_up.add(f)
    renamed = []
    for was, m in zip(before, moves, strict=True):
        if ends(was) == ends(m):
            continue
        m["reason"] += "; less close here, so that the picture does not jump at the cut"
        m["rev"] = rev_of([m["scale0"], m["scale1"], m["ease"], m["f1"] - m["f0"], m["centre"], m.get("path")])
        if m["kind"] != was["kind"]:
            _move_anchor(m, pieces[m["piece"]], fps, ms)
            renamed.append((was["kind"], m["kind"], m["src0"]))
    if renamed:
        for n, m in enumerate(moves):
            m["_ord"] = [m["f0"], n]
        assign_ids([m for m in moves if m["kind"] not in COVER_KINDS], lambda _m: "move")
    return moves, renamed


def _between(m: dict, scales: list[float], centres: list, head: float) -> dict:
    """``m`` from one scale to another, both at most as close as it was, on the smoothest curve that fits."""
    got = {k: v for k, v in m.items() if k != "path"}
    got["scale0"], got["scale1"] = scales
    got["centre"] = [[_round(v) for v in clamp_centre(tuple(c), s)] for c, s in zip(centres, scales)]
    got["upscale"] = _round(max(scales) / head)
    if abs(scales[1] - scales[0]) > 1e-9:
        got["kind"] = "push-in" if scales[1] > scales[0] else "pull-out"
    still = scales[0] == scales[1] and got["centre"][0] == got["centre"][1]
    own = [] if m.get("path") or m["ease"] == "hold" else [m["ease"]]
    for name in ["hold"] if still else [*own, "ease-in-out", "linear"]:
        got["ease"] = name
        if smoothness(got)[0]:
            break
    return got


def _morph_cuts(out, pieces, info, tracks, dissolves, fps, vetoed, vetoed_dissolve, rev_of, ms, choices) -> list[dict]:  # noqa: ANN001, PLR0913
    """Morph cuts (#195): a same-angle cut where the face visibly jumps (at least ``SEE_PX``, or a retake / filler /
    false start was cut there) and nothing else covers it (no B-roll or card hides it, no dissolve already, the framing
    does not change by ``DELIBERATE_STEP``: a chapter start or a clean cut kept to avoid mixing displaced faces
    included) blends the ``MORPH_FRAMES`` frames around the join, so the pose change reads as one motion instead of a
    jump. A jump over ``MORPH_MAX_PX`` (a crossfade would show two faces) or a minute already holding ``MORPH_PER_MIN``
    morph cuts leaves the cut clean, with the reason in ``considered`` (#426). No frame is added or lost and the audio is untouched; a piece too short for it gets a shorter one (at least 4
    frames) or none. A review veto removes it like any dissolve."""
    have = {int(d["f"]) for d in dissolves}
    got: list[dict] = []
    for k in range(1, len(pieces)):
        f = int(pieces[k]["f0"])
        delta, side, _ = choices[k]
        if not side or f in have or k in vetoed_dissolve:
            continue
        gap = _join_gap(pieces, tracks, k)  # the largest move of any face-box edge, as the soft cuts measure it
        if why := _moved(info, k):
            out.considered.append(_skip(pieces[k], "dissolve", f"no morph cut: {why}; the cut stays clean"))
            continue
        if gap is None or gap > MORPH_MAX_PX:
            why = (
                "the pose across the cut is unmeasured" if gap is None
                else f"the face box moves {gap:.0f} px, over the {MORPH_MAX_PX:.0f} px a crossfade can hide without "
                "showing two faces"
            )  # fmt: skip
            out.considered.append(_skip(pieces[k], "dissolve", f"no morph cut: {why}; the cut stays clean"))
            continue
        if side < 2:
            continue
        o_now = float(pieces[k]["out0"])
        if sum(1 for g in got if o_now - 60.0 < float(g["out0"]) + 1e-9) >= MORPH_PER_MIN:
            out.considered.append(
                _skip(pieces[k], "dissolve", f"no morph cut: {MORPH_PER_MIN} morph cuts already in the last 60 s, more "
                      "would read as a constant shimmer; the cut stays clean")
            )  # fmt: skip
            continue
        o = float(pieces[k]["out0"])
        d = {"kind": "dissolve", "piece": k, "f": f, "f0": f - side, "f1": f + side, "frames": 2 * side,
             "out0": _round(o - side / fps), "out1": _round(o + side / fps), "score": round(min(1.0, delta / (2 * STATIC_PX)), 3),
             "morph": True, "jump_px": round(delta, 1), "pose_px": round(gap, 1),
             "reason": f"{2 * side}-frame morph cut: the face jumps {delta:.0f} px at the cut (1080p) and nothing else "
             "covers it; the frames around the join blend into one motion"}  # fmt: skip
        _anchor(d, pieces[k], fps, rev_of, ms)
        got.append(d)
    from ..review_pack import assign_ids  # noqa: PLC0415

    assign_ids(got, lambda m: "cover")
    kept = []
    for d in got:
        d.pop("_ord", None)
        if vetoed("dissolve", d["src0"]):
            out.considered.append(_skip(pieces[d["piece"]], "dissolve", f"vetoed in review ({d['id']})"))
        else:
            kept.append(d)
    return kept


def _asked_dissolves(out, pieces, cfg, clean, opaque, fps, close_cuts=frozenset(), unread=frozenset()) -> list[dict]:  # noqa: ANN001, PLR0913
    """The dissolves the approved storyboard has between two parts, where the picture allows one."""
    from ..review_pack import assign_ids, ms, rev_of  # noqa: PLC0415

    made: dict[int, dict] = {}
    for key, k in (cfg.get("asked_dissolve") or {}).items():
        p = pieces[k] if k is not None else None
        f = int(p["f0"]) if p else 0
        side = (
            min(
                int(cfg.get("asked_frames") or DISSOLVE_FRAMES) // 2,
                *(int(x["f1"]) - int(x["f0"]) - 1 for x in pieces[k - 1 : k + 1]),
            )
            if p
            else 0
        )
        why = (
            "the two parts run straight on, there is no cut to dissolve"
            if p is None
            else "the picture cuts to or from a closer view there, so it stays a cut"
            if f in close_cuts
            else "the speaker could not be compared on its two sides, and a dissolve might show two of them; it stays a cut"
            if f in clean & unread
            else "the speaker or a hand is in another place after it, so a dissolve would show two of them; it stays a cut"
            if f in clean
            else "another picture is shown there"
            if hidden_cut(opaque, f)
            else "the shot is too short for one"
            if side < 1
            else ""
        )
        if why:
            out.odd[key] = why
        elif move_edit(cfg.get("vetoes") or [], key, "dissolve", float(p["src0"])).get("hide"):
            out.off.add(key)
        else:
            o = float(p["out0"])
            made[f] = {"kind": "dissolve", "piece": k, "f": f, "f0": f - side, "f1": f + side, "frames": 2 * side,
                       "out0": _round(o - side / fps), "out1": _round(o + side / fps), "score": 1.0, "approved": True, "ask": key,
                       "reason": "the approved storyboard dissolves here"}  # fmt: skip
            _anchor(made[f], p, fps, rev_of, ms)
    assign_ids(list(made.values()), lambda m: "cover")
    return list(made.values())


def _judge_pushes(out: Plan, pieces: list[dict], cfg: dict) -> None:
    for key, k in (cfg.get("asked_push") or {}).items():
        if any(m.get("ask") == key and shows_push(m, cfg.get("vetoes") or []) for m in out.moves):
            out.off.discard(key)  # a fragment beside a source card still moves in
        elif key not in out.off:
            gone = [c["reason"] for c in out.considered if c["subject"] == f"push-in at {float(pieces[k]['out0']):.2f} s"]
            out.odd[key] = (
                "another picture is shown over it"
                if any("under a" in reason for reason in gone)
                else "the shot is too short to move in calmly"
                if (int(pieces[k]["f1"]) - int(pieces[k]["f0"])) / float(out.fps) < 1.0
                else "the recording has no spare pixels to move in without going soft"
            )


def _plan_covers(out, pieces, info, moves, fps, frames, S, cap, head, beside=1.0):  # noqa: ANN001, ANN202, PLR0913
    """Cut covers, the quiet category (never animated, no SFX, not counted in ``max_per_min`` / ``min_gap_s``): at a
    jump cut the moves leave unchanged, where the face visibly jumps (``_face_jump``), a static reframe alternates the
    piece between wide and ``S.cover`` (centred on the face, no animation); where the room for that is missing, or the
    jump is small, a short dissolve (``DISSOLVE_FRAMES``); under ``SEE_PX`` the jump is invisible and stays as it is.
    Returns ``(static cover moves, dissolves, {piece: why a cut stays as it is})``."""
    n = len(pieces)
    total = max([frames, *(g.f1 for g in segments(moves))]) if frames else 0
    sc, _, _ = sample(segments(moves), total) if moves and total else ([1.0] * total, [], [])
    start = [sc[int(p["f0"])] if int(p["f0"]) < len(sc) else 1.0 for p in pieces]
    end = [sc[int(p["f1"]) - 1] if 0 < int(p["f1"]) <= len(sc) else 1.0 for p in pieces]
    fixed = {m["piece"] for m in moves}
    tight = {m["piece"] for m in moves if m.get("close")}
    cov = min(S.cover, cap)
    static_ok = cov >= 1.0 + MIN_STEP - 1e-9
    covers: list[dict] = []
    dissolves: list[dict] = []
    seen: dict[int, str] = {}
    for k in range(1, n):
        i, prev = info[k], info[k - 1]
        screen_cut = i["kind"] == "screen" and prev["kind"] == "screen"
        if screen_cut:
            cfg = out.cfg
            if not cfg.get("cover_screen_cuts", True):
                continue
            if abs(start[k] - end[k - 1]) >= MIN_STEP - 1e-9:
                continue
            p = pieces[k]
            body = _body(info, k)  # how much of the picture differs between the two sides of the cut
            if body is not None and body < SCREEN_SAME:
                seen[k] = "plain cut: the screen looks the same on both sides"
                continue
            if body is not None and body > POSE_MATCH:  # a dissolve would show two pages, or two poses, at once
                seen[k] = f"plain cut: too much of one part of the screen changes here for a dissolve ({body:.0%})"
                continue
            want = max(DISSOLVE_FRAMES, round(float(cfg.get("transition_s") or 0.0) * fps))
            side = max(1, min(want // 2, int(p["f1"]) - int(p["f0"]), int(pieces[k - 1]["f1"]) - int(pieces[k - 1]["f0"])))
            if side < 1:
                seen[k] = NO_COVER
                continue
            f, o = int(p["f0"]), float(p["out0"])
            total_frames = side * 2
            dissolves.append(
                {
                    "kind": "dissolve",
                    "piece": k,
                    "f": f,
                    "f0": f - side,
                    "f1": f + side,
                    "frames": total_frames,
                    "out0": _round(o - side / fps),
                    "out1": _round(o + side / fps),
                    "reason": f"{total_frames}-frame crossfade: the screen changes a little at the cut; the picture stays still",
                    "score": 1.0,
                    "screen": True,
                }
            )
            continue
        if i["chapter"] or i["kind"] != "face" or prev["kind"] != "face":
            continue
        if abs(start[k] - end[k - 1]) >= MIN_STEP - 1e-9:
            continue  # the framing already changes across this cut
        delta = _face_jump(prev["edge1"], i["edge0"])
        forced = i["after"]  # a retake / filler / false start was cut here: covered whatever the jump
        body, moved = _body(info, k), _moved(info, k)
        hand = moved is not None and not info[k].get("blind") and not (body is not None and body > POSE_MATCH)
        big = hand or (body is not None and body >= POSE_JUMP)  # the pose jumps (gesture, posture) however still the face is
        if delta < SEE_PX and not forced and not big:
            seen[k] = f"no visible jump (the face moves {delta:.0f} px at 1080p)"
            continue
        p = pieces[k]
        nxt_clash = k + 1 < n and k + 1 in fixed and abs(start[k + 1] - cov) < MIN_STEP - 1e-9
        nxt_clash = nxt_clash or (k + 1 in tight and cov > beside + 1e-9)
        room = static_ok and k not in fixed and not nxt_clash and abs(cov - end[k - 1]) >= MIN_STEP - 1e-9
        score = min(1.0, max(delta / (2 * STATIC_PX), (body or 0.0) / (2 * POSE_JUMP), 0.5 if hand else 0.0))
        least = float(out.cfg.get("min_cut_step") or 0.0)
        if moved and least > HARD_MAX + 1e-9 and _boxes_match(prev["edge1"], i["edge0"]) and k not in fixed:
            # the face alone would have been blended, and a small reframe is left out later (``_no_small_steps``)
            near = _round(1.0 + least)
            beside_it = [end[k - 1], *([start[k + 1]] if k + 1 < n else [])]
            if near <= cap + 1e-9 and all(near - s >= least - 1e-6 for s in beside_it) and not i.get("blind"):
                c = _centre(i["box"], near)
                why = f"shown {near:.2f}x closer from this cut on: {moved}"
                m = _move("cut-cover", k, p, int(p["f0"]), int(p["f1"]), near, near, c, c, "hold", why, score, head)
                m |= {"cover": "closer", "closer": True, "jump_px": round(delta, 1)}
                covers.append(m)
                fixed.add(k)
                start[k] = end[k] = near
                continue
        if (delta >= STATIC_PX or big) and room:
            c = _centre(i["box"], cov)
            what = f"the face jumps {delta:.0f} px at the cut (1080p)" if delta >= STATIC_PX else ""
            if big:
                what += "; " if what else ""
                what += (
                    "a hand or an arm moves at the cut"
                    if hand
                    else f"the body moves at the cut ({body:.0%} of the picture changes)"
                )
            why = f"static reframe {cov:.2f}x: {what}" + (f"; a {forced} was cut here" if forced else "")
            m = _move("cut-cover", k, p, int(p["f0"]), int(p["f1"]), cov, cov, c, c, "hold", why, score, head)
            m["cover"], m["jump_px"] = "static", round(delta, 1)
            if body is not None:
                m["pose"] = round(body, 4)
            covers.append(m)
            fixed.add(k)
            start[k] = end[k] = cov
            continue
        if moved:  # a dissolve here would show two poses: a straight cut
            seen[k] = f"clean cut: {moved}" + ("" if room else "; no room for a reframe")
            continue
        f = int(p["f0"])
        if int(p["f1"]) - f < 3 or int(pieces[k - 1]["f1"]) - int(pieces[k - 1]["f0"]) < 3:  # a run too short to mix
            seen[k] = NO_COVER
            continue
        why = f"{DISSOLVE_FRAMES}-frame dissolve: the face jumps {delta:.0f} px at the cut (1080p)" + (
            f"; a {forced} was cut here" if forced else ""
        )
        if delta >= STATIC_PX:
            why += ", no room for a static reframe next to the neighbouring framing"
        o = float(p["out0"])
        dissolves.append(
            {"kind": "dissolve", "piece": k, "f": f, "f0": f - 1, "f1": f + 1, "frames": DISSOLVE_FRAMES,
             "out0": _round(o - 1 / fps), "out1": _round(o + 1 / fps), "reason": why, "score": round(score, 3),
             "jump_px": round(delta, 1)}
        )  # fmt: skip
    return covers, dissolves, seen


# ------------------------------------------------------------------------------------------------ moments + reasons


def _moments(S_of: dict[int, dict], sal: dict[int, dict], pro: dict[int, dict]) -> list[dict]:
    """Every scored sentence as a moment: its salience, plus a delivery lift when it is already a candidate."""
    out = []
    for sid, s in S_of.items():
        r = sal.get(sid)
        if r is None:
            continue
        base = float(r.get("score") or 0.0)
        pr = pro.get(sid) or {}
        lift = float(pr.get("lift") or 0.0) if base >= SAL_FLOOR else 0.0
        out.append(
            {
                "sid": sid,
                "t0": float(s["t0"]),
                "t1": float(s["t1"]),
                "text": str(s.get("text") or ""),
                "score": round(min(1.0, base + LIFT_WEIGHT * lift), 3),
                "reason": str(r.get("reason") or "none"),
                "cues": [str(c) for c in r.get("cues") or []],
                "delivery": [str(c) for c in pr.get("cues") or []] if lift > 0 else [],
                "source": str(r.get("source") or "rules"),
            }
        )
    return sorted(out, key=lambda m: m["t0"])


def _quote(text: str, n: int = 6) -> str:
    """The first ``n`` words of a sentence for a reason, ``...`` when cut short."""
    w = text.split()
    s = " ".join(w[:n]).rstrip(",;:.!?-")
    return s + ("..." if len(w) > n else "")


def _norm(w: str) -> str:
    return re.sub(r"^[^\w]+|[^\w]+$", "", w.lower())


_BIG = {"hundred", "hundreds", "thousand", "thousands", "million", "millions", "billion", "billions", "dozen", "half",
        "twice", "double", "triple"}  # fmt: skip


def _figure(mo: dict, words: list[dict]) -> tuple[str, str]:
    """What a ``number`` sentence is about as said, with its noun: ``("number", "1.5 degrees")`` for a figure (the first
    digit cue, with the next word when that is another cue, a unit), ``("quantity", "decades")`` for a quantity word."""
    cues = [c.split(":", 1)[1].strip().lower() for c in mo["cues"] if c.startswith("number:")]
    if not cues:
        return "number", _quote(mo["text"], 3)
    pick = next((c for c in cues if any(ch.isdigit() for ch in c) or c in _BIG), cues[0])
    noun = "number" if any(ch.isdigit() for ch in pick) or pick in _BIG else "quantity"
    ws = [w for w in words if mo["t0"] - 1e-6 <= float(w["t0"]) < mo["t1"] + 1e-6]
    for j, w in enumerate(ws):
        said = _norm(str(w.get("w", "")))
        if said == pick or (pick.isdigit() and said.replace(",", "").startswith(pick) and said[0].isdigit()):
            if said != pick:
                pick = said  # '2,000' is one word for the speaker, two cues for the rules
            nxt = _norm(str(ws[j + 1].get("w", ""))) if j + 1 < len(ws) else ""
            if nxt and nxt != pick and nxt in cues:
                return noun, f"{pick} {nxt}"
            break
    return noun, pick


_LABEL = {
    "key_point": "a key point",
    "emphasis": "an emphasis line",
    "punchline": "the punchline",
    "turn": "a turn in the argument",
    "number": "a number",
    "none": "a point",
}


def _say(kind: str, mo: dict, words: list[dict], secs: float = 0.0, s1: float = 1.0) -> str:
    """The human reason of a move: what it is on, in the speaker's words, and the delivery that backs it."""
    q = _quote(mo["text"])
    label = _LABEL.get(mo["reason"], "a point")
    if mo["reason"] == "number":
        noun, n = _figure(mo, words)
        text = f"push-in before the {noun} '{n}'" if kind == "push-in" else f"{kind} on the {noun} '{n}'"
    elif kind == "push-in":
        text = f"push-in toward {label}: '{q}'"
    else:
        text = f"{kind} on {label}: '{q}'"
    if mo["delivery"]:
        text += f" ({', '.join(mo['delivery'])})"
    if kind == "push-in":
        text += f"; {(s1 - 1) * 100:.0f}% over {secs:.1f} s toward the face"
    return text


def opaque_ranges(covered: list) -> list[tuple[int, int, str]]:
    """B-roll spans ``[f0, f1, id(, fade_frames)]`` -> their opaque output frames ``[f0 + fade, f1 - fade)`` with the id
    (the crossfades show the A-roll; empty when the fades meet)."""
    out = []
    for c in covered:
        a, b, i = int(c[0]), int(c[1]), str(c[2])
        fade = int(c[3]) if len(c) > 3 else 0
        if b - fade > a + fade:
            out.append((a + fade, b - fade, i))
    return out


def split_around_cards(move: dict, opaque: list[tuple[int, int, str]], fps: float) -> list[dict]:
    """Return the portions of ``move`` outside opaque source-card ranges, preserving its sampled path exactly."""
    blocked = sorted(
        (max(int(move["f0"]), a), min(int(move["f1"]), b), i)
        for a, b, i in opaque
        if i.startswith("card:") and a < int(move["f1"]) and int(move["f0"]) < b
    )
    if not blocked:
        return [move]
    visible = []
    cursor = int(move["f0"])
    for a, b, _i in blocked:
        if cursor < a:
            visible.append((cursor, a))
        cursor = max(cursor, b)
    if cursor < int(move["f1"]):
        visible.append((cursor, int(move["f1"])))
    source = move_segments([move])[0]
    parts = []
    ids = ", ".join(dict.fromkeys(i for _a, _b, i in blocked))
    for n, (a, b) in enumerate(visible):
        if b <= a:
            continue
        path = []
        for frame in range(a, b):
            scale, cx, cy = source.at(frame)
            path.append([frame, _round(scale), _round(cx), _round(cy)])
        part = dict(move)
        part.update(
            {
                "f0": a,
                "f1": b,
                "out0": _round(float(move["out0"]) + (a - int(move["f0"])) / fps),
                "out1": _round(float(move["out0"]) + (b - int(move["f0"])) / fps),
                "scale0": path[0][1],
                "scale1": path[-1][1],
                "centre": [path[0][2:], path[-1][2:]],
                **({"path": path, "ease": "linear"} if len(path) > 1 else {"ease": "hold"}),
                "reason": f"{move['reason']}; split around source card ({ids})",
                "_ord": [int(move["_ord"][0]), n],
            }
        )
        parts.append(part)
    return parts


def hidden_cut(opaque: list[tuple[int, int, str]], f: int) -> str | None:
    """The span hiding the cut into output frame ``f``: both frames ``f - 1`` and ``f`` in its opaque part, else None."""
    return next((i for a, b, i in opaque if a <= f - 1 and f < b), None)


def _record_uncovered(out: Plan, piece: dict, why: str, lo_p: float) -> None:
    """Record a jump cut left uncovered for a structural reason as a decision (no move, no id). A cut with nothing
    salient to land on is no longer a reason: cut covers handle those cuts (``_plan_covers``)."""
    out.considered.append(
        {
            "subject": f"jump cut at {float(piece['out0']):.2f} s",
            "candidates": [{"scale": 1.0, "score": 1.0}, {"scale": round(lo_p, 4), "score": 0.0}],
            "criteria": ["chapter start", "a face on both sides", "headroom for a punch-in", "review vetoes"],
            "scores": [1.0, 0.0],
            "chosen": None,
            "reason": f"jump cut left uncovered: {why}",
            "rejected": [{"kind": "punch-in"}],
            "confidence": 1.0,
            "decision_id": None,
        }
    )


def _out_at(p: dict, f: int) -> float:
    """Output time of frame ``f`` inside piece ``p``, on the piece's own frame grid (as a move record states it)."""
    fps = (int(p["f1"]) - int(p["f0"])) / max(1e-9, float(p["out1"]) - float(p["out0"]))
    return _round(float(p["out0"]) + (f - int(p["f0"])) / fps) if fps else _round(float(p["out0"]))


def _move(kind, k, p, f0, f1, s0, s1, c0, c1, ease_, reason, score, head) -> dict:  # noqa: ANN001, PLR0913
    out1 = _out_at(p, f1) if int(p["f1"]) > int(p["f0"]) else _round(float(p["out1"]))
    return {
        "kind": kind,
        "piece": k,
        "out0": _out_at(p, f0),
        "out1": out1,
        "f0": int(f0),
        "f1": int(f1),
        "scale0": _round(s0),
        "scale1": _round(s1),
        "centre": [[_round(c0[0]), _round(c0[1])], [_round(c1[0]), _round(c1[1])]],
        "ease": ease_,
        "reason": reason,
        "score": round(float(score), 3),
        "upscale": _round(max(s0, s1) / head),
    }


def _skip(p: dict, kind: str, why: str, m: dict | None = None) -> dict:
    return {
        "subject": f"{kind} at {float(p['out0']):.2f} s",
        "candidates": [{"scale": 1.0, "score": 1.0}] + ([{"scale": m["scale1"], "score": m["score"]}] if m else []),
        "criteria": ["per-minute cap", "headroom / legibility cap", "framing change at the next cut"],
        "scores": [1.0] + ([m["score"]] if m else []),
        "chosen": None,
        "reason": f"no {kind}: {why}",
        "rejected": [{"kind": kind}],
        "confidence": 1.0,
        "decision_id": None,
    }


# ------------------------------------------------------------------------------------------------ rendering + gates


segments = move_segments  # the renderer's segments for a move list (rushes.render.camera)


def _jitter(values: list[float]) -> float:
    """Largest second difference over the largest first difference (0 for a still path); > JITTER_RATIO is stepped."""
    d = [b - a for a, b in zip(values, values[1:])]
    big = max((abs(x) for x in d), default=0.0)
    if big < 1e-9:
        return 0.0
    dd = [b - a for a, b in zip(d, d[1:])]
    return max((abs(x) for x in dd), default=0.0) / big


def _monotonic(values: list[float]) -> bool:
    d = [b - a for a, b in zip(values, values[1:])]
    return all(x >= -1e-12 for x in d) or all(x <= 1e-12 for x in d)


def _rate(values: list[float]) -> float:
    return max((abs(b - a) for a, b in zip(values, values[1:])), default=0.0)


def smoothness(m: dict) -> tuple[bool, float]:
    """The one smoothness rule (#538), ``moves_smooth`` per move and the planner's check before it emits a move: the
    sampled scale and centre are monotonic, not stepped (jitter at most ``JITTER_RATIO``) and, for a camera move, change
    at most ``MAX_RATE`` per frame (a screen reframe's zoom has its own caps). ``(ok, jitter)``."""
    segs = segments([m])
    f0, f1 = min(g.f0 for g in segs), max(g.f1 for g in segs)
    sc, cx, cy = sample([Seg(g.f0 - f0, g.f1 - f0, g.s0, g.s1, g.c0, g.c1, g.ease) for g in segs], f1 - f0)
    if m.get("kind") in BOX_PUNCHES:  # zoom in, hold, zoom out: each run on its own, under the punch's own rate cap
        top = max(sc)
        i0, i1 = sc.index(top), len(sc) - 1 - sc[::-1].index(top)
        runs = [(0, i0 + 1), (i0, i1 + 1), (i1, len(sc))]
        j = max(_jitter(v[a:b]) for v in (sc, cx, cy) for a, b in runs)
        fast = max(_rate(sc), _rate(cx), _rate(cy)) > REGION_MAX_RATE + 1e-9
        return all(_monotonic(v[a:b]) for v in (sc, cx, cy) for a, b in runs) and j <= JITTER_RATIO and not fast, j
    j = max(_jitter(sc), _jitter(cx), _jitter(cy))
    fast = m.get("kind") != "screen-reframe" and max(_rate(sc), _rate(cx), _rate(cy)) > MAX_RATE + 1e-9
    return all(_monotonic(v) for v in (sc, cx, cy)) and j <= JITTER_RATIO and not fast, j


def gates(doc: dict) -> tuple[dict[str, bool], dict]:
    """qa gates on ``work/moves.json``: ``moves_smooth`` (per move the sampled scale and centre are monotonic and not
    stepped), ``moves_softness`` (effective upscale at most ``max_upscale``; any upscale above 1.0 is reported in
    ``info``), ``moves_jump_cuts`` (PF1: every jump cut that is not exempt changes the scale by ``MIN_STEP``) and
    ``moves_cut_step`` (the instant scale step at every cut at most ``MAX_CUT_STEP``: a bigger one reads as a jolt,
    except into and out of a close-up the plan marks (``close``) when it is at least the plan's ``min_cut_step``;
    screen cuts, screen-reframe frames and cuts hidden under B-roll are not measured) and ``moves_soft_pose`` (#426: no
    dissolve, soft or morph, whose two sides' face boxes differ by more than ``MATCH_PX``: two faces; #1000: nor one whose
    hands or body moved)."""
    moves = doc.get("moves") or []
    head = float(doc.get("headroom") or 1.0)
    max_up = float(doc.get("max_upscale") or 1.0)
    jitter: dict[str, float] = {}
    smooth = True
    for m in moves:
        ok, j = smoothness(m)
        if not ok:
            jitter[str(m.get("id"))] = round(j, 4)
            smooth = False
    # Screen captures use screen.max_zoom and their own resolution clamp. Camera softness remains governed by
    # moves.max_upscale; mixing the caps would make an intentional 4K UI crop fail the camera gate.
    camera_moves = [m for m in moves if m.get("kind") not in ("screen-reframe", *BOX_PUNCHES)]
    peak = max((max(g.s0, g.s1) for m in camera_moves for g in segments([m])), default=None)
    up = peak / head if peak is not None else 1.0  # the upscale a move adds; the fit's own is not a move's
    total = max([int(doc.get("frames") or 0), *(g.f1 for m in moves for g in segments([m]))])
    sc, _, _ = sample(segments(moves), total) if total else ([], [], [])
    drawn = {int(d["f"]) for d in doc.get("dissolves") or []}  # a dissolve cut counts only with its record behind it
    same = [
        c["f"]
        for c in doc.get("cuts") or []
        if c.get("exempt") is None
        and not (c.get("cover") == "dissolve" and c["f"] in drawn)
        and abs(sc[c["f"]] - sc[c["f"] - 1]) < MIN_STEP - 1e-9
    ]
    liars = [  # a cut recorded as invisible must be one: no cut with a visible face jump may hide behind that reason
        c["f"]
        for c in doc.get("cuts") or []
        if str(c.get("exempt") or "").startswith("no visible jump")
        and not float(c.get("jump_px", math.inf)) < SEE_PX  # no measurement is no proof
    ]
    drawn_card = {int(d["f"]) for d in (doc.get("_camoverlay") or {}).get("dissolves") or []}
    bare_card = [c["f"] for c in doc.get("cuts") or [] if c.get("card") and c["f"] not in drawn_card]  # card cut, no dissolve
    same = sorted({*same, *liars, *bare_card})
    screen_f = {f for m in moves if m.get("kind") == "screen-reframe" for g_ in segments([m]) for f in range(g_.f0, g_.f1)}
    steps = [
        (int(c["f"]), abs(sc[c["f"]] - sc[c["f"] - 1]))
        for c in doc.get("cuts") or []
        if 0 < int(c["f"]) < len(sc)
        and not c.get("screen")
        and not str(c.get("exempt") or "").startswith("hidden under")
        and not {int(c["f"]) - 1, int(c["f"])} & screen_f
    ]
    ups = [m for m in moves if (m.get("close") and m.get("kind") == "punch-in") or m.get("closer")]
    at = {int(f) for m in ups for f in (m["f0"], m["f1"])}
    least = max(float(doc.get("min_cut_step") or DELIBERATE_STEP), MAX_CUT_STEP)
    meant = [(f, st) for f, st in steps if f in at and st >= least - 1e-6]  # the cuts to and from a planned close-up
    steps = [x for x in steps if x not in meant]
    jarring = [f for f, st in steps if st > MAX_CUT_STEP + 1e-9]
    uncovered = uncovered_jumps(doc, sc)
    mixed, unmeasured = [], []  # a dissolve (soft or morph) over a pose the face box says differs: two faces
    for d in doc.get("dissolves") or []:
        if not (d.get("soften") or d.get("morph")):
            continue
        px = d.get("pose_px")
        if isinstance(px, bool) or not isinstance(px, int | float) or not math.isfinite(px):
            unmeasured.append(int(d["f"]))  # absent or not a number: no proof, it must not pass silently
        elif px > MATCH_PX + 1e-9:
            mixed.append(int(d["f"]))
    for d in doc.get("dissolves") or []:  # hands and body, on record only between two views of the speaker
        if not d.get("screen") and (d.get("hands", 0.0) >= HAND_MATCH or d.get("pose", 0.0) > POSE_MATCH):
            mixed.append(int(d["f"]))
    mixed = sorted(set(mixed))
    mixed, unmeasured = sorted(mixed), sorted(unmeasured)
    sparse = [  # #484: a long screen hold on a view that is mostly empty canvas reads as a mistake (a notice)
        {"out": _round(m.get("out0", 0.0)), "s": round((int(m["f1"]) - int(m["f0"])) / fps_of(m), 2), "fill": float(m["fill"])}
        for m in moves
        if m.get("kind") == "screen-reframe" and m.get("ease") == "hold" and isinstance(m.get("fill"), int | float)
        and float(m["fill"]) < SPARSE_FILL and (int(m["f1"]) - int(m["f0"])) / fps_of(m) >= SPARSE_HOLD_S - 1e-9
    ]  # fmt: skip
    region = [m for m in moves if m.get("kind") in BOX_PUNCHES]
    lines = float((doc.get("source_size") or [0, 0])[1])
    coarse = [  # #412: a region punch that leaves fewer than MIN_CROP_LINES source lines (or an unknown source) is soft
        str(m.get("id"))
        for m in region
        if not lines or lines / max(max(g_.s0, g_.s1) for g_ in segments([m])) < MIN_CROP_LINES - 1e-6
    ]
    g = {
        "moves_smooth": smooth,
        "moves_softness": up <= max_up + 1e-9,
        "moves_jump_cuts": not same,
        "moves_cut_step": not jarring,
        "moves_soft_pose": not mixed and not unmeasured,
        **({"moves_region_resolution": not coarse} if region else {}),
    }
    info = {
        "moves": {
            "count": len(moves),
            "screen_reframes": sum(m.get("kind") == "screen-reframe" for m in moves),
            "max_upscale": round(up, 4),
            "upscaled": up > 1.0 + 1e-9,
            "allowed_upscale": max_up,
            "jitter": jitter,
            "same_framing_cuts": same,
            "max_slow_scale_per_s": _round(max(map(_slow_rate, moves), default=0.0)),
            "max_cut_step": round(max((st for _f, st in steps), default=0.0), 4),
            "cut_step_limit": MAX_CUT_STEP,
            "jarring_cuts": jarring,
            **({"close_ups": len(ups), "max_close_up_step": round(max((st for _f, st in meant), default=0.0), 4)} if ups else {}),
            "uncovered_jumps": uncovered,
            "mixed_pose_dissolves": mixed,
            "unmeasured_pose_dissolves": unmeasured,
            "sparse_screen_holds": sparse,
            **({"region_punches": len(region), "coarse_region_punches": coarse} if region else {}),
        }
    }
    return g, info


def fps_of(m: dict) -> float:
    """A move's frame rate from its own output times and frames (30 when they cannot tell)."""
    n, secs = int(m["f1"]) - int(m["f0"]), float(m.get("out1", 0.0)) - float(m.get("out0", 0.0))
    return n / secs if n > 0 and secs > 1e-9 else 30.0


def uncovered_jumps(doc: dict, sc: list[float] | None = None) -> list[dict]:
    """The jump cuts a viewer still sees (#195): the face visibly jumps (``jump_px`` at least ``SEE_PX``) and nothing
    covers it: no B-roll or card hides it, no dissolve mixes it, and the framing does not change by a deliberate size
    (``DELIBERATE_STEP``; a smaller punch reads as an accident). Exempt cuts count too (a chapter start, a clean cut
    kept to avoid mixing displaced faces, no room). ``{f, out, jump_px, step, why}``; qa reports them as notices."""
    if sc is None:
        total = max([int(doc.get("frames") or 0), *(g.f1 for m in doc.get("moves") or [] for g in segments([m]))])
        sc = sample(segments(doc.get("moves") or []), total)[0] if total else []
    drawn = {int(d["f"]) for d in doc.get("dissolves") or []}
    out = []
    for c in doc.get("cuts") or []:
        f, jump, why = int(c["f"]), c.get("jump_px"), str(c.get("exempt") or "")
        if jump is None or float(jump) < SEE_PX or c.get("screen") or why.startswith("hidden under") or c.get("card"):
            continue
        if f in drawn or c.get("soft"):
            continue
        step = abs(sc[f] - sc[f - 1]) if 0 < f < len(sc) else 0.0
        if not why and step >= DELIBERATE_STEP - 1e-9:
            continue
        reason = why or f"the framing steps only {step * 100:.0f}%: reads as an accident, not a new shot"
        out.append({"f": f, "out": c.get("out"), "jump_px": float(jump), "step": round(step, 4), "why": reason})
    return out


def notices(doc: dict) -> list[str]:
    """qa notices: an effective upscale above 1.0 (softer than the source) with its value, and planning warnings."""
    _g, info = gates(doc)
    out = [f"moves: {w}" for w in doc.get("warnings") or []]
    for u in info["moves"]["uncovered_jumps"]:
        out.append(f"moves: visible jump cut at {float(u['out'] or 0):.2f} s (the face moves {u['jump_px']:.0f} px): {u['why']}")
    if info["moves"]["upscaled"]:
        out.append(f"moves: effective upscale {info['moves']['max_upscale']:.3f}x past the source resolution")
    for h in info["moves"]["sparse_screen_holds"]:
        out.append(
            f"moves: sparse screen view at {h['out']:.2f} s: held {h['s']:.1f} s with {h['fill']:.0%} of it holding content "
            f"(under {SPARSE_FILL:.0%}); veto or re-frame it in review"
        )
    return out
