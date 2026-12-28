"""The review pack (``work/draft/review.json``): decision ids anchored in take time, revs for what a decision is now
(review-loop.md point 2)."""

import copy
import json
import os
import random
import re
from pathlib import Path

import jsonschema
import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st

from rushes import review_pack as rp
from rushes.artifacts import SCHEMA_DIR
from rushes.cut_reasons import CUT, KEEP, cut_reason
from rushes.review_pack import Anchors, caption_cues, decision_key, ms, pack
from rushes.stages.captions import Reading, _split_point, chunk_words, cue_frames, cue_records, output_words, source_indices
from rushes.stages.cut import place, snap
from rushes.timeline import from_dicts, to_output, to_take

from .conftest import has_ffmpeg

KINDS = ("cuts", "removed", "trims", "chapters", "captions", "graphics", "overlays")
VOCAB = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel", "india", "juliet", "kilo", "lima"]
BOX = {"x": 0.05, "y": 0.75, "w": 0.3, "h": 0.15}


# ------------------------------------------------------------------------------------------------ a synthetic edit
def make_take(draw):
    """Sentences of words in take time (gaps far from the 0.5 s chunk rule), every sentence ending in a full stop."""
    n_sent = draw(st.integers(3, 7))
    words, sents, t = [], [], 0.37
    for sid in range(n_sent):
        n_words = draw(st.integers(2, 6))
        w0 = len(words)
        for k in range(n_words):
            dur = draw(st.integers(12, 45)) / 100 + 0.003
            text = draw(st.sampled_from(VOCAB)) + ("." if k == n_words - 1 else "")
            words.append({"w": text, "t0": round(t, 3), "t1": round(t + dur, 3), "i": len(words)})
            t += dur + 0.05
        sents.append(
            {
                "id": sid,
                "w0": w0,
                "w1": len(words) - 1,
                "t0": words[w0]["t0"],
                "t1": words[-1]["t1"],
                "text": " ".join(w["w"] for w in words[w0:]),
            }
        )
        t += draw(st.integers(60, 150)) / 100
    return words, sents, t


def make_pieces(sents, kept, fps, duration, out_fps=None):
    pieces = [{"src0": sents[s]["t0"] - 0.1, "src1": sents[s]["t1"] + 0.1, "sids": [s]} for s in kept]
    snap(pieces, fps, duration)
    return place(pieces, out_fps or fps)


def make_cues(words, pieces):
    """The captions stage's cue records (captions.json ``cues``)."""
    ow = output_words(words, pieces)
    cuts, rt = [p["out1"] for p in pieces[:-1]], pieces[-1]["out1"]  # as the stage: cuts, and cues end by the runtime
    return cue_records(chunk_words(ow, 32, 1, cuts=cuts, runtime=rt), source_indices(words, pieces), 32, 1, runtime=rt)


def make_graphics(words, sents, pieces, out_fps, specs):
    """Cues as the graphics stage writes them: a start in output time on the frame grid, and the take-time anchor
    (a sentence, or the take time of a spoken word)."""
    ps = from_dicts(pieces, out_fps)
    out = []
    for i, (k, j, frames, kind, label, by_sid) in enumerate(specs):
        sid = pieces[k % len(pieces)]["sids"][0]
        s = sents[sid]
        w = words[s["w0"] + j % (s["w1"] - s["w0"] + 1)]
        t_out = to_output(ps, (s if by_sid else w)["t0"])
        if t_out is None:
            continue
        f0 = round(t_out * out_fps)
        anchor = {"sid": sid} if by_sid else {"t": round(to_take(ps, round(t_out, 6)), 6)}
        out.append(
            {
                "id": f"gfx-{i:03d}-{kind}",
                "kind": kind,
                "template": f"{kind}/clean",
                "params": {"label": label},
                "f0": f0,
                "f1": f0 + frames,
                "out0": round(f0 / out_fps, 6),
                "out1": round((f0 + frames) / out_fps, 6),
                "frames": frames,
                "box": dict(BOX),
                "clip": f"work/graphics/gfx-{i:03d}-{kind}.mov",
                "anchor": anchor,
                "reason": "placed after value landed",
            }
        )
    return out


def make_overlays(pieces, ks):
    return [
        {
            "id": f"cam-{n:04d}",
            "kind": "camera",
            "owner": "camoverlay",
            "out0": pieces[k]["out0"],
            "out1": pieces[k]["out1"],
            "box": {"x": 0.7, "y": 0.7, "w": 0.25, "h": 0.25},
            "z": 10,
            "_piece": k,
        }
        for n, k in enumerate(sorted({k % len(pieces) for k in ks}))
    ]


def build_inputs(e, pieces=None):
    words, sents, duration, fps, out_fps, kept, gspecs, oks = e
    pieces = pieces or make_pieces(sents, kept, fps, duration, out_fps)
    plan = [{"id": s, "title": f"Part {i}"} for i, s in enumerate(kept)]
    chapters = [{"t": 0.0 if i == 0 else round(pieces[i]["out0"], 2), "title": f"Part {i}", "id": s} for i, s in enumerate(kept)]
    edl = {
        "engine": "words",
        "fps": fps,
        "out_fps": out_fps,
        "pieces": pieces,
        "runtime": pieces[-1]["out1"],
        "source_duration": duration,
        "chapters": chapters,
        "cut_sentences": [s["id"] for s in sents if s["id"] not in kept],
        "kept_sentences": list(kept),
    }
    return {
        "edl": edl,
        "words": words,
        "sentences": sents,
        "cues": make_cues(words, pieces),
        "graphics": make_graphics(words, sents, pieces, out_fps, gspecs),
        "overlays": make_overlays(pieces, oks),
        "plan": plan,
        "flags": {str(s["id"]): ["retake"] for s in sents if s["id"] not in kept},
    }


@st.composite
def edits(draw):
    words, sents, duration = make_take(draw)
    fps = draw(st.sampled_from([24.0, 25.0, 30.0, 30000 / 1001, 60000 / 1001]))
    out_fps = draw(st.sampled_from([fps, 30.0, 25.0]))  # render.fps can differ from the camera's
    kept = sorted(draw(st.sets(st.integers(0, len(sents) - 1), min_size=2, max_size=len(sents))))
    spec = st.tuples(
        st.integers(0, 10),
        st.integers(0, 5),
        st.integers(5, 40),
        st.sampled_from(["lower-third", "link-card", "chapter-card"]),
        st.sampled_from(VOCAB),
        st.booleans(),
    )
    gspecs = draw(st.lists(spec, max_size=4))
    oks = draw(st.lists(st.integers(0, 10), max_size=3))
    return words, sents, duration, fps, out_fps, kept, gspecs, oks


def ids(p: dict, kind: str | None = None) -> list[str]:
    return [e["id"] for k in KINDS if kind in (None, k) for e in p[k]]


def revs(p: dict) -> dict[str, str]:
    return {e["id"]: e["rev"] for k in KINDS for e in p[k]}


def unique_anchors(p: dict) -> bool:
    return not any(re.search(r"-\d+$", x) for x in ids(p))


# ------------------------------------------------------------------------------------------------ the id function
def test_id_format_and_hash():
    a = decision_key("cut", ("main", 1000, 2500))
    assert a == decision_key("cut", ["main", 1000, 2500])
    assert re.fullmatch(r"cut:[0-9a-f]{10}", a)
    assert a != decision_key("cut", ("main", 1000, 2501))
    assert re.fullmatch(r"graphic:link-card:[0-9a-f]{10}", decision_key("graphic:link-card", ("x",)))
    assert rp.norm_kind("Link Card:2") == "link-card-2" and ":" not in rp.norm_kind("a:b")


def test_ms_rounding_edge_is_off_the_half_millisecond():
    # a 29.97 fps frame instant can land on an exact half millisecond; float noise either side must not move it
    t = 15 * 1001 / 30000  # 0.5005 s
    assert ms(t) == ms(t + 1e-12) == ms(t - 1e-12) == 500
    assert ms(1.0) == 1000 and ms(0.0) == 0


def test_word_snap_survives_ms_rounding():
    words = [{"w": "a", "t0": 1.0, "t1": 1.3}, {"w": "b", "t0": 1.3, "t1": 1.62}, {"w": "c", "t0": 2.0, "t1": 2.4}]
    pieces = from_dicts([{"src0": 0.9, "src1": 2.5, "out0": 0.0, "out1": 1.6, "f0": 0, "f1": 48}], 30.0)
    an = Anchors(pieces, 30.0, words)
    assert an.at_out(0.4) == an.at_out(0.4004) == an.at_out(0.3996) == ("main", 1300)
    assert an.at_out(1.1) == ("main", 2000)
    assert an.at_out(0.7) == ("main", 1300)  # inside word b: its start
    assert an.at_out(0.95) == ("main", 2000)  # in the gap before c: the next word


def test_clipped_first_word_anchors_on_its_real_start():
    """A word that starts before its piece is clipped on the output: the cue's src is that word's take-time start,
    before the piece (docs: src may lie before the piece), never the next word."""
    words = [{"w": "a", "t0": 1.0, "t1": 1.3, "i": 0}, {"w": "b.", "t0": 1.35, "t1": 1.6, "i": 1}]
    pieces = [{"src0": 1.1, "src1": 1.7, "sids": [0]}]
    place(pieces, 30.0)
    assert Anchors(from_dicts(pieces, 30.0), 30.0, words).at_out(0.0) == ("main", 1000)
    p = pack({"fps": 30.0, "pieces": pieces}, words=words, cues=make_cues(words, pieces))
    assert p["captions"][0]["src"] == 1.0
    q = pack({"fps": 30.0, "pieces": pieces}, words=words, cues=caption_cues(output_words(words, pieces), 32, 1))
    assert q["captions"][0]["src"] == 1.0 and q["captions"][0]["id"] == p["captions"][0]["id"]


def test_rush_and_time_at_a_cut_instant_come_from_the_same_piece():
    raw = [
        {"rush": "main", "src0": 0.0, "src1": 1.0, "out0": 0.0, "out1": 1.0, "f0": 0, "f1": 30},
        {"rush": "cam", "src0": 5.0, "src1": 6.0, "out0": 1.0, "out1": 2.0, "f0": 30, "f1": 60},
    ]
    an = Anchors(from_dicts(raw, 30.0), 30.0)
    assert an.take_of_out(1.0) == ("cam", 5.0)  # the next piece shows at the cut, as to_take says
    assert an.at_out(1.0) == ("cam", 5000)


def test_at_frame_is_independent_of_other_pieces():
    a = from_dicts(
        [
            {"src0": 0.0, "src1": 1.0, "out0": 0, "out1": 1.0, "f0": 0, "f1": 30},
            {"src0": 5.0, "src1": 6.0, "out0": 1.0, "out1": 2.0, "f0": 30, "f1": 60},
        ],
        30.0,
    )
    b = from_dicts(
        [
            {"src0": 0.0, "src1": 1.5, "out0": 0, "out1": 1.5, "f0": 0, "f1": 45},
            {"src0": 5.0, "src1": 6.0, "out0": 1.5, "out1": 2.5, "f0": 45, "f1": 75},
        ],
        30.0,
    )
    assert Anchors(a, 30.0).at_frame(40) == Anchors(b, 30.0).at_frame(55) == ("main", ms(5.0 + 10 / 30))
    assert Anchors(a, 30.0).at_frame(60, end=True) == ("main", 6000)  # an end frame belongs to the piece it closes
    assert Anchors(a, 30.0).at_frame(99) is None


def test_entries_without_a_take_anchor_have_null_src():
    pieces = place([{"src0": 1.0, "src1": 2.0, "sids": []}], 30.0)
    ov = {"id": "x", "kind": "camera", "owner": "camoverlay", "out0": 5.0, "out1": 6.0, "box": BOX, "z": 1}
    cue = {"t0": 7.0, "t1": 7.5, "text": "late"}
    p = pack({"fps": 30.0, "pieces": pieces}, cues=[cue], overlays=[ov])
    assert p["overlays"][0]["anchor"] == "out" and p["overlays"][0]["src0"] is None
    assert p["captions"][0]["anchor"] == "out" and p["captions"][0]["src"] is None
    doc = {"schema": "rushes.review_pack/1", **p}
    jsonschema.validate(doc, _schema())


def test_sentence_keys_without_sentence_times_say_so():
    """No sentences.json: a chapter or graphic anchored on a sentence id keys on that id, with anchor "sentence" and
    a null src (the schema's pairing), never "take" without a take time."""
    pieces = place([{"src0": 1.0, "src1": 2.0, "sids": [3]}], 30.0)
    g = {"id": "g", "kind": "lower-third", "template": "lower-third/clean", "params": {}, "f0": 3, "f1": 30}
    g |= {"out0": 0.1, "out1": 1.0, "box": BOX, "anchor": {"sid": 3, "k": 1}}
    edl = {"fps": 30.0, "pieces": pieces, "chapters": [{"t": 0.0, "title": "Intro", "id": 3}]}
    p = pack(edl, graphics=[g])
    ch, gx = p["chapters"][0], p["graphics"][0]
    assert (ch["anchor"], ch["src"], ch["key"]) == ("sentence", None, ["sid", 3])
    assert (gx["anchor"], gx["src"], gx["key"]) == ("sentence", None, ["lower-third", "sid", 3, 1])
    jsonschema.validate({"schema": "rushes.review_pack/1", **p}, _schema())


def test_overlay_without_a_box_has_no_box():
    pieces = place([{"src0": 1.0, "src1": 2.0, "sids": []}], 30.0)
    ov = {"id": "x", "kind": "sound", "owner": "music", "out0": 0.2, "out1": 0.6, "z": 1}
    p = pack({"fps": 30.0, "pieces": pieces}, overlays=[ov])
    assert "box" not in p["overlays"][0]
    jsonschema.validate({"schema": "rushes.review_pack/1", **p}, _schema())


def test_camoverlay_corner_decision_and_reason_appear_in_review_pack():
    pieces = place([{"src0": 1.0, "src1": 2.0, "sids": []}], 30.0)
    ov = {
        "id": "cam-0000",
        "kind": "camera",
        "owner": "camoverlay",
        "out0": 0.0,
        "out1": 1.0,
        "box": BOX,
        "z": 10,
        "corner": "bottom-left",
        "reason": "median face yaw -0.40 looks left; starts on the left",
        "params": {"corner": "bottom-left"},
    }
    p = pack({"fps": 30.0, "pieces": pieces}, overlays=[ov])
    decision = p["overlays"][0]
    assert decision["id"].startswith("overlay:camera:")
    assert decision["corner"] == "bottom-left"
    assert decision["reason"] == ov["reason"]
    assert decision["params"] == {"corner": "bottom-left"}
    jsonschema.validate({"schema": "rushes.review_pack/1", **p}, _schema())


# ------------------------------------------------------------------------------------------------ properties
@settings(max_examples=60, deadline=None)
@given(edits())
def test_rerun_without_edits_same_ids_and_revs(e):
    a, b = pack(**build_inputs(e)), pack(**build_inputs(e))
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    words, sents, duration, fps, out_fps, kept, gspecs, oks = e
    assert len(a["cuts"]) == len(kept) and len(a["removed"]) == len(sents) - len(kept)
    assert all(r["reasons"] == ["retake"] for r in a["removed"])


@settings(max_examples=100, deadline=None)
@given(edits(), st.data())
def test_changed_cut_changes_only_its_id(e, data):
    """Move one piece's start and/or end by one or two source frames and re-place the edit: only that cut: id
    changes (and the camera card that starts with it, when its start moved). Captions, graphics, chapters and
    removed sentences keep their ids even though every later output time moved."""
    words, sents, duration, fps, out_fps, kept, gspecs, oks = e
    base = build_inputs(e)
    pieces = base["edl"]["pieces"]
    j = data.draw(st.integers(0, len(pieces) - 1), label="piece")
    d0 = data.draw(st.sampled_from([0, -2, -1, 1, 2]), label="start frames")
    d1 = data.draw(st.sampled_from([0, -2, -1, 1, 2]), label="end frames")
    assume(d0 or d1)
    new = [{k: p[k] for k in ("src0", "src1", "sids")} for p in copy.deepcopy(pieces)]
    new[j]["src0"] = round(new[j]["src0"] + d0 / fps, 4)
    new[j]["src1"] = round(new[j]["src1"] + d1 / fps, 4)
    prev = new[j - 1]["src1"] if j else 0.0
    nxt = new[j + 1]["src0"] if j + 1 < len(new) else duration
    assume(prev + 0.01 < new[j]["src0"] and new[j]["src1"] < nxt - 0.01)
    new = place(new, out_fps)
    a = pack(**base)
    b = pack(**build_inputs(e, pieces=new))
    assume(unique_anchors(a) and unique_anchors(b))
    ca, cb = ids(a, "cuts"), ids(b, "cuts")
    assert [x == y for x, y in zip(ca, cb)] == [k != j for k in range(len(pieces))]
    for kind in ("removed", "chapters", "captions", "graphics"):
        assert ids(a, kind) == ids(b, kind), kind
    keep = lambda p: [o["id"] for o, src in zip(p["overlays"], base["overlays"]) if not (src["_piece"] == j and d0)]  # noqa: E731
    assert keep(a) == keep(b)


ANCHOR_MOVES = ["caption", "graphic", "chapter", "removed", "overlay"]


def _move_anchor(inp: dict, what: str, i: int) -> dict:
    """Change what one decision is anchored on (a different decision now)."""
    q = copy.deepcopy(inp)
    if what == "caption":  # the cue now starts one word later
        c = q["cues"][i]
        c["w0"] += 1
    elif what == "graphic":  # tied to another kept sentence
        g = q["graphics"][i]
        a = g["anchor"]
        now = q["sentences"][a["sid"]]["t0"] if "sid" in a else a["t"]
        others = [p["sids"][0] for p in q["edl"]["pieces"] if abs(q["sentences"][p["sids"][0]]["t0"] - now) > 0.01]
        g["anchor"] = {"sid": others[0]}
    elif what == "chapter":  # planned at another sentence
        q["plan"][i]["id"] = -100 - i
        q["edl"]["chapters"][i]["id"] = -100 - i
    elif what == "removed":
        sid = q["edl"]["cut_sentences"][i]
        q["sentences"][sid] = {**q["sentences"][sid], "t0": q["sentences"][sid]["t0"] + 0.01}
    elif what == "overlay":  # starts a frame later
        # On the frame grid, not out0 + 1/fps: the render (render/windows.py) and the pack put an overlay on frame
        # round(out0 * fps), and a piece's out0 can sit on a half frame (24 fps placed at 30 fps: 2.25 s = frame 67.5).
        # There out0 + 1/fps rounds to the same frame 68, so the overlay shows on the same frames: not a real move.
        o, fps = q["overlays"][i], q["edl"]["out_fps"]
        o["out0"] = round((round(o["out0"] * fps) + 1) / fps, 6)
    return q


def _take(spans: list[tuple[float, float]], ends: list[int]) -> tuple[list[dict], list[dict]]:
    """Words and sentences from explicit (t0, t1) spans; ``ends`` are the last word index of each sentence."""
    words = [{"w": "alpha" + ("." if i in ends else ""), "t0": a, "t1": b, "i": i} for i, (a, b) in enumerate(spans)]
    sents, w0 = [], 0
    for sid, w1 in enumerate(ends):
        text = " ".join(w["w"] for w in words[w0 : w1 + 1])
        sents.append({"id": sid, "w0": w0, "w1": w1, "t0": spans[w0][0], "t1": spans[w1][1], "text": text})
        w0 = w1 + 1
    return words, sents


# Hypothesis counterexample: a 24 fps take rendered at 30 fps puts piece 2's start (the overlay's out0) on a half
# output frame, 2.25 s = frame 67.5. A move of exactly 1/30 s rounded to the same frame 68 (render/windows.py).
_HALF_FRAME_OVERLAY = _take(
    [(0.37, 0.493), (0.543, 0.666), (1.316, 1.439), (1.489, 1.612), (1.662, 1.785), (1.835, 1.958), (2.008, 2.131)]
    + [(2.781, 3.234), (3.284, 3.737), (4.387, 4.51), (4.56, 4.683), (5.333, 5.456), (5.506, 5.629)]
    + [(6.279, 6.402), (6.452, 6.575)],
    [1, 6, 8, 10, 12, 14],
) + (7.225, 24.0, 30.0, [1, 2, 3], [], [2])


@settings(max_examples=100, deadline=None)
@given(edits(), st.sampled_from(ANCHOR_MOVES), st.integers(0, 50))
@example(e=_HALF_FRAME_OVERLAY, what="overlay", k=0)
def test_perturb_one_anchor_only_its_id_changes(e, what, k):
    base = build_inputs(e)
    src = {
        "caption": base["cues"][:-1],  # never the last cue: its successor word must exist
        "graphic": base["graphics"],
        "chapter": base["plan"],
        "removed": base["edl"]["cut_sentences"],
        "overlay": base["overlays"],
    }[what]
    assume(src)
    i = k % len(src)  # an index, not st.data(), so the counterexample above can be pinned with @example
    if what == "caption":
        assume(base["cues"][i]["w0"] < base["cues"][i]["w1"])  # the next word is in the same cue
    a, b = pack(**base), pack(**_move_anchor(base, what, i))
    assume(unique_anchors(a) and unique_anchors(b))
    changed = set(ids(a)) - set(ids(b))
    assert len(ids(a)) == len(ids(b)) and len(changed) == 1
    assert next(iter(changed)).startswith(what + ":")


PROPERTY_EDITS = ["caption-text", "graphic-hold", "graphic-params", "overlay-box", "chapter-title", "removed-reason"]


def _edit_property(inp: dict, what: str, i: int) -> dict:
    """Change what one decision is, not which decision it is."""
    q = copy.deepcopy(inp)
    if what == "caption-text":
        q["cues"][i]["text"] += " zulu"
    elif what == "graphic-hold":
        g = q["graphics"][i]
        g["f1"] += 5
        g["frames"] += 5
        g["out1"] = round(g["f1"] / q["edl"]["out_fps"], 6)
    elif what == "graphic-params":
        q["graphics"][i]["params"] = {"label": "changed"}
    elif what == "overlay-box":
        q["overlays"][i]["box"] = {**q["overlays"][i]["box"], "x": 0.05}
    elif what == "chapter-title":
        q["edl"]["chapters"][i]["title"] += " (new)"
        q["plan"][i]["title"] += " (new)"
    elif what == "removed-reason":
        q["flags"][str(q["edl"]["cut_sentences"][i])] = ["filler"]
    return q


@settings(max_examples=100, deadline=None)
@given(edits(), st.sampled_from(PROPERTY_EDITS), st.data())
def test_editing_a_decision_keeps_its_id_and_changes_its_rev(e, what, data):
    base = build_inputs(e)
    src = {
        "caption-text": base["cues"],
        "graphic-hold": base["graphics"],
        "graphic-params": base["graphics"],
        "overlay-box": base["overlays"],
        "chapter-title": base["plan"],
        "removed-reason": base["edl"]["cut_sentences"],
    }[what]
    assume(src)
    i = data.draw(st.integers(0, len(src) - 1))
    q = _edit_property(base, what, i)
    if what == "graphic-params":
        assume(base["graphics"][i]["params"] != q["graphics"][i]["params"])
    a, b = pack(**base), pack(**q)
    assume(unique_anchors(a) and unique_anchors(b))
    assert sorted(ids(a)) == sorted(ids(b))
    ra, rb = revs(a), revs(b)
    changed = [k for k in ra if ra[k] != rb[k]]
    assert len(changed) == 1 and changed[0].split(":")[0] == what.split("-")[0]


def test_moving_a_graphic_keeps_its_id_and_changes_its_rev():
    e = list(_fixed_edit())
    e[6] = [(0, 0, 90, "link-card", "docs", False)]
    base = build_inputs(tuple(e))
    moved = copy.deepcopy(base)
    g = moved["graphics"][0]
    g["f0"] += 375
    g["f1"] += 375
    g["out0"] = round(g["f0"] / moved["edl"]["out_fps"], 6)
    g["out1"] = round(g["f1"] / moved["edl"]["out_fps"], 6)

    before, after = pack(**base)["graphics"][0], pack(**moved)["graphics"][0]
    assert before["id"] == after["id"]
    assert before["rev"] != after["rev"]


def _said_take(spans):
    """Words and sentences of a take: ``spans`` lists each sentence's (start, words) and words are 0.123 s long with
    0.05 s gaps (as ``make_take`` makes them)."""
    words, sents = [], []
    for sid, (t0, ws) in enumerate(spans):
        w0 = len(words)
        for k, w in enumerate(ws.split()):
            a = round(t0 + k * 0.173, 3)
            words.append({"w": w, "t0": a, "t1": round(a + 0.123, 3), "i": len(words)})
        text = " ".join(w["w"] for w in words[w0:])
        sents.append({"id": sid, "w0": w0, "w1": len(words) - 1, "t0": t0, "t1": words[-1]["t1"], "text": text})
    return words, sents


# found on main: cue 0 and three more cues on its start word, cue 0 shuffled to index 1 and a duplicate at index 10;
# the duplicates were ordered by their ordinal's JSON text, where [.., 10] sorts before [.., 1]
_TWO_DIGIT_ORDINALS = (
    *_said_take(
        [
            (0.37, "alpha alpha."),
            (1.316, "alpha alpha."),
            (2.262, "alpha alpha."),
            (3.208, "alpha alpha alpha alpha alpha charlie."),
            (4.846, "alpha alpha alpha alpha alpha charlie."),
            (6.484, "alpha alpha."),
        ]
    ),
    7.43,
    24.0,
    24.0,
    [0, 1, 2, 3, 4, 5],
    [],
    [],
)


@settings(max_examples=60, deadline=None)
@given(edits(), st.integers(1, 3), st.randoms(use_true_random=False))
@example(_TWO_DIGIT_ORDINALS, 3, random.Random(0))
def test_ids_unique_and_independent_of_input_order(e, dup, rnd):
    base = build_inputs(e)
    extra = [dict(base["cues"][0], text=f"{base['cues'][0]['text']} {k}") for k in range(dup)]  # same start word
    base["cues"] = base["cues"] + extra
    base["overlays"] = base["overlays"] + [dict(o, id=o["id"] + "x", box={**o["box"], "w": 0.2}) for o in base["overlays"]]
    p = pack(**base)
    every = ids(p)
    assert len(every) == len(set(every))
    first = [c for c in p["captions"] if c["key"] == p["captions"][0]["key"]]
    assert len(first) == dup + 1 and {c["id"] for c in first} >= {
        f"{first[0]['id'].split('-')[0]}-{k}" for k in range(2, dup + 2)
    }
    shuffled = copy.deepcopy(base)
    for k in ("graphics", "overlays", "plan"):
        rnd.shuffle(shuffled[k])
    # cues: any order, except that cues on one start word (only made up here) keep the captions stage's order,
    # their ordinal; the overlays above differ in their stage ids, the graphics in their anchors
    order = list(range(len(base["cues"])))
    rnd.shuffle(order)
    same = {0, *range(len(base["cues"]) - dup, len(base["cues"]))}
    slots = iter(sorted(same))
    shuffled["cues"] = [base["cues"][next(slots) if i in same else i] for i in order]
    q = pack(**shuffled)
    m = lambda p: sorted((x["id"], x["rev"], json.dumps(x["key"])) for k in KINDS for x in p[k])  # noqa: E731
    assert m(p) == m(q)


def test_forced_hash_clashes_lengthen_every_clashing_id(monkeypatch):
    monkeypatch.setattr(rp, "HASH_LEN", 1)
    monkeypatch.setattr("rushes.decision_id.HASH_LEN", 1)  # assign_ids lives there
    entries = [{"key": ["main", k], "rev": "r"} for k in range(40)]  # 40 keys, 16 one-digit hashes: clashes
    rp.assign_ids(entries, lambda e: "cut")
    got = {json.dumps(e["key"]): e["id"] for e in entries}
    assert len(set(got.values())) == 40 and not any("-" in i for i in got.values())
    for e in entries:  # each id is the shortest prefix of the full hash that no other key shares
        h = e["id"].split(":")[1]
        full = rp.digest(e["key"])
        assert full.startswith(h)
        others = [rp.digest(x["key"]) for x in entries if x is not e]
        assert not any(o.startswith(h) for o in others)
        assert len(h) == 1 or any(o.startswith(h[:-1]) for o in others)
    rev = list(reversed(copy.deepcopy(entries)))
    rp.assign_ids(rev, lambda e: "cut")
    assert {json.dumps(e["key"]): e["id"] for e in rev} == got  # order never matters


def test_identical_keys_are_numbered_by_their_ordinal_not_rev_or_position():
    a = [{"key": [1], "rev": "aaaa", "_ord": [2.0, "b"]}, {"key": [1], "rev": "bbbb", "_ord": [1.0, "a"]}]
    b = list(reversed(copy.deepcopy(a)))
    rp.assign_ids(a, lambda e: "caption")
    rp.assign_ids(b, lambda e: "caption")
    by = lambda es: {e["_ord"][1]: e["id"] for e in es}  # noqa: E731
    assert by(a) == by(b) and by(a)["b"] == by(a)["a"] + "-2"


def test_duplicate_ordinals_compare_as_numbers():
    """Ordinals are compared value by value, numbers as numbers: [1] comes before [10] and [2], whatever the text."""
    es = [{"key": [7], "rev": r, "_ord": o} for r, o in (("c", [0.5, 10]), ("a", [0.5, 1]), ("b", [0.5, 2]))]
    rp.assign_ids(es, lambda e: "caption")
    base = es[1]["id"]
    assert [e["id"] for e in es] == [f"{base}-3", base, f"{base}-2"]
    mixed = [{"key": [7], "rev": "x", "_ord": [1, None]}, {"key": [7], "rev": "y", "_ord": [1, "gfx-000"]}]
    rp.assign_ids(mixed, lambda e: "caption")  # None and text in one place: no TypeError, a fixed order
    assert mixed[1]["id"].endswith("-2")


def _with_duplicates(base, n):
    """True duplicates: ``n`` more caption cues on the first cue's start word, graphics on the first graphic's anchor
    and frame, overlays over the first overlay's frames (no ``assume(unique_anchors)``: the keys collide on purpose)."""
    base = copy.deepcopy(base)
    c0 = base["cues"][0]
    base["cues"][1:1] = [dict(c0, text=f"{c0['text']} {k}") for k in range(n)]
    if base["graphics"]:
        g0 = base["graphics"][0]
        base["graphics"] += [dict(g0, id=f"{g0['id']}-d{k}", params={"label": f"dup {k}"}) for k in range(n)]
    if base["overlays"]:
        o0 = base["overlays"][0]
        base["overlays"] += [dict(o0, id=f"{o0['id']}-d{k}", box={**o0["box"], "w": 0.1 + k / 10}) for k in range(n)]
    return base


@settings(max_examples=100, deadline=None)
@given(edits(), st.integers(1, 3), st.sampled_from(["captions", "graphics", "overlays"]), st.data())
def test_editing_one_duplicate_keeps_every_id(e, n, section, data):
    """Two decisions on the same anchor are numbered -2, -3, ... by an ordinal nobody edits (their place in the
    stage's output and the stage's own id), so editing one of them (its text, template parameters or box) changes
    its rev only: no -N moves to the other."""
    base = _with_duplicates(build_inputs(e), n)
    a = pack(**base)
    keys = [rp.canon(x["key"]) for x in a[section]]
    dups = [k for k, x in enumerate(keys) if keys.count(x) > 1]
    if not dups:
        return  # the first decision fell outside every piece: nothing duplicated in this section
    which = data.draw(st.sampled_from(dups))
    ref = a[section][which]
    edited = copy.deepcopy(base)
    if section == "captions":
        k = next(i for i, c in enumerate(edited["cues"]) if rp._r(c["t0"]) == ref["t0"] and c["text"] == ref["text"])
        edited["cues"][k]["text"] = "Zz " + edited["cues"][k]["text"]
    elif section == "graphics":
        g = next(g for g in edited["graphics"] if g["id"] == ref["ref"])
        g["params"] = {"label": "AAA edited"}
    else:
        o = next(o for o in edited["overlays"] if o["id"] == ref["ref"])
        o["box"] = {**o["box"], "h": 0.05}
    b = pack(**edited)
    assert ids(b) == ids(a)
    assert [x["rev"] for x in b[section]] != [x["rev"] for x in a[section]]
    assert len(set(ids(b))) == len(ids(b))


# ------------------------------------------------------------------------------------------------ chapters, removed
def _two_piece_take():
    words = [{"w": w, "t0": 1.0 + i * 0.3, "t1": 1.25 + i * 0.3, "i": i} for i, w in enumerate("a b. c d. e f.".split())]
    sents = [
        {"id": 0, "w0": 0, "w1": 1, "t0": 1.0, "t1": 1.55, "text": "a b."},
        {"id": 1, "w0": 2, "w1": 3, "t0": 1.6, "t1": 2.15, "text": "c d."},
        {"id": 2, "w0": 4, "w1": 5, "t0": 2.2, "t1": 2.75, "text": "e f."},
    ]
    return words, sents


def test_chapter_anchors_on_the_planned_sentence_not_the_first_kept_one():
    words, sents = _two_piece_take()
    plan = [{"id": 0, "title": "Intro"}, {"id": 1, "title": "Middle"}]
    kept_all = make_pieces(sents, [0, 1, 2], 30.0, 4.0)
    kept_02 = make_pieces(sents, [0, 2], 30.0, 4.0)
    edl_all = {"fps": 30.0, "pieces": kept_all, "kept_sentences": [0, 1, 2], "chapters": [{"t": 0, "title": "Intro", "id": 0}]}
    edl_all["chapters"].append({"t": 0.6, "title": "Middle", "id": 1})
    edl_02 = {"fps": 30.0, "pieces": kept_02, "kept_sentences": [0, 2], "chapters": [{"t": 0, "title": "Intro", "id": 0}]}
    edl_02["chapters"].append({"t": 0.5, "title": "Middle", "id": 2})  # the cut stage walked sentence 1 forward to 2
    a = pack(edl_all, words=words, sentences=sents, plan=plan)
    b = pack(edl_02, words=words, sentences=sents, plan=plan)
    assert ids(a, "chapters") == ids(b, "chapters")  # the same decision: "a chapter at sentence 1"
    assert a["chapters"][1]["rev"] != b["chapters"][1]["rev"]  # what it opens on changed
    assert b["chapters"][1]["plan_sid"] == 1 and b["chapters"][1]["sid"] == 2 and b["chapters"][1]["src"] == 1.6


def test_removed_sentences_say_why():
    words, sents = _two_piece_take()
    pieces = make_pieces(sents, [0], 30.0, 4.0)
    edl = {"engine": "words", "fps": 30.0, "pieces": pieces, "kept_sentences": [0], "cut_sentences": [1, 2]}
    p = pack(edl, words=words, sentences=sents, flags={"1": ["retake", "said again later"]}, edits_cut={2})
    assert [(r["sid"], r["reasons"]) for r in p["removed"]] == [(1, ["retake"]), (2, ["edits.json"])]
    # the silence engine keeps whole sentences only: one outside every piece was too quiet to count,
    # one flagged but still inside a piece is kept (not removed)
    sil = {"engine": "silence", "fps": 30.0, "pieces": pieces, "kept_sentences": [0], "cut_sentences": [0]}
    q = pack(sil, words=words, sentences=sents, flags={"0": ["filler"]})
    assert [r["sid"] for r in q["removed"]] == [1, 2]
    assert q["removed"][0]["reasons"] == ["quiet"]


@pytest.mark.parametrize(
    ("engine", "warning", "more", "code"),
    [
        ("words", None, {"shortened": {1}}, "length"),
        ("words", None, {"shortened": {1}, "scanned": {1}}, "scan"),
        (
            "words",
            "dropped sentence 1 ('c d.'): the recording cuts it off at its end with the voice still sounding; keep it",
            {},
            "cut_off",
        ),
        (
            "words",
            "dropped sentence 1 ('c d.'): the source picture under it is damaged; keep it over a still picture",
            {},
            "damaged",
        ),
        ("words", "dropped sentence 1 (no_voice): no sound under it and no word aligned; keep it", {}, "no_voice"),
        (
            "words",
            "ending trimmed to the last complete sentence: the source ends mid-sentence (dropped sentences 1, 2, ending 'e f.'); keep them",
            {},
            "fragment",
        ),
        ("words", "dropped sentence 1: its words overlap the next ones", {}, "no_clean_cut"),
        ("words", "dropped sentence 12 (no_voice): no sound under it", {}, "unknown"),
        ("words", "dropped sentences [1, 2]: no sound under them (only partly kept)", {}, "no_voice"),
        ("words", None, {}, "unknown"),
        ("highlights", None, {}, "not_chosen"),
        ("auto-editor", None, {}, "quiet"),
    ],
)
def test_a_removed_sentence_takes_its_reason_from_the_record_that_knows_it(engine, warning, more, code):
    words, sents = _two_piece_take()
    edl = {"engine": engine, "fps": 30.0, "pieces": make_pieces(sents, [0], 30.0, 4.0), "kept_sentences": [0]}
    edl["warnings"] = [warning] if warning else []
    r = pack(edl, words=words, sentences=sents, **more)["removed"][0]
    assert (r["sid"], r["reasons"]) == (1, [code])
    said = r["why"]
    assert said == CUT[code]
    assert "engine" not in said and "_" not in said


def test_a_part_of_a_sentence_and_a_filler_say_so():
    words, sents = _two_piece_take()
    pieces = place([{"src0": 0.9, "src1": 1.9, "sids": [0]}], 30.0)
    p = pack({"engine": "silence", "fps": 30.0, "pieces": pieces, "kept_sentences": [0]}, words=words, sentences=sents)
    assert [r["reasons"] for r in p["removed"]] == [["partly"], ["quiet"]]
    sents[1]["text"] = "Um, uh."
    p = pack({"engine": "words", "fps": 30.0, "pieces": pieces, "kept_sentences": [0]}, words=words, sentences=sents)
    assert p["removed"][0]["reasons"] == ["filler"]


def test_every_cut_producer_has_a_plain_sentence_in_the_table_the_studio_reads():
    from rushes import loud_moments, trims, word_cuts
    from rushes.stages.cut import CUT_FLAGS, TRIM_KEYS
    from rushes.stages.retakes import LLM_LABELS
    from rushes.storyboard.board import FLAG_WHY

    props = json.loads((SCHEMA_DIR / "trims.json").read_text())["properties"]["items"]["items"]["properties"]
    kinds = set(trims.KINDS) | {k for k, _ in TRIM_KEYS} | set(props["reason"]["enum"])
    kinds.update(_schema()["properties"]["trims"]["items"]["properties"]["reason"]["enum"])
    assert kinds | CUT_FLAGS | set(LLM_LABELS) <= CUT.keys()
    assert all(cut_reason(flag) != CUT["unknown"] for flag in FLAG_WHY)
    assert set(trims.NO_ROOM) | (set(props["why"]["anyOf"][1]["enum"]) - {None}) <= KEEP.keys()
    for reason in [
        loud_moments.AROUND_OUT,
        loud_moments.MORE,
        loud_moments.BLACK,
        word_cuts.WORDS_GONE,
        "left over from a removed sentence: and",
    ]:
        assert cut_reason(reason) != CUT["unknown"]
    for kind, sentence in CUT.items():
        assert sentence.startswith("Cut: ") and "_" not in sentence and sentence != f"Cut: {kind}"
    ui = (Path(__file__).parents[1] / "ui/src/lib/decisionText.ts").read_text(encoding="utf-8")
    assert "src/rushes/data/cut-reasons.json" in ui


@pytest.mark.parametrize("second", [False, True])
def test_a_repeat_points_to_the_copy_that_plays(second):
    from rushes import trims

    from .test_trims import detect, seq

    words = seq("we go go now")
    (tr,) = detect(words)
    trims.annotate([tr], "main")
    if second:
        tr.update(moved="second", w0=2, w1=2, t0=words[2]["t0"], t1=words[2]["t1"])
    tr.update(cut0=tr["t0"], cut1=tr["t1"])
    pieces = place([{"src0": 0.3, "src1": tr["cut0"], "sids": []}, {"src0": tr["cut1"], "src1": 2.0, "sids": []}], 30.0)
    edl = {"fps": 30.0, "pieces": pieces}
    p = pack(edl, words=words, trims=[tr])
    (row,) = p["trims"]
    assert row["why"] == tr["why"] == p["cuts"][1]["why_before"] == "Cut: says it twice"
    origin = words[1 if second else 2]["t0"]
    assert row["kept"] == {"text": "go", "src0": origin, "out0": pytest.approx(to_output(from_dicts(pieces), origin))}
    assert len(rp.cut_lines(p)) == 1
    edl["trimmed_words"] = [1, 2]
    assert "kept" not in pack(edl, words=words, trims=[tr])["trims"][0]


def test_the_kept_words_can_follow_a_cut_aside():
    words, sents = _two_piece_take()
    words[4]["w"], sents[2]["text"] = "a", "a f."
    pieces = make_pieces(sents, [2], 30.0, 4.0)
    edl = {"fps": 30.0, "pieces": pieces, "kept_sentences": [2]}
    restart, aside = pack(edl, words=words, sentences=sents, flags={"0": ["false_start"], "1": ["editor"]})["removed"]
    assert restart["kept"]["text"] == "a" and restart["kept"]["src0"] == words[4]["t0"]
    assert "kept" not in aside and aside["why"] == "Cut: an aside for the editor"


def test_a_pause_has_a_reason_even_without_a_transcript():
    pieces = place([{"src0": 0.0, "src1": 1.0, "sids": []}, {"src0": 2.0, "src1": 3.0, "sids": []}], 30.0)
    p = pack({"fps": 30.0, "pieces": pieces})
    assert rp.cut_lines(p) == ["0:01.000  Cut: shortens a pause"]
    assert "Cut: shortens a pause" in rp.markdown(p)


# ------------------------------------------------------------------------------------------------ schema and content
def _schema() -> dict:
    return json.loads((SCHEMA_DIR / "review_pack.json").read_text(encoding="utf-8"))


def test_schema_is_valid_and_matches_the_artifact_name():
    s = _schema()
    jsonschema.Draft202012Validator.check_schema(s)
    assert s["properties"]["schema"]["const"] == "rushes.review_pack/1"
    assert s["properties"]["counts"]["additionalProperties"] is False and set(s["properties"]["counts"]["required"]) == set(KINDS)
    bad = {
        "schema": "rushes.review_pack/1",
        **pack({"fps": 30.0, "pieces": place([{"src0": 0.0, "src1": 1.0, "sids": []}], 30.0)}),
    }
    bad["counts"]["extra"] = 1
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, s)


@settings(max_examples=30, deadline=None)
@given(edits())
def test_pack_validates_and_ids_carry_their_kind(e):
    p = pack(**build_inputs(e))
    jsonschema.validate({"schema": "rushes.review_pack/1", **p}, _schema())
    assert p["id_scheme"] == "rushes.decision-id/1"
    for k in KINDS:
        for x in p[k]:
            pre = {"graphics": f"graphic:{x.get('kind')}:", "overlays": f"overlay:{x.get('kind')}:"}.get(
                k, rp.PREFIX.get(k, "") + ":"
            )
            assert (
                x["id"].startswith(pre)
                and x["id"].split(":")[-1].split("-")[0] == rp.digest(x["key"])[: len(x["id"].split(":")[-1].split("-")[0])]
            )


def test_entries_carry_times_and_positions():
    words, sents = _two_piece_take()
    pieces = make_pieces(sents, [0, 1], 30.0, 4.0)
    edl = {"fps": 30.0, "pieces": pieces, "runtime": pieces[-1]["out1"], "chapters": [{"t": 0.0, "title": "Intro", "id": 0}]}
    p = pack(edl, words=words, sentences=sents, cues=make_cues(words, pieces))
    c = p["cuts"][0]
    assert (
        c["n"] == 1 and c["src0"] == pieces[0]["src0"] and c["out0"] == 0.0 and c["frames"] == pieces[0]["f1"] - pieces[0]["f0"]
    )
    assert c["text"] == "a b." and c["stale"] is False and c["anchor"] == "take"
    assert p["chapters"][0]["title"] == "Intro" and p["chapters"][0]["t"] == 0.0
    assert [x["n"] for x in p["captions"]] == list(range(1, len(p["captions"]) + 1))
    assert p["counts"]["cuts"] == len(p["cuts"]) and p["runtime"] == pieces[-1]["out1"]
    assert list(p["captions"][0])[:5] == ["id", "rev", "n", "anchor", "key"]


def test_placement_attached_by_cue_position_and_part_of_the_rev():
    words = [{"w": w, "t0": 1.0 + i * 0.3, "t1": 1.25 + i * 0.3, "i": i} for i, w in enumerate("one two three.".split())]
    pieces = make_pieces([{"t0": 1.0, "t1": 1.85}], [0], 30.0, 3.0)
    cues = make_cues(words, pieces)
    placed = [{"t0": c["t0"], "t1": c["t1"], "baseline": 0.8, "style": "halo", "box": [0.2, 0.75, 0.6, 0.05]} for c in cues]
    edl = {"fps": 30.0, "pieces": pieces, "runtime": pieces[-1]["out1"]}
    p = pack(edl, words=words, cues=cues, placement=placed)
    assert p["captions"][0]["placement"] == {"baseline": 0.8, "style": "halo", "box": [0.2, 0.75, 0.6, 0.05]}
    lifted = [dict(x, baseline=0.6) for x in placed]
    q = pack(edl, words=words, cues=cues, placement=lifted)
    assert ids(p) == ids(q) and p["captions"][0]["rev"] != q["captions"][0]["rev"]
    r = pack(edl, words=words, cues=cues, placement=[placed[0], placed[0]])
    assert "placement" not in r["captions"][0] and any("placement" in w for w in r["warnings"])


@pytest.mark.parametrize("style_lines", [1, 2])
def test_caption_cues_match_the_captions_stage(style_lines):
    from rushes.stages.captions import cue_times, split_lines

    words = [
        [i * 0.3, i * 0.3 + 0.25, w] for i, w in enumerate("the quick brown fox jumps over the lazy dog again and again.".split())
    ]
    cues = caption_cues(words, 16, style_lines)
    chunks = chunk_words(words, 16, style_lines)
    assert [c["t0"] for c in cues] == [c[0][0] for c in chunks]  # anchors on the first word
    assert [c["t1"] for c in cues] == [t1 for _, t1, _ in cue_times(chunks)]
    assert [c["text"] for c in cues] == [
        "\n".join(" ".join(x[2] for x in ln) for ln in split_lines(c, 16, style_lines)) for c in chunks
    ]


# ------------------------------------------------------------------------------------------------ files and CLI
def _fixed_edit():
    return _FixedDraw()(edits())


class _FixedDraw:
    """The smallest example of a strategy: a deterministic take for file tests."""

    def __call__(self, strategy, label=None):
        from hypothesis import find

        return find(strategy, lambda _: True)


def _write_run(run, e, gspecs=None, oks=None, state=True):
    from rushes.artifacts import write_artifact

    words, sents, duration, fps, out_fps, kept, g0, o0 = e
    e = (words, sents, duration, fps, out_fps, kept, g0 if gspecs is None else gspecs, o0 if oks is None else oks)
    inp = build_inputs(e)
    w = run / "work"
    (w / "overlays").mkdir(parents=True, exist_ok=True)
    edl = {**inp["edl"], "source": "take.mp4", "reject": [], "warnings": []}
    write_artifact(w / "edl.json", "edl", edl)
    write_artifact(w / "words.json", "words", words)
    write_artifact(w / "sentences.json", "sentences", sents)
    write_artifact(w / "plan.json", "plan", {"chapters": inp["plan"]})
    write_artifact(w / "flags.json", "flags", inp["flags"])
    write_artifact(w / "words_out.json", "words_out", output_words(words, inp["edl"]["pieces"]))
    write_artifact(w / "captions.json", "captions", {"chunks": len(inp["cues"]), "lint": [], "cues": inp["cues"]})
    write_artifact(w / "graphics.json", "graphics", {"engine": "fake", "reason": None, "cues": inp["graphics"], "skipped": []})
    gov = [
        {"id": c["id"], "kind": "graphic", "owner": "graphics", "out0": c["out0"], "out1": c["out1"], "box": c["box"], "z": 20}
        for c in inp["graphics"]
    ]
    write_artifact(w / "overlays" / "graphics.json", "overlays", {"owner": "graphics", "overlays": gov})
    cam = [{k: v for k, v in o.items() if k != "_piece"} for o in inp["overlays"]]
    write_artifact(w / "overlays" / "camoverlay.json", "overlays", {"owner": "camoverlay", "overlays": cam})
    if state:
        prod = {
            "edl.json": "cut",
            "captions.json": "captions",
            "graphics.json": "graphics",
            "overlays/camoverlay.json": "camoverlay",
        }
        files = {f"work/{k}": {"stage": v, "key": "k", "id": [0, 0]} for k, v in prod.items()}
        (run / "state.json").write_text(json.dumps({"schema": "rushes.state/2", "stages": {}, "files": files}), encoding="utf-8")
    return inp


GSPECS = [(0, 1, 30, "link-card", "docs", False), (1, 0, 30, "lower-third", "me", True)]


def test_build_writes_draft_review_from_work_files(tmp_path):
    from rushes.artifacts import read_artifact
    from rushes.review_pack import build

    e = _fixed_edit()
    run = tmp_path / "run"
    inp = _write_run(run, e, GSPECS, [1])
    got = build(run)
    rj, md = run / "work" / "draft" / "review.json", run / "work" / "draft" / "review.md"
    assert got["path"] == str(rj) and got["summary"] == str(md)
    doc = read_artifact(rj, "review_pack")  # validates against the schema
    n_sent, n_kept = len(e[1]), len(e[5])
    assert doc["counts"] == {
        "cuts": n_kept,
        "removed": n_sent - n_kept,
        "trims": 0,
        "chapters": n_kept,
        "captions": len(inp["cues"]),
        "graphics": 2,
        "overlays": 1,
    }
    assert [o["owner"] for o in doc["overlays"]] == ["camoverlay"]  # graphics come from graphics.json, once
    assert {g["ref"] for g in doc["graphics"]} == {"gfx-000-link-card", "gfx-001-lower-third"}
    assert {g["reason"] for g in doc["graphics"]} == {"placed after value landed"}
    assert doc["missing"] == [] and doc["warnings"] == [] and doc["links"] == {"draft": None, "review": None}
    assert not any(x["stale"] for k in KINDS for x in doc[k])
    text = md.read_text(encoding="utf-8")
    for x in doc["cuts"] + doc["captions"] + doc["graphics"]:
        assert f"`{x['id']}`" in text
    before = rj.read_bytes()
    assert build(run)["cuts"] == got["cuts"] and rj.read_bytes() == before  # byte-identical: no timestamps
    assert build(run, live=lambda owner: owner != "camoverlay")["counts"]["overlays"] == 0
    dest = tmp_path / "elsewhere"
    assert build(run, dest)["path"] == str(dest / "review.json") and (dest / "review.md").exists()


def _bump(path, secs):
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + int(secs * 1e9)))


def test_entries_from_files_older_than_the_edl_are_stale(tmp_path):
    """`rushes run --only cut captions`: the EDL and captions are new, graphics and the camera card are not."""
    from rushes.review_pack import build

    run = tmp_path / "run"
    _write_run(run, _fixed_edit(), GSPECS, [0])
    w = run / "work"
    _bump(w / "edl.json", 10)
    _bump(w / "captions.json", 20)  # captions re-ran after the cut
    p = build(run)
    assert p["counts"]["graphics"] and p["counts"]["overlays"] and p["counts"]["chapters"]
    assert all(x["stale"] for x in p["graphics"] + p["overlays"])
    assert not any(x["stale"] for x in p["captions"] + p["chapters"] + p["cuts"] + p["removed"])
    warn = "\n".join(p["warnings"])
    assert "work/graphics.json (graphics stage) is older than work/edl.json" in warn
    assert "--force --only graphics`" in warn and "--force --only camoverlay`" in warn  # a command that re-runs it
    assert "work/overlays/camoverlay.json (camoverlay stage)" in warn and "captions.json" not in warn
    assert "(stale)" in (w / "draft" / "review.md").read_text(encoding="utf-8")
    _bump(w / "edl.json", 30)  # now everything downstream is older
    assert all(x["stale"] for x in build(run)["captions"])


def test_stale_uses_the_edl_fingerprint_each_consumer_recorded(tmp_path):
    """Recorded inputs decide, not mtimes: a forced cut that rewrites the same EDL under the same key leaves its
    consumers fresh (their cache stays valid too); a changed EDL makes the consumers that ran on the old one stale."""
    from rushes.artifacts import read_artifact, write_artifact
    from rushes.pipeline import _file_id, run_file_fp
    from rushes.review_pack import build

    run = tmp_path / "run"
    _write_run(run, _fixed_edit(), GSPECS, [0])
    w = run / "work"
    st = json.loads((run / "state.json").read_text(encoding="utf-8"))

    def record_cut():
        st["files"]["work/edl.json"] = {"stage": "cut", "key": "cut-key-1", "id": _file_id(w / "edl.json")}

    record_cut()
    fp = run_file_fp(run, st["files"], w / "edl.json", "graphics")
    st["stages"] = {s: {"status": "done", "key": s, "inputs": {"work/edl.json": fp}} for s in ("captions", "graphics")}
    (run / "state.json").write_text(json.dumps(st), encoding="utf-8")
    edl = read_artifact(w / "edl.json", "edl")
    write_artifact(w / "edl.json", "edl", edl)  # rushes run --force --only cut: same EDL, same key, newer file
    _bump(w / "edl.json", 50)
    record_cut()
    (run / "state.json").write_text(json.dumps(st), encoding="utf-8")
    p = build(run)
    assert not any(x["stale"] for x in p["captions"] + p["graphics"])
    assert all(x["stale"] for x in p["overlays"])  # camoverlay recorded no inputs: the mtime fallback still applies
    write_artifact(w / "edl.json", "edl", {**edl, "chapters": []})  # a different cut (new content, no state update)
    p = build(run)
    assert all(x["stale"] for x in p["captions"] + p["graphics"])
    warn = "\n".join(p["warnings"])
    assert "work/captions.json (captions stage) ran on an older work/edl.json" in warn
    assert "`rushes run <take> --profile <profile> --force --only captions`" in warn


def test_older_captions_without_a_cue_list_are_rebuilt_with_a_warning(tmp_path):
    from rushes.artifacts import write_artifact
    from rushes.review_pack import build

    run = tmp_path / "run"
    inp = _write_run(run, _fixed_edit(), [], [])
    write_artifact(run / "work" / "captions.json", "captions", {"chunks": len(inp["cues"]), "lint": []})
    _bump(run / "work" / "captions.json", 5)
    p = build(run)
    assert p["counts"]["captions"] == len(inp["cues"]) and any("no cue list" in x for x in p["warnings"])
    exact = pack(**inp)
    assert ids(p, "captions") == ids(exact, "captions")  # the snapped anchors find the same start words
    assert "work/words_out.json" in p["inputs"]


def test_build_with_only_an_edl_lists_what_is_missing(tmp_path):
    from rushes.artifacts import write_artifact
    from rushes.review_pack import build

    pieces = place([{"src0": 1.0, "src1": 3.0, "sids": []}], 30.0)
    w = tmp_path / "work"
    w.mkdir()
    edl = {"fps": 30.0, "out_fps": 30.0, "engine": "silence", "source": "t.mp4", "pieces": pieces, "runtime": 2.0}
    edl |= {"source_duration": 4.0, "cut_sentences": [], "kept_sentences": [], "chapters": [], "reject": [], "warnings": []}
    write_artifact(w / "edl.json", "edl", edl)
    p = build(tmp_path)
    assert p["counts"]["cuts"] == 1 and p["counts"]["captions"] == 0
    assert any(m.startswith("work/captions.json") for m in p["missing"])


def test_edits_cut_from_the_take_folder_is_a_reason(tmp_path):
    from rushes.review_pack import build

    e = _fixed_edit()
    run, take = tmp_path / "run", tmp_path / "take"
    take.mkdir()
    _write_run(run, e, [], [])
    sid = next(s["id"] for s in e[1] if s["id"] not in e[5])
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [sid]}), encoding="utf-8")
    p = build(run, take=take)
    assert "edits.json" in next(r for r in p["removed"] if r["sid"] == sid)["reasons"]


def test_missing_edl_is_usage_error(tmp_path, capsys):
    from rushes.cli import main

    take = tmp_path / "take"
    take.mkdir()
    rc = main(["review-pack", str(take), "--out", str(tmp_path / "run"), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 2 and env["ok"] is False and env["error"]["kind"] == "usage" and "--to cut" in env["error"]["fix"]
    assert env["command"] == "review-pack"


def test_review_pack_cli_json(tmp_path, capsys):
    from rushes.cli import main

    take = tmp_path / "take"
    take.mkdir()
    run = tmp_path / "run"
    _write_run(run, _fixed_edit(), [], [])
    rc = main(["review-pack", str(take), "--out", str(run), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 0 and env["rushes_json"] == 1 and env["ok"] and env["command"] == "review-pack"
    assert Path(env["data"]["path"]).as_posix().endswith("work/draft/review.json") and env["data"]["counts"]["cuts"] >= 2
    assert env["data"]["cuts"][0]["id"].startswith("cut:")
    assert main(["review-pack", str(take), "--out", str(run)]) == 0
    assert "review pack:" in capsys.readouterr().out


def test_contract_lists_review_pack():
    from rushes.cli import build_parser
    from rushes.contract import contract

    c = contract(build_parser())["commands"]["review-pack"]
    assert {"--json", "--dest", "--out", "--profile"} <= set(c["flags"]) and c["positionals"] == ["take"] and c["tier"] == "beta"


# ------------------------------------------------------------------------------------------------ the sample take
def _sample_pack(sample_run, capsys):
    from rushes.cli import main

    from .conftest import SAMPLE_ARGS

    rc = main(["review-pack", str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 0 and env["ok"], env
    return env["data"]


@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_sample_run_rerun_without_edits_keeps_every_id(sample_run, capsys):
    from rushes.cli import main

    from .conftest import SAMPLE_ARGS

    a = _sample_pack(sample_run, capsys)
    assert a["counts"]["cuts"] > 1 and a["counts"]["captions"] > 5 and a["missing"] == [] and a["warnings"] == []
    assert a["links"]["draft"] is None and not any(x["stale"] for k in KINDS for x in a[k])
    first = (sample_run.out / "work" / "draft" / "review.json").read_bytes()
    rc = main(["run", str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out), "--json"])
    assert rc == 0, capsys.readouterr().out
    capsys.readouterr()
    b = _sample_pack(sample_run, capsys)
    assert ids(a) == ids(b) and revs(a) == revs(b)
    assert (sample_run.out / "work" / "draft" / "review.json").read_bytes() == first
    # a forced cut rewrites the same EDL under the same key: its consumers stay cached, and so stay fresh here
    rc = main(["run", str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out), "--force", "--only", "cut", "--json"])
    assert rc == 0, capsys.readouterr().out
    capsys.readouterr()
    c = _sample_pack(sample_run, capsys)
    assert c["warnings"] == [] and not any(x["stale"] for k in KINDS for x in c[k]) and ids(c) == ids(a)


@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_sample_run_changed_cut_changes_only_its_ids(sample_run, capsys):
    """Cut one sentence of a middle piece in edits.json: the piece that held it (and a neighbour the cut stage may
    regrow into the freed room) get new ids; every other piece, and every caption away from it, keeps its id."""
    from rushes.cli import main

    from .conftest import SAMPLE_ARGS

    a = _sample_pack(sample_run, capsys)
    k = len(a["cuts"]) // 2
    sid = a["cuts"][k]["sids"][-1]
    (sample_run.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [sid]}), encoding="utf-8")
    rc = main(["run", str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out), "--only", "cut", "captions", "--json"])
    assert rc == 0, capsys.readouterr().out
    capsys.readouterr()
    b = _sample_pack(sample_run, capsys)
    near = {k - 1, k, k + 1}
    far = [c["id"] for i, c in enumerate(a["cuts"]) if i not in near]
    assert set(far) <= set(ids(b, "cuts"))
    assert a["cuts"][k]["id"] not in ids(b, "cuts")
    removed = next(r for r in b["removed"] if r["sid"] == sid)
    assert removed["reasons"] == ["edits.json"] and sid not in {r["sid"] for r in a["removed"]}
    assert set(ids(a, "removed")) <= set(ids(b, "removed"))
    lo = min(a["cuts"][i]["src0"] for i in near if 0 <= i < len(a["cuts"]))
    hi = max(a["cuts"][i]["src1"] for i in near if 0 <= i < len(a["cuts"]))
    away = lambda p: [c["id"] for c in p["captions"] if not lo <= c["src"] <= hi]  # noqa: E731
    assert away(a) == away(b) and len(away(a)) > 3
    assert not any(x["stale"] for x in b["captions"] + b["chapters"])  # cut and captions re-ran


TRIM_WORDS = ["so", "it", "works", "watch", "this", "click", "here", "then", "save", "now", "okay", "really", "absolutely"]


@st.composite
def cut_takes(draw):
    """Output words of a jump-cut edit, normal or dense speech (words 0.08-0.25 s, gaps 0-0.05 s, mostly sentence
    ends), with cuts at a share of the gaps over 0.1 s: the shapes that sit on the reading rules' thresholds."""
    dense = draw(st.booleans())
    ws, t = [], draw(st.floats(0, 0.5))
    for i in range(draw(st.integers(2, 50))):
        dur = draw(st.floats(0.08, 0.25) if dense else st.floats(0.12, 0.6))
        end = draw(st.integers(0, 9)) < (7 if dense else 2)
        ws.append([round(t, 3), round(t + dur, 3), draw(st.sampled_from(TRIM_WORDS)) + ("." if end else ""), i])
        gaps = [0.0, 0.02, 0.05] if dense else [0.0, 0.02, 0.05, 0.1, draw(st.floats(0, 0.8))]
        t += dur + draw(st.sampled_from(gaps))
    idx = [i for i in range(len(ws) - 1) if ws[i + 1][0] - ws[i][1] > 0.1]
    assume(idx)
    share = draw(st.sampled_from([0.2, 0.5, 1.0]))
    cuts = sorted(draw(st.permutations(idx))[: max(1, int(len(idx) * share))])
    return ws, cuts, draw(st.integers(0, len(cuts) - 1))


_TRIM_WORDS_732 = [
    [0.383, 0.74, "so.", 0],
    [1.455, 1.705, "so.", 1],
    [1.805, 2.305, "so.", 2],
    [2.805, 3.309, "so.", 3],
    [3.875, 4.336, "so.", 4],
    [4.336, 4.586, "so.", 5],
    [4.586, 4.768, "so.", 6],
    [4.788, 4.952, "so.", 7],
    [4.972, 5.472, "so.", 8],
    [5.749, 5.915, "so.", 9],
    [5.915, 6.451, "so.", 10],
    [6.451, 6.757, "so.", 11],
    [6.757, 7.15, "so.", 12],
    [7.17, 7.74, "so.", 13],
    [7.76, 8.309, "works", 14],
    [8.359, 8.771, "works", 15],
    [8.821, 9.321, "works", 16],
    [9.739, 10.301, "this", 17],
    [10.301, 10.489, "works", 18],
    [10.509, 10.759, "works", 19],
    [10.759, 11.259, "so", 20],
    [11.259, 11.759, "so", 21],
    [11.759, 12.259, "works.", 22],
]


# #961: a limit met exactly before the trim was missed by the rounding after it (1 ms between two words, or a frame
# where a time lies exactly half way). The first is the gap of 1.2 s, the others the room a cue has to be read.
_PAUSE_961 = [
    [4.291, 4.794, "it", 0],
    [22.992, 23.587, "so.", 1],
    [24.279, 24.853, "works", 2],
    [25.415, 25.923, "save", 3],
]
_ROOM_961 = [
    [4.906, 5.03, "then", 0],
    [21.747, 22.199, "save", 1],
    [22.808, 23.158, "then", 2],
    [23.697, 24.205, "really", 3],
]
_HALF_961 = [
    [3.675, 4.175, "so", 0],
    [17.775, 17.895, "now", 1],
    [20.11, 20.61, "watch", 2],
    [21.41, 21.61, "really", 3],
    [21.71, 21.96, "click", 4],
]
_END_961 = [  # the end of the video is not rounded with the words: here it decides whether the last word stands alone
    [0.2, 0.6, "now.", 0],
    [2.0, 2.5, "watch.", 1],
    [3.5, 4.0, "click.", 2],
    [5.0, 5.5, "save.", 3],
    [6.5, 7.0, "here.", 4],
    [8.0, 8.25, "so.", 5],
    [8.35, 8.75, "works", 6],
    [9.25, 9.783, "so.", 7],
]
_HALF_TWO_CUTS_961 = [
    [3.108, 3.233, "so", 0],
    [18.113, 18.313, "works.", 1],
    [18.413, 18.538, "click", 2],
    [19.338, 19.538, "it", 3],
    [19.638, 19.888, "then.", 4],
]


@settings(max_examples=300, deadline=None)
@given(
    cut_takes(),
    st.sampled_from([24000 / 1001, 30000 / 1001, 25.0, 60.0]),
    st.sampled_from([(32, 1), (18, 2)]),
    st.sampled_from([1, 2]),
)
@example(e=(_TRIM_WORDS_732, [0], 0), fps=24000 / 1001, shape=(32, 1), frames=1)
@example(e=(_PAUSE_961, [0], 0), fps=60.0, shape=(32, 1), frames=1)
@example(e=(_ROOM_961, [0], 0), fps=60.0, shape=(18, 2), frames=1)
@example(e=(_HALF_961, [0], 0), fps=25.0, shape=(32, 1), frames=2)
@example(e=(_END_961, [0], 0), fps=30000 / 1001, shape=(32, 1), frames=1)
@example(e=(_HALF_TWO_CUTS_961, [0, 1], 0), fps=25.0, shape=(18, 2), frames=1)
def test_trimming_a_cut_regroups_captions_only_at_that_cut(e, fps, shape, frames):
    """Trim the piece before one cut by 1-2 frames (every later word moves; output words are re-rounded to the
    millisecond): only the cues at that cut can change their first word (their review-pack id): the cue holding the
    last word before the cut, the one after it, and the one after that (a cue the cut's own cue had to give way to)."""
    ws, cuts, j = e
    rules = Reading(fps=fps)
    d = frames / fps
    k = cuts[j]
    cut_t = [round((ws[i][1] + ws[i + 1][0]) / 2, 3) for i in cuts]
    assume(cut_t[j] - ws[k][1] >= d + 0.01)  # the trim takes silence, not the word
    rt = round(ws[-1][1] + 0.35, 3)
    moved = [[round(w[0] - (d if w[3] > k else 0), 3), round(w[1] - (d if w[3] > k else 0), 3), w[2], w[3]] for w in ws]
    a = chunk_words(ws, *shape, rules=rules, cuts=cut_t, runtime=rt)
    b = chunk_words(moved, *shape, rules=rules, cuts=[c - (d if n >= j else 0) for n, c in enumerate(cut_t)], runtime=rt - d)

    def at_cut(chunks):
        i = next(n for n, c in enumerate(chunks) if c[-1][3] >= k)
        return {c[0][3] for c in chunks[i : i + 3]}

    changed = {c[0][3] for c in a} ^ {c[0][3] for c in b}
    assert changed <= at_cut(a) | at_cut(b), (
        sorted(changed),
        k,
        [[c[0][3], c[-1][3]] for c in a],
        [[c[0][3], c[-1][3]] for c in b],
    )


@settings(max_examples=200, deadline=None)
@given(
    cut_takes(),
    st.sampled_from([24000 / 1001, 25.0, 30000 / 1001, 30.0, 50.0, 60.0]),
    st.sampled_from([(32, 1), (18, 2)]),
    st.integers(1, 9),
)
@example(e=([[0.1, 0.2, "so.", 0], [1.05, 1.1, "save", 1], [1.25, 1.75, "click", 2]], [0], 0), fps=30.0, shape=(18, 2), frames=1)
def test_moving_the_whole_edit_by_frames_moves_every_caption_with_it(e, fps, shape, frames):
    """#961: times as the edit stores them (to the microsecond). The same words a few frames later make the same cues,
    each exactly that many frames later, also where a time lies half way between two frames."""
    ws, cuts, _ = e
    rules = Reading(fps=fps)
    cut_t = [(ws[i][1] + ws[i + 1][0]) / 2 for i in cuts]
    d = frames / fps
    moved = [[round(w[0] + d, 6), round(w[1] + d, 6), *w[2:]] for w in ws]
    a = chunk_words(ws, *shape, rules=rules, cuts=cut_t)
    b = chunk_words(moved, *shape, rules=rules, cuts=[c + d for c in cut_t])
    assert [[w[3] for w in c] for c in a] == [[w[3] for w in c] for c in b]
    assert [(f0 + frames, f1 + frames) for f0, f1, _ in cue_frames(a, rules)] == [(f0, f1) for f0, f1, _ in cue_frames(b, rules)]


def test_a_limit_met_exactly_holds_when_a_time_is_rounded_the_other_way():
    """#961: a pause on the limit, and two pauses of one length, decide alike when one word lies 1 ms to either side."""
    rules = Reading(pause_s=0.5)

    def groups(words):
        return [[w[2] for w in c] for c in chunk_words(words, 18, 1, rules=rules)]

    pause = [[0.0, 0.5, "save", 0], [1.0, 1.4, "the", 1], [1.4, 1.9, "work", 2]]
    merge = [[0.0, 0.4, "okay", 0], [1.6, 2.0, "absolutely", 1]]  # a tiny cue joins the next one up to 1.2 s away
    long = [[0.0, 0.6, "okay", 0], [0.7, 1.3, "absolutely", 1], [1.4, 2.0, "nothing", 2], [2.1, 2.7, "changes", 3]]
    for words, k in ((pause, 1), (merge, 1), (long, 1), (long, 2), (long, 3)):
        seen = []
        for off in (-0.001, 0.0, 0.001):
            shifted = [list(w) for w in words]
            shifted[k][0] = round(shifted[k][0] + off, 3)
            seen.append(groups(shifted))
        assert seen[0] == seen[1] == seen[2], (k, seen)
    # the same two limits where a caption never starts late: a tiny cue up to 1.2 s before the next, a lone word at 0.5 s
    strict = lambda ws, fps: [len(c) for c in chunk_words(ws, 18, 1, rules=Reading(fps=fps, max_late_s=0))]  # noqa: E731
    assert strict([[0.252, 0.752, "this", 0], [1.952, 2.452, "absolutely", 1]], 30.0) == [2]
    assert strict([[0.252, 0.752, "this", 0], [1.953, 2.453, "absolutely", 1]], 30.0) == [2]  # rounded 1 ms further
    lone = [[0.016, 0.316, "this", 0], [0.816, 1.266, "okay", 1], [1.766, 2.016, "absolutely", 2]]
    assert strict(lone, 60.0) == [3]
    # of two pauses of one length the first is taken, also when the other became 1 ms longer
    even = [[0.0, 2.0, "okay", 0], [2.4, 4.0, "absolutely", 1], [4.4, 6.0, "nothing", 2]]
    assert {_split_point([even[0], [2.4 + a, *even[1][1:]], [4.4 + b, *even[2][1:]]]) for a, b in ((0, 0), (0, 0.001))} == {1}


def test_pack_lists_static_stretches_only_for_the_checked_edit(tmp_path):
    from rushes.artifacts import write_artifact

    run = tmp_path / "run"
    _write_run(run, _fixed_edit(), GSPECS, [1])
    info = {"static_stretch": {"stretches": [{"t0": 1, "t1": 4.5, "s": 3.5}, {"t0": 6, "t1": 9, "s": 3}]}}
    report = {"pass": False, "failed": ["static_stretch"], "gates": {"static_stretch": False}, "info": info}
    (run / "out").mkdir(exist_ok=True)
    write_artifact(run / "out/qa.json", "qa", report)
    got = rp.build(run)
    assert "out/qa.json" in got["inputs"]
    text = (run / "work/draft/review.md").read_text(encoding="utf-8")
    assert "1.000–4.500 s" in text and "6.000–9.000 s" in text
    assert "out/qa.json" not in rp.build(run, draft=True)["inputs"]
    _bump(run / "work/edl.json", 60)
    assert "out/qa.json" not in rp.build(run)["inputs"]
