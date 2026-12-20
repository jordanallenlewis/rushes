"""#695: the body's position across a jump cut picks its treatment. A dissolve between two talking-head pieces whose
body (hands, arms, shoulders) moved mixes two poses (ghosted hands); a big pose jump gets a deliberate punch-in."""

import subprocess

import numpy as np
import pytest

from rushes.picture import moves as M

from .conftest import has_ffmpeg
from .test_moves import FPS, cfg, make_pieces, plan_, words_for
from .test_moves_covers import box, plan
from .test_moves_no_small_steps import _jumping_track


def test_pose_distance_is_the_share_of_the_picture_that_moved():
    a = np.full((90, 160), 100, np.uint8)
    b = a.copy()
    assert M.pose_distance(a, b) == 0.0
    b[60:90, 0:40] = 200  # a hand came up in one corner: 30 x 40 of 90 x 160 pixels
    assert abs(M.pose_distance(a, b) - 30 * 40 / (90 * 160)) < 1e-4
    noise = (a.astype(int) + np.random.default_rng(1).integers(-8, 9, a.shape)).astype(np.uint8)
    assert M.pose_distance(a, noise) == 0.0  # sensor noise and compression are no movement
    assert M.pose_distance(a, np.zeros((10, 10), np.uint8)) is None  # frames of two sizes: unmeasured


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_stage_measures_the_pose_at_each_join_on_the_main_rush(tmp_path):
    """A gray picture whose 'hand' (a white box) comes up at 1.5 s: the cut there measures a big jump, the cut
    inside the still part none, and a screen piece is never measured."""
    from rushes.stages.moves import join_motion

    main = tmp_path / "main.mp4"
    graph = "color=c=gray:s=320x180:r=30:d=3,drawbox=x=20:y=100:w=80:h=80:color=white:t=fill:enable='gte(t,1.5)'"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", graph, "-pix_fmt", "yuv420p", str(main)], check=True)
    cuts = [(0.0, 0.6), (0.8, 1.4), (1.6, 2.4), (2.5, 2.9)]
    pieces = [{"rush": "main", "src0": a, "src1": b} for a, b in cuts]
    got = join_motion({"main": str(main)}, pieces, 30.0, (320, 180), set())
    assert got[1] == 0.0 and got[3] == 0.0  # the same still picture either side
    assert got[2] >= M.POSE_JUMP  # the hand came up between the two pieces
    assert 2 not in join_motion({"main": str(main)}, pieces, 30.0, (320, 180), {2})  # a screen piece
    pieces[3]["rush"] = "cam"
    assert 3 not in join_motion({"main": str(main)}, pieces, 30.0, (320, 180), set())  # another rush
    assert join_motion({"main": str(tmp_path / "none.mp4")}, pieces, 30.0, (320, 180), set()) == {}


def test_a_small_face_jump_with_moving_hands_is_a_straight_cut_not_a_dissolve():
    pieces = make_pieces([3.0] * 3)
    boxes = [box(), box(0.004), box(0.004)]  # 8 px: the face alone would dissolve
    assert len(plan(pieces, boxes).dissolves) == 1
    p = plan(pieces, boxes, join_motion={1: 0.05})  # the hands moved between the two pieces
    assert p.dissolves == [] and p.moves == []
    cut = {c["f"]: c for c in p.cuts}[pieces[1]["f0"]]
    assert "clean cut" in cut["exempt"] and "body" in cut["exempt"] and "5%" in cut["exempt"]
    assert all(M.gates(p.doc())[0].values())
    # still the same pose: the dissolve stays
    assert len(plan(pieces, boxes, join_motion={1: 0.01}).dissolves) == 1


def test_a_big_pose_jump_between_near_identical_framings_gets_a_punch_in():
    pieces = make_pieces([3.0] * 3)
    boxes = [box(), box(0.001), box(0.001)]  # 2 px: the face does not jump
    assert plan(pieces, boxes).moves == []
    # 4K source to 4K output: headroom 1.0 still allows the modest 1.06x crop
    p = plan(pieces, boxes, headroom=1.0, join_motion={1: 0.2})
    (m,) = p.moves
    assert m["kind"] == "cut-cover" and m["cover"] == "static" and m["piece"] == 1
    assert m["scale1"] == M.STYLES["subtle"].cover and m["pose"] == 0.2
    assert "the body moves" in m["reason"] and "20%" in m["reason"]
    assert p.dissolves == []
    cut = {c["f"]: c for c in p.cuts}[pieces[1]["f0"]]
    assert cut["exempt"] is None and cut["coverage"] == "framing-change"
    assert all(M.gates(p.doc())[0].values())
    # no headroom for a crop: a straight cut with the reason, never a dissolve
    tight = plan(pieces, boxes, headroom=0.9, join_motion={1: 0.2})
    assert tight.moves == [] and tight.dissolves == []
    assert "clean cut" in {c["f"]: c for c in tight.cuts}[pieces[1]["f0"]]["exempt"]


def test_no_morph_cut_across_a_moved_body():
    pieces = make_pieces([3.0] * 5)
    chapters = [{"t": pieces[3]["out0"], "title": "two"}]
    faces = _jumping_track(pieces, 3, 0.0035)  # 6.7 px: a morph cut by the face alone
    f = pieces[3]["f0"]
    kw = {"chapters": chapters}
    morph = plan_(pieces, words_for(pieces), faces, FPS, cfg(min_cut_step=0.12), **kw)
    assert [d["f"] for d in morph.dissolves if d.get("morph")] == [f]
    moved = plan_(pieces, words_for(pieces), faces, FPS, cfg(min_cut_step=0.12, join_motion={3: 0.05}), **kw)
    assert not [d for d in moved.dissolves if d["f"] == f]
    assert any("no morph cut" in c["reason"] and "body" in c["reason"] for c in moved.considered)
    assert all(M.gates(moved.doc())[0].values())
