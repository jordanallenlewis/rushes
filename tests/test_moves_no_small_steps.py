"""No framing step too small to read as deliberate, and morph cuts over bare jumps (#195)."""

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
    assert any("reads as an accident" in c.get("reason", "") for c in new.considered)


def _jumping_track(pieces, k, dx=0.04):
    """A face that sits ``dx`` of the frame further right from piece ``k`` on (a pose change at that cut)."""
    track = face_track(pieces)
    at = pieces[k]["src0"]
    for x in track:
        if x["t"] >= at:
            x["box"] = [x["box"][0] + dx, *x["box"][1:]]
    return track


def test_a_bare_jump_at_a_chapter_start_gets_a_morph_cut():
    pieces = make_pieces([3.0] * 5)
    chapters = [{"t": pieces[3]["out0"], "title": "two"}]
    faces = _jumping_track(pieces, 3)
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


def test_no_morph_without_a_visible_jump():
    pieces = make_pieces([3.0] * 5)
    plan = run(pieces, chapters=[{"t": pieces[3]["out0"], "title": "two"}], min_cut_step=0.12)
    assert not [d for d in plan.dissolves if d.get("morph")]


def test_a_still_piece_after_a_push_in_reset_gets_the_slow_glide():
    """Review F1: the glide synthesized for a still piece gets its id like every move (no KeyError on ``rev``)."""
    pieces = make_pieces([6.0, 1.0])  # the push-in on the first piece resets at the cut; the second has no move
    plan = plan_(pieces, words_for(pieces), face_track(pieces), FPS, cfg(min_cut_step=0.12), chapters=[])
    glide = [m for m in plan.moves if m["piece"] == 1 and "back to the piece's framing" in m["reason"]]
    assert len(glide) == 1 and glide[0]["id"] and glide[0]["rev"]
    assert all(s < 1e-4 or s >= 0.12 for s in _steps(plan, pieces))
