"""One smoothness rule for the moves planner and qa's ``moves_smooth`` (#538): a planned move never fails the gate."""

from hypothesis import example, given, settings
from hypothesis import strategies as st

from rushes.picture import moves as M
from rushes.render.camera import Seg, sample

from .test_moves import FPS, cfg, face_track, make_pieces, plan_, salience_for, sentences_for, words_for
from .test_moves_covers import box, track

# The move from #538 (nasa-gavin-60, nasa-interview profile): a "slow" pull-out clamped to 3 frames.
CLAMPED = {"kind": "pull-out", "f0": 663, "f1": 666, "scale0": 1.04, "scale1": 1.0,
           "centre": [[0.5, 0.4], [0.5, 0.42]], "ease": "ease-out"}  # fmt: skip


def _per_frame(m: dict) -> float:
    """The largest per-frame scale or centre change of one move, measured on the renderer's reference path."""
    (g,) = M.segments([m])
    sc, cx, cy = sample([Seg(0, g.f1 - g.f0, g.s0, g.s1, g.c0, g.c1, g.ease)], g.f1 - g.f0)
    return max(abs(b - a) for v in (sc, cx, cy) for a, b in zip(v, v[1:])) if len(sc) > 1 else 0.0


def test_the_clamped_pull_out_from_538_fails_the_shared_rule_and_the_gate():
    assert not M.smoothness(CLAMPED)[0]
    assert not M.gates({"moves": [CLAMPED | {"id": "move:x"}]})[0]["moves_smooth"]


def test_a_linear_step_dressed_as_a_move_fails_too():
    """A 4 % change over 3 frames is a step whatever its ease: the per-frame limit catches what the jitter ratio lets
    through (a linear path has next to no second difference)."""
    m = CLAMPED | {"ease": "linear", "id": "move:x"}
    assert M.smoothness(m)[1] <= M.JITTER_RATIO and _per_frame(m) > M.MAX_RATE
    assert not M.gates({"moves": [m]})[0]["moves_smooth"]
    assert M.smoothness(m | {"f1": 663 + 45})[0]  # the same change over 1.5 s is a glide


def test_a_screen_reframe_keeps_its_own_zoom_caps():
    m = {"kind": "screen-reframe", "f0": 0, "f1": 24, "scale0": 1.0, "scale1": 2.0, "ease": "linear",
         "centre": [[0.5, 0.5], [0.5, 0.5]], "id": "move:s"}  # fmt: skip
    assert _per_frame(m) > M.MAX_RATE and M.smoothness(m)[0]


def test_a_short_piece_after_a_pushed_in_piece_holds_instead_of_a_3_frame_glide():
    """The #538 shape: a push-in fills a piece, then a 3-frame piece before the next move. Stepping back to wide over
    3 frames is the step min_cut_step hides, so the planner keeps the clean cut and says why."""
    pieces = make_pieces([6.0, 0.1, 6.0])
    assert pieces[1]["f1"] - pieces[1]["f0"] == 3
    plan = plan_(pieces, words_for(pieces), face_track(pieces), FPS, cfg(min_cut_step=0.12, flow=True), chapters=[])
    f = pieces[1]["f0"]
    assert not [m for m in plan.moves if int(m["f0"]) == f]  # no glide on the short piece
    assert any("too short to change the framing smoothly" in c["reason"] for c in plan.considered)
    g, info = M.gates(plan.doc())
    assert g["moves_smooth"], info["moves"]["jitter"]
    assert all(M.smoothness(m)[0] for m in plan.moves)


def test_a_glide_with_room_is_still_planned():
    pieces = make_pieces([6.0, 1.0])  # 30 frames: room for a 6 % glide under the per-frame limit
    plan = plan_(pieces, words_for(pieces), face_track(pieces), FPS, cfg(min_cut_step=0.12), chapters=[])
    (glide,) = [m for m in plan.moves if "back to the piece's framing" in m["reason"]]
    assert M.smoothness(glide)[0] and _per_frame(glide) <= M.MAX_RATE + 1e-9


piece_durs = st.lists(st.one_of(st.floats(0.03, 0.5), st.floats(0.5, 3.0), st.floats(3.0, 12.0)), min_size=1, max_size=12)


@given(d=piece_durs, scores=st.lists(st.floats(0.0, 1.0), min_size=12, max_size=12),
       style=st.sampled_from(["subtle", "energetic"]), flow=st.booleans(), step=st.sampled_from([0.0, 0.12]),
       jumps=st.lists(st.sampled_from([0.0, 0.004, 0.03]), min_size=12, max_size=12))  # fmt: skip
@example(d=[6.0, 0.1, 6.0], scores=[0.9] * 12, style="subtle", flow=True, step=0.12, jumps=[0.0] * 12)
@example(d=[0.25, 0.25], scores=[0.0] * 12, style="subtle", flow=True, step=0.0, jumps=[0.0, 0.004] + [0.0] * 10)  # #604
@settings(max_examples=120, deadline=None)
def test_every_planned_move_passes_moves_smooth(d, scores, style, flow, step, jumps):
    pieces = [p for p in make_pieces(d) if p["f1"] > p["f0"]]
    if not pieces:
        return
    n = len(pieces)
    faces = track(pieces, [box(sum(jumps[: k + 1])) for k in range(n)])  # face jumps at some cuts
    c = {"min_gap_s": None} | cfg(style=style, flow=flow, min_cut_step=step)
    plan = M.plan(pieces, words_for(pieces), faces, FPS, c, chapters=[], sentences=sentences_for(pieces),
                  salience=salience_for(pieces, scores[:n]))  # fmt: skip
    for m in plan.moves:
        assert M.smoothness(m)[0], m
        if m["kind"] != "screen-reframe":
            assert _per_frame(m) <= M.MAX_RATE + 1e-9, m
    g, info = M.gates(plan.doc())
    assert g["moves_smooth"], info["moves"]["jitter"]
