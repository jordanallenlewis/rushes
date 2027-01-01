"""graphics: designed cards rendered once per cue as alpha clips, placed clear of the face and other overlays
(DESIGN 10.13, ADR 0008).

Cues (`cues`), all in output time and snapped to the output frame grid:

- **title card** (``graphics.title_card``: ``template``, ``title``, ``subtitle``, ``hold``): from the first frame;
- **lower third** (``graphics.lower_third``: ``template``, ``at = "first_sentence"``, ``title``, ``subtitle``; the
  title falls back to ``brand_values.name``): at the start of the first kept sentence (``at = "after_title"``: the
  first one that starts after the title card);
- **callouts** (``graphics.callouts``: phrase -> ``{title, subtitle, template, hold}``): a card, by default
  ``stat-card/<style>``, at the first mention of the phrase that can be shown;
- **quote cards** (``graphics.quotes``: phrase -> ``{title, subtitle, template, hold}``): a pulled quote, by default
  ``quote-card/<style>``, from the start of the first kept sentence that says the phrase and can show it (an empty
  title is that sentence; one too long for the card is skipped with the reason);
- **link cards** (``graphics.link_cards``, phrases in ``graphics.links``: phrase -> ``{label, url}``): when a
  registered phrase is spoken, at most once per link and at least ``graphics.min_gap`` seconds after the previous
  link card (a mention too soon waits for the link's next mention); the address is shown without its scheme;
- **chapter cards** (``graphics.chapter_cards``): at each chapter after the first, "Chapter N" and its title;
- **end card** (``graphics.end_card``: ``template``, ``title``, ``subtitle``): over the last ``graphics.hold`` seconds of
  the master, starting no earlier than the last word plus the cut's tail beat (``edl.json`` ``end_card_at``; the cut
  holds the last picture long enough for the template's ``hold.min`` after it, and the card runs on over that hold);
  ``end-card/clean`` is a full-frame card (title and credit line) over the last shot with a dark scrim;
- **end screen** (``graphics.end_screen``, ``layout`` other than ``none``; #273): a YouTube end screen in the end
  card's place (an end-card cue drawn with ``end-screen/clean`` and an ``end_screen`` record) over the same window as
  the end card (``end_card_window``: from the cut's ``end_card_at`` to the end of the held last picture the cut
  reserved for it), at most ``hold`` (5-20 s) seconds, never over speech and never shorter than 5 s (else none, with a
  notice; none on a video under 25 s either). The element areas of YouTube Studio's template (`rushes.endscreen`)
  stay clear, the video element on the side clear of the face (`rushes.endscreen_place`), over the last shot under a
  soft grade, a LUMEN backdrop, or an opaque plain surface when a face would sit under the elements (`_end_screen`);
  an optional sign-off line sits above them;
- **subscribe** (``graphics.subscribe``): one silent three-second subscribe-and-bell click after the first salient
  sentence, or near 30%, clear of B-roll and other graphics and outside the first/last 15 seconds;
- **phrase cards** (``graphics.phrase_cards``, ``graphics.type``; #298): per section, the key phrase of its most salient
  kept sentence, its word groups timed to the spoken words (`rushes.phrase_cards`; qa gate ``phrase_cards``);
- the edits file's ``overlays`` (``{sid, kind, params}``): a card of that kind at sentence ``sid``.

The edits file's ``graphics`` overrides (``{kind, sid?, k?, t?, end?, params?, hold?, place?, time?, hide?}``, written by
``rushes feedback apply``) match the approved key, or kind and anchor on earlier runs (`_override`): ``params`` merge into the card's, ``hold``
replaces ``graphics.hold`` for it, ``place`` is tried first, ``time`` moves it in output time, ``hide`` skips it with
the reason.

A cue lasts ``graphics.hold`` seconds, clamped to its template's ``hold`` window and to the end of the video.

A full-frame template covers the frame. The closing scrim fades in before the text, other full-frame overlays
use a smoothstep fade (``END_FADE_S``). Placement (`place`) tries the template's anchors in order and takes the first box that overlaps neither a face (the
analyze face track of the main rush over the cue's window, padded) nor any overlay registered by other stages or by an
earlier cue (``rushes.overlays``: a camera picture-in-picture, another card), and that stays out of the caption band
(``rushes.caption_band``: an anchor whose box would reach into it is slid beside it or lifted just above it, a
``decided`` event; the captions never move for a card). A cue with no clear box is skipped with the reason. Each clip is
rendered by the ``graphics`` port at the box's pixel size (ProRes 4444 with alpha, exactly the cue's frames at the
output rate), copied to ``work/graphics/<id>.mov`` and registered in ``work/overlays/graphics.json`` (z 20) so the
render composites it, with the card's smallest text size (``text_px``, `rushes.templates.text_px` at the output height)
for qa's ``overlay_text_size`` gate. Every template used passes the template lint first. Off by default (``graphics.enabled = false``):
then only an empty record is written. On, with cues, but HyperFrames not ready (no Node 22.19+, not installed): a
``notice`` event (kind warning, fix ``rushes tools install hyperframes``), a WARNING, and every cue skipped with the
reason; never silently empty.

The credit line (``graphics.credit``, `rushes.credit`) is a still overlay (``work/graphics/credit.png``, z 30) over every
interval credited footage is on screen, drawn whether or not any card is; qa's ``credit_shown`` gate checks it covers
them.

Invariants:
- A ready tool gets one retry for the missing card alone. Test: tests/test_storyboard_enforcement.py::test_only_the_missing_card_is_tried_again
- An approved plugin never falls back to another renderer. Test: tests/test_plugin_choices.py::test_no_silent_substitution
- Losing a plugin stops the job unless the recording was agreed. Test: tests/test_plugin_choices.py::test_missing_plugin
- Bloodshot receives the approved layer settings without the recording or fonts. Test: tests/test_plugin_choices.py::test_layer_request
- Keep credits inside the safe edges. Test: tests/test_credit.py::test_the_credit_fits_inside_the_platform_edges
- Show the credit line over credited footage, clear of the caption band. Test: tests/test_credit.py::test_the_credit_shows_over_credited_footage_clear_of_the_caption_band
- Lift lower thirds clear of the reserved caption band and record the move. Test: tests/test_graphics.py::test_graphics_stage_keeps_the_band_and_records_the_move
- Warn with an install command when an old Node version prevents rendering. Test: tests/test_graphics.py::test_graphics_on_without_hyperframes_is_a_loud_notice_not_silence
- Search the brand's ``templates_dir`` before the built-ins, and hash its files. Test: tests/test_graphics.py::test_the_brand_templates_dir_shadows_a_builtin_template
- Keep a brand colour a template's text cannot read on out with a warning, never a failure. Test: tests/test_graphics.py::test_a_brand_colour_the_template_cannot_take_is_a_run_warning_not_a_silent_drop
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from .. import closed, overlays, tools
from .. import credit as CR
from .. import logos as LG
from .. import phrase_cards as PC
from .. import voice_lead as VL
from ..align import spell_number
from ..artifacts import read_artifact, write_artifact
from ..broll_text import card_blocks, clear_window, text_overlap
from ..cache import read_text_shared
from ..caption_band import KEYS as BAND_KEYS
from ..caption_band import Band, clear_of, moved, reserved
from ..captions_place import font_file
from ..decision_id import near, reviewed
from ..endscreen import MAX_S as END_SCREEN_MAX_S
from ..endscreen import MIN_S as END_SCREEN_MIN_S
from ..endscreen import MIN_VIDEO_S, fit_signoff
from ..endscreen_place import band as end_screen_band
from ..endscreen_place import choose as end_screen_slots
from ..endscreen_place import norm as slot_norm
from ..engines.graphics import LOSSLESS, SCRIM_S, SUPPORTED_KINDS, GraphicsReq, fps_arg
from ..engines.graphics_cinetic import cinetic_status, face_problem
from ..engines.ports import EngineError
from ..fonts import BOLD
from ..generate import lumen
from ..lint import MAX_CPS
from ..media import cfr_filter, count_frames
from ..phrases import frequencies
from ..pipeline import TAKE_EDITS, Ctx, StageFailed, stage
from ..render.camera import moved_box
from ..render.moves_io import load_segments, moves_input
from ..storyboard import pins, plugin_draw
from ..storyboard.follow import Clock
from ..templates import BUILTIN_DIR, FONTS_DIR, fill_params, load_spec, resolve, text_px
from ..templates.lint import brand_colors, lint_template
from ..timeline import Piece, from_dicts, master_runtime, output_fps, to_output, to_take, words_in_pieces
from ..util import log, put_in_place, run
from .captions import NUMBER_WORDS
from .cut import plan_sentence

DIR = "graphics"
CINETIC_CHOICES = ("cinetic", "graphics/cinetic")
Z = 20  # above a camera picture-in-picture (camoverlay), below captions (burned last)
MARGIN_X, MARGIN_Y = 0.04, 0.06  # title-safe margins, share of the frame
FACE_PAD = 0.02  # a face box grows by this much on each side before the overlap test
_NDIGITS = 6
SUBSCRIBE_DUR = 3.0
SUBSCRIBE_EDGE_GUARD = 15.0
SUBSCRIBE_SALIENCE_MIN = 0.7
END_FADE_S = 0.5  # a full-frame end card fades in over the last shot for this long (smoothstep)
BACKDROP_KEYS = ("provider", "model", "upstream", "licence", "style", "seed", "loop_s", "frames", "cache_key")
END_SCREEN_TEMPLATE = "end-screen/clean"
END_SCREEN_REPLACES = "replaced by the end screen (graphics.end_screen)"
END_SCREEN_SHORT = f"YouTube allows end screens only on videos of at least {MIN_VIDEO_S:g} s"
END_SCREEN_NO_ROOM = f"under {END_SCREEN_MIN_S:g} s of picture after the last word"
END_SCREEN_OPAQUE = 0.98  # the plain-surface fallback hides the picture: the clip's alpha under the slots at least this
END_SCREEN_VEIL = {"last_shot": 0.55, "lumen": 0.3, "surface": 1.0}  # the grade's opacity over each background
END_SCREEN_FACE_MAX = 0.05  # share of the face that may sit under the element areas over the last shot
BACKDROP_SURFACE_ALPHA = 0.62  # a full-frame card's surface over a LUMEN backdrop: the shader shows, the text still reads


# ------------------------------------------------------------------------------------------------- cues
def _read(ctx: Ctx, name: str, default: Any) -> Any:
    p = ctx.w(f"{name}.json")
    return read_artifact(p, name) if p.exists() else default


def _toks(s: str) -> list[str]:
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)
    return [t for t in re.sub(r"[^\w']+", " ", s.lower()).split() if t]


def _display_url(url: str) -> str:
    return re.sub(r"^[a-z][a-z0-9+.-]*://", "", str(url).strip(), flags=re.I).rstrip("/")


def _fit(spec: dict, params: dict) -> dict:
    """Strings longer than the template allows are shortened with an ellipsis (rule cues never fail on length)."""
    props = spec.get("params") or {}
    out = dict(params)
    for k, v in params.items():
        n = (props.get(k) or {}).get("maxLength")
        if isinstance(v, str) and n and len(v) > n:
            out[k] = v[: max(1, n - 1)].rstrip() + "…"
    return out


def card_template(ctx: Any, kind: str, title: str, subtitle: str) -> dict:
    """The template of an approved card and what the taste says about it. A callout that is too long for its number card
    stands in a lower third. The storyboard asks here before the approval (``as_made``), so that the text fits."""
    style, brand = str(ctx.p("graphics.style", "clean") or "clean"), _brand_templates(ctx)
    if kind != "callout":
        own = ctx.p(f"graphics.{kind.replace('-', '_')}") or {}
        return {**own, "template": own.get("template") or f"{kind}/{style}"}
    callouts = [c for c in (ctx.p("graphics.callouts") or {}).values() if isinstance(c, dict)]
    own = next((c for c in callouts if str(c.get("title")) == title), {})
    template, params = str(own.get("template") or f"stat-card/{style}"), {"title": title, "subtitle": subtitle}
    if _fit(load_spec(resolve(template, brand)), params) != params:
        template = f"lower-third/{style}"
    return {**own, "template": template}


def _phrase_times(words: list[list], phrase: str) -> list[float]:
    """Output start times of every mention of ``phrase`` in output words ``[[t0, t1, w]]``."""
    want = _toks(phrase)
    parts = [(t, w[0]) for w in words for t in _toks(w[2])]
    toks = [t for t, _ in parts]
    n = len(want)
    if not n:
        return []
    return [float(parts[i][1]) for i in range(len(toks) - n + 1) if toks[i : i + n] == want]


def _next_number(words: list[list], start: float, end: float) -> tuple[float, str] | None:
    """First change of spoken quantity in a stat card's window, ignoring repeats like '10 ... ten'."""
    first = None
    for i, (t, _, text) in enumerate(words):
        if t < start:
            continue
        if t >= end:
            break
        token = text.lower().strip(".,!?;:")
        if (
            token == "a"
            and i + 1 < len(words)
            and words[i + 1][2].lower().rstrip(".,")
            in {"half", "third", "quarter", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"}
        ):
            token = words[i + 1][2].lower().rstrip(".,")
        elif token not in NUMBER_WORDS and not re.fullmatch(r"[$£€+-]?\d[\d,./]*%?", token):
            continue
        # The aligner spells cardinals through billions. Compare longer identifiers literally.
        value = spell_number(token) if sum(ch.isdigit() for ch in token) <= 12 else token
        if first is None:
            first = value
        elif value != first:
            return t, token
    return None


def _sentence_start(sents: list[dict], pieces: list[Piece], sid: int) -> float | None:
    for s in sents:
        if int(s["id"]) == int(sid):
            return to_output(pieces, float(s["t0"]))
    return None


def _sentence_holds(s: dict, pieces: list[Piece], t: float) -> bool:
    """Sentence ``s`` (take time) is in the edit and output time ``t`` falls within it."""
    t0, t1 = to_output(pieces, float(s["t0"])), to_output(pieces, float(s["t1"]))
    return t0 is not None and t1 is not None and t0 - 1e-6 <= t <= t1 + 1e-6


def _override(overrides: list[dict], kind: str, anchor: dict | None) -> dict | None:
    """The edits.json ``graphics`` override of the cue of ``kind`` tied to ``anchor`` (the last that matches), or None.
    A cue matches by kind (as the review pack writes it) and anchor: ``end``; ``sid`` with ``k``; ``t`` to the ms."""
    from ..review_pack import ms, norm_kind  # noqa: PLC0415

    anchor = anchor or {}
    hit = None
    for o in overrides:
        if o.get("ask") or norm_kind(o["kind"]) != norm_kind(kind):
            continue
        if o.get("end"):
            ok = bool(anchor.get("end"))
        elif "sid" in o:
            ok = anchor.get("sid") == int(o["sid"]) and anchor.get("k") == o.get("k")
        elif "t" in o:
            ok = "t" in anchor and ms(float(anchor["t"])) == ms(float(o["t"]))
        else:
            ok = False
        if ok:
            hit = o
    return hit


def _salience(ctx: Ctx) -> dict[int, float]:
    """Sentence salience from an optional ``work/salience.json``. Accept the common list and sid-map shapes so the
    graphics rule stays useful while the salience producer remains an optional sidecar rather than a core artifact."""
    p = ctx.w("salience.json")
    if not p.exists():
        return {}
    try:
        raw = json.loads(read_text_shared(p))
    except (OSError, ValueError):
        return {}
    rows = raw.get("sentences", raw.get("scores", raw)) if isinstance(raw, dict) else raw
    out: dict[int, float] = {}
    if isinstance(rows, dict):
        rows = [({"sid": sid, **v} if isinstance(v, dict) else {"sid": sid, "score": v}) for sid, v in rows.items()]
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        sid = row.get("sid", row.get("id", row.get("sentence_id")))
        score = row.get("score", row.get("salience"))
        try:
            out[int(sid)] = float(score)
        except (TypeError, ValueError):
            continue
    return out


def _subscribe_points(sents: list[dict], words: list[dict], pieces: list[Piece]) -> list[dict]:
    """Kept sentence ends followed by a measured pause, or word pauses without sentence timing, in output time."""
    points = []
    ow = words_in_pieces(words, pieces)
    sentence_times = sorted(
        (float(t0), float(t1), int(s["id"]))
        for s in sents
        if (t0 := to_output(pieces, float(s["t0"]))) is not None and (t1 := to_output(pieces, float(s["t1"]))) is not None
    )
    for i, (_start, end, sid) in enumerate(sentence_times):
        if ow:
            next_speech = next((float(w[0]) for w in ow if float(w[0]) >= end - 1e-9), None)
        else:
            next_speech = sentence_times[i + 1][0] if i + 1 < len(sentence_times) else None
        if next_speech is None or next_speech - end >= 0.35:
            points.append({"t": end, "sid": sid})
    if points:
        return sorted(points, key=lambda p: (p["t"], p["sid"]))
    return _word_pauses(ow, pieces)


def _word_pauses(ow: list, pieces: list[Piece]) -> list[dict]:
    points = []
    for i, word in enumerate(ow):
        end = float(word[1])
        if i == len(ow) - 1 or float(ow[i + 1][0]) - end >= 0.35:
            points.append({"t": end, "src": to_take(pieces, end)})
    return points


def _subscribe_cue(
    ctx: Ctx, runtime: float, pieces: list[Piece], sents: list[dict], existing: list[dict], prepared: tuple | None = None
) -> tuple[dict | None, str]:
    """The one subscribe cue anchor and its reason, after timing exclusions; ``None`` carries a reviewable skip reason."""
    latest = runtime - SUBSCRIBE_EDGE_GUARD - SUBSCRIBE_DUR
    if latest < SUBSCRIBE_EDGE_GUARD:
        return None, "video is too short to keep the animation outside the first and last 15 s"
    if prepared is not None and prepared[0]:
        ow, timing = prepared
        points = [
            {"t": b, "sid": int(s["id"])}
            for s in sents
            for a, b, pause in [timing[id(s)]]
            if a is not None and b is not None and pause
        ]
        points.sort(key=lambda p: (p["t"], p["sid"]))
        if not points:
            points = _word_pauses(ow, pieces)
    else:
        points = _subscribe_points(sents, _read(ctx, "words", []), pieces)
    points = [p for p in points if SUBSCRIBE_EDGE_GUARD <= p["t"] <= latest]
    if not points:
        return None, "no sentence end or pause is clear of the first and last 15 s"

    scores = _salience(ctx)
    salient = [p for p in points if p.get("sid") in scores and scores[p["sid"]] >= SUBSCRIBE_SALIENCE_MIN]
    salient = [p for p in salient if p["t"] >= runtime * 0.20]
    if salient:
        start = min(salient, key=lambda p: (p["t"], p.get("sid", -1)))
        base = f"after the first salient sentence (salience {scores[start['sid']]:.2f}) after 20% of the video"
    else:
        target = runtime * 0.30
        after_value = [p for p in points if p["t"] >= runtime * 0.25]
        if not after_value:
            return None, "no sentence end or pause is available at or after 25% of the video"
        start = min(after_value, key=lambda p: (abs(p["t"] - target), p["t"] < target, p["t"]))
        base = "near 30% of the video, snapped to a sentence end or pause"

    blocked = [(float(c["out0"]), float(c["out1"]), c["kind"]) for c in existing]
    for span in (_read(ctx, "broll", {}) or {}).get("spans") or []:
        blocked.append((float(span["out0"]), float(span["out1"]), "B-roll"))
    for o in overlays.load(ctx):
        if o.get("owner") == "broll" or o.get("layer") == "base" or o.get("kind") == "broll":
            blocked.append((float(o["out0"]), float(o["out1"]), "B-roll"))

    def clear(p: dict) -> bool:
        return not any(p["t"] < b and a < p["t"] + SUBSCRIBE_DUR for a, b, _kind in blocked)

    candidates = [p for p in points if p["t"] >= start["t"] - 1e-9]
    chosen = next((p for p in candidates if clear(p)), None)
    if chosen is None:
        return None, f"{base}; no later sentence end or pause avoids B-roll and other graphics"
    moved = chosen["t"] > start["t"] + 1e-9
    reason = f"{base}; moved to the first clear sentence end" if moved else base
    # The decision is the one subscribe cue after the value point. Keep its id tied to that point even when collision
    # avoidance moves the pixels to a later sentence; otherwise adding unrelated B-roll would rename the decision.
    anchor = {"sid": start["sid"]} if "sid" in start else {"t": round(float(start["src"]), 6)}
    return {"t": chosen["t"], "anchor": anchor}, reason


NO_PLACE = "it has no room beside the face, the captions and the other pictures"
BLANK = "its drawing came out empty"
END_RELEASE_S = 0.3  # without a cut tail beat (``edl.json`` ``end_card_at``) the end card waits this long after the last word


def end_card_window(edl: dict, ow: list) -> tuple[float, float]:
    """``(end, earliest start)`` of the end card in output time: it ends with the master's held last picture (the edit's
    ``runtime`` plus ``tail_pad_s``) and starts no earlier than the cut's ``end_card_at`` (the last word plus its tail
    beat), else ``END_RELEASE_S`` after the last word in ``ow`` (``[t0, t1, text]``)."""
    end = float(edl["runtime"]) + float(edl.get("tail_pad_s") or 0.0)
    last = max((float(w[1]) for w in ow), default=None)
    at = edl.get("end_card_at")
    start = float(at) if at is not None else (last + END_RELEASE_S if last is not None else end)
    return end, min(start, end)


def _board_cards(ctx: Ctx, edl: dict, fps: float) -> dict[str, list[dict]] | None:
    """The cards of the approved storyboard by kind, each with the output time ``t`` it comes at; None without one."""
    asked = pins.asks(ctx, "graphics")
    if not asked:
        return None
    clock = Clock(edl["pieces"], _read(ctx, "words", []), fps)
    return board_cards(asked, clock, edl, ctx.edits().get("graphics") or [])


def _opening(edl: dict) -> float:
    opening = float((edl.get("cold_open") or {}).get("end") or 0.0)
    if edl.get("cold_open") and (edl.get("intro") or {}).get("source") == "cold_open":
        opening += float(edl["intro"]["duration"])
    return opening


def board_cards(asked: list[dict], clock: Clock, edl: dict, edits: list[dict]) -> dict[str, list[dict]]:
    """Place each card on the output clock, with what Review says about it (``edit``)."""
    from ..review_pack import norm_kind  # noqa: PLC0415

    fps = clock.fps
    out: dict[str, list[dict]] = {"title-card": [], "end-card": [], "callout": []}
    for a in asked:
        if a["key"] == "only":
            continue
        rows = clock.stretches(a)
        t = None if not rows else (rows[0][2] if a["at"] is None else clock.frame(rows, a["at"])) / fps
        if t is not None and (choice := a.get("plugin")) and choice.get("anchors"):
            # A cut between two words can invalidate a previously measured entrance.
            onsets = [float(x) for x in choice["params"]["onsets"].split(",")]
            times = a.get("word_times") or [w[1] for w in choice["anchors"]]
            for onset, delta in zip(times, onsets, strict=True):
                if abs(clock.frame(rows, onset) - (t + delta) * fps) > 1.01:
                    t = None
                    break
        src = a["at"] if a["at"] is not None or not rows else rows[0][0]
        kind = a["kind"]
        if kind == "title-card" and not a.get("plugin"):
            t = _opening(edl)
            if edits:
                src = to_take(from_dicts(edl["pieces"], fps), t)
        out.setdefault(kind, []).append({**a, "t": t, "src": src})
    cards = {c["key"]: c for group in out.values() for c in group}

    def fits(e: dict, c: dict) -> bool:
        kind = norm_kind(e["kind"])
        if kind == "stat-card" or ("ask" in e and kind not in ("title-card", "end-card")):  # any template can hold a callout
            kind = "callout"
        if kind != c["kind"]:
            return False
        if c["kind"] == "end-card":
            return bool(e.get("end"))
        free = "ask" in e and c["at"] is None  # its place follows the cut
        return "t" in e and c["src"] is not None and (free or near(e, c["src"]))

    said = reviewed(edits, {k: c for k, c in cards.items() if not c.get("plugin")}, fits)
    for key, c in cards.items():
        c["edit"] = said.get(key) or {}
    return out


def _follow_board(ctx: Ctx, doc: dict) -> None:
    """Say per approved card why it is not there (``work/followed/graphics.json``)."""
    if not (asked := pins.asks(ctx, "graphics")):
        return pins.record(ctx, "graphics", [])
    cues = {c["ask"]: "" for c in doc["cues"] if c.get("ask")}
    left = {s["ask"]: s for s in reversed(doc["skipped"]) if s.get("ask") and s["ask"] not in cues}
    # an agreed recording has its reason, and is no fault
    plain = lambda s: s["reason"] if "unavailable" in s else s["reason"].split(": ", 1)[-1]  # noqa: E731
    why = {a["key"]: doc.get("reason") or "" for a in asked if a["key"] not in cues and a["key"] != "only"}
    no_tool = not doc.get("engine", True) and doc.get("reason") not in (None, "no cues")  # None: its own rows say why
    broken = {k for k in why if no_tool or ("unavailable" in left.get(k, {}) and left[k]["reason"] not in (NO_PLACE, BLANK))}
    pins.record(ctx, "graphics", asked, why | {key: plain(s) for key, s in left.items()}, set(cues), broken=broken)


def _as_asked(ctx: Ctx, card: dict | None) -> dict:
    text = {"title": card["text"], "subtitle": card["sub"]} if card else {}
    return {**card_template(ctx, card["kind"], **text), **text} if card else {}


def _cue_data(words: list[dict], pieces: list[Piece], phrases: list[str], sents: list[dict]) -> tuple:
    """The playback order and mentions used by every cue, including the pauses used for a subscription."""
    from ..native.cards import cue_words
    from ..native.exact import pick

    def python() -> tuple:
        ow = words_in_pieces(words, pieces)
        times = []
        for s in sents:
            a, b = to_output(pieces, float(s["t0"])), to_output(pieces, float(s["t1"]))
            following = next((w[0] for w in ow if b is not None and w[0] >= b - 1e-9), None)
            times.append((a, b, following is None or following - b >= 0.35))
        return ow, {p: _phrase_times(ow, p) for p in phrases}, times

    return pick("cue_words", lambda: cue_words(words, pieces, phrases, sents), python, strict=True)


def _cues(ctx: Ctx, *, batch: bool = False) -> tuple[list[dict], list[dict]]:
    edl = read_artifact(ctx.w("edl.json"), "edl")
    fps = output_fps(edl)
    runtime = float(edl["runtime"])
    pieces = from_dicts(edl["pieces"], fps)
    style = str(ctx.p("graphics.style", "clean") or "clean")
    hold = float(ctx.p("graphics.hold", 5.0))
    out: list[dict] = []
    skipped: list[dict] = []
    edits = ctx.edits() if (ctx.take / "edits.json").exists() else {}
    overrides = edits.get("graphics") or []
    words = _read(ctx, "words", [])
    sents = _read(ctx, "sentences", [])
    lead = int(ctx.p("cut.voice_lead_frames", 0))
    brand_templates = _brand_templates(ctx)
    board = _board_cards(ctx, edl, fps)  # with an approved storyboard its cards, and no others of their kinds
    extra = bool(ctx.p("graphics.enabled", False))  # what the storyboard does not show follows the profile
    timing = {}
    if batch:
        requested = []
        if extra and ctx.p("graphics.link_cards", False):
            requested.extend(ctx.p("graphics.links") or {})
        if board is None:
            requested.extend(p for p, co in (ctx.p("graphics.callouts") or {}).items() if (co or {}).get("at") is None)
        if extra:
            requested.extend(ctx.p("graphics.quotes") or {})
        ow, hits, stamps = _cue_data(words, pieces, list(dict.fromkeys(requested)), sents)
        timing = {id(s): stamp for s, stamp in zip(sents, stamps, strict=True)}
    else:
        ow, hits = words_in_pieces(words, pieces), {}

    def sentence_start(s: dict) -> float | None:
        return timing[id(s)][0] if timing else to_output(pieces, float(s["t0"]))

    def holds(s: dict, t: float) -> bool:
        if not timing:
            return _sentence_holds(s, pieces, t)
        a, b, _ = timing[id(s)]
        return a is not None and b is not None and a - 1e-6 <= t <= b + 1e-6

    def mentions_of(phrase: str) -> list[float]:
        return hits[phrase] if batch else _phrase_times(ow, phrase)

    changes = {card["key"]: card["edit"] for group in (board or {}).values() for card in group}
    ask: dict[str, Any] = {}

    def add(
        kind: str,
        template: str,
        params: dict,
        t0: float | None,
        why: str,
        anchor: dict | None,
        end_at: float | None = None,
        cue_hold: float | None = None,
    ) -> bool:
        """Append the cue; False (with the reason in ``skipped``) when it cannot be shown. ``anchor`` is what the cue
        is tied to in take time (``{"sid"}`` with ``k``, the card's ordinal at that sentence in edits.json, ``{"t"}``
        or ``{"end": True}``), kept for the review pack's ids; None when there is nothing to tie it to."""
        if t0 is None:
            skipped.append({"kind": kind, "reason": f"{why}: not in the edit"})
            return False
        ov = changes[ask["ask"]] if ask else (_override(overrides, kind, anchor) or {})
        if ov.get("hide"):  # consumed: a hidden link card does not wait for the link's next mention
            skipped.append({"kind": kind, "reason": f"{why}: hidden by edits.json", "t": round(t0, 3)})
            return True
        params = {**params, **(ov.get("params") or {})}
        tdir = resolve(template, () if "plugin" in ask else brand_templates)
        spec = load_spec(tdir)
        voice = None
        if "time" in ov:
            t0 = float(ov["time"])
        elif (
            lead
            and "plugin" not in ask
            and end_at is None
            and kind != "title-card"
            and float(spec["box"]["w"]) >= 1
            and float(spec["box"]["h"]) >= 1
        ):
            # the card replaces the picture: it waits for the words it belongs to (cut.voice_lead_frames)
            onset = _sentence_start(sents, pieces, int(anchor["sid"])) if anchor and "sid" in anchor else t0
            onset = t0 if onset is None else onset
            before = max((float(w[1]) for w in ow if float(w[0]) < onset - 1e-6), default=None)
            if (at := VL.switch(before, onset, lead, fps)) is not None:
                t0, voice = at / fps, VL.record(at, lead, onset, before)
        h = spec.get("hold") or {}
        lo, hi = float(h.get("min", 1.0)), float(h.get("max", 30.0))
        dur = min(max(float(ov.get("hold", hold if cue_hold is None else cue_hold)), lo), hi)
        if kind == "subscribe":
            if t0 < SUBSCRIBE_EDGE_GUARD or t0 + dur > runtime - SUBSCRIBE_EDGE_GUARD:
                skipped.append(
                    {"kind": kind, "reason": f"{why}: time override crosses the first or last 15 s", "t": round(t0, 3)}
                )
                return False
            temporal = [(float(c["out0"]), float(c["out1"])) for c in out]
            temporal += [(float(s["out0"]), float(s["out1"])) for s in ((_read(ctx, "broll", {}) or {}).get("spans") or [])]
            temporal += [
                (float(o["out0"]), float(o["out1"]))
                for o in overlays.load(ctx)
                if o.get("owner") == "broll" or o.get("layer") == "base" or o.get("kind") == "broll"
            ]
            if any(t0 < b and a < t0 + dur for a, b in temporal):
                skipped.append(
                    {"kind": kind, "reason": f"{why}: time override overlaps B-roll or another graphic", "t": round(t0, 3)}
                )
                return False
        anchors = list(spec.get("anchors") or ["bottom-left"])
        if ov.get("place"):
            anchors = [ov["place"], *[a for a in anchors if a != ov["place"]]]
        if end_at is not None:  # an end card ends with the master (the held last picture after the edit included)
            t0 = max(0.0, end_at - dur)
        f0, f1 = round(max(0.0, t0) * fps), min(round((t0 + dur) * fps), round((runtime if end_at is None else end_at) * fps))
        if (f1 - f0) / fps < lo - 1e-6:
            skipped.append({"kind": kind, "reason": f"{why}: it comes under {lo} s before the end", "t": round(t0, 3)})
            return False
        if kind == "stat-card" and (change := _next_number(ow, t0, f1 / fps)):
            at, number = change
            cutoff = math.floor(at * fps)
            minimum = f0 + math.ceil(lo * fps - 1e-6)
            f1 = max(cutoff, minimum)
            action = f"kept minimum {lo:g}s despite" if cutoff < minimum else "ended before"
            why += f", {action} next number {number!r} at {at:.3f}s"
        out.append(
            {
                "kind": kind,
                "template": template,
                "template_dir": str(tdir),
                "params": fill_params(spec, _fit(spec, params)),
                "f0": f0,
                "f1": f1,
                "out0": round(f0 / fps, _NDIGITS),
                "out1": round(f1 / fps, _NDIGITS),
                "size": (float(spec["box"]["w"]), float(spec["box"]["h"])),
                "text_px": text_px(tdir, 1.0),
                "anchors": anchors,
                "why": why,
                **({"anchor": anchor} if anchor else {}),
                **({"voice": voice} if voice else {}),
                **ask,
            }
        )
        return True

    def add_asked(card: dict, *args: Any, **kwargs: Any) -> bool:
        ask["ask"] = card["key"]
        if "plugin" in card:
            ask["plugin"] = card["plugin"]
        n = len(skipped)
        try:
            return add(*args, **kwargs)
        finally:
            for s in skipped[n:]:
                s["ask"] = card["key"]
            ask.clear()

    title_end = 0.0  # where the title card ends (0 without one): lower_third.at = "after_title" waits for it
    tc = ctx.p("graphics.title_card") or {}
    for cards in (board or {}).values():
        for card in cards:
            if not (choice := card.get("plugin")):
                continue
            if (
                add_asked(
                    card,
                    card["kind"],
                    choice["template"],
                    choice["params"],
                    card["t"],
                    "approved 3D scene" if choice["id"] == "graphics/bloodshot" else "approved card",
                    {"t": card["src"]} if card["src"] is not None else None,
                    cue_hold=choice["duration"],
                )
                and card["kind"] == "title-card"
            ):
                title_end = float(out[-1]["out1"])
    asked = next((a for a in board["title-card"] if not a.get("plugin")), None) if board else None
    if board is not None:
        tc = _as_asked(ctx, asked)
    opening = _opening(edl)
    if tc.get("template") and tc.get("title"):
        src = to_take(pieces, opening)
        th = tc.get("hold")
        put = add if asked is None else partial(add_asked, asked)
        if (
            put(
                "title-card",
                tc["template"],
                {"title": tc["title"], "subtitle": tc.get("subtitle", "")},
                opening,
                "start" if not opening else "after the cold open",
                {"t": round(src, 6)} if src is not None else None,
                cue_hold=float(th) if th else None,
            )
            and out
            and out[-1]["kind"] == "title-card"
        ):
            title_end = float(out[-1]["out1"])

    lt = ctx.p("graphics.lower_third") or {}
    if extra and lt.get("template") and lt.get("at", "first_sentence") in ("first_sentence", "after_title"):
        title = lt.get("title") or ctx.p("brand_values.name") or ""
        after = title_end if lt.get("at") == "after_title" else 0.0
        starts = [(t, int(s["id"])) for s in sents if (t := sentence_start(s)) is not None and t >= after - 1e-6]
        first = min(starts, default=None)
        if not title:
            skipped.append({"kind": "lower-third", "reason": "no title (graphics.lower_third.title or brand name)"})
        else:
            add(
                "lower-third",
                lt["template"],
                {"title": title, "subtitle": lt.get("subtitle", "")},
                first[0] if first else None,
                "first sentence",
                {"sid": first[1]} if first else None,
            )

    if extra and ctx.p("graphics.chapter_cards", False):
        plan = (_read(ctx, "plan", {}) or {}).get("chapters") or []
        kept = {int(x) for x in edl.get("kept_sentences") or []}
        for i, ch in enumerate(edl.get("chapters") or [], 1):
            if float(ch["t"]) > opening + 0.5:  # the first chapter opens the video
                add(
                    "chapter-card",
                    f"chapter-card/{style}",
                    {"eyebrow": f"Chapter {i}", "title": ch["title"]},
                    float(ch["t"]),
                    f"chapter {i}",
                    {"sid": psid} if (psid := plan_sentence(ch, plan, kept)) is not None else None,
                )

    links = ctx.p("graphics.links") or {}
    if extra and ctx.p("graphics.link_cards", False) and links:
        mentions = sorted((t, phrase) for phrase in links for t in mentions_of(phrase))
        gap, last, shown = float(ctx.p("graphics.min_gap", 20.0)), None, set()
        for t, phrase in mentions:
            if phrase in shown or (last is not None and t - last < gap):
                continue
            ln = links[phrase] or {}
            params = {"label": ln.get("label") or phrase, "url": _display_url(ln.get("url", ""))}
            src = to_take(pieces, t)
            anchor = {"t": round(src, 6)} if src is not None else None
            if add(
                "link-card", f"link-card/{style}", params, t, f"link {phrase!r}", anchor
            ):  # a skipped mention waits for the next
                shown.add(phrase)
                last = t
        for phrase in links:
            if phrase not in shown:
                said = any(p == phrase for _, p in mentions)
                why = "no mention could be shown (min_gap, end of the video)" if said else "never said in the edit"
                skipped.append({"kind": "link-card", "reason": f"link {phrase!r}: {why}"})

    callouts = ctx.p("graphics.callouts") or {}
    for card in board["callout"] if board else []:
        own = _as_asked(ctx, card)
        template, ch = own["template"], own.get("hold")
        add_asked(card, template.split("/", 1)[0], template, {"title": card["text"], "subtitle": card["sub"]}, card["t"],
                  "approved card", {"t": round(card["src"], 6)} if card["src"] is not None else None,
                  cue_hold=float(ch) if ch else None)  # fmt: skip
    if callouts and board is None:  # a stat card (or any template) at the first mention of each phrase that can be shown
        for phrase, co in callouts.items():
            co = co or {}
            template = str(co.get("template") or f"stat-card/{style}")
            kind = template.split("/", 1)[0]
            params = {"title": co.get("title", ""), "subtitle": co.get("subtitle", "")}
            ch = co.get("hold")
            if co.get("at") is not None:  # at a moment of the recording, not a phrase: footage with little speech
                at = float(co["at"])
                t_out = to_output(pieces, at)
                if t_out is None:
                    skipped.append({"kind": kind, "reason": f"callout {phrase!r}: {at:g} s of the recording is not in the edit"})
                else:
                    add(kind, template, params, t_out, f"callout {phrase!r} at {at:g} s", {"t": round(at, 6)},
                        cue_hold=float(ch) if ch else None)  # fmt: skip
                continue
            times = mentions_of(phrase)
            for t in times:
                src = to_take(pieces, t)
                anchor = {"t": round(src, 6)} if src is not None else None
                if add(kind, template, params, t, f"callout {phrase!r}", anchor, cue_hold=float(ch) if ch else None):
                    break
            if not times:
                skipped.append({"kind": kind, "reason": f"callout {phrase!r}: never said in the edit"})

    for phrase, q in (
        (ctx.p("graphics.quotes") or {}) if extra else {}
    ).items():  # a pulled quote at the first sentence that says it
        q = q or {}
        template = str(q.get("template") or f"quote-card/{style}")
        kind = template.split("/", 1)[0]
        times = mentions_of(phrase)
        if not times:
            skipped.append({"kind": kind, "reason": f"quote {phrase!r}: never said in the edit"})
            continue
        n = int(((load_spec(resolve(template)).get("params") or {}).get("title") or {}).get("maxLength") or 0)
        qh = q.get("hold")
        for t in times:
            sent = next((s for s in sents if holds(s, t)), None)
            if sent is None:
                continue
            sid, title = int(sent["id"]), str(q.get("title") or "").strip() or str(sent.get("text") or "").strip()
            why = f"quote {phrase!r}: sentence {sid}"
            if n and len(title) > n:
                skipped.append({"kind": kind, "reason": f"{why}: {len(title)} characters, the card holds {n}; set a title"})
                break
            t0 = _sentence_start(sents, pieces, sid)
            if add(kind, template, {"title": title, "subtitle": q.get("subtitle", "")}, t0, why, {"sid": sid, "k": 0},
                   cue_hold=float(qh) if qh else None):  # fmt: skip
                break

    ec = ctx.p("graphics.end_card") or {}
    es = (ctx.p("graphics.end_screen") or {}) if extra else {}
    asked = next(iter(board["end-card"]), None) if board else None
    if board is not None:
        ec = _as_asked(ctx, asked)
    end_hold, screen = hold, None
    if str(es.get("layout") or "none") != "none":  # a YouTube end screen takes the end card's place (#273)
        if ec.get("template") and ec.get("title"):
            named = {"ask": asked["key"]} if asked else {}
            skipped.append({"kind": "end-card", "reason": f"end: {END_SCREEN_REPLACES}", **named})
        ec = {"template": END_SCREEN_TEMPLATE, "title": es.get("title") or "", "subtitle": es.get("subtitle") or ""}
        end_hold = float(es.get("hold") or 12.0)
        screen = {k: es.get(k, d) for k, d in (("layout", "none"), ("side", "auto"), ("background", "auto"))}
        if (length := master_runtime(edl)) < MIN_VIDEO_S:
            skipped.append({"kind": "end-card", "reason": f"end screen: {END_SCREEN_SHORT} ({length:.1f} s)"})
            ec = {}
    # the card (or end screen) waits for the last word's release (the cut's tail beat, ``end_card_at``) and runs on over
    # the held last picture the cut reserved for it (``tail_pad_s``)
    end_at, start_at = end_card_window(edl, ow)
    if screen and ec and (room := end_at - start_at) < END_SCREEN_MIN_S - 1e-6:
        # never over speech: an end screen too short for YouTube's 5 s is no end screen, and the video ends cleanly
        skipped.append({"kind": "end-card", "reason": f"end screen: {END_SCREEN_NO_ROOM} ({max(0.0, room):.2f} s)"})
        ec = {}
    if ec.get("template") and (ec.get("title") or screen):
        put = add if asked is None or screen else partial(add_asked, asked)
        if (
            put(
                "end-card",
                ec["template"],
                {"title": ec["title"], "subtitle": ec.get("subtitle", "")},
                start_at,
                "end screen" if screen else "end",
                {"end": True},
                end_at=end_at,
                cue_hold=min(end_hold, max(0.0, end_at - start_at)),
            )
            and out
            and out[-1]["kind"] == "end-card"
        ):
            out[-1]["want"] = {"title": str(ec["title"]), "subtitle": str(ec.get("subtitle") or "")}
            if screen:
                out[-1]["end_screen"] = screen

    at_sid: dict[int, int] = {}  # cards per sentence so far, in edits.json order: two cards at one sentence differ
    for o in edits.get("overlays") or []:
        kind = str(o.get("kind") or "lower-third")
        params = dict(o.get("params") or {})
        template = str(params.pop("template", "") or f"{kind}/{style}")
        if "url" in params:
            params["url"] = _display_url(params["url"])
        sid = int(o["sid"])
        k = at_sid.get(sid, 0)
        at_sid[sid] = k + 1
        anchor = {"sid": sid, "k": k}
        add(kind, template, params, _sentence_start(sents, pieces, sid), f"edits.json sentence {sid}", anchor)

    if extra and ctx.p("graphics.subscribe", False) and not any(c["kind"] == "subscribe" for c in out):
        kept = {int(sid) for sid in edl.get("kept_sentences") or []}
        subscribe_sents = [s for s in sents if int(s["id"]) in kept] if "kept_sentences" in edl else sents
        picked, why = _subscribe_cue(ctx, runtime, pieces, subscribe_sents, out, (ow, timing) if batch else None)
        if picked is None:
            skipped.append({"kind": "subscribe", "reason": why})
        else:
            add("subscribe", "subscribe/clean", {}, picked["t"], why, picked["anchor"])

    explicit = board is not None and any(
        a.get("plugin_phrases") or a.get("kind") == "phrase-card" for a in pins.asks(ctx, "graphics")
    )
    if not explicit and extra and ctx.p("graphics.phrase_cards", False):
        _phrase_cards(ctx, add, out, skipped, edl, ow, sents, pieces, f"phrase-card/{style}", opening, timing)

    out.sort(key=lambda c: (c["f0"], c["kind"]))
    for i, c in enumerate(out):
        c["id"] = f"gfx-{i:03d}-{c['kind']}"
    return out, skipped


def _phrase_cards(
    ctx: Ctx,
    add: Any,
    out: list[dict],
    skipped: list[dict],
    edl: dict,
    ow: list,
    sents: list[dict],
    pieces: list[Piece],
    template: str,
    opening: float,
    timing: dict | None = None,
) -> None:
    """One spoken-phrase card per section (``graphics.phrase_cards``, `rushes.phrase_cards`): the key phrase of its most
    salient kept sentence, its word groups timed to the spoken words. A phrase whose window meets another card waits for
    the section's next sentence; a section without one records why."""
    fps = output_fps(edl)
    from PIL import ImageFont  # noqa: PLC0415

    tdir = resolve(template, _brand_templates(ctx))
    spec = load_spec(tdir)
    face = None
    available = 0.0
    if tdir == BUILTIN_DIR / "phrase-card" / "clean":
        # Match the single-line template at its 1080 design scale, including both 30 px insets.
        width, height = int(ctx.p("render.width")), int(ctx.p("render.height"))
        box = spec["box"]
        pixels, _ = box_pixels((box["w"], box["h"]), width, height)
        available = pixels * 1080 / min(width, height) - 60
        family, folder = ctx.p("brand_values.font"), ctx.p("brand_values.font_dir")
        path = font_file(family, True, str(folder)) if family and folder else None
        face = ImageFont.truetype(path or str(BOLD), 50)
    max_chars = int(((spec.get("params") or {}).get("title") or {}).get("maxLength") or 36)
    m = spec.get("motion") or {}
    arrive_s = max((float((w or {}).get("duration", 0.0)) for w in (m.get("weights") or {}).values()), default=0.3)
    exit_s = float((m.get("exit") or {}).get("duration", 0.233))
    typ = ctx.p("graphics.type") or {}
    entrance = str(typ.get("entrance") or "words")
    accent = typ.get("accent", "none")
    cps, margin = (
        min(MAX_CPS, float(ctx.p("captions.max_cps", MAX_CPS) or MAX_CPS)),
        float(ctx.p("qa.card_reading_margin_s", 0.3) or 0.0),
    )
    kept = {int(x) for x in edl.get("kept_sentences") or []} if "kept_sentences" in edl else None
    scores = _salience(ctx)
    lines = [str(s.get("text", "")) for s in sents]
    tf = None
    picks = {}
    if timing:
        from ..native.cards import card_phrases
        from ..native.exact import pick

        def python() -> list:
            nonlocal tf
            tf = frequencies(lines)
            return [PC.candidate(line, max_chars, tf) for line in lines]

        choices = pick("card_phrases", lambda: card_phrases(lines, max_chars), python, strict=True)
        picks = {id(s): ph for s, ph in zip(sents, choices, strict=True)}
    else:
        tf = frequencies(lines)
    timed = []
    for s in sents:
        t0, t1 = timing[id(s)][:2] if timing else (to_output(pieces, float(s["t0"])), to_output(pieces, float(s["t1"])))
        if (kept is None or int(s["id"]) in kept) and t0 is not None and t1 is not None:
            timed.append((t0, t1, s))
    for n, (a, b) in enumerate(PC.sections(edl.get("chapters") or [], float(edl["runtime"]), opening), 1):
        here = sorted((x for x in timed if a - 1e-6 <= x[0] < b - 1e-6), key=lambda x: (-scores.get(int(x[2]["id"]), 0.0), x[0]))
        why = "no kept sentence" if not here else f"no sentence holds a phrase of {PC.MIN_WORDS}-{PC.MAX_WORDS} words"
        for t0, t1, s in here:
            sid = int(s["id"])
            ws = [w for w in ow if t0 - 1e-3 <= float(w[0]) <= t1 + 1e-3]
            sentence = str(s.get("text", ""))
            ph = picks[id(s)] if picks else PC.candidate(sentence, max_chars, tf)
            while ph and face and face.getlength(ph.text) > available:
                if tf is None:
                    tf = frequencies(lines)
                ph = PC.candidate(sentence, len(ph.text) - 1, tf)
            idx = PC.locate(ws, ph.words) if ph else None
            if idx is None:
                continue
            said = [ws[i] for i in idx]
            text = " ".join(PC.display(w[2]) for w in said)
            f0, ons, f1 = PC.timing(said, fps, arrive_s, exit_s, len(text) / cps + margin)  # qa's card_reading_time
            clash = next((c for c in out if c["f0"] < f1 and f0 < c["f1"]), None)
            if clash is not None or len(text) > max_chars:
                why = f"the phrase {text!r} would meet the {clash['kind']}" if clash else f"{text!r} is too long"
                continue
            acc = str(accent) if str(accent).isdigit() and int(accent) < len(said) else ""
            params = {"title": text, "onsets": ",".join(str(o / fps) for o in ons), "accent": acc, "entrance": entrance}
            src = to_take(pieces, float(said[0][0]))
            why_cue = f"section {n}: key phrase of sentence {sid}"
            why_cue += f" (salience {scores[sid]:.2f})" if sid in scores else " (no salience: the first sentence with one)"
            anchor = {"t": round(src, 6)} if src is not None else None
            if add("phrase-card", template, params, f0 / fps, why_cue, anchor, cue_hold=(f1 - f0) / fps):
                break
        else:
            skipped.append({"kind": "phrase-card", "reason": f"section {n}: {why}"})


def cues(ctx: Ctx) -> list[dict]:
    """Every graphic cue of the edit (rules, then the edits file), in output order."""
    return _cues(ctx)[0]


# ------------------------------------------------------------------------------------------------- placement
def _overlaps(a: tuple, b: tuple) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _anchor_box(anchor: str, w: float, h: float) -> tuple[float, float, float, float]:
    vert, _, horiz = anchor.partition("-")
    if anchor == "center":
        vert, horiz = "middle", "center"
    x = {"left": MARGIN_X, "right": 1 - MARGIN_X - w}.get(horiz, (1 - w) / 2)
    y = {"top": MARGIN_Y, "bottom": 1 - MARGIN_Y - h}.get(vert, (1 - h) / 2)
    return (x, y, w, h)


def box_pixels(size: Sequence[float], W: int, H: int) -> tuple[int, int]:
    """A template box ``(w, h)`` (shares of a landscape frame) in even pixels on a ``W`` x ``H`` frame.

    On a portrait frame the box keeps the shape it has on a 16:9 frame of the same short side (as wide as the title-safe
    width allows), instead of becoming a narrow, tall box whose text overflows; a full-frame box stays the whole frame.
    """
    sw, sh = float(size[0]), float(size[1])
    if H <= W or (sw >= 1.0 - 1e-9 and sh >= 1.0 - 1e-9):
        return max(2, round(sw * W / 2) * 2), max(2, round(sh * H / 2) * 2)
    w = round(sw * W * 16 / 9 / 2) * 2
    safe = math.floor(W * (1 - 2 * MARGIN_X) / 2) * 2
    return max(2, min(w, safe)), max(2, round(sh * W / 2) * 2)


def full_frame(cue: dict) -> bool:
    """The cue's template box is the whole frame (a full-frame end card)."""
    return float(cue["size"][0]) >= 1.0 - 1e-9 and float(cue["size"][1]) >= 1.0 - 1e-9


def place(
    cue: dict,
    faces: list,
    overlays: list,
    W: int,
    H: int,
    band: Band | None = None,
    notes: list[dict] | None = None,
) -> tuple[float, float, float, float] | None:
    """The first of the cue's anchors whose box (its template size, even pixels, inside title-safe margins) overlaps
    no face (padded by ``FACE_PAD``), no overlay box and not the caption ``band``; None when every anchor is taken. A
    full-frame template (`full_frame`) is the whole frame, whatever lies under it.
    An anchor whose box would enter the band is moved clear of it first (`caption_band.clear_of`: slid beside it, or
    lifted to sit just above it; never shrunk, the card is drawn at its template size); each move that wins is
    appended to ``notes`` (``anchor``, ``how``, ``from``, ``to``). Boxes are ``(x, y, w, h)`` normalised to the frame."""
    w_px, h_px = box_pixels(cue["size"], W, H)
    w, h = min(1.0, w_px / W), min(1.0, h_px / H)
    if full_frame(cue):  # a full-frame card replaces the picture: nothing to keep clear of
        return (0.0, 0.0, 1.0, 1.0)
    blocked = [(f[0] - FACE_PAD, f[1] - FACE_PAD, f[2] + 2 * FACE_PAD, f[3] + 2 * FACE_PAD) for f in faces]
    blocked += [tuple(o) for o in overlays]
    for a in cue.get("anchors") or ["bottom-left"]:
        x, y, _, _ = _anchor_box(a, w, h)
        x_px, y_px = round(x * W), round(y * H)
        box0 = (x_px / W, y_px / H, w, h)
        cleared, how = clear_of(box0, band, top=MARGIN_Y, left=MARGIN_X, right=1 - MARGIN_X)
        if cleared is None:
            continue
        box = (round(cleared[0] * W) / W, math.floor(cleared[1] * H) / H, w, h) if how else box0
        if not any(_overlaps(box, b) for b in blocked):
            if how and notes is not None:
                notes.append({"anchor": a, "how": how, "from": box0, "to": box})
            return box
    return None


def _faces(
    ana: dict,
    pieces: list[Piece],
    out0: float,
    out1: float,
    segs: list | None = None,
    *,
    held: bool = False,
    samples: list | None = None,
) -> list[tuple]:
    """Face boxes of the main rush shown between output times ``out0`` and ``out1`` (analyze face track); ``segs``,
    the base picture's camera moves, put each box where the moved frame shows it."""
    rush = (ana.get("rushes") or {}).get("main") or {}
    # A cue can begin beyond the last piece. Include the final sample interval of the held shot.
    start = out0 - 0.5
    if held and pieces and out1 > pieces[-1].out1:
        start = min(start, pieces[-1].out1 - 1 / float(ana.get("fps") or 1))
    boxes = []
    for s in (rush.get("faces") or []) if samples is None else samples:
        if not s.get("box"):
            continue
        t = to_output(pieces, float(s["t"]))
        if t is None or not start <= t <= out1 + 0.5:
            continue
        box = [float(v) for v in s["box"]]
        if segs:
            p = next((p for p in pieces if p.src0 <= float(s["t"]) < p.src1), None)
            if p is not None:
                rate = p.frames / max(1e-9, p.out1 - p.out0)
                box = moved_box(box, segs, p.f0 + int(round((float(s["t"]) - p.src0) * rate)))
                if box is None:
                    continue
        boxes.append(tuple(box))
    return boxes


def _face_plan(ana: dict, pieces: list[Piece], cues: list[dict], segs: list) -> dict[str, list[tuple]]:
    """Select the observations once for all initial placements. A shorter retry still checks its own interval."""
    from ..native.cards import face_windows
    from ..native.exact import pick

    def boxes(samples: list | None = None) -> dict[str, list[tuple]]:
        return {
            c["id"]: _faces(
                ana,
                pieces,
                c["out0"],
                c["out1"],
                segs,
                held=c["kind"] == "end-card",
                samples=None if samples is None else samples[i],
            )
            for i, c in enumerate(cues)
        }

    def compiled() -> dict[str, list[tuple]] | None:
        rush = (ana.get("rushes") or {}).get("main") or {}
        faces = [s for s in rush.get("faces") or [] if s.get("box")]
        # The end card may begin on a hold. Widen the search to include the last shot.
        windows = [
            (
                min(c["out0"], pieces[-1].out1 - 1 / float(ana.get("fps") or 1))
                if pieces and c["kind"] == "end-card" and c["out1"] > pieces[-1].out1
                else c["out0"],
                c["out1"],
            )
            for c in cues
        ]
        selected = face_windows(faces, windows, pieces)
        return None if selected is None else boxes(selected)

    return pick("face_windows", compiled, boxes, strict=True)


# ------------------------------------------------------------------------------------------------- the stage
_PRIOR_OVERLAY_OWNERS = frozenset({"broll", "cards", "camoverlay"})


def _overlay_files(ctx: Ctx) -> list[Path]:
    """Overlay manifests produced before graphics; later stale manifests must not affect its key."""
    return [f for f in overlays.files(ctx) if f.stem in _PRIOR_OVERLAY_OWNERS]


def _overlay_boxes(ctx: Ctx, out0: float, out1: float) -> list[tuple]:
    """Overlay boxes produced before graphics; later stale manifests must not move cards."""
    return overlays.boxes_between(ctx, out0, out1, owners=_PRIOR_OVERLAY_OWNERS) + _page_lines(ctx, out0, out1)


def _page_lines(ctx: Ctx, out0: float, out1: float) -> list[tuple]:
    """The marked line of every page shown meanwhile (``rushes.pages``): it is what the viewer is asked to read."""
    spans = (_read(ctx, "broll", {}) or {}).get("spans") or []
    rows = [(s, ((s.get("picture") or {}).get("page") or {}).get("line")) for s in spans]
    return [tuple(line) for s, line in rows if line and float(s["out0"]) < out1 and out0 < float(s["out1"])]


def _brand_templates(ctx: Ctx) -> list[str]:
    """The brand's own template folder (``brand_values.templates_dir``), searched before the built-ins."""
    d = ctx.p("brand_values.templates_dir")
    return [str(d)] if d else []


def _inputs(ctx: Ctx) -> list[Path]:
    names = ("edl", "words", "sentences", "analysis", "ingest", "plan", "salience", "broll")
    tpl = sorted(p for p in BUILTIN_DIR.rglob("*") if p.is_file()) + sorted(p for p in FONTS_DIR.rglob("*") if p.is_file())
    others = _overlay_files(ctx)
    fd = ctx.p("brand_values.font_dir")
    brand_fonts = sorted(p for p in Path(fd).iterdir() if p.is_file()) if fd and Path(fd).is_dir() else []
    tpl += [p for d in _brand_templates(ctx) for p in sorted(Path(d).rglob("*")) if p.is_file()]
    brand_fonts += LG.files(ctx.p("graphics.logos"), _logo_home(ctx)) if ctx.p("graphics.enabled", False) else []
    edits = [ctx.take / TAKE_EDITS.removeprefix("<take>/")]
    return [ctx.w(f"{n}.json") for n in names] + [ctx.w("qa-heal.json")] + moves_input(ctx) + edits + others + tpl + brand_fonts


def _blank_head(clip: Path, frames: int, fps: float, min_variance: float, min_edge_density: float) -> int:
    """Frames at the start of a rendered card that show its panel before its content (0: the content is there by the
    third frame, where QA's ``overlays_not_blank`` looks). Found here, the card is trimmed before the render instead of
    failing QA after it. 0 as well when nothing shows in the first second: QA decides about such a card."""
    from .qa import _overlay_frame, content_present, overlay_blank  # noqa: PLC0415 - qa is the heavier module

    if frames <= 3 or not overlay_blank(_overlay_frame(clip, 2, fps), min_variance, min_edge_density):
        return 0
    for k in range(3, min(max(4, round(fps)), frames // 2)):
        if content_present(_overlay_frame(clip, k, fps), min_variance, min_edge_density):
            return k
    return 0


def _blank(ctx: Ctx, clip: Path, k: int, fps: float) -> bool:
    """Whether nobody would see frame ``k`` of a card, or QA would call it blank."""
    from .qa import _overlay_frame, overlay_blank  # noqa: PLC0415 - qa is the heavier module

    frame = _overlay_frame(clip, k, fps)
    least = float(ctx.p("qa.overlay_min_variance", 20.0)), float(ctx.p("qa.overlay_min_edge_density", 0.004))
    return (frame.shape[2] == 4 and frame[..., 3].max() < 8) or overlay_blank(frame, *least)


def _trim_clip(clip: Path, head: int, tail: int, frames: int, fps: float) -> int:
    """Remove blank edge frames while preserving the alpha clip, losslessly (``LOSSLESS``: the card keeps its one lossy
    encode, the engine's). The output is conformed to the exact rate: without it the container ends at the start of the
    last frame, and at many lengths readers drop that frame."""
    end = frames - tail
    if head < 0 or tail < 0 or end <= head:
        return 0
    tmp = clip.with_name(f"{clip.stem}.trim.mov")
    run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            clip,
            "-vf",
            f"trim=start_frame={head}:end_frame={end},setpts=PTS-STARTPTS,{cfr_filter(fps)}",
            "-an",
            *LOSSLESS,
            tmp,
        ]
    )
    put_in_place(tmp, clip)
    return end - head


def _extra_for(c: dict, extra: dict, warn: Callable[[str], None] = log, *, accent_text: bool = False) -> dict:
    """``extra`` for one cue, its brand colours checked against the template like the template lint does.

    The brand card colour (``colors.card``) becomes the template's surface, keeping the template's own transparency
    when it has no alpha byte of its own, unless the template's text reads under the lint's contrast on it (the
    template's surface is kept). The brand accent is dropped (the template's own kept) when the template paints text in
    the accent and it reads under that contrast against the surface in use. Each colour kept out is passed to ``warn``."""
    brand = extra.get("colors") or {}
    if not brand:
        return extra
    colors = brand_colors(Path(c["template_dir"]), brand, c["id"], c["template"], warn, accent_text=accent_text)
    rest = {k: v for k, v in extra.items() if k != "colors"}
    return rest | ({"colors": colors} if colors else {})


def _backdrop(ctx: Ctx, fps: float, W: int, H: int, memo: dict) -> tuple[Path, dict] | None:
    """The LUMEN loop for full-frame cards (``graphics.backdrop = "lumen"``), drawn once per run in the brand colours
    (``brand_values.accent_color``, ``outline_color``) and cached in ``work/generate/lumen``; None (plain surface) with
    a ``notice`` when LUMEN is not installed or cannot draw."""
    if "loop" in memo:
        return memo["loop"]
    settings = lumen.settings_from(ctx)
    brand = ctx.profile.section("brand_values")
    colours = [str(brand[k]) for k in ("accent_color", "outline_color") if brand.get(k)]
    try:
        seed = lumen.seed_of(settings, str(brand.get("name") or "rushes"))
        memo["loop"] = lumen.loop(settings, (W, H), fps, seed, colours, ctx.w("generate") / "lumen")
        if msg := closed.warning("graphics", str(memo["loop"][1].get("network_why") or "")):
            log(f"WARNING: {msg}")
            ctx.events.notice("warning", msg, fix=closed.WARNING_FIX)
        log(f"graphics: LUMEN backdrop {memo['loop'][1]['model']} seed {seed}, {memo['loop'][1]['frames']} frames per loop")
    except (lumen.LumenError, OSError, ValueError) as e:
        memo["loop"] = None
        msg = f"graphics: no LUMEN backdrop ({e}); full-frame cards keep their plain surface"
        log(f"WARNING: {msg}")
        ctx.events.notice("warning", msg, fix=lumen.INSTALL_CMD)
    return memo["loop"]


def _end_screen(
    ctx: Ctx, c: dict, faces: list[tuple], fps: float, W: int, H: int, memo: dict
) -> tuple[dict, tuple[Path, dict] | None]:
    """The end screen's choices for cue ``c`` (``graphics.end_screen``): the element areas (`rushes.endscreen`, the
    video element on the side that keeps the speaker's face clear), the sign-off band above them and the background.

    ``background = auto`` is the LUMEN backdrop when ``graphics.backdrop = "lumen"``, else the last shot under a soft
    grade. Over the last shot, a face that would sit under the element areas (more than ``END_SCREEN_FACE_MAX`` of it,
    on either side) is hidden: by the LUMEN backdrop when it is installed, else by the template's plain surface. A
    LUMEN backdrop that cannot draw falls back the same way, with its notice. Returns the record and the LUMEN loop."""
    es = c["end_screen"]
    side, ss, cover = end_screen_slots(str(es["layout"]), str(es.get("side") or "auto"), faces, W, H)
    bg = str(es.get("background") or "auto")
    why = f"graphics.end_screen.background = {bg}"
    if bg == "auto":
        bg = "lumen" if ctx.p("graphics.backdrop", "plain") == "lumen" else "last_shot"
        why = f"auto: graphics.backdrop = {ctx.p('graphics.backdrop', 'plain')}"
    if bg == "last_shot" and cover > END_SCREEN_FACE_MAX:
        bg = "lumen" if lumen.status(lumen.settings_from(ctx))["ok"] else "surface"
        why = f"{cover:.0%} of the face would sit under the end-screen elements over the last shot"
    bd = _backdrop(ctx, fps, W, H, memo) if bg == "lumen" else None
    if bg == "lumen" and bd is None:
        bg = "surface" if cover > END_SCREEN_FACE_MAX else "last_shot"
        why += "; LUMEN could not draw"
    b = end_screen_band(str(es["layout"]), W, H)
    rec = {
        "layout": es["layout"],
        "side": side,
        "background": bg,
        "background_why": why,
        "slots": [slot_norm(s, W, H) for s in ss],
        "text_band": {"x": round(b[0], 6), "y": round(b[1], 6), "w": round(b[2], 6), "h": round(b[3], 6)},
        "face_under_slots": round(cover, 4),
        "frame": [W, H],
        "band_param": ",".join(f"{v:.4f}" for v in b),
    }
    log(f"graphics: end screen {es['layout']}, video {side}, background {bg} ({why})")
    ctx.events.decided(
        "end screen",
        why,
        chosen={"layout": es["layout"], "side": side, "background": bg, "face_under_slots": round(cover, 4)},
        criteria=["face clear of the element areas", "graphics.end_screen.side", "graphics.end_screen.background"],
    )
    return rec, bd


def _see_through(surface: str) -> str:
    """The template's surface colour at `BACKDROP_SURFACE_ALPHA` of its own opacity, as ``#rrggbbaa``."""
    m = re.fullmatch(r"#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?", str(surface or ""))
    rgb, alpha = (m.group(1), int(m.group(2) or "ff", 16)) if m else ("0f1216", 255)
    return f"#{rgb.lower()}{round(alpha * BACKDROP_SURFACE_ALPHA):02x}"


def _slot_alpha(clip: Path, frame: int, slots: list[dict], W: int, H: int) -> float:
    """Lowest alpha (0-1) of ``clip``'s frame ``frame`` over the element areas ``slots`` (normalised boxes): how much of
    the picture under them the end screen hides. 0.0 when the frame cannot be read."""
    import numpy as np  # noqa: PLC0415

    w, h = max(16, W // 8), max(9, H // 8)
    try:
        buf = run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-i",
                clip,
                "-map",
                "0:v:0",
                "-vf",
                # Alpha is full-range even for limited-range ProRes colour. FFmpeg 6 inherits the colour range here.
                f"select=eq(n\\,{int(frame)}),alphaextract,scale={w}:{h}:flags=area:in_range=full:out_range=full",
                "-frames:v",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "-",
            ],
            capture_output=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return 0.0
    if len(buf) < w * h:
        return 0.0
    a = np.frombuffer(buf[: w * h], np.uint8).reshape(h, w)
    low = 1.0
    for s in slots:
        x0, y0 = int(math.floor(s["x"] * w)), int(math.floor(s["y"] * h))
        x1, y1 = int(math.ceil((s["x"] + s["w"]) * w)), int(math.ceil((s["y"] + s["h"]) * h))
        cut = a[max(0, y0) : min(h, y1), max(0, x0) : min(w, x1)]
        if cut.size:
            low = min(low, float(cut.min()) / 255.0)
    return low


def _over_backdrop(clip: Path, loop: Path, frames: int, fps: float, W: int, H: int) -> None:
    """Composite the card clip over the LUMEN loop (scaled to the frame, repeated from its first frame as often as the
    cue needs: the loop is seamless) into the same clip, exactly ``frames`` long, losslessly (``LOSSLESS``)."""
    tmp = clip.with_name(f"{clip.stem}.backdrop.mov")
    graph = (
        f"[0:v]scale={W}:{H}:flags=lanczos,setsar=1,format=yuva444p10le[b];"
        "[1:v]setsar=1[c];[b][c]overlay=format=auto,format=yuva444p10le"
    )
    run(
        ["ffmpeg", "-v", "error", "-y", "-stream_loop", "-1", "-r", fps_arg(fps), "-i", loop, "-i", clip]
        + ["-filter_complex", graph, "-frames:v", str(frames), "-an", *LOSSLESS, tmp]
    )
    put_in_place(tmp, clip)


def _record(ctx: Ctx, doc: dict) -> None:
    write_artifact(ctx.w("graphics.json"), "graphics", doc)


@stage(
    "graphics",
    edits=("graphics", "overlays", "redact?"),
    version=13,
    reads=[
        "plugins.allow",
        *("graphics", "brand_values", "render.width", "render.height", "generate.providers", "cut.voice_lead_frames"),
        "qa.overlay_margin",
        *("qa.overlay_min_variance", "qa.overlay_min_edge_density", "qa.card_reading_margin_s", "captions.max_cps"),
        *BAND_KEYS,
    ],
    inputs=_inputs,
    outputs=["work/graphics.json"],
    engine="graphics",
    tool="ffmpeg",
    needs=[
        *(f"work/{n}.json" for n in ("edl", "words", "sentences", "analysis", "ingest", "plan", "salience", "broll", "moves")),
        "work/qa-heal.json",
        *(f"work/overlays/{o}.json" for o in sorted(_PRIOR_OVERLAY_OWNERS)),  # only the earlier owners (not chapterstrip)
    ],
    writes=["work/followed/graphics.json", "work/graphics/**", "work/overlays/graphics.json", "work/generate/lumen/**"],
)
def graphics(ctx: Ctx) -> None:
    """Designed cards (lower third, link, chapter, end) as alpha clips placed clear of the face and other overlays, and
    the credit line over credited footage (``graphics.credit``)."""
    doc = _cards(ctx)
    if ctx.p("graphics.enabled", False) and (rec := _credit(ctx, doc["cues"])) is not None:
        doc["credit"] = rec
    if ctx.p("graphics.logos") and ctx.p("graphics.enabled", False):
        doc["logos"] = _logos(ctx)
    stopped = plugin_draw.results(doc, pins.asks(ctx, "graphics"))
    _record(ctx, doc)
    _follow_board(ctx, doc)
    if stopped and not ctx._shared.get("storyboard"):  # the run gate reports the part and offers choices
        raise StageFailed(
            stopped[0],
            kind="gate_failed",
            fix="Retry or choose Keep the recording in the storyboard.",
            detail="The approved plugin could not draw this part.",
        )


def _logo_home(ctx: Ctx) -> Path:
    return LG.folder(str(ctx.p("graphics.logo_dir", "") or ""), ctx.profile.path.parent)


def _safe_edges(zone: tuple, W: int, H: int) -> tuple[float, float, float, float]:
    """Keep both title and platform margins, rounded inward to even pixels."""
    left = math.ceil(max(MARGIN_X, zone[0]) * W / 2) * 2 / W
    top = math.ceil(max(MARGIN_Y, zone[1]) * H / 2) * 2 / H
    right = math.floor(min(1 - MARGIN_X, zone[2]) * W / 2) * 2 / W
    bottom = math.floor(min(1 - MARGIN_Y, zone[3]) * H / 2) * 2 / H
    return left, top, right, bottom


def _logos(ctx: Ctx) -> dict:
    """The logos of ``graphics.logos`` (`rushes.logos`), each once at the first mention that has room for it: beside the
    speaker, clear of the face, the captions, the other overlays and the text of the B-roll."""
    from .qa import overlay_layout  # noqa: PLC0415

    edl = read_artifact(ctx.w("edl.json"), "edl")
    fps = output_fps(edl)
    pieces, runtime = from_dicts(edl["pieces"], fps), float(edl["runtime"])
    W, H = int(ctx.p("render.width")), int(ctx.p("render.height"))
    overrides = (ctx.edits() if (ctx.take / "edits.json").exists() else {}).get("graphics") or []
    logos = LG.registered(ctx.p("graphics.logos"), _logo_home(ctx))
    from ..native.cards import logo_mentions
    from ..native.exact import mode, pick

    words = _read(ctx, "words", [])

    def python() -> tuple:
        missed: dict[str, str] = {}
        return LG.mentions(words_in_pieces(words, pieces), logos, missed), missed

    said, missed = pick("logo_mentions", lambda: logo_mentions(words, pieces, logos), python, strict=True)
    segs, band = load_segments(ctx), reserved(ctx, "graphics")
    text = _BrollText(ctx) if ctx.p("graphics.avoid_text", True) else None
    registered = overlays.floating(overlays.load(ctx, owners={"graphics"}))
    zone, boxes = overlay_layout(registered, W, H, float(ctx.p("qa.overlay_margin", 0.02)), list(ctx.profile.platforms.values()))
    taken = [(o["out0"], o["out1"], box) for o, box in boxes if o["kind"] != LG.KIND]
    left, top, right, bottom = _safe_edges(zone, W, H)
    shown: list[dict] = []
    skipped: list[dict] = []

    def leave(logo: dict, why: str, fix: str = "") -> None:
        skipped.append({"name": logo["name"], "reason": why})
        log(f"{'WARNING: ' if fix else ''}graphics: logo {logo['name']!r} not shown: {why}")
        if fix:
            ctx.events.notice("warning", f"graphics: the logo of {logo['name']} is not shown: {why}", fix=fix)

    def interval(t: float) -> tuple[int, int, float, float]:
        f0 = math.ceil(t * fps - 1e-6)
        f1 = min(round(runtime * fps), f0 + round(float(ctx.p("graphics.logo_hold", 3.0)) * fps))
        return f0, f1, round(f0 / fps, _NDIGITS), round(f1 / fps, _NDIGITS)

    face_plan = None
    if mode() != "off":
        times = {str(t): t for rows in said.values() for t, _ in rows}
        windows = []
        for key, t in times.items():
            _, _, start, end = interval(t)
            windows.append(dict(id=key, kind=LG.KIND, out0=start, out1=end))
        if windows:
            face_plan = _face_plan(_read(ctx, "analysis", {}), pieces, windows, segs)

    for logo in sorted(logos, key=lambda x: said[x["name"]][:1] or [(math.inf, "")]):
        rows = said[logo["name"]]
        if not rows:
            leave(logo, missed.get(logo["name"], "its name is not said in the edit"))
            continue
        if logo["problem"]:
            leave(
                logo,
                logo["problem"],
                "put the picture in graphics.logo_dir, and a <name>.licence.txt that says why you may show it",
            )
            continue
        try:
            plate = LG.card(logo["path"], W, H)
        except Exception as e:  # noqa: BLE001 - a damaged picture fails in a dozen ways (SyntaxError for its camera data)
            leave(logo, f"{logo['path'].name} does not open ({e or type(e).__name__})", "use a PNG with a transparent ground")
            continue
        w, h, why = plate.width / W, plate.height / H, ""
        for t, phrase in rows:
            f0, f1, out0, out1 = interval(t)
            src = to_take(pieces, t)
            if (_override(overrides, LG.KIND, {"t": round(src, 6)} if src is not None else None) or {}).get("hide"):
                why = "you took it out in Review"
                break
            if f1 - f0 < round(LG.MIN_S * fps):
                why = why or "the video ends right after its name"
                continue
            boxes_here = (
                face_plan[str(t)] if face_plan is not None else _faces(_read(ctx, "analysis", {}), pieces, out0, out1, segs)
            )
            faces = [(x - FACE_PAD, y - FACE_PAD, a + 2 * FACE_PAD, b + 2 * FACE_PAD) for x, y, a, b in boxes_here]
            others = _overlay_boxes(ctx, out0, out1) + [b for a, z, b in taken if a < out1 and out0 < z]
            others += [b for _, _, b in text.blocks(out0, out1)] if text is not None else []
            box = None
            for x, y, _, _ in LG.beside(faces, w, h, (left, top, right, bottom)):
                at = (round(x * W / 2) * 2 / W, round(y * H / 2) * 2 / H, w, h)
                cleared, how = clear_of(at, band, top=top, left=left, right=right)
                if cleared is None:
                    continue
                at = (math.floor(cleared[0] * W) / W, math.floor(cleared[1] * H) / H, w, h) if how else at
                if at[0] >= left and at[1] >= top and not any(_overlaps(at, b) for b in faces + others):
                    box = at
                    break
            if box is None:
                why = "no place clear of the face, the captions and the other overlays"
                continue
            oid, clip = f"logo-{len(shown):03d}", ctx.w(DIR) / f"logo-{len(shown):03d}.mkv"
            clip.parent.mkdir(parents=True, exist_ok=True)
            LG.clip(plate, f1 - f0, fps, str(fps_arg(fps)), clip)
            if (got := count_frames(clip)) != f1 - f0:
                raise StageFailed(f"{clip.name}: {got} frames, the logo needs {f1 - f0}", kind="gate_failed", reportable=True,
                                  detail="A processed clip no longer matches the length of the original.")  # fmt: skip
            overlays.register(ctx, oid, LG.KIND, out0, out1, box, clip, Z, reason=f"logo: {logo['name']} is named")
            taken.append((out0, out1, box))
            shown.append(
                {"id": oid, "name": logo["name"], "file": logo["path"].name, "phrase": phrase, "licence": str(logo["note"]["licence"]),
                 "src": None if src is None else round(src, 6), "out0": out0, "out1": out1, "frames": f1 - f0,
                 "box": dict(zip("xywh", box)), "clip": str(clip)}
            )  # fmt: skip
            why = ""
            break
        if why:
            leave(logo, why)
    log(f"graphics: {len(shown)} logo(s) shown, {len(skipped)} not")
    return LG.record(shown, skipped)


def _credit(ctx: Ctx, cards: list[dict]) -> dict | None:
    """Draw the ``graphics.credit`` line and register it over every interval credited footage is on screen (or the
    whole video, ``when = "always"``), at the right of the top or bottom title-safe edge, clear of the caption band
    (`caption_band.clear_of`) and of the boxes of other overlays shown meanwhile (it takes the left side, else that
    interval is skipped with the reason, and qa's ``credit_shown`` gate fails). Footage of a public library shows a line
    of its own over its span (``graphics.credit.found``). None with nothing to credit."""
    from .broll import load_spans  # noqa: PLC0415

    cfg = CR.config(ctx.p("graphics.credit", {}))
    bdoc = _read(ctx, "broll", {}) or {}
    spans = load_spans(ctx)
    own = CR.found(spans, bdoc.get("sources") or {}, bdoc.get("within")) if cfg["found"] else []
    if not cfg["text"] and not own:
        return None
    edl = read_artifact(ctx.w("edl.json"), "edl")
    fps, runtime = output_fps(edl), float(edl["runtime"])
    H = int(ctx.p("render.height"))
    plan: list[CR.Interval] = []
    if not cfg["text"]:
        pass
    elif cfg["when"] == "always":
        plan = [(0.0, runtime, ("always",))] if runtime > 0 else []
    else:
        plan = CR.needed(spans, bdoc.get("inserts") or {}, runtime, bool(cfg["main"]), gap=1.5 / fps)
    px = CR.text_size(float(cfg["size"]), H)
    rec: dict[str, Any] = {k: cfg[k] for k in ("text", "place", "when", "main")} | {"text_px": px, "shown": [], "skipped": []}
    if own:
        rec["found"] = [{"insert": name, "text": text} for _, _, name, text in own]
    if not plan and not own:
        rec["reason"] = "no credited footage on screen (no insert with credit = true, graphics.credit.main = false)"
        log(f"graphics: credit: {rec['reason']}")
        return rec
    if plan:
        _credit_line(ctx, cards, rec, cfg["text"], "credit.png", plan)
    for k, (a, b, name, text) in enumerate(own):
        _credit_line(ctx, cards, rec, text, f"credit-found-{k:02d}.png", [(a, b, (name,))], of=name)
    log(f"graphics: credit shown over {len(rec['shown'])} interval(s), {len(rec['skipped'])} skipped")
    return rec


CREDIT_MAX_H = 0.35  # share of the frame's height the line of a found picture may take


def _credit_line(
    ctx: Ctx, cards: list[dict], rec: dict, text: str, name: str, plan: list[CR.Interval], of: str | None = None
) -> None:  # fmt: skip
    """Draw one credit line and register it over its intervals; where it shows and where it cannot goes into ``rec``.
    ``of``: the found picture it credits. Such a line is owed, so it takes as many rows as the frame needs, and where its
    corner is taken the next free place along the edges."""
    from .qa import safe_zone  # noqa: PLC0415

    W, H, px = int(ctx.p("render.width")), int(ctx.p("render.height")), rec["text_px"]
    zone = safe_zone(W, H, float(ctx.p("qa.overlay_margin", 0.02)), list(ctx.profile.platforms.values()))
    left, top, right, bottom = edges = _safe_edges(zone, W, H)
    wide, high = round(W * (right - left)), round(H * (bottom - top))
    drawn = text if of is None else CR.wrap(text, px, wide)
    w, h = CR.measure(drawn, px)
    if w > wide or h > min(H * (MARGIN_Y * 2 if of is None else CREDIT_MAX_H), high):
        why = f"the credit of {of} takes {w} x {h} px at {px} px, too much of the frame"
        fix = "make graphics.credit.size smaller, or show another picture there"
        if of is None:
            why = "The credit does not fit inside the title-safe width and height."
            fix = "shorten graphics.credit.text"
        rec["skipped"] += [{"t0": round(a, 3), "t1": round(b, 3), "sources": list(s), "reason": why} for a, b, s in plan]
        log(f"WARNING: graphics: {why}")
        ctx.events.notice("warning", f"graphics: credit not shown: {why}", fix=fix, video_t=plan[0][0])
        return
    clip = ctx.w(DIR) / name
    CR.draw(drawn, px, clip)
    band = reserved(ctx, "graphics")
    vert = str(rec["place"])
    below = [o for o in overlays.load(ctx, _PRIOR_OVERLAY_OWNERS) if o.get("layer") == "base" and o.get("fade")]
    for i, (a, b, src) in enumerate(plan, len(rec["shown"]) + len(rec["skipped"])):
        others = _overlay_boxes(ctx, a, b) + [
            tuple(c["box"][k] for k in ("x", "y", "w", "h")) for c in [*cards, *rec["shown"]] if c["out0"] < b and a < c["out1"]
        ]
        box = None
        for spot, box0 in _credit_spots(vert, w / W, h / H, edges, [] if of is None else others, stacked=of is not None):
            moved_box, how = clear_of(box0, band, top=top, left=left, right=right)
            if moved_box is not None and not any(_overlaps(moved_box, o) for o in others):
                if how:
                    moved(ctx, f"credit line {i} ({spot})", how, box0, moved_box, band)
                box = moved_box
                break
        if box is None:
            why = "no place at the top or bottom edge clear of the caption band and the other overlays"
            rec["skipped"].append({"t0": round(a, 3), "t1": round(b, 3), "sources": list(src), "reason": why})
            log(f"WARNING: graphics: credit {a:.2f}-{b:.2f}s not shown: {why}")
            continue
        oid = f"credit-{i:03d}"
        credit = None if of is None else {"insert": of, "text": text}
        # over one shot the line comes and goes with it, never at full strength over a shot that is leaving
        fade = next((o["fade"] for o in below if max(abs(o["out0"] - a), abs(o["out1"] - b)) < 1e-3), {})
        overlays.register(
            ctx, oid, CR.KIND, a, b, box, clip, CR.Z, text_px=px, reason=f"credit: {', '.join(src)}", credit=credit,
            fade=(fade["in"], fade["out"]) if fade else None, ease=fade.get("ease"),
        )  # fmt: skip
        bx = {"x": box[0], "y": box[1], "w": box[2], "h": box[3]}
        rec["shown"].append({"id": oid, "out0": round(a, 6), "out1": round(b, 6), "sources": list(src), "box": bx})
    rec.setdefault("clip", str(clip))


def _credit_spots(
    vert: str, w: float, h: float, edges: tuple[float, float, float, float], others: list[tuple], stacked: bool
) -> list[tuple[str, tuple]]:
    """Where a credit line may go inside ``edges`` (left, top, right, bottom), the best place first: the corners of its edge;
    ``stacked``: then beside what is in the way there, then the same at the other edge."""
    left, top, right, bottom = edges
    out = []
    for edge in (vert, "top" if vert == "bottom" else "bottom") if stacked else (vert,):
        y0 = top if edge == "top" else bottom - h
        corners = [(f"{edge}-{side}", (right - w if side == "right" else left, y0, w, h)) for side in ("right", "left")]
        out += corners
        ys = sorted({o[1] - h - 0.01 if edge == "bottom" else o[1] + o[3] + 0.01 for o in others}, reverse=edge == "bottom")
        out += [(at, (x, y, w, h)) for y in ys if top <= y <= bottom - h for at, (x, _, _, _) in corners]
    return out


def _asked(cue: dict) -> dict:
    """Which approved card a cue is, for the record of what became of it."""
    return {"ask": cue["ask"]} if "ask" in cue else {}


def _cards(ctx: Ctx) -> dict:
    """The cards of work/graphics.json: drawn, placed and registered as overlays; returns the record."""
    gdir = ctx.w(DIR)
    if not ctx.p("graphics.enabled", False) and not overlays.asked(ctx, "graphics"):
        shutil.rmtree(gdir, ignore_errors=True)
        log("graphics: disabled (graphics.enabled = false)")
        return {"engine": None, "reason": "graphics.enabled = false", "cues": [], "skipped": []}
    edl = read_artifact(ctx.w("edl.json"), "edl")
    fps = output_fps(edl)
    pieces = from_dicts(edl["pieces"], fps)
    edit_frames = round(float(edl["runtime"]) * fps)
    W, H = int(ctx.p("render.width")), int(ctx.p("render.height"))
    from ..native.exact import mode

    todo, skipped = _cues(ctx, batch=mode() != "off")
    for sk in skipped:
        if str(sk.get("reason", "")).startswith("end screen: "):  # configured but not shown: say so, never silently
            msg = f"graphics: no {sk['reason']}; the video ends on its last shot"
            log(f"WARNING: {msg}")
            fix = "keep at least 5 s of picture after the last word (cut.tail)" if END_SCREEN_NO_ROOM in msg else None
            ctx.events.notice("warning", msg, fix=fix)
    shutil.rmtree(gdir, ignore_errors=True)
    if not todo:
        log(f"graphics: no cues ({len(skipped)} skipped)")
        return {"engine": None, "reason": "no cues", "cues": [], "skipped": skipped}
    for tdir in sorted({c["template_dir"] for c in todo}):
        errs = lint_template(Path(tdir))
        if errs:
            raise StageFailed(
                f"template {tdir} fails the lint: {'; '.join(errs[:5])}",
                kind="gate_failed",
                fix="fix the template",
                detail="Check the selected graphics template.",
            )

    def card_type(c: dict) -> tuple[str, bool]:
        grouped = (
            ctx.p("graphics.phrase_cards", False)
            and c["kind"] in {"lower-third", "chapter-card", "stat-card"}
            and Path(c["template_dir"]).is_relative_to(BUILTIN_DIR)
        )
        return str(load_spec(Path(c["template_dir"])).get("kind") or ""), grouped

    cinetic_kinds = SUPPORTED_KINDS["graphics/cinetic"]
    ordinary = [c for c in todo if not c.get("plugin")]
    eng = None
    try:
        if ordinary:
            eng = ctx.engines.select("graphics")
    except EngineError as e:
        choice = ctx.p("graphics.engine", "auto") or "auto"
        if e.kind == "unavailable" and choice in CINETIC_CHOICES:
            # The optional Cinetic renderer is not installed here: say so, then draw with the built-in renderer.
            cst = cinetic_status()
            msg = f"graphics: the Cinetic renderer is not ready ({cst['reason'] or e}); using the built-in renderer"
            log(f"WARNING: {msg}; to use it: {cst['fix']}")
            choice = "graphics/hyperframes"
            try:
                eng = ctx.engines.select("graphics", choice=choice)
                ctx.events.notice("warning", msg, fix=cst["fix"])  # only once it is true: without both, no card is drawn
            except EngineError as e2:
                e = e2
        if eng is None:
            st = tools.hyperframes_status()
            if e.kind != "unavailable" or st["ok"] or choice not in ("auto", "hyperframes", "graphics/hyperframes"):
                raise e from None  # another engine's problem: its own error, not HyperFrames'

            g = tools.graphics_status(st)  # HyperFrames not ready (Node too old, not installed): loud, never silent
            msg = f"graphics: off, {g['reason']}; {len(ordinary)} card(s) not drawn"
            log(f"WARNING: {msg}; run: {g['fix']}")
            ctx.events.notice("warning", msg, fix=g["fix"], video_t=min(c["out0"] for c in ordinary))
            for c in ordinary:
                kind, grouped = card_type(c)
                status = "unsupported" if grouped or kind not in cinetic_kinds else "unavailable"
                skipped.append(
                    {
                        "kind": c["kind"],
                        "cinetic_status": status,
                        "reason": f"{c['why']}: {g['reason']}",
                        "t": c["out0"],
                        **_asked(c),
                    }
                )
            todo = [] if any(c.get("ask") for c in ordinary) else [c for c in todo if c.get("plugin")]
            if not todo:
                return {"engine": None, "reason": msg, "cues": [], "skipped": skipped}
    named = (ctx.p("graphics.engine", "auto") or "auto") != "auto"
    brand = ctx.profile.section("brand_values")
    extra: dict[str, Any] = {"scale": min(W, H) / 1080}  # the short side: a portrait card is not drawn 1.8x
    colours = {k: brand[b] for k, b in (("accent", "accent_color"), ("card", "card_color")) if brand.get(b)}
    if colours:
        extra["colors"] = colours
    if brand.get("font") and brand.get("font_dir"):
        extra |= {"font_family": brand["font"], "font_dir": str(brand["font_dir"])}
    gdir.mkdir(parents=True, exist_ok=True)
    segs = load_segments(ctx)  # cards keep clear of the face where the camera moves put it
    heal = json.loads(read_text_shared(ctx.w("qa-heal.json"))).get("overlays", {}) if ctx.w("qa-heal.json").exists() else {}
    band = reserved(ctx, "graphics")  # the captions' fixed strip: cards keep out of it, the captions never move
    done = []
    backdrops: dict = {}
    builtin: Any = None  # the built-in renderer, picked on the first card the chosen engine does not draw
    face = ""
    if eng and eng.manifest.id == "graphics/cinetic":
        face = face_problem(extra, managed=True) if eng.manifest.isolation == "subprocess" else face_problem(extra)
    told: set[str] = set()
    colour_told: set[str] = set()

    def warn(msg: str, at: float) -> None:  # a brand colour a template cannot take: shown in the run, not only in the log
        log(f"WARNING: {msg}")
        if (what := msg.split(": ", 2)[-1]) in colour_told:  # once per template and colour, not once per card
            return
        colour_told.add(what)
        fix = "pick a brand colour the card's text reads on (4.5:1), or a brand template"
        ctx.events.notice("warning", msg, fix=fix, video_t=at)

    text = _BrollText(ctx) if any(not full_frame(c) for c in todo) else None  # B-roll text under floating cards
    track = _read(ctx, "analysis", {})  # once: every card asks for the faces under it
    face_plan = _face_plan(track, pieces, todo, segs) if mode() != "off" else None
    default, default_face = eng, face
    making, bound = pins.Making(ctx), {}

    def spot(c: dict, notes: list[dict]) -> tuple[tuple | None, list, list]:
        """Where the card goes (None: nowhere), the faces it keeps clear of, and the text under it."""
        blocks = text.blocks(c["out0"], c["out1"]) if text is not None and not full_frame(c) else []
        avoid = bool(ctx.p("graphics.avoid_text", True))
        faces = (
            face_plan[c["id"]]
            if face_plan is not None
            else _faces(track, pieces, c["out0"], c["out1"], segs, held=c["kind"] == "end-card")
        )
        others = _overlay_boxes(ctx, c["out0"], c["out1"])
        box = place(c, faces, others + ([b for _, _, b in blocks] if avoid else []), W, H, band, notes)
        if box is None and blocks and avoid and not c.get("plugin"):
            # no corner is clear of the clip's text: show the card only while no text-carrying B-roll is on screen
            lo = float(load_spec(Path(c["template_dir"])).get("hold", {}).get("min", 1.0))
            win = clear_window(c["out0"], c["out1"], [(a, b) for a, b, _ in blocks], lo)
            if win is not None:
                c["f0"], c["f1"] = max(c["f0"], math.ceil(win[0] * fps - 1e-6)), min(c["f1"], math.floor(win[1] * fps + 1e-6))
                c["out0"], c["out1"] = round(c["f0"] / fps, _NDIGITS), round(c["f1"] / fps, _NDIGITS)
                c["text_trimmed"] = True
                faces = _faces(track, pieces, c["out0"], c["out1"], segs)
                box = place(c, faces, _overlay_boxes(ctx, c["out0"], c["out1"]), W, H, band, notes)
        return box, faces, blocks

    def ready(c: dict) -> None:
        """An approved card that has no place is found before any card is drawn; the others are made."""
        if not c.get("ask"):
            return
        if choice := c.get("plugin"):
            eng = plugin_draw.bind(ctx, choice)
            face = face_problem(extra, managed=True) if eng.manifest.id == "graphics/cinetic" else ""
            if face:
                raise EngineError("unavailable", f"The plugin cannot draw this font ({face}).")
            bound[c["ask"]] = eng
        if (heal.get(c["id"]) or {}).get("drop"):
            raise pins.Impossible(BLANK)
        if spot(c, [])[0] is None:
            raise pins.Impossible(NO_PLACE)

    def draw(c: dict) -> None:
        nonlocal builtin
        c = dict(c)  # each try starts from the card's own time and size
        choice = c.get("plugin")
        eng, face = (bound[c["ask"]], "") if choice else (default, default_face)
        assert eng is not None
        kind, grouped = card_type(c)
        unsupported = bool(face) or grouped or kind not in cinetic_kinds
        fix = heal.get(c["id"]) or {}
        if fix.get("drop"):
            skipped.append(
                {
                    "kind": c["kind"],
                    "cinetic_status": "unsupported" if unsupported else "blank",
                    "reason": f"{c['why']}: QA removed a blank cue",
                    "t": c["out0"],
                    **_asked(c),
                }
            )
            return
        notes: list[dict] = []
        box, faces, blocks = spot(c, notes)
        if box is None:
            if c.get("ask"):
                raise pins.Impossible(NO_PLACE)
            why = "no anchor clear of the face, overlays and caption band" if band else "no anchor clear of the face and overlays"
            if blocks and ctx.p("graphics.avoid_text", True):
                why += " and the text inside the B-roll"
            skipped.append({"kind": c["kind"], "reason": f"{c['why']}: {why}", "t": c["out0"], **_asked(c)})
            return
        for n in notes:
            moved(ctx, f"{c['kind']} {c['id']} ({n['anchor']})", n["how"], n["from"], n["to"], band)
        n = c["f1"] - c["f0"]
        settled = c["f1"] >= edit_frames  # the last picture of the video: it holds, never exits mid-motion
        typography = (ctx.p("graphics.type") or {}) if grouped else None
        accent_text = isinstance((typography or {}).get("accent"), int)
        # An approved card uses the colours checked for its preview, even if the taste has since changed.
        settings = {k: v for k, v in extra.items() if k != "colors"} if choice else extra
        if choice and choice["id"] == "graphics/bloodshot":
            settings = {}  # a film with no lettering never needs the maker's font folder
        params = {**c["params"], **_extra_for(c, settings, partial(warn, at=c["out0"]), accent_text=accent_text)}
        screen = None
        if c.get("end_screen"):
            screen, bd = _end_screen(ctx, c, faces, fps, W, H, backdrops)
            # the sign-off wraps (two lines each, balanced) and steps its type down to fit the band; never cut short
            tb = screen["text_band"]
            screen["text_fit"] = fit_signoff(
                c["params"].get("title", ""), c["params"].get("subtitle", ""), (tb["w"] * W, tb["h"] * H), H / 1080
            )
            c["params"] = {
                **c["params"],
                "band": screen["band_param"],
                "veil": f"{END_SCREEN_VEIL[screen['background']]:g}",
                "size": f"{screen['text_fit']['size']:g}",
            }
            params |= {k: c["params"][k] for k in ("band", "veil", "size")}
            if c.get("text_px") is not None:
                c["text_px"] = float(c["text_px"]) * screen["text_fit"]["size"]
        elif not choice and ctx.p("graphics.backdrop", "plain") == "lumen" and full_frame(c):
            bd = _backdrop(ctx, fps, W, H, backdrops)
        else:
            bd = None
        face_band = None
        if c["kind"] == "end-card":
            # Conservative bounds include wrapped lines and the travel during arrival.
            region = screen["text_band"] if screen else {"x": 0.04, "y": 0.25, "w": 0.92, "h": 0.5}
            has_text = bool(params.get("title") or params.get("subtitle"))
            bounds = tuple(region[k] for k in ("x", "y", "w", "h"))
            if has_text and any(_overlaps(bounds, f) for f in faces):
                face_band = region
            if c["template"] == "end-card/clean" or (screen and screen["background"] == "last_shot" and face_band):
                params["scrim"] = c["params"]["scrim"] = SCRIM_S
        if bd is not None and screen is None and not params.get("scrim"):
            surface = (params.get("colors") or {}).get("surface") or (load_spec(Path(c["template_dir"])).get("colors") or {}).get(
                "surface", ""
            )
            params["colors"] = {**(params.get("colors") or {}), "surface": _see_through(surface)}
        req = GraphicsReq(
            Path(c["template_dir"]),
            params,
            n / fps,
            fps,
            round(box[2] * W),
            round(box[3] * H),
            start_settled=not choice and c["kind"] == "title-card" and c["f0"] == 0,
            end_settled=settled,
            typography=typography,
        )
        use = eng
        what = f"the brand font ({face})" if face else "grouped word entrances" if grouped else f"{kind} cards"
        if choice and choice["id"] == "graphics/bloodshot":
            status, reason = "unsupported", "Bloodshot selected for the approved 3D scene"
        elif unsupported:
            status, reason = "unsupported", f"Cinetic does not draw {what}"
        elif eng.manifest.id == "graphics/cinetic":
            status, reason = "selected", "Cinetic selected"
        elif named and ctx.p("graphics.engine") not in CINETIC_CHOICES:
            status, reason = "profile", "taste choice"
        else:
            status, reason = "unavailable", "Cinetic unavailable"
        if face or (eng.manifest.id in SUPPORTED_KINDS and (grouped or kind not in SUPPORTED_KINDS[eng.manifest.id])):
            if choice:
                raise EngineError("bad_input", "The approved plugin does not support this card.")
            # The chosen engine does not draw this card kind or font: the built-in renderer does, and the run goes on.
            if builtin is None:
                try:
                    builtin = ctx.engines.select("graphics", choice="graphics/hyperframes")
                except EngineError as e3:
                    builtin = e3
            if isinstance(builtin, EngineError):
                if c.get("ask"):
                    raise builtin
                skipped.append(
                    {
                        "kind": c["kind"],
                        "cinetic_status": status,
                        "reason": f"{c['why']}: {eng.manifest.id} does not draw {what} and {builtin}",
                        "t": c["out0"],
                        **_asked(c),
                    }
                )
                return
            use = builtin
            if what not in told:
                told.add(what)
                msg = f"graphics: {eng.manifest.id} does not draw {what}; using the built-in renderer"
                if named:  # the profile asked for this engine by name; with "auto" the mix is the plan, not a problem
                    log(f"WARNING: {msg}")
                    ctx.events.notice("warning", msg, video_t=c["out0"])
                else:
                    log(msg)
        try:
            res, backend, scratch = use.attempt(req, ctx)
            if (c.get("ask") or use.manifest.id == "graphics/cinetic") and (
                not getattr(res, "clip", None) or not res.clip.is_file() or not res.clip.stat().st_size
            ):
                if scratch is not None:
                    shutil.rmtree(scratch, ignore_errors=True)
                raise EngineError("failed", "empty clip")
        except Exception as exc:  # noqa: BLE001 - a failed optional renderer must leave per-card evidence
            if isinstance(exc, EngineError) and (exc.kind in {"protocol", "bad_input"} or "cancelled" in exc.message):
                raise
            if ctx._shared.get("cancelled") or not getattr(exc, "fallback", True):
                raise
            if c.get("ask") or use.manifest.id != "graphics/cinetic":
                raise
            if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)):
                why = "timeout"
            elif isinstance(exc, EngineError):
                why = f"{exc.kind}: {exc.message}"
            else:
                why = f"crash ({type(exc).__name__})"
            status, reason = "failed", f"Cinetic failed: {why}"
            if builtin is None:
                try:
                    builtin = ctx.engines.select("graphics", choice="graphics/hyperframes")
                except EngineError as err:
                    builtin = err
            if isinstance(builtin, EngineError):
                skipped.append(
                    {"kind": c["kind"], "cinetic_status": status, "reason": f"{c['id']}: {reason}", "t": c["out0"], **_asked(c)}
                )
                return
            use = builtin
            res, backend, scratch = use.attempt(req, ctx)
        network, why = getattr(res, "network", ""), getattr(res, "network_why", "")
        if network not in (closed.NAMESPACE, closed.SETTINGS):  # a program may say anything here: only what is known is kept
            network = why = ""
        if (msg := closed.warning("graphics", why)) and msg not in told:
            told.add(msg)
            log(f"WARNING: {msg}")
            ctx.events.notice("warning", msg, fix=closed.WARNING_FIX)
        clip = gdir / f"{c['id']}.mov"
        shutil.copyfile(res.clip, clip)
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
        got = count_frames(clip)
        if got != n:
            raise StageFailed(
                f"{clip.name}: {got} frames, the cue needs {n}",
                kind="gate_failed",
                fix="report the engine bug",
                detail="A processed clip no longer matches the length of the original.",
                reportable=True,
            )
        if bd is not None:
            _over_backdrop(clip, bd[0], n, fps, round(box[2] * W), round(box[3] * H))
        if screen is not None and screen["background"] == "surface":
            # the fallback must really hide the face: measure the rendered clip's alpha under the element areas
            screen["surface_alpha"] = round(_slot_alpha(clip, n - 1, screen["slots"], W, H), 4)
        # The scrim deliberately precedes the text. Keep those frames and avoid a second fade.
        blank = (
            0
            if params.get("scrim")
            else _blank_head(
                clip, n, fps, float(ctx.p("qa.overlay_min_variance", 20.0)), float(ctx.p("qa.overlay_min_edge_density", 0.004))
            )
        )
        head, tail = blank + int(fix.get("head_frames", 0)), int(fix.get("tail_frames", 0))
        if head or tail:
            trimmed = _trim_clip(clip, head, tail, n, fps)
            if trimmed <= 0:
                clip.unlink(missing_ok=True)
                if c.get("ask"):
                    raise EngineError("failed", "The drawing was blank.")
                skipped.append(
                    {
                        "kind": c["kind"],
                        "cinetic_status": "unsupported" if unsupported else "blank",
                        "reason": f"{c['why']}: QA found no non-blank frames",
                        "t": c["out0"],
                        **_asked(c),
                    }
                )
                return
            got = count_frames(clip)
            if got != trimmed:
                raise StageFailed(
                    f"{clip.name}: QA trim made {got} frames, expected {trimmed}",
                    kind="gate_failed",
                    fix="report the ffmpeg trim bug",
                    detail="A processed clip no longer matches the length of the original.",
                    reportable=True,
                )
            c["f0"], c["f1"] = c["f0"] + head, c["f1"] - tail
            c["out0"], c["out1"] = round(c["f0"] / fps, _NDIGITS), round(c["f1"] / fps, _NDIGITS)
            n = trimmed
        if c.get("ask") and _blank(ctx, clip, n // 2, fps):
            raise EngineError("failed", "The drawing was blank.")
        tpx = None if c.get("text_px") is None else round(float(c["text_px"]) * float(extra["scale"]), 3)
        fade = (
            (min(END_FADE_S, (c["out1"] - c["out0"]) / 3), 0.0)
            if full_frame(c) and (not params.get("scrim") or bd is not None)
            else None
        )
        if face_band:
            # The face is clear only once the first text frame is up: measure there, under the composite fade-in.
            first = min(n - 1, max(0, round(float(params.get("scrim") or 0.0) * fps) - head))
            t = min(1.0, first / fps / fade[0]) if fade and fade[0] > 0 else 1.0
            c["face_under_text"] = True
            c["text_surface_alpha"] = round(_slot_alpha(clip, first, [face_band], W, H) * t * t * (3 - 2 * t), 4)
        overlays.register(ctx, c["id"], "graphic", c["out0"], c["out1"], box, clip, Z, fade=fade, ease="smooth", text_px=tpx)
        bx = {"x": box[0], "y": box[1], "w": box[2], "h": box[3]}
        overlap = text.overlap(box, c["out0"], c["out1"]) if text is not None and not full_frame(c) else None
        keep = ("id", "kind", "template", "params", "f0", "f1", "out0", "out1", "anchor", "want", "voice")
        keep += ("face_under_text", "text_surface_alpha", "ask")
        done.append(
            {
                **{k: c[k] for k in keep if k in c},
                "reason": c["why"],
                "engine": use.manifest.id,
                **({"backend": backend} if use.manifest.id == "graphics/bloodshot" else {}),
                "cinetic_status": status,
                "engine_reason": reason,
                "version": getattr(use.manifest, "version", None),
                "frames": n,
                "box": bx,
                "clip": str(clip),
                **closed.record(network, why),
                **plugin_draw.proof(use, c, clip),
                **({"auto_trim": {"head_frames": head, "tail_frames": tail}} if head or tail else {}),
                **({"text_px": tpx} if tpx is not None else {}),
                **({"text_overlap": round(overlap, 4)} if overlap is not None else {}),
                **({"text_trimmed": True} if c.get("text_trimmed") else {}),
                **({"end_settled": True} if settled else {}),
                **({"backdrop": {k: bd[1][k] for k in BACKDROP_KEYS}} if bd is not None else {}),
                **({"end_screen": {k: v for k, v in screen.items() if k != "band_param"}} if screen else {}),
                **(
                    {"phrase": {"faces": [list(f) for f in faces], "band": list(band.box) if band else None}}
                    if c["kind"] == "phrase-card"
                    else {}
                ),
            }
        )
        log(f"graphics: {c['id']} {c['out0']:.2f}-{c['out1']:.2f}s at ({box[0]:.2f}, {box[1]:.2f})")

    for work in (ready, draw):
        for c in list(todo):
            try:
                making(c.get("ask"), partial(work, c), "The drawing could not be made", c["out0"])
            except pins.Impossible as exc:
                gone = getattr(exc.__cause__, "kind", "") == "unavailable"
                skipped.append({"kind": c["kind"], "reason": str(exc), "unavailable": gone, "t": c["out0"], **_asked(c)})
                if exc.__cause__ and (c.get("plugin") or {}).get("fallback") != "recording":  # nothing more until the tool works
                    todo = []
                    break
                todo.remove(c)
    probe = text.probe if text is not None else "none"
    log(f"graphics: {len(done)} placed, {len(skipped)} skipped")
    primary = default.manifest.id if default else (done[0]["engine"] if done else None)
    return {"engine": primary, "reason": None, "cues": done, "skipped": skipped, "text_probe": probe}


class _BrollText:
    """The text in the lower part of the B-roll clips, read (OCR, `rushes.broll_text`) only for the spans a floating card
    would sit over, once per span. ``probe`` is ``"tesseract"`` once an engine read a clip, else ``"none"`` (no engine,
    or no B-roll clip: nothing to avoid or check)."""

    def __init__(self, ctx: Ctx) -> None:
        from ..screen import tesseract_available  # noqa: PLC0415
        from .broll import load_spans  # noqa: PLC0415

        self.spans = [s for s in load_spans(ctx) if s.get("clip")] if tesseract_available() else []
        self.read: dict[int, list] = {}
        self.probe = "none"

    def _boxes(self, k: int) -> list:
        if k not in self.read:
            from ..broll_text import frame_reader, span_text  # noqa: PLC0415
            from ..screen import ocr_boxes  # noqa: PLC0415

            self.read[k] = span_text([self.spans[k]], frame_reader(), ocr_boxes).get(0, [])
            self.probe = "tesseract"
        return self.read[k]

    def _under(self, t0: float, t1: float) -> dict[int, list]:
        return {
            k: self._boxes(k)
            for k, s in enumerate(self.spans)
            if float(s["out0"]) < t1 and t0 < float(s["out1"]) and Path(str(s["clip"])).is_file()
        }

    def blocks(self, t0: float, t1: float) -> list[tuple[float, float, tuple]]:
        """``(out0, out1, padded box)`` of the text under the window (`rushes.broll_text.card_blocks`)."""
        return card_blocks(self.spans, self._under(t0, t1), t0, t1)

    def overlap(self, box: tuple, t0: float, t1: float) -> float | None:
        """Share of the card ``box`` on the clips' text while it shows; None without a B-roll text probe."""
        under = self._under(t0, t1)
        if not under:
            return None
        return max(text_overlap(box, b) for b in under.values())


def graphics_gates(doc: dict) -> tuple[dict, dict]:
    """qa's gate on work/graphics.json: ``end_card_full_frame``, a configured end card is drawn (not skipped, unless a
    review hid it), covers the whole frame for its duration (not a corner card over the speaker) and shows its
    configured title and credit line in full (``want``: not shortened, not lost). No end card configured: no gate.
    ``card_broll_text``: no floating card (a footage credit, a lower third) covers text read inside the B-roll under it
    (``text_overlap`` per cue, `rushes.broll_text`); not judged when no OCR engine read a clip (``text_probe``)."""
    on_text = [
        {"id": c.get("id"), "overlap": c["text_overlap"], "t0": c.get("out0"), "t1": c.get("out1")}
        for c in doc.get("cues") or []
        if float(c.get("text_overlap") or 0) > 0
    ]
    gates, info = _end_card_gates(doc)
    pg, pinfo = phrase_card_gate(doc)
    gates, info = gates | pg, info | pinfo
    if doc.get("text_probe", "none") != "none":
        gates["card_broll_text"] = not on_text
        if on_text:
            info["card_broll_text"] = {"covered": on_text[:20]}
    return gates, info


def phrase_card_gate(doc: dict) -> tuple[dict, dict]:
    """``phrase_cards`` on the spoken-phrase cards of work/graphics.json: each holds at most ``MAX_WORDS`` words and at
    most one accent word, and its box stays inside the title-safe margins, off every face box seen while it shows and out
    of the caption band (``phrase``: what placement kept clear of). No phrase card: no gate."""
    cards = [c for c in doc.get("cues") or [] if c.get("kind") == "phrase-card"]
    if not cards:
        return {}, {}
    bad = []
    eps = 1e-3  # placement rounds a box to whole pixels
    for c in cards:
        p, rec, b = c.get("params") or {}, c.get("phrase") or {}, c.get("box") or {}
        box = tuple(float(b.get(k, 0.0)) for k in ("x", "y", "w", "h"))
        why = []
        if (n := len(str(p.get("title") or "").split())) > PC.MAX_WORDS:
            why.append(f"{n} words, at most {PC.MAX_WORDS}")
        if len([a for a in str(p.get("accent") or "").split(",") if a.strip()]) > 1:
            why.append("more than one accent word")
        if c.get("template") == "phrase-card/night" and box == (0, 0, 1, 1):
            # The landscape replaces the camera. Only its reading line must clear the captions.
            box = (0.08, 0.61, 0.84, 0.15)
            rec = {**rec, "faces": []}
        x, y, w, h = box
        if x < MARGIN_X - eps or y < MARGIN_Y - eps or x + w > 1 - MARGIN_X + eps or y + h > 1 - MARGIN_Y + eps:
            why.append(f"box {b} leaves the title-safe area")
        if any(_overlaps(box, tuple(f)) for f in rec.get("faces") or []):
            why.append("box covers the face")
        if rec.get("band") and _overlaps(box, tuple(rec["band"])):
            why.append("box enters the caption band")
        bad += [{"id": c.get("id"), "why": wy} for wy in why]
    return {"phrase_cards": not bad}, ({"phrase_cards": {"bad": bad}} if bad else {})


def _end_card_gates(doc: dict) -> tuple[dict, dict]:
    ends = [c for c in doc.get("cues") or [] if c.get("kind") == "end-card"]
    excused = ("hidden by edits.json", END_SCREEN_REPLACES, END_SCREEN_SHORT, END_SCREEN_NO_ROOM)
    lost = [
        s for s in doc.get("skipped") or [] if s.get("kind") == "end-card" and not any(e in str(s.get("reason")) for e in excused)
    ]
    gates, info = end_screen_gate(ends)
    overlaps = [c for c in ends if c.get("face_under_text")]
    if overlaps:
        uncovered = [c["id"] for c in overlaps if float(c.get("text_surface_alpha", 0)) < 0.85]
        gates["end_card_face_clear"] = not uncovered
        if uncovered:
            info["end_card_face_clear"] = {"uncovered": uncovered}
    if not ends and not lost:
        return gates, info
    bad = [{"id": None, "why": f"skipped: {s.get('reason')}"} for s in lost]
    for c in ends:
        b = c.get("box") or {}
        if not (
            float(b.get("x", 1)) <= 1e-6
            and float(b.get("y", 1)) <= 1e-6
            and float(b.get("w", 0)) >= 1 - 1e-6
            and float(b.get("h", 0)) >= 1 - 1e-6
        ):
            bad.append({"id": c.get("id"), "why": f"box {b} is not the full frame"})
        params = c.get("params") or {}
        for k, v in (c.get("want") or {}).items():
            if v and str(params.get(k, "")) != str(v):
                bad.append({"id": c.get("id"), "why": f"{k} {params.get(k)!r} is not the configured {v!r}"})
    return {"end_card_full_frame": not bad, **gates}, ({"end_card": {"bad": bad}} if bad else {}) | info


def _boxes_touch(a: dict, b: dict) -> bool:
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


def end_screen_gate(ends: list[dict]) -> tuple[dict, dict]:
    """``end_screen_clear`` on the end-card cues that are YouTube end screens (``end_screen`` record): it lasts
    5-20 s, its sign-off text fits its band in full (wrapped to at most two lines each, ``text_fit``; never cut), the
    band touches no element area, and over the last shot no more than ``END_SCREEN_FACE_MAX`` of
    the speaker's face sits under the element areas (a LUMEN backdrop hides the picture; the plain-surface fallback only
    when the rendered clip is at least ``END_SCREEN_OPAQUE`` opaque there, ``surface_alpha``). No end screen: no gate."""
    screens = [c for c in ends if c.get("end_screen")]
    if not screens:
        return {}, {}
    bad = []
    for c in screens:
        es = c["end_screen"]
        dur = float(c["out1"]) - float(c["out0"])
        if not END_SCREEN_MIN_S - 1e-6 <= dur <= END_SCREEN_MAX_S + 1e-6:
            bad.append({"id": c.get("id"), "why": f"{dur:.2f} s long, YouTube end screens last 5-20 s"})
        band, params = es.get("text_band"), c.get("params") or {}
        if (fit := es.get("text_fit")) is not None and not fit.get("fits"):
            bad.append(
                {
                    "id": c.get("id"),
                    "why": f"the sign-off text does not fit its band in full: {fit.get('title_lines')} title and "
                    f"{fit.get('subtitle_lines')} subtitle lines at font step {fit.get('size')}, "
                    f"{fit.get('height_px')} px tall in {fit.get('band_px')} px",
                }
            )
        if band and (params.get("title") or params.get("subtitle")):
            hit = [s["kind"] for s in es.get("slots") or [] if _boxes_touch(band, s)]
            if hit:
                bad.append({"id": c.get("id"), "why": f"the sign-off band touches the {', '.join(hit)} element area"})
        cover = float(es.get("face_under_slots") or 0.0)
        if cover > END_SCREEN_FACE_MAX + 1e-9:
            if es.get("background") == "last_shot":
                bad.append({"id": c.get("id"), "why": f"{cover:.0%} of the face is under the element areas"})
            elif es.get("background") == "surface" and float(es.get("surface_alpha", 0.0)) < END_SCREEN_OPAQUE:
                alpha = float(es.get("surface_alpha", 0.0))
                bad.append(
                    {
                        "id": c.get("id"),
                        "why": f"{cover:.0%} of the face is under the element areas and the plain surface over it is "
                        f"only {alpha:.0%} opaque",
                    }
                )
    return {"end_screen_clear": not bad}, ({"end_screen": {"bad": bad}} if bad else {})
