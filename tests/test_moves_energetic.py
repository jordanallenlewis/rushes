"""moves.style = "energetic" on a short take (#452): it plans at least as many moves as "subtle", and an empty plan
always says why."""

import pytest

from rushes.picture import moves as M

from .test_moves import FPS, cfg, make_pieces, salience_for, sentences_for, words_for
from .test_moves_covers import box, track


def _plan(style: str, durs, scores, head=2.0, **kw):  # noqa: ANN001, ANN202
    pieces = make_pieces(durs)
    faces = track(pieces, [box(dx=0.025 * (k % 2)) for k in range(len(pieces))])  # a visible jump at every cut
    c = cfg(style=style, headroom=head, flow=True, min_cut_step=0.12, min_gap_s=None) | kw  # the stage's defaults
    return M.plan(
        pieces, words_for(pieces), faces, FPS, c, sentences=sentences_for(pieces), salience=salience_for(pieces, scores)
    )


def _camera_moves(p: M.Plan) -> list[dict]:
    return [m for m in p.moves if m["kind"] not in M.COVER_KINDS]


@pytest.mark.parametrize(
    ("durs", "scores", "head"),
    [
        ([2.369, 14.231], [0.3, 0.45], 2.0),
        ([2.983, 13.617], [0.9, 0.45], 2.0),
        ([3.519, 9.26, 1.559, 1.505, 0.757], [0.45, 0.9, 0.45, 0.45, 0.6], 1.0),
        ([2.871, 9.233, 2.111, 1.722, 0.664], [0.0, 0.45, 0.6, 0.9, 0.45], 2.0),
    ],
)
def test_energetic_plans_at_least_as_many_moves_as_subtle_on_a_short_take(durs, scores, head):
    subtle, energetic = (_plan(s, durs, scores, head) for s in ("subtle", "energetic"))
    assert _camera_moves(subtle)
    assert len(_camera_moves(energetic)) >= len(_camera_moves(subtle))


def test_a_punch_in_too_small_for_min_cut_step_is_never_planned_and_says_why():
    """A hard punch is at most 1.06x: under moves.min_cut_step it would be dropped after planning, so it never takes
    the piece or a slot from the flow and the push-ins."""
    p = _plan("energetic", [2.369, 14.231], [0.3, 0.45])
    assert not [m for m in p.moves if m["kind"] == "punch-in"]
    assert any("moves.min_cut_step" in c["reason"] for c in p.considered if c["subject"].startswith("punch-in"))
    assert not any("reads as an accident" in c["reason"] for c in p.considered if c["subject"].startswith("punch-in"))


def test_an_empty_plan_says_why_when_nothing_was_tried():
    p = _plan("energetic", [1.0, 1.0], [0.0, 0.0], flow=False)  # nothing salient, pieces too short: no candidate
    assert not _camera_moves(p)
    (w,) = p.warnings
    assert w.startswith("no camera moves: none was tried") and "moves.flow is off" in w


def test_an_empty_plan_says_why_when_every_candidate_was_refused():
    p = _plan("energetic", [5.0, 5.0], [0.9, 0.9], max_per_min=1e-6)  # no slot in any minute
    assert not _camera_moves(p)
    (w,) = p.warnings
    assert w.startswith("no camera moves: ") and "refused" in w and "moves.max_per_min" in w
