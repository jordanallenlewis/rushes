"""Eased camera motion (moves.flow): slow continuous push-ins, pull-outs and drifts on face pieces, hard punches
(at most 1.06x) and qa's per-cut scale-step gate (``moves_cut_step``)."""

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from rushes.picture import moves as M
from rushes.render.camera import sample, transform_at, zoom_box

from .test_moves import FPS, cfg, edits, make_pieces, mixed_track, salience_for, sentences_for, words_for
from .test_moves_covers import box, track

FLOW_KINDS = {"push-in", "pull-out", "drift"}


def flow_plan(pieces, boxes=None, scores=None, faces=None, **kw):
    n = len(pieces)
    fz = faces if faces is not None else track(pieces, boxes or [box()] * n)
    c = cfg(**{"flow": True, **kw})
    return M.plan(pieces, words_for(pieces), fz, FPS, {"min_gap_s": None} | c, chapters=kw.get("chapters_", []),
                  sentences=sentences_for(pieces), salience=salience_for(pieces, scores or [0.0] * n))  # fmt: skip


def scales(plan, pieces):
    return sample(M.segments(plan.moves), pieces[-1]["f1"])[0]


def path(plan, pieces):
    return list(zip(*sample(M.segments(plan.moves), pieces[-1]["f1"])))


def cut_frames(pieces):
    return {p["f0"] for p in pieces[1:]}


def still_runs(pts, cuts, fps=FPS):
    """Longest stretch (seconds) the camera (scale and crop centre) stays exactly still, a cut ending a stretch."""
    best = run = 0
    for f in range(1, len(pts)):
        if f in cuts or max(abs(a - b) for a, b in zip(pts[f], pts[f - 1])) > 1e-7:
            run = 0
        else:
            run += 1
            best = max(best, run)
    return best / fps


# ------------------------------------------------------------------------------------------------ the qa metric


def _punch_doc(scale: float) -> dict:
    pieces = make_pieces([3.0] * 3)
    p = pieces[1]
    m = {"id": "move:aaaaaaaaaa", "kind": "punch-in", "piece": 1, "f0": p["f0"], "f1": p["f1"], "scale0": scale,
         "scale1": scale, "centre": [[0.5, 0.5], [0.5, 0.5]], "ease": "hold", "reason": "x"}  # fmt: skip
    cuts = [{"f": q["f0"], "out": q["out0"], "exempt": None} for q in pieces[1:]]
    return {"moves": [m], "cuts": cuts, "headroom": 2.0, "max_upscale": 1.1, "frames": pieces[-1]["f1"]}


def test_the_old_instant_1_10_punch_fails_the_cut_step_gate_and_1_06_passes():
    gates, info = M.gates(_punch_doc(1.10))
    assert not gates["moves_cut_step"]
    assert info["moves"]["max_cut_step"] == pytest.approx(0.10)
    assert info["moves"]["jarring_cuts"] == [90, 180]  # into the punch and back out
    assert info["moves"]["cut_step_limit"] == M.MAX_CUT_STEP
    gates, info = M.gates(_punch_doc(1.06))
    assert gates["moves_cut_step"] and info["moves"]["jarring_cuts"] == []
    assert M.MAX_CUT_STEP - 0.06 >= 0.01 - 1e-9  # the new hard punch passes with margin
    assert 0.10 - M.MAX_CUT_STEP >= 0.02 - 1e-9  # the old one fails clearly


def test_screen_and_hidden_cuts_are_not_measured():
    doc = _punch_doc(1.30)
    doc["cuts"][0]["screen"] = True
    doc["cuts"][1]["exempt"] = "hidden under a B-roll span (b1)"
    assert M.gates(doc)[0]["moves_cut_step"]


# ------------------------------------------------------------------------------------------------ hard punches


@pytest.mark.parametrize("style", ["subtle", "energetic"])
def test_hard_punches_are_at_most_1_06_and_keep_a_clean_face_cut(style):
    pieces = make_pieces([3.0] * 5)
    plan = M.plan(pieces, words_for(pieces), track(pieces, [box()] * 5), FPS, cfg(style=style, min_gap_s=0),
                  chapters=[], sentences=sentences_for(pieces), salience=salience_for(pieces, [0.9] * 5))  # fmt: skip
    punches = [m for m in plan.moves if m["kind"] == "punch-in"]
    assert punches and all(m["scale0"] <= 1.06 + 1e-9 for m in punches)
    soft = {d["f"]: d for d in plan.dissolves if d.get("soften")}
    sc = scales(plan, pieces)
    for c in plan.cuts:
        step = abs(sc[c["f"]] - sc[c["f"] - 1])
        assert step <= M.HARD_MAX + 1e-9
        if step >= M.SOFT_FROM - 1e-9:
            assert c["coverage"] == "framing-change" and "soft" not in c
    assert not soft
    assert all(M.gates(plan.doc())[0].values())


def test_static_cut_cover_is_1_06_and_clean():
    pieces = make_pieces([3.0] * 4)
    plan = M.plan(pieces, words_for(pieces), track(pieces, [box(), box(0.03), box(0.03), box(0.03)]), FPS, cfg(),
                  chapters=[], sentences=sentences_for(pieces), salience=salience_for(pieces, [0.0] * 4))  # fmt: skip
    (m,) = plan.moves
    assert m["cover"] == "static" and m["scale0"] == pytest.approx(1.06)
    assert not plan.dissolves
    assert all(M.gates(plan.doc())[0].values())


# ------------------------------------------------------------------------------------------------ flow


def test_a_long_piece_is_never_still_for_long_push_in_first_then_drift_and_pull_out():
    pieces = make_pieces([40.0])
    plan = flow_plan(pieces)
    flow = [m for m in plan.moves if m.get("flow")]
    assert flow and {m["kind"] for m in flow} == FLOW_KINDS
    first = flow[0]
    S = M.STYLES["subtle"]
    assert first["kind"] == "push-in" and first["scale0"] == 1.0 and S.push[0] - 1e-9 <= first["scale1"] <= S.push[1]
    assert first["ease"] == "ease-in-out" and first["f0"] == 0
    secs = (first["f1"] - first["f0"]) / FPS
    assert 4.0 <= secs <= 12.0  # over a sentence or two
    assert still_runs(path(plan, pieces), set()) <= S.idle_s
    for a, b in zip(flow, flow[1:]):  # one continuous path: each move starts where the last ended
        assert a["f1"] == b["f0"] and a["scale1"] == pytest.approx(b["scale0"])
    assert all(m["reason"] and "flow" in m["reason"] for m in flow)
    assert all(M.gates(plan.doc())[0].values())


def _interview(start, gap):
    """A three-part pull-out ends at 1.04 on a face jump, then a gap before a six-second push."""
    pieces = make_pieces([start, 0.44, 4.57, 2.37, gap + 6.0])
    sentences = sentences_for(pieces)
    sentences[-1]["t0"] = pieces[-1]["src0"] + gap + 1.0
    plan = M.plan(
        pieces,
        words_for(pieces),
        track(pieces, [box()] * 4 + [box(0.03)]),
        FPS,
        cfg(flow=True, idle_s=start / 2, min_cut_step=0.12),
        chapters=[{"t": pieces[-1]["out0"]}],
        sentences=sentences,
        salience=salience_for(pieces, [0.0] * 4 + [0.9]),
    )
    return pieces, plan


def test_short_tail_before_a_push_holds_the_framing_across_a_chapter_cut():
    pieces, plan = _interview(17.08, 0.87)
    pull = [m for m in plan.moves if m["kind"] == "pull-out"]
    assert len(pull) == 3 and pull[-1]["scale1"] == 1.04
    f = pieces[-1]["f0"]
    pts = path(plan, pieces)
    assert pts[f] == pytest.approx(pts[f - 1])
    hold, push = [m for m in plan.moves if m["piece"] == 4]
    assert hold["ease"] == "hold" and hold["out1"] - hold["out0"] >= M.TURN_HOLD_S
    assert push["out0"] == pytest.approx(25.33, abs=0.01)
    assert (push["scale0"], push["scale1"]) == (1.04, 1.06)
    assert all(pt == pytest.approx(pts[f - 1]) for pt in pts[f : push["f0"] + 1])
    gates, info = M.gates(plan.doc())
    assert all(gates.values())
    assert info["moves"]["max_slow_scale_per_s"] <= 0.01


def test_a_short_pause_lasts_long_enough_to_reverse_the_zoom():
    pieces, plan = _interview(17.08, 0.1)
    hold, push = [m for m in plan.moves if m["piece"] == 4]
    assert hold["f1"] == push["f0"]
    assert hold["out1"] - hold["out0"] >= M.TURN_HOLD_S
    assert hold["scale0"] == hold["scale1"] == push["scale0"] == 1.04
    assert all(M.gates(plan.doc())[0].values())


def test_a_source_card_exposing_only_the_fast_part_of_a_zoom_holds_the_visible_end():
    pieces = make_pieces([6.0])
    plan = flow_plan(pieces, covered=[[0, 50, "card:source", 0]])
    (part,) = plan.moves
    assert part["f0"] == 50 and part["scale0"] == part["scale1"] == 1.08
    assert part["ease"] == "hold" and all(M.gates(plan.doc())[0].values())


def test_a_glide_with_room_leaves_a_hold_before_the_next_push():
    _, plan = _interview(28.19, 3.77)
    glide, push = [m for m in plan.moves if m["piece"] == 4]
    assert glide["scale0"] == 1.04 and glide["scale1"] == push["scale0"] == 1.0
    assert glide["out1"] - glide["out0"] >= 3.0
    assert push["out0"] - glide["out1"] >= 0.5


def test_flow_holds_at_wide_before_reversing_in_one_shot():
    plan = flow_plan(make_pieces([40.0]))
    pull = next(m for m in plan.moves if m["kind"] == "pull-out")
    hold, push = plan.moves[plan.moves.index(pull) + 1 :][:2]
    assert hold["ease"] == "hold" and hold["out1"] - hold["out0"] >= 0.5
    assert pull["scale1"] == hold["scale0"] == hold["scale1"] == push["scale0"] == 1.0
    assert push["scale1"] > push["scale0"]


@pytest.mark.parametrize("style", ["subtle", "energetic"])
def test_each_piece_of_a_fast_flow_stays_within_the_style_rate(style):
    pieces = make_pieces([2.75, 2.38, 0.87])
    plan = flow_plan(pieces, style=style)
    assert len(plan.moves) == 3
    rates = [abs(m["scale1"] - m["scale0"]) / (m["out1"] - m["out0"]) for m in plan.moves]
    assert 0 < max(rates) <= M.STYLES[style].slow_rate + 1e-9
    assert M.gates(plan.doc())[1]["moves"]["max_slow_scale_per_s"] == round(max(rates), 6)


def test_qa_measures_the_short_tail_but_excludes_a_review_framing():
    doc = _punch_doc(1.06)
    tail = doc["moves"][0] | {"kind": "pull-out", "scale0": 1.04, "scale1": 1.0, "out0": 24.46, "out1": 25.33, "ease": "ease-out"}
    doc["moves"] = [tail]
    assert M.gates(doc)[1]["moves"]["max_slow_scale_per_s"] == round(0.04 / 0.87, 6)
    tail["kind"] = "push-in"
    M.reframe(tail, {"scale": 1.3}, cap=1.5, head=2.0)
    assert M.gates(doc)[1]["moves"]["max_slow_scale_per_s"] == 0.0


def test_flow_is_off_unless_asked():
    pieces = make_pieces([40.0])
    plan = M.plan(pieces, words_for(pieces), track(pieces, [box()]), FPS, cfg(), chapters=[],
                  sentences=sentences_for(pieces), salience=salience_for(pieces, [0.0]))  # fmt: skip
    assert plan.moves == []


def test_flow_respects_max_per_min_and_min_gap():
    pieces = make_pieces([120.0])
    plan = flow_plan(pieces, max_per_min=2, min_gap_s=20)
    starts = sorted(m["out0"] for m in plan.moves if m.get("flow") and m["stroke"][0] == 0)
    assert starts
    assert all(b - a >= 20 - 1e-6 for a, b in zip(starts, starts[1:]))
    assert all(sum(a <= b < a + 60 for b in starts) <= 2 for a in starts)
    assert all(M.gates(plan.doc())[0].values())


def test_one_move_runs_across_cuts_with_no_visible_jump():
    pieces = make_pieces([2.5] * 12)
    plan = flow_plan(pieces)
    sc = scales(plan, pieces)
    multi = [m for m in plan.moves if m.get("flow") and m["stroke"][1] > 1]
    assert multi, "a move spans several short pieces"
    for c in plan.cuts:
        assert abs(sc[c["f"]] - sc[c["f"] - 1]) < 1e-6  # the face does not jump: the camera carries on
        assert c["exempt"].startswith("no visible jump")
    assert still_runs(path(plan, pieces), set()) <= M.STYLES["subtle"].idle_s
    assert all(M.gates(plan.doc())[0].values())


def test_displaced_faces_in_flow_stay_clean_without_two_hard_steps_in_a_row():
    pieces = make_pieces([2.5] * 16)
    boxes = [box(0.03 * (k % 2)) for k in range(16)]  # 58 px at every cut
    plan = flow_plan(pieces, boxes)
    sc = scales(plan, pieces)
    assert not plan.dissolves
    hard = []
    for c in plan.cuts:
        step = abs(sc[c["f"]] - sc[c["f"] - 1])
        assert step <= M.HARD_MAX + 1e-9
        if step < M.MIN_STEP - 1e-9:
            assert "clean cut" in c["exempt"]
        hard.append(step >= M.MIN_STEP - 1e-9)
    assert not any(a and b for a, b in zip(hard, hard[1:]))
    assert all(M.gates(plan.doc())[0].values())


def test_vetoing_a_flow_move_drops_it_and_the_path_stays_whole():
    pieces = make_pieces([40.0])
    first = flow_plan(pieces)
    v = [m for m in first.moves if m.get("flow")][1]
    plan = flow_plan(pieces, vetoes=[{"kind": v["kind"], "t": round(v["src0"], 3), "hide": True}])
    assert v["id"] not in {m["id"] for m in plan.moves}
    assert any(c["reason"].endswith("vetoed in review") and c["chosen"] is None for c in plan.considered)
    flow = [m for m in plan.moves if m.get("flow")]
    for a, b in zip(flow, flow[1:]):
        assert a["f1"] == b["f0"] and a["scale1"] == pytest.approx(b["scale0"])
    assert all(M.gates(plan.doc())[0].values())


def test_flow_moves_are_decisions_with_reasons_and_carry_no_sfx():
    from rushes.audio.soundscape import sfx_candidates

    pieces = make_pieces([30.0])
    plan = flow_plan(pieces)
    ids = {m["id"] for m in plan.moves}
    assert ids and ids <= {c["decision_id"] for c in plan.considered if c["decision_id"]}
    assert sfx_candidates([], [], plan.moves, "subtle") == []


@given(e=edits(), style=st.sampled_from(["subtle", "energetic"]), head=st.floats(0.5, 2.5), per_min=st.integers(0, 10),
       max_up=st.sampled_from([0, 1.0, 1.05, 1.2]), jumps=st.booleans())  # fmt: skip
@example(
    e=(
        [1.0, 1.0, 6.0, 16.0, 1.0, 1.0, 1.0, 14.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
        [False, False, True, True, False, False, False, True, False, False, False, False, False, False],
        [0.41015625, 0.0, 0.125, 0.25],
    ),
    style="subtle",
    head=1.0,
    per_min=0,
    max_up=0,
    jumps=False,
)
# a pull-out to the picture edge: its rounded end centre fell just outside the narrowing bounds, so the clamp bent it
@settings(max_examples=80, deadline=None)
def test_flow_properties_on_random_edits(e, style, head, per_min, max_up, jumps):
    d, has_face, bx = e
    pieces = make_pieces(d)
    fz = mixed_track(pieces, has_face, bx)
    if jumps:  # the face shifts at every other cut
        for s in fz:
            k = next((i for i, p in enumerate(pieces) if s["t"] < p["src1"] + 1e-9), len(pieces) - 1)
            if s["box"] and k % 2:
                s["box"] = [min(1 - s["box"][2], s["box"][0] + 0.03), *s["box"][1:]]
    c = cfg(style=style, headroom=head, max_per_min=per_min, max_upscale=max_up, flow=True)
    plan = M.plan(pieces, words_for(pieces), fz, FPS, {"min_gap_s": None} | c, chapters=[],
                  sentences=sentences_for(pieces), salience=salience_for(pieces, [0.0] * len(pieces)))  # fmt: skip
    S = M.STYLES[style]
    segs = M.segments(plan.moves)
    sc = scales(plan, pieces)
    cuts = cut_frames(pieces)
    for f in range(1, len(sc)):
        if f in cuts:
            assert abs(sc[f] - sc[f - 1]) <= M.HARD_MAX + 1e-6
        else:
            assert abs(sc[f] - sc[f - 1]) < 0.01  # no jump inside a piece
    for m in plan.moves:
        p = pieces[m["piece"]]
        assert p["f0"] <= m["f0"] < m["f1"] <= p["f1"]
        if m.get("flow"):
            assert has_face[m["piece"]] and m["scale0"] >= 1 and m["scale1"] <= max(1.0, S.push[1]) + 1e-9
            for f in range(m["f0"], m["f1"], 5):  # the face stays inside the crop
                zx, zy, zw, zh = zoom_box(fz_box(fz, p), *transform_at(segs, f))
                assert zx >= -1e-5 and zy >= -1e-5 and zx + zw <= 1 + 1e-5 and zy + zh <= 1 + 1e-5
    starts = sorted(m["out0"] for m in plan.moves if m["kind"] not in ("punch-in", "cut-cover") and m.get("stroke", [0])[0] == 0)
    cap_n = per_min or S.max_per_min
    assert all(sum(a <= b < a + 60 for b in starts) <= cap_n for a in starts)
    gates, _ = M.gates(plan.doc())
    assert all(gates.values()), gates


def fz_box(fz, p):
    return next(s["box"] for s in fz if p["src0"] <= s["t"] < p["src1"] and s["box"])


# ------------------------------------------------------------------------------------------------ soft cuts and the pose (#426)


SMALL = (0.49, 0.45, 0.03, 0.05)


def _fine_track(pieces, boxes, late=None):
    """A face track every 0.1 s: one box per piece, but the head of piece 0 settles into ``late`` for its last 0.3 s."""
    out = []
    for k, (p, b) in enumerate(zip(pieces, boxes, strict=True)):
        t = p["src0"]
        while t < p["src1"] - 1e-9:
            at_end = late is not None and k == 0 and t >= p["src1"] - 0.3 - 1e-9
            out.append({"t": round(t, 4), "box": list(late if at_end else b), "frontal": True})
            t += 0.1
    return out


def _soften(late=None, rushes=None, veto=False, tracks=None):
    """``_soften`` on hard punches (strong salience) with the face tracks given by rush id (the main rush's by default).
    The planner keeps same-rush face cuts clean unless the zoomed boxes line up, so the soft candidates are asked for
    directly."""
    pieces = make_pieces([3.0] * 5)
    for p, r in zip(pieces, rushes or [], strict=False):
        p["rush"] = r
    faces = _fine_track(pieces, [SMALL] * 5, late)
    plan = M.plan(pieces, words_for(pieces), faces, FPS, cfg(min_gap_s=0), chapters=[],
                  sentences=sentences_for(pieces), salience=salience_for(pieces, [0.9] * 5))  # fmt: skip
    tr = {"main": faces} if tracks is None else tracks(faces)
    got = M._soften(plan, pieces, tr, plan.moves, set(), FPS, pieces[-1]["f1"], [], lambda *_: veto,
                    lambda x: "r", lambda t: int(t * 1000))  # fmt: skip
    return pieces, plan, got


def test_a_soft_cut_between_matching_poses_keeps_its_dissolve_and_records_the_match():
    _, _, got = _soften()
    assert got and all(d["soften"] and d["pose_px"] <= M.MATCH_PX and "pose matches" in d["reason"] for d in got)


def test_a_soft_cut_between_different_poses_lands_as_a_clean_cut_with_the_reason():
    late = (SMALL[0] + 0.012, *SMALL[1:])  # the head has moved 23 px in the last 0.3 s before the first cut
    pieces, plan, got = _soften(late)
    assert pieces[1]["f0"] not in {d["f"] for d in got}  # no dissolve over the two poses
    assert {d["f"] for d in got}  # the cuts with a matching pose still soften
    why = [c for c in plan.considered if "the pose differs across the cut" in str(c)]
    assert why and "hard cut" in str(why)


# the join matrix: a side is measured only against the face track of its own rush; anything else is a hard cut
ROWS = [
    # name, rushes, tracks (given the main track), measured?
    ("main/main", None, None, True),
    ("main/other, other has no track", ["main", "other", "other", "main", "main"], None, False),
    ("other/other same rush, no track", ["other"] * 5, None, False),
    ("other/other different rushes, no tracks", ["a", "b", "a", "b", "a"], None, False),
    ("a rush with no track beside one with", ["main", "main", "cam2", "cam2", "main"], None, False),
    ("other/other same rush, own track", ["other"] * 5, lambda f: {"main": [], "other": f}, True),
    ("two rushes, both tracks", ["a", "b", "a", "b", "a"], lambda f: {"a": f, "b": f}, True),
    ("samples only far from every join", None, lambda f: {"main": [x for x in f if 1.0 <= x["t"] % 3 < 2.0]}, False),
    ("samples only after each join, none before", None, lambda f: {"main": [x for x in f if x["t"] % 3 < 1.0]}, False),
    ("samples only before each join, none after", None, lambda f: {"main": [x for x in f if x["t"] % 3 >= 2.0]}, False),
    ("other rush track given, main only on one side", ["main", "other", "other", "main", "main"],
     lambda f: {"main": f, "other": []}, False),
    # #440: before each join only a sample 0.4 s away, outside the 0.25 s window where the dissolve mixes frames
    ("the only sample before a join is 0.4 s away", None,
     lambda f: {"main": [x for x in f if not 3.6 + 1e-6 < x["t"] % 4 < 4.0]}, False),
]  # fmt: skip


def test_a_join_is_measured_only_within_the_dissolve_window():
    """#440: the pose is measured within SOFT_EDGE_S (0.25 s) of the cut, as documented; a stale matching box 0.4 s
    before the join is no measurement of the frames a dissolve mixes."""
    pieces = make_pieces([3.0, 3.0])
    a0, b0 = pieces[0]["src1"], pieces[1]["src0"]
    stale = [{"t": a0 - 0.4, "box": list(SMALL), "frontal": True}, {"t": b0, "box": list(SMALL), "frontal": True}]
    assert M._join_gap(pieces, {"main": stale}, 1) is None
    near = [{"t": a0 - 0.2, "box": list(SMALL), "frontal": True}, {"t": b0, "box": list(SMALL), "frontal": True}]
    assert M._join_gap(pieces, {"main": near}, 1) == pytest.approx(0.0, abs=1e-9)
    assert M.JOIN_REACH_S == M.SOFT_EDGE_S == 0.25


@pytest.mark.parametrize(("name", "rushes", "tracks", "measured"), ROWS, ids=[r[0] for r in ROWS])
def test_the_soft_join_matrix(name, rushes, tracks, measured):
    pieces, plan, got = _soften(rushes=rushes, tracks=tracks)
    cuts = {d["f"] for d in got}
    if measured:
        assert cuts and all(d["pose_px"] <= M.MATCH_PX for d in got)
    else:
        # a join with an unmeasured side is a hard cut, logged; joins fully measured elsewhere still soften
        bad = [
            k
            for k in range(1, 5)
            if M._join_gap(
                pieces, tracks(_fine_track(pieces, [SMALL] * 5)) if tracks else {"main": _fine_track(pieces, [SMALL] * 5)}, k
            )
            is None
        ]
        assert bad and not {pieces[k]["f0"] for k in bad} & cuts
        assert any("unmeasured" in str(c) for c in plan.considered)


def test_the_soft_pose_gate_flags_a_dissolve_over_a_different_pose_and_an_unmeasured_one():
    _, plan, got = _soften()
    doc = plan.doc()
    doc["dissolves"] = [dict(d) for d in got]
    assert M.gates(doc)[0]["moves_soft_pose"]
    doc["dissolves"][0]["pose_px"] = M.MATCH_PX + 5
    gates, info = M.gates(doc)
    assert not gates["moves_soft_pose"] and info["moves"]["mixed_pose_dissolves"] == [got[0]["f"]]
    for bad in (None, "0", True, float("nan")):  # absent or not a number is never 0 px (review F2)
        doc["dissolves"][0]["pose_px"] = bad
        gates, info = M.gates(doc)
        assert not gates["moves_soft_pose"] and info["moves"]["unmeasured_pose_dissolves"] == [got[0]["f"]], bad
    doc["dissolves"][0].pop("pose_px")
    assert not M.gates(doc)[0]["moves_soft_pose"]
    doc["dissolves"][0]["pose_na"] = "free text is not proof"
    assert not M.gates(doc)[0]["moves_soft_pose"]


def test_a_soft_cut_with_no_face_to_measure_is_a_clean_cut_not_a_dissolve():
    pieces, plan, _ = _soften()
    got = M._soften(plan, pieces, {}, plan.moves, set(), FPS, pieces[-1]["f1"], [], lambda *_: False,
                    lambda x: "r", lambda t: int(t * 1000))  # fmt: skip
    assert not got and any("unmeasured" in str(c) for c in plan.considered)


def test_a_vetoed_soft_dissolve_is_dropped_and_logged():
    _, plan, got = _soften(veto=True)
    assert not got and any("vetoed in review" in str(c) for c in plan.considered)
