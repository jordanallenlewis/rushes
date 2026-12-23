"""No framing step too small to read as deliberate, and morph cuts over bare jumps (#195)."""

import pytest

from rushes.picture import moves as M

from .test_moves import FPS, cfg, face_track, make_pieces, plan_, run, scale_track, words_for


def _steps(plan, pieces):
    sc = scale_track(plan, pieces)
    return [round(abs(sc[p["f0"]] - sc[p["f0"] - 1]), 4) for p in pieces[1:]]


def test_small_hard_punches_become_no_step():
    pieces = make_pieces([3.0] * 6)
    chapters = [{"t": pieces[3]["out0"], "title": "two"}]
    old = run(pieces, chapters=chapters)
    assert any(0 < s < M.DELIBERATE_STEP for s in _steps(old, pieces))  # the 4-6 % punches the review saw
    new = run(pieces, chapters=chapters, min_cut_step=0.12)
    assert all(s < 1e-4 or s >= 0.12 for s in _steps(new, pieces))
    assert not [m for m in new.moves if m["kind"] in ("punch-in", "cut-cover") and m.get("ease") == "hold"]
    # a hard punch (at most 1.06x) can never step 0.12: it is not planned, and the reason names the key (#452)
    assert any("under moves.min_cut_step" in c.get("reason", "") for c in new.considered)


def _jumping_track(pieces, k, dx=0.04):
    """A face that sits ``dx`` of the frame further right from piece ``k`` on (a pose change at that cut), sampled at
    the analyze.fps default (5 per second): a join is measured only from samples within 0.25 s of it (#440)."""
    track = face_track(pieces, rate=5)
    at = pieces[k]["src0"]
    for x in track:
        if x["t"] >= at:
            x["box"] = [x["box"][0] + dx, *x["box"][1:]]
    return track


def test_a_bare_jump_at_a_chapter_start_gets_a_morph_cut():
    pieces = make_pieces([3.0] * 5)
    chapters = [{"t": pieces[3]["out0"], "title": "two"}]
    faces = _jumping_track(pieces, 3, 0.0035)  # 6.7 px: a jump a crossfade can hide
    f = pieces[3]["f0"]
    old = plan_(pieces, words_for(pieces), faces, FPS, cfg(), chapters=chapters)
    assert {c["f"]: c["exempt"] for c in old.cuts}[f] == "chapter start"
    new = plan_(pieces, words_for(pieces), faces, FPS, cfg(min_cut_step=0.12), chapters=chapters)
    morph = [d for d in new.dissolves if d.get("morph")]
    assert [d["f"] for d in morph] == [f] and morph[0]["frames"] == M.MORPH_FRAMES
    assert morph[0]["id"].startswith("cover:") and "morph cut" in morph[0]["reason"]
    cut = {c["f"]: c for c in new.cuts}[f]
    assert cut["exempt"] is None and cut["cover"] == "dissolve"
    doc = new.doc()
    assert f not in {u["f"] for u in M.uncovered_jumps(doc)}
    assert M.gates(doc)[0]["moves_jump_cuts"]


def test_a_morph_cut_at_a_40_px_jump_is_left_clean_with_the_reason_and_a_6_px_one_is_kept():
    pieces = make_pieces([3.0] * 5)
    chapters = [{"t": pieces[3]["out0"], "title": "two"}]
    far = plan_(pieces, words_for(pieces), _jumping_track(pieces, 3, 0.0208), FPS, cfg(min_cut_step=0.12), chapters=chapters)
    assert not [d for d in far.dissolves if d.get("morph")]  # 40 px: a crossfade would show two faces
    assert any("no morph cut: the face box moves 40 px" in c["reason"] for c in far.considered)
    assert all(M.gates(far.doc())[0].values())
    near = plan_(pieces, words_for(pieces), _jumping_track(pieces, 3, 0.0033), FPS, cfg(min_cut_step=0.12), chapters=chapters)
    kept = [d for d in near.dissolves if d.get("morph")]
    assert len(kept) == 1 and kept[0]["pose_px"] <= M.MORPH_MAX_PX  # 6 px: kept
    assert all(M.gates(near.doc())[0].values())


MORPH_ROWS = [
    # name, rush of piece 2, rush of piece 3 (the cut under test), extra face tracks by rush, measured?
    ("main/main", "main", "main", None, True),
    ("main/other, no track", "main", "other", None, False),
    ("other/other same rush, no track", "other", "other", None, False),
    ("other/other different rushes, no tracks", "a", "b", None, False),
    ("other/other same rush, own track", "other", "other", "own", True),
    ("two rushes, both tracks", "a", "b", "both", True),
    ("samples only far from the join", "main", "main", "far", False),
    ("samples only after the join", "main", "main", "after", False),
]


@pytest.mark.parametrize(("name", "r2", "r3", "extra", "measured"), MORPH_ROWS, ids=[r[0] for r in MORPH_ROWS])
def test_the_morph_join_matrix(name, r2, r3, extra, measured):
    """A morph cut is made only where both sides are measured against the face track of their own rush."""
    pieces = make_pieces([3.0] * 5)
    pieces[2]["rush"], pieces[3]["rush"] = r2, r3
    faces = _jumping_track(pieces, 3, 0.0035)
    if extra == "far":  # nothing within reach of the join at source 12 to 13 s (a distant sample is no measurement)
        faces = [x for x in faces if not 11.0 <= x["t"] < 13.9]
    if extra == "after":
        faces = [x for x in faces if not 11.0 <= x["t"] < 13.0]
    rush_faces = {"own": {"other": faces}, "both": {"a": faces, "b": faces}}.get(extra)
    chapters = [{"t": pieces[3]["out0"], "title": "two"}]
    plan = plan_(pieces, words_for(pieces), faces, FPS, cfg(min_cut_step=0.12, **({"rush_faces": rush_faces} if rush_faces else {})),
                 chapters=chapters)  # fmt: skip
    morph = [d for d in plan.dissolves if d.get("morph")]
    if measured:
        assert [d["f"] for d in morph] == [pieces[3]["f0"]] and morph[0]["pose_px"] <= M.MORPH_MAX_PX
    else:
        assert not morph
        assert any("no morph cut: the pose across the cut is unmeasured" in c["reason"] for c in plan.considered)
    assert all(M.gates(plan.doc())[0].values())


def test_morph_cuts_are_capped_per_minute():
    pieces = make_pieces([2.0] * 30)  # a 6 px jump at every cut
    track = face_track(pieces, rate=5)
    for k in range(1, len(pieces)):
        for x in track:
            if x["t"] >= pieces[k]["src0"]:
                x["box"] = [x["box"][0] + (0.0035 if k % 2 else -0.0035), *x["box"][1:]]
    # chapter starts get no cut cover, so every cut is bare and wants a morph cut
    chapters = [{"t": p["out0"], "title": f"c{k}"} for k, p in enumerate(pieces[1:], 1)]
    plan = plan_(pieces, words_for(pieces), track, FPS, cfg(min_cut_step=0.12), chapters=chapters)
    morph = sorted(float(d["out0"]) for d in plan.dissolves if d.get("morph"))
    assert morph and all(sum(1 for t in morph if t0 <= t < t0 + 60) <= M.MORPH_PER_MIN for t0 in morph)
    assert any("morph cuts already in the last 60 s" in c["reason"] for c in plan.considered)


def test_the_soft_pose_gate_measures_morph_cuts_too():
    pieces = make_pieces([3.0] * 5)
    plan = plan_(pieces, words_for(pieces), _jumping_track(pieces, 3, 0.0035), FPS, cfg(min_cut_step=0.12),
                 chapters=[{"t": pieces[3]["out0"], "title": "two"}])  # fmt: skip
    doc = plan.doc()
    d = next(d for d in doc["dissolves"] if d.get("morph"))
    d["pose_px"] = 40.0
    gates, info = M.gates(doc)
    assert not gates["moves_soft_pose"] and info["moves"]["mixed_pose_dissolves"] == [d["f"]]


def test_no_morph_without_a_visible_jump():
    pieces = make_pieces([3.0] * 5)
    plan = run(pieces, chapters=[{"t": pieces[3]["out0"], "title": "two"}], min_cut_step=0.12)
    assert not [d for d in plan.dissolves if d.get("morph")]


def test_a_still_piece_after_a_push_in_reset_gets_the_slow_glide():
    """Review F1: the glide synthesized for a still piece gets its id like every move (no KeyError on ``rev``)."""
    pieces = make_pieces([6.0, 5.0])  # the push-in on the first piece resets at the cut; the second has no move
    plan = plan_(pieces, words_for(pieces), face_track(pieces), FPS, cfg(min_cut_step=0.12), chapters=[])
    glide = [m for m in plan.moves if m["piece"] == 1 and "back to the piece's framing" in m["reason"]]
    assert len(glide) == 1 and glide[0]["id"] and glide[0]["rev"]
    assert all(s < 1e-4 or s >= 0.12 for s in _steps(plan, pieces))


def test_a_big_height_change_blocks_the_morph_though_the_eye_line_barely_moves():
    """The cap is the largest move of any face-box edge (as the soft cuts measure), not the eye-line jump (#426 review)."""
    pieces = make_pieces([3.0] * 5)
    track = face_track(pieces, rate=5)
    for x in track:
        if x["t"] >= pieces[3]["src0"]:
            b = list(x["box"])
            b[0] += 0.0035  # a visible 6.7 px jump of the eye line ...
            b[3] += 0.06  # ... while the box grows 65 px taller: another pose
            x["box"] = b
    plan = plan_(pieces, words_for(pieces), track, FPS, cfg(min_cut_step=0.12),
                 chapters=[{"t": pieces[3]["out0"], "title": "two"}])  # fmt: skip
    assert not [d for d in plan.dissolves if d.get("morph")]
    assert any("no morph cut: the face box moves" in c["reason"] for c in plan.considered)
