"""``moves.close_up`` (#1043): a sentence that matters may open its piece in a deliberate closer framing. Every step it
makes is at least ``moves.min_cut_step``; every other step stays under qa's 7 %."""

import subprocess

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes.artifacts import write_artifact
from rushes.picture import moves as M
from rushes.render.camera import sample

from .conftest import has_ffmpeg
from .test_moves import FPS, cfg, make_pieces, salience_for, sentences_for, words_for
from .test_moves_covers import box, track

WISH = {"close_up": 1.3, "min_cut_step": 0.15, "max_upscale": 1.35, "headroom": 1.0, "flow": True, "min_gap_s": None}


def _plan(durs, scores, faces=None, chapters=(), jump=0.025, style="energetic", **kw):
    pieces = make_pieces(durs)
    fz = faces or track(pieces, [box(dx=jump * (k % 2)) for k in range(len(pieces))])
    c = cfg(style=style) | WISH | kw
    plan = M.plan(pieces, words_for(pieces), fz, FPS, c, chapters=[{"t": pieces[k]["out0"], "title": "x"} for k in chapters],
                  sentences=sentences_for(pieces), salience=salience_for(pieces, scores))  # fmt: skip
    return plan, pieces


def _close(plan):
    return [m for m in plan.moves if m.get("close")]


def _steps(plan, pieces):
    """``{piece: scale step at the cut into it}`` and the pieces whose cut a close framing makes (in or out)."""
    sc = sample(M.segments(plan.moves), pieces[-1]["f1"])[0]
    mine = {f for m in _close(plan) for f in (m["f0"], m["f1"])}
    steps = {k: abs(sc[p["f0"]] - sc[p["f0"] - 1]) for k, p in enumerate(pieces) if k}
    return steps, {k for k in steps if pieces[k]["f0"] in mine}


def _sound(plan, pieces, floor):
    steps, mine = _steps(plan, pieces)
    for k, s in steps.items():
        assert s >= floor - 1e-6 if k in mine else s <= M.MAX_CUT_STEP + 1e-9, (k, s, k in mine)
    gates, info = M.gates(plan.doc())
    assert all(gates.values()), (gates, info)


DURS, SCORES = [8.0, 6.0, 8.0, 6.0, 8.0], [0.0, 0.0, 0.9, 0.0, 0.0]


@pytest.mark.parametrize("jump", [0.0, 0.025])
def test_a_key_point_at_a_cut_opens_in_the_close_framing_and_the_next_cut_is_wide(jump):
    plan, pieces = _plan(DURS, SCORES, jump=jump)  # a visible jump or not: the new framing is the point
    (m,) = _close(plan)
    assert (m["kind"], m["piece"], m["ease"]) == ("punch-in", 2, "hold")
    assert (m["f0"], m["f1"]) == (pieces[2]["f0"], pieces[2]["f1"])
    assert m["scale0"] == m["scale1"] == 1.3
    assert m["reason"].startswith("close-up on a key point: 'so we can see'")
    assert m["moment"]["sid"] == 2
    sc = sample(M.segments(plan.moves), pieces[-1]["f1"])[0]
    assert sc[pieces[3]["f0"]] == 1.0
    _sound(plan, pieces, 0.15)
    write = plan.doc()
    assert write["close_up"] == 1.3 and write["min_cut_step"] == 0.15
    cuts = {c["f"]: c for c in plan.cuts}
    assert all(cuts[pieces[k]["f0"]]["coverage"] == "framing-change" for k in (2, 3))


def test_the_artifact_fits_its_schema(tmp_path):
    plan, _ = _plan(DURS, SCORES)
    assert _close(plan)
    write_artifact(tmp_path / "moves.json", "moves", plan.doc())


def test_the_eye_line_sits_on_the_upper_third():
    plan, pieces = _plan(DURS, SCORES, faces=track(make_pieces(DURS), [[0.42, 0.3, 0.16, 0.28]] * 5))
    (m,) = _close(plan)
    s, (_cx, cy) = m["scale0"], m["centre"][0]
    eye = 0.3 + M.EYE_LINE * 0.28
    assert (eye - (cy - 0.5 / s)) * s == pytest.approx(1 / 3, abs=1e-5)


def test_off_by_default_and_at_one():
    for off in (None, 0, 1, 1.0):
        plan, _ = _plan(DURS, SCORES, close_up=off)
        assert not _close(plan) and "close_up" not in plan.doc() and not any("close_up" in w for w in plan.warnings)
    base = cfg(style="energetic") | {k: v for k, v in WISH.items() if k != "close_up"}
    pieces = make_pieces(DURS)
    args = (pieces, words_for(pieces), track(pieces, [box()] * 5), FPS)
    kw = {"sentences": sentences_for(pieces), "salience": salience_for(pieces, SCORES)}
    a, b = M.plan(*args, base, **kw), M.plan(*args, base | {"close_up": 1.0}, **kw)
    assert a.doc() == b.doc() and a.considered == b.considered


def test_never_two_in_a_row_never_on_a_chapter_start_never_on_the_first_piece():
    plan, pieces = _plan([6.0] * 9, [0.9] * 9, chapters=(4,), min_gap_s=0.001, max_per_min=30)
    got = [m["piece"] for m in _close(plan)]
    assert got and 0 not in got and 4 not in got
    assert all(b - a >= 2 for a, b in zip(got, got[1:]))
    _sound(plan, pieces, 0.15)


def test_a_chapter_start_after_a_close_framing_is_covered_by_the_change_back_to_wide():
    plan, pieces = _plan(DURS, SCORES, chapters=(3,))
    assert [m["piece"] for m in _close(plan)] == [2]
    assert {c["f"]: c["exempt"] for c in plan.cuts}[pieces[3]["f0"]] is None
    assert pieces[3]["f0"] not in {u["f"] for u in M.uncovered_jumps(plan.doc())}
    _sound(plan, pieces, 0.15)


def test_the_budget_and_the_gap_hold():
    plan, _ = _plan([3.0] * 40, [0.9] * 40, max_per_min=4, min_gap_s=8.0, flow=False)
    starts = [m["out0"] for m in plan.moves if m["kind"] not in M.COVER_KINDS]
    assert _close(plan)
    assert all(b - a >= 8.0 - 1e-9 for a, b in zip(starts, starts[1:]))
    assert all(sum(a <= b < a + 60 for b in starts) <= 4 for a in starts)


def test_a_piece_too_short_to_read_as_a_shot_gets_none():
    plan, _ = _plan([8.0, 6.0, 0.6, 6.0, 8.0], SCORES)
    assert not _close(plan)
    assert any("too short to hold a close-up" in c["reason"] for c in plan.considered)


@pytest.mark.parametrize("close_up", [1.15, 1.2, 1.25, 1.3])
def test_the_flow_and_a_push_in_beside_it_leave_no_step_in_between(close_up):
    for scores in (SCORES, [0.0, 0.8, 0.9, 0.8, 0.0], [0.0, 0.95, 0.9, 0.95, 0.0]):
        plan, pieces = _plan([14.0, 7.0, 6.0, 7.0, 14.0], scores, close_up=close_up)
        _sound(plan, pieces, 0.15)
    plan, _ = _plan([14.0, 7.0, 6.0, 7.0, 14.0], SCORES, close_up=close_up)
    assert _close(plan) and any(m.get("flow") for m in plan.moves)


durs = st.lists(st.floats(0.6, 15.0, allow_nan=False), min_size=3, max_size=14)


@given(d=durs, data=st.data())
@settings(max_examples=150, deadline=None)
def test_no_step_between_seven_percent_and_min_cut_step_on_random_edits(d, data):
    n = len(d)
    draw = data.draw
    scores = draw(st.lists(st.sampled_from([0.0, 0.45, 0.7, 0.9]), min_size=n, max_size=n))
    dx = draw(st.lists(st.sampled_from([0.0, 0.003, 0.025]), min_size=n, max_size=n))
    step = draw(st.sampled_from([0.0, 0.12, 0.15, 0.2]))
    pieces = make_pieces(d)
    kw = {
        "faces": track(pieces, [box(dx=x) for x in dx]),
        "style": draw(st.sampled_from(["subtle", "energetic"])),
        "close_up": draw(st.sampled_from([1.12, 1.15, 1.18, 1.2, 1.25, 1.35, 1.5])),
        "min_cut_step": step,
        "flow": draw(st.booleans()),
        "min_gap_s": draw(st.sampled_from([None, 0.001])),
        "chapters": draw(st.lists(st.integers(1, n - 1), max_size=2, unique=True)),
        "asked_still": draw(st.lists(st.integers(0, n - 1), max_size=2)),
    }
    plan, _ = _plan(d, scores, **kw)
    _sound(plan, pieces, step or M.DELIBERATE_STEP)
    if _close(plan):  # rejecting one leaves no jolt either
        m = _close(plan)[0]
        cut, _ = _plan(d, scores, **kw | {"vetoes": [{"kind": "punch-in", "t": m["src0"], "hide": True}]})
        assert m["piece"] not in [x["piece"] for x in _close(cut)]
        _sound(cut, pieces, step or M.DELIBERATE_STEP)


# ------------------------------------------------------------------------------------------------ softening


def test_no_dissolve_or_morph_softens_it_however_small_the_face():
    pieces = make_pieces(DURS)
    tiny = track(pieces, [[0.49, 0.33, 0.02, 0.035]] * 5)  # the zoom moves its edges less than a dissolve could hide
    for step in (0.0, 0.15):
        plan, _ = _plan(DURS, SCORES, faces=tiny, min_cut_step=step, asked_dissolve={"a": 2, "b": 3}, asked_frames=8)
        assert [m["piece"] for m in _close(plan)] == [2]
        assert not {pieces[2]["f0"], pieces[3]["f0"]} & {d["f"] for d in plan.dissolves}
        assert plan.odd["a"][0] == "not_possible" and "closer" in plan.odd["a"][1]


# ------------------------------------------------------------------------------------------------ review and storyboard


def _review(**kw):
    plan, _ = _plan(DURS, SCORES)
    return {"kind": "punch-in", "t": _close(plan)[0]["src0"], **kw}


def test_a_veto_shows_the_piece_and_the_next_wide():
    plan, pieces = _plan(DURS, SCORES, vetoes=[_review(hide=True)])
    assert not _close(plan)
    assert any("vetoed in review" in c["reason"] for c in plan.considered)
    assert {c["f"]: c["exempt"] for c in plan.cuts}[pieces[2]["f0"]] == "vetoed in review"
    assert not any("moves.close_up" in w for w in plan.warnings)  # the person's own choice, not a failure
    _sound(plan, pieces, 0.15)


@pytest.mark.parametrize(("asked", "got"), [(1.22, 1.22), (1.34, 1.34), (1.9, 1.35)])
def test_a_review_framing_sets_its_scale_and_centre(asked, got):
    plan, pieces = _plan(DURS, SCORES, vetoes=[_review(scale=asked, centre=[0.55, 0.45])])
    (m,) = _close(plan)
    assert m["scale0"] == m["scale1"] == pytest.approx(got) and m["reviewed"]
    assert m["centre"][0] == pytest.approx([0.55, 0.45])
    _sound(plan, pieces, 0.15)


def test_a_review_framing_too_near_to_wide_is_kept_a_clear_step_away():
    plan, pieces = _plan(DURS, SCORES, vetoes=[_review(scale=1.1)])
    (m,) = _close(plan)
    assert 1.15 <= m["scale0"] <= 1.21 + 1e-9 and "a smaller step reads as an accident" in m["reason"]
    _sound(plan, pieces, 0.15)
    wide, pieces = _plan(DURS, SCORES, vetoes=[_review(scale=1.0)])  # dragged out to the whole picture: no close-up
    assert not _close(wide)
    _sound(wide, pieces, 0.15)


def test_a_reviewed_push_in_before_it_stays_a_clear_step_below():
    scores = [0.0, 0.8, 0.9, 0.0, 0.0]
    d = [8.0, 7.0, 6.0, 8.0, 8.0]
    first, _ = _plan(d, scores)
    push = next(m for m in first.moves if m["kind"] == "push-in" and m["piece"] == 1 and not m.get("flow"))
    plan, pieces = _plan(d, scores, vetoes=[{"kind": "push-in", "t": push["src0"], "scale": 1.28}])
    assert [m["piece"] for m in _close(plan)] == [2]
    _sound(plan, pieces, 0.15)


def test_broll_and_cards_over_the_piece():
    pieces = make_pieces(DURS)
    a, b = pieces[2]["f0"], pieces[2]["f1"]
    whole, _ = _plan(DURS, SCORES, covered=[[a - 10, b + 10, "b1"]])
    assert not _close(whole) and any("under a B-roll span (b1)" in c["reason"] for c in whole.considered)
    _sound(whole, pieces, 0.15)
    for span in ([a - 10, a + 40, "b1"], [b - 40, b + 10, "b1"], [a + 40, b - 40, "b1"]):
        part, _ = _plan(DURS, SCORES, covered=[span])
        assert len(_close(part)) == 1
        assert M.gates(part.doc())[0]["moves_cut_step"]
    card, _ = _plan(DURS, SCORES, covered=[[a + 40, b - 40, "card:c1"]])
    assert [(m["f0"], m["f1"]) for m in _close(card)] == [(a, a + 40), (b - 40, b)]
    _sound(card, pieces, 0.15)


def test_the_storyboards_still_and_move_wishes_win():
    still, pieces = _plan(DURS, SCORES, asked_still=[2])
    assert not _close(still) and any("holds the picture still" in c["reason"] for c in still.considered)
    _sound(still, pieces, 0.15)
    push, pieces = _plan(DURS, SCORES, asked_push={"p": 2})
    assert not _close(push) and "p" not in push.odd
    for close_up, got in ((1.3, [2]), (1.18, [])):  # with no room for both, the approved move is made
        before, pieces = _plan(DURS, SCORES, asked_push={"p": 1}, close_up=close_up)
        assert "p" not in before.odd and [m["piece"] for m in _close(before)] == got


# ------------------------------------------------------------------------------------------------ warnings


def test_a_recording_without_the_room_says_so():
    plan, _ = _plan(DURS, SCORES, max_upscale=1.1)
    assert not _close(plan)
    (w,) = [w for w in plan.warnings if "moves.close_up" in w]
    assert "no room" in w and "1.10x" in w and "1.15x" in w


def test_a_smaller_close_up_than_asked_says_so():
    plan, pieces = _plan(DURS, SCORES, max_upscale=1.2)
    assert [m["scale0"] for m in _close(plan)] == [1.2]
    assert any("moves.close_up" in w and "1.20x instead of 1.30x" in w for w in plan.warnings)
    _sound(plan, pieces, 0.15)


def test_a_wish_under_the_smallest_step_says_so():
    plan, _ = _plan(DURS, SCORES, close_up=1.1)
    assert not _close(plan)
    assert any("moves.close_up" in w and "moves.min_cut_step" in w for w in plan.warnings)


def test_no_place_for_one_says_so():
    plan, _ = _plan(DURS, [0.0] * 5)
    assert any(w.startswith("moves.close_up: no close-up was placed") for w in plan.warnings)


# ------------------------------------------------------------------------------------------------ the qa gate


def _doc():
    plan, pieces = _plan(DURS, SCORES)
    return plan.doc(), pieces


def test_qa_accepts_only_a_planned_close_framing_at_or_above_the_smallest_step():
    doc, pieces = _doc()
    gates, info = M.gates(doc)
    assert gates["moves_cut_step"] and info["moves"]["max_cut_step"] <= M.MAX_CUT_STEP
    assert info["moves"]["close_ups"] == 1 and info["moves"]["max_close_up_step"] == pytest.approx(0.3, abs=0.07)
    m = next(m for m in doc["moves"] if m.get("close"))
    m.pop("close")  # the same step, not marked by the plan
    gates, info = M.gates(doc)
    assert not gates["moves_cut_step"] and pieces[2]["f0"] in info["moves"]["jarring_cuts"]
    m |= {"close": True, "scale0": 1.13, "scale1": 1.13}  # marked, but under min_cut_step
    assert not M.gates(doc)[0]["moves_cut_step"]
    m |= {"scale0": 1.3, "scale1": 1.3}
    other = {**m, "id": "move:bbbbbbbbbb", "piece": 4, "f0": pieces[4]["f0"], "f1": pieces[4]["f1"], "close": False}
    doc["moves"] = [x for x in doc["moves"] if x["piece"] != 4] + [other]  # another jolt next to a good close-up
    gates, info = M.gates(doc)
    assert not gates["moves_cut_step"] and info["moves"]["jarring_cuts"] == [pieces[4]["f0"]]


# ------------------------------------------------------------------------------------------------ rendered


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_rendered_the_face_is_larger_by_the_planned_factor_on_the_first_frame_and_on_the_eye_line(tmp_path):
    """A white box stands in for the face: its size and place in the rendered frames either side of both cuts."""
    from rushes.hardware import mezzanine_encoder
    from rushes.render.compose import Source, WindowSources, compose_window
    from rushes.render.windows import Window

    W, H = 640, 360
    face = [0.4, 0.3, 0.2, 0.3]
    d = [2.0, 2.0, 2.0]
    plan, pieces = _plan(d, [0.0, 0.9, 0.0], faces=track(make_pieces(d), [face] * 3), flow=False)
    (m,) = _close(plan)
    x, y, w, h = (round(face[0] * W), round(face[1] * H), round(face[2] * W), round(face[3] * H))
    base, dst = tmp_path / "base.mkv", tmp_path / "out.mkv"
    n = pieces[-1]["f1"]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=black:s={W}x{H}:r=30:d={n / 30}", "-vf",
                    f"drawbox={x}:{y}:{w}:{h}:white:fill", "-pix_fmt", "yuv420p", "-c:v", "ffv1", str(base)], check=True)  # fmt: skip
    src = WindowSources(30.0, "30", W, H, "yuv420p", [(0, Source(str(base), 0, n))], moves=M.segments(plan.moves))
    compose_window(Window(0.0, n / 30, 0, n, ()), src, None, mezzanine_encoder("ffv1", "yuv420p"), dst)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(dst), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                         capture_output=True, check=True).stdout  # fmt: skip
    frames = np.frombuffer(raw, np.uint8).reshape(n, H, W)

    def seen(f):  # (top, width, height) of the box in rendered frame f
        rows, cols = np.where(frames[f].max(axis=1) > 128)[0], np.where(frames[f].max(axis=0) > 128)[0]
        return rows[0], len(cols), len(rows)

    first, back = m["f0"], m["f1"]
    _, w0, h0 = seen(first - 1)
    top, w1, h1 = seen(first)
    assert w1 / w0 == pytest.approx(1.3, abs=0.02) and h1 / h0 == pytest.approx(1.3, abs=0.03)
    assert (top + M.EYE_LINE * h1) / H == pytest.approx(1 / 3, abs=0.01)
    assert seen(back - 1)[1:] == (w1, h1)  # held to its last frame
    assert seen(back)[1:] == (w0, h0)  # and wide again on the next cut's first frame
