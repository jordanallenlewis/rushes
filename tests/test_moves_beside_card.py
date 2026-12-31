"""#1054: no cut jumps by more than qa's 7 %, also where a source card hides a part of the camera's path or an approved
move ends further in than a hard punch; and an edit without such a cut keeps the plan it had."""

import random

import pytest

from rushes.picture import moves as M
from rushes.render.camera import sample

from .test_moves import FPS, cfg, make_pieces, salience_for, sentences_for, words_for
from .test_moves_covers import box, track


def _plan(durs, scores=None, dx=None, **kw):
    pieces = make_pieces(durs)
    chapters = [{"t": pieces[k]["out0"], "title": "x"} for k in kw.pop("chapters", ())]
    faces = track(pieces, [box(dx=x) for x in dx or [0.0] * len(durs)])
    lost = kw.pop("lost", ())  # pieces in which no face is found
    for s in faces:
        if any(pieces[k]["src0"] <= s["t"] < pieces[k]["src1"] for k in lost):
            s["box"] = None
    c = cfg(style=kw.pop("style", "energetic")) | {"min_gap_s": None} | kw
    plan = M.plan(pieces, words_for(pieces), faces, FPS, c, chapters=chapters, sentences=sentences_for(pieces),
                  salience=salience_for(pieces, scores or [0.0] * len(durs)))  # fmt: skip
    return plan, pieces


def _steps(plan, pieces):
    sc = sample(M.segments(plan.moves), pieces[-1]["f1"])[0]
    return {k: round(abs(sc[p["f0"]] - sc[p["f0"] - 1]), 4) for k, p in enumerate(pieces) if k}


def _sound(plan):
    gates, info = M.gates(plan.doc())
    assert all(gates.values()), (gates, info["moves"]["jarring_cuts"])


@pytest.fixture
def unrepaired(monkeypatch):
    """The plan as it was before: the repair changes nothing."""

    def plan(*a, **kw):
        with monkeypatch.context() as m:
            m.setattr(M, "_calm", lambda pieces, info, moves, *_a: (moves, []))
            return _plan(*a, **kw)

    return plan


def test_a_card_that_starts_on_the_cut_leaves_no_jump_before_it(unrepaired):
    """The flow is at 1.10x where the card begins; the card shows the recording as it is."""
    durs = [10.0, 8.0, 8.0]
    pieces = make_pieces(durs)
    card = {"covered": [[pieces[1]["f0"], pieces[1]["f1"] - 30, "card:c1"]], "flow": True, "scores": [0.0] * 3}
    was, _ = unrepaired(durs, **card)
    assert _steps(was, pieces)[1] > M.MAX_CUT_STEP  # the case that was traced
    plan, _ = _plan(durs, **card)
    assert _steps(plan, pieces)[1] <= M.HARD_MAX + 1e-6
    _sound(plan)
    changed = [m for m in plan.moves if "does not jump" in m["reason"]]
    assert changed and all(m["f1"] <= pieces[1]["f0"] for m in changed)  # only what leads into that cut
    assert [m for m in plan.moves if m["f0"] >= pieces[1]["f0"]] == [m for m in was.moves if m["f0"] >= pieces[1]["f0"]]


def test_a_card_that_ends_on_the_cut_leaves_no_jump_after_it(unrepaired):
    durs = [10.0, 8.0, 8.0]
    pieces = make_pieces(durs)
    card = {"covered": [[30, pieces[1]["f0"], "card:c1"]], "flow": True}
    was, _ = unrepaired(durs, **card)
    assert _steps(was, pieces)[1] > M.MAX_CUT_STEP
    plan, _ = _plan(durs, **card)
    assert _steps(plan, pieces)[1] <= M.HARD_MAX + 1e-6
    _sound(plan)


@pytest.mark.parametrize("nxt", [{}, {"asked_push": {"a": 0, "b": 1}}], ids=["wide", "another approved move"])
def test_an_approved_move_in_ends_near_enough_for_the_next_cut(unrepaired, nxt):
    durs = [9.0, 8.0, 8.0]
    kw = {"asked_push": {"a": 0}} | nxt
    was, pieces = unrepaired(durs, **kw)
    assert _steps(was, pieces)[1] > M.MAX_CUT_STEP
    plan, _ = _plan(durs, **kw)
    push = next(m for m in plan.moves if m["piece"] == 0)
    assert push["kind"] == "push-in" and push["scale1"] - push["scale0"] >= 0.05 and not plan.odd
    _sound(plan)


def test_an_approved_move_over_a_card_goes_on_from_where_it_was():
    durs = [15.0, 2.0, 8.0]
    plan, pieces = _plan(durs, asked_push={"a": 0}, covered=[[300, 330, "card:c1"]], chapters=(1,), min_cut_step=0.12, lost=(1,))
    before, after = [m for m in plan.moves if m["piece"] == 0]
    assert before["scale0"] < before["scale1"] <= after["scale0"] < after["scale1"] <= 1.0 + M.HARD_MAX + 1e-6
    _sound(plan)


def test_a_framing_held_over_from_the_cut_before_ends_near_enough_for_a_shot_without_a_face(unrepaired):
    kw = {"asked_push": {"a": 0}, "min_cut_step": 0.12, "lost": (2,), "flow": False}
    was, pieces = unrepaired([9.0, 3.0, 8.0], **kw)
    assert _steps(was, pieces) == {1: 0.0, 2: pytest.approx(0.1, abs=0.03)}  # held at the end of the move in, then wide
    plan, _ = _plan([9.0, 3.0, 8.0], **kw)
    assert _steps(plan, pieces)[2] <= M.HARD_MAX + 1e-6
    _sound(plan)


def test_a_scale_a_person_chose_stays_and_a_centre_alone_does_not_hold_the_jump():
    durs = [9.0, 8.0]
    free, _ = _plan(durs, asked_push={"a": 0})
    at = {"kind": "push-in", "ask": "a", "t": next(m["src0"] for m in free.moves if m["piece"] == 0)}
    chosen, _ = _plan(durs, asked_push={"a": 0}, vetoes=[at | {"scale": 1.2}])
    assert next(m for m in chosen.moves if m["piece"] == 0)["scale1"] == 1.2  # and qa says so: it is their choice
    centred, _ = _plan(durs, asked_push={"a": 0}, vetoes=[at | {"centre": [0.55, 0.45]}])
    assert next(m for m in centred.moves if m["piece"] == 0)["scale1"] <= 1.0 + M.HARD_MAX + 1e-6
    _sound(centred)


def test_a_screen_view_beside_the_cut_is_not_measured_so_the_plan_stays(unrepaired):
    durs = [9.0, 8.0]
    kw = {"asked_push": {"a": 0}, "screen_pieces": [1]}
    was, pieces = unrepaired(durs, **kw)
    view = [[pieces[1]["f0"], pieces[1]["f1"], 1]]
    assert _plan(durs, **kw, screen_views=view)[0].doc() == was.doc() != _plan(durs, **kw)[0].doc()


def test_a_veto_under_the_name_the_repair_gave_a_move_still_works():
    durs = [10.0, 8.0, 8.0]
    card = {"covered": [[300, 510, "card:c1"]], "flow": True}
    plan, _ = _plan(durs, **card)
    m = next(m for m in plan.moves if m["kind"] == "pull-out" and "does not jump" in m["reason"])
    gone, _ = _plan(durs, **card, vetoes=[{"kind": "pull-out", "t": m["src0"], "hide": True}])
    assert not any(x["kind"] == "pull-out" and x["src0"] == m["src0"] for x in gone.moves)
    _sound(gone)


# ------------------------------------------------------------------------------------------------ random edits


def _random_edit(r: random.Random) -> dict:
    n = r.randint(2, 12)
    durs = [round(r.choice([r.uniform(0.3, 2), r.uniform(1, 6), r.uniform(5, 15)]), 2) for _ in range(n)]
    pieces = make_pieces(durs)
    end = pieces[-1]["f1"]
    covered = []
    for i in range(r.randint(0, 3)):
        p = r.choice(pieces)
        a = max(0, r.choice([p["f0"], p["f0"] + r.randint(-40, 40), r.randint(p["f0"], p["f1"])]))
        b = min(end, r.choice([a + r.randint(3, 200), p["f1"], p["f1"] + r.randint(-3, 3)]))
        if b > a:
            covered.append([a, b, r.choice(["card:", "card:", "b", "layout:"]) + str(i)])
    push = r.sample(range(n), r.randint(1, min(2, n))) if r.random() < 0.25 else []
    kw = {
        "scores": [r.choice([0.0, 0.45, 0.7, 0.9]) for _ in durs],
        "dx": [r.choice([0.0, 0.0, 0.003, 0.025, 0.06]) for _ in durs],
        "lost": [k for k in range(n) if r.random() < 0.08],
        "chapters": [k for k in range(1, n) if r.random() < 0.1],
        "style": r.choice(["subtle", "energetic"]),
        "flow": r.random() < 0.6,
        "min_cut_step": r.choice([0.0, 0.12, 0.15]),
        "max_upscale": r.choice([0, 1.05, 1.2, 1.35]),
        "close_up": r.choice([0, 0, 0, 1.15, 1.3]),
        "asked_push": {f"p{k}": k for k in push},
        "asked_still": [k for k in range(n) if r.random() < 0.05 and k not in push],
        "covered": covered,
    }
    if r.random() < 0.3:
        kw |= {"join_motion": {k: r.choice([0.0, 0.05, 0.12]) for k in range(1, n)}}
        kw |= {"join_hands": {k: r.choice([0.0, 0.6]) for k in range(1, n)}}
    return {"durs": durs, **kw}


def test_no_cut_jumps_on_random_edits_with_cards(unrepaired):
    jumped = 0
    for seed in range(400):
        e = _random_edit(random.Random(seed))
        plan, _ = _plan(**e)
        gates, info = M.gates(plan.doc())
        assert gates["moves_cut_step"], (seed, info["moves"]["jarring_cuts"])
        if (made := cfg_jolts(plan)) is None:
            continue
        jumped += 1  # only these were planned again; what else held before still does
        was, _ = unrepaired(**e)
        old = M.gates(was.doc())[0]
        assert not old["moves_cut_step"] and made, seed
        assert all(gates[k] for k in old if old[k]), (seed, old, gates)
        assert plan.odd == was.odd and len({m["id"] for m in plan.moves}) == len(plan.moves), seed
    assert 8 <= jumped <= 80  # about one in twenty, so the test keeps meeting them


def cfg_jolts(plan) -> list[int] | None:
    return plan.cfg.get("_jolts")
