"""The settled matte beside the matte without settling (#1020), over every scene that was ever found to go wrong.

`plain` is the pipeline without `rushes.picture.pockets`: what the model said, with lost parts put back. It leaves a patch
half see-through and the final check reports it. Settling may only make that better: where it changes a frame, the frame
must come closer to the truth, and a report may only go away where the fault is gone."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pytest
from scipy import ndimage as ndi

from rushes.engines.matte import MatteReq, decode_range, read_alpha, run_matte, write_rgb
from rushes.picture import dropout, pockets
from rushes.picture.alpha_health import DIP_FRACTION_LIMIT, interior_dips

from . import test_matte_pockets as tp
from .conftest import has_ffmpeg

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
H, W, SHIRT, SKIN, CHAIR, WALL = tp.H, tp.W, tp.SHIRT, tp.SKIN, tp.CHAIR, tp.WALL
JACKET = (30, 30, 36)
Y, X = np.mgrid[:H, :W]


@dataclass
class Scene:
    pictures: list
    model: list  # what the model answers
    truth: list
    place: list  # per frame, the pixels the model doubts


def _noisy(p, i, noise=2.0):
    return np.clip(p + np.random.default_rng(i).normal(0, noise, p.shape), 0, 255).astype(np.uint8)


def _still(said, colour=None, room=CHAIR, hole=False):
    """One patch, nothing moves. ``hole``: it really is a gap that shows ``room``; else a part of the body in ``colour``."""
    if hole:
        pictures, truth, gaps = tp._shot([40] * len(said), room=room)
        spot = gaps[0]
    else:
        pictures, truth, _ = tp._shot([0] * len(said))
        spot = (np.abs(X - 190) < 20) & (np.abs(Y - 140) < 24)
        for i, p in enumerate(pictures):
            if colour is not None:
                p[spot] = _noisy(np.full((H, W, 3), colour, float), i)[spot]
    model = [np.where(spot, s, m).astype(np.float32) for s, m in zip(said, truth)]
    return Scene(pictures, model, truth, [spot] * len(said))


WRONG = {  # answers of the model for a solid part that is wrong on a few frames
    "0.8, once 0.03": [0.8] * 6 + [0.03] + [0.8] * 18,
    "0.6, once 0.03": [0.6] * 20 + [0.03] + [0.6] * 6,
    "0.6, once 0.03 early": [0.6] * 3 + [0.03] + [0.6] * 20,
    "twice": [0.6] * 6 + [0.03] + [0.6] * 7 + [0.03] + [0.6] * 9,
    "every fourth": ([0.6] * 3 + [0.03]) * 7,
    "two in a row": [0.7] * 6 + [0.03] * 2 + [0.7] * 12,
    "four in a row": [0.6] * 6 + [0.03] * 4 + [0.6] * 14,
    "seven in a row": [0.6] * 6 + [0.03] * 7 + [0.6] * 14,
    "on the first frame": [0.03] + [0.6] * 20,
    "on the last frame": [0.6] * 20 + [0.03],
    "on the first four": [0.03] * 4 + [0.6] * 20,
    "on the first five": [0.03] * 5 + [0.6] * 15,
    "on the last five": [0.6] * 15 + [0.03] * 5,
    "on the first and the last frame": [0.03] + [0.6] * 9 + [0.03],
    "one before, two after": [0.03] + [0.6] * 9 + [0.03] * 2,
    "two before, one after": [0.03] * 2 + [0.6] * 4 + [0.03],
    "five on both sides": [0.03] * 5 + [0.6] * 5 + [0.03] * 5,
    "leaning to room once": [0.6] * 8 + [0.39] + [0.6] * 12,
    "leaning to room": [0.35] * 20,
    "sure, then a dropout in the doubt": [1.0] * 10 + [0.7, 0.7, 0.03, 0.7, 0.7] + [1.0] * 6,
}


def _hand(speed, said, skin, wall, shade):
    pictures, model, hands = tp._hand(speed, said, skin, wall, shade)
    return Scene(pictures, model, [np.where(h, 1.0, m).astype(np.float32) for h, m in zip(hands, model)], hands)


def _hand_with_dropouts():
    """A hand comes in front of the wall and rests; one answer in the doubt is wrong."""
    s = _hand(9.0, 0.7, SKIN, WALL, 8.0)
    for i in (12, 24):
        s.model[i] = np.where(s.place[i], 0.03, s.model[i]).astype(np.float32)
    return s


def _slides_over(skin, wall, speed, said):
    pictures, mattes, gaps = tp._shot([60] * (6 + min(40, int(70 / speed))), room=wall, sleeve=skin)
    model, truth = [], []
    for i, (p, m, gap) in enumerate(zip(pictures, mattes, gaps)):
        hand = gap & (X > 330 - speed * max(0, i - 5)) & (abs(Y - 145) < 30)
        p[hand] = _noisy(np.full((H, W, 3), skin, float), i)[hand]
        model.append(np.where(gap, said if i > 5 else 0.0, m).astype(np.float32))
        truth.append(np.where(hand, 1.0, m).astype(np.float32))
    return Scene(pictures, model, truth, gaps)


def _creeps_in(skin, wall, speed):
    """A soft-edged hand close to the wall's colour creeps over an open gap; the model doubts all of the gap."""
    pictures, mattes, gaps = tp._shot([60] * int(16 + 44 / speed), room=wall, sleeve=JACKET)
    model, truth = [], []
    for i, (m, gap) in enumerate(zip(mattes, gaps)):
        hand = gap & (X > 336 - speed * max(0, i - 11)) & (abs(Y - 145) < 30)
        soft = (ndi.gaussian_filter(hand.astype(float), 3.0) * gap)[..., None]
        pictures[i] = np.rint(pictures[i] * (1 - soft) + np.array(skin, float) * soft).astype(np.uint8)
        model.append(np.where(gap, 0.6 if i > 9 else 0.0, m).astype(np.float32))
        truth.append(np.where(hand, 1.0, m).astype(np.float32))
    return Scene(pictures, model, truth, gaps)


def _print_passes(colour, said):
    pictures, model, truth, spots = [], [], [], []
    for i in range(24):
        middle = 60 + min(130, 14 * i)
        body = (np.abs(X - middle) <= 80) & (Y >= 40)
        spot = (np.abs(X - middle) < 16) & (np.abs(Y - 140) < 15)
        p = np.empty((H, W, 3))
        p[:], p[body], p[spot] = WALL, SHIRT, colour
        pictures.append(_noisy(p, i))
        model.append(np.where(spot, said, body).astype(np.float32))
        truth.append(body.astype(np.float32))
        spots.append(spot)
    return Scene(pictures, model, truth, spots)


def _widths(widths, said, **kw):
    pictures, truth, gaps = tp._shot(widths, **kw)
    most = gaps[int(np.argmax(widths))]
    model = [m if s is None else np.where(most, s, m).astype(np.float32) for s, m in zip(said, truth)]
    return Scene(pictures, model, truth, [most] * len(widths))


def _opening(**kw):
    said = [tp.HALF[i - 12] if i in tp.OPENING else None for i in range(tp.N)]
    return _widths([0] * 12 + [8, 16, 24, 32] + [40] * 14, said, **kw)


def _moving_arm(backwards, **kw):
    s = _opening(**kw)
    return Scene(*(part[::-1] for part in (s.pictures, s.model, s.truth, s.place))) if backwards else s


def _shaking(what, said):
    """The camera shakes by some pixels in front of a patterned background; the gap is open all the time."""
    s = _widths([40] * 30, [said if i > 11 else None for i in range(30)], room=WALL)
    rng = np.random.default_rng(4)
    for i, m in enumerate(s.truth):
        dx, dy = (int(v) for v in rng.integers(-2, 3, 2))
        if what == "bricks":
            pattern = 45.0 * ((((Y + dy) % 12) < 2) | (((X + dx + 12 * ((Y + dy) // 12 % 2)) % 24) < 2))
        elif what == "books":
            pattern = 90.0 * np.sin(((X + dx) // 7) * 12.9898)
        else:  # a television behind the gap, a still camera
            pattern = 60.0 * np.sin((X + 9 * i) / 5.0 + Y / 11.0)
        there = (m < 0.5) if what != "television" else s.place[i]
        s.pictures[i] = np.where(there[..., None], np.clip(s.pictures[i] - pattern[..., None], 0, 255), s.pictures[i])
        s.pictures[i] = s.pictures[i].astype(np.uint8)
    return s


def _shadow():
    """A shadow falls on the wall behind an open gap while the model doubts it."""
    s = _widths([40] * 26, [0.6 if i > 11 else None for i in range(26)], room=WALL)
    for i, p in enumerate(s.pictures):
        if i > 13:
            p[s.place[i]] = (p[s.place[i]] * (1 - 0.1 * min(3, i - 13))).astype(np.uint8)
    return s


def _uncovers(off, sure, speed=99):
    """A sleeve in nearly the colour of the chair lies over the gap, the model doubts it, and then it leaves."""
    sleeve = tuple(c + off for c in CHAIR)
    widths = [min(40, speed * max(0, i - 7)) for i in range(20)] + [40] * sure
    return _widths(widths, [0.6 if w < 40 else None for w in widths], sleeve=sleeve)


def _two_at_once():
    """A gap that is known, and beside it a print nobody is ever sure of, in the same frames."""
    s = _still([0.0] * 10 + [0.6] * 4 + [0.0] * 10, hole=True)
    spot = (np.abs(X - 150) < 15) & (np.abs(Y - 160) < 15)
    for i, p in enumerate(s.pictures):
        p[spot] = (250, 220, 20)
        s.model[i] = np.where(spot, 0.55, s.model[i]).astype(np.float32)
    return s


def _hand_dropped():
    """A gap in doubt; at the same time the model loses a hand on the other side, so weakly that only the last look finds it."""
    s = _still([0.0] * 12 + [0.6] * 4 + [0.0] * 14, hole=True)
    hand = (np.abs(X - 90) < 24) & (np.abs(Y - 150) < 26)
    for i, p in enumerate(s.pictures):
        p[hand] = SKIN
        s.truth[i] = np.where(hand, 1.0, s.truth[i]).astype(np.float32)
        s.model[i] = np.where(hand, {9: 0.3, 10: 0.4}.get(i, 1.0), s.model[i]).astype(np.float32)
    return s


def _lost_once():
    """Five wrong answers, then the whole subject is gone for one frame: that is no camera cut after which they count."""
    s = _still([0.6] * 10 + [0.02] * 5 + [0.6] * 11)
    s.model[15] = np.zeros((H, W), np.float32)
    return s


SCENES = {
    **{f"solid: {k}": lambda said=v: _still(said) for k, v in WRONG.items()},
    **{f"print: {k}": lambda said=v: _still(said, colour=(250, 220, 20)) for k, v in WRONG.items()},
    **{f"cup like the wall: {k}": lambda said=v: _still(said, colour=WALL) for k, v in WRONG.items()},
    **{
        f"gap, few wrong answers {s}": lambda s=s: _still([0.6] * 8 + [s] * 3 + [0.6] * 12, room=CHAIR, hole=True)
        for s in (0.95, 1.0)
    },
    "gap, sure at both ends": lambda: _still([0.0, 0.01, 0.68, 0.65, 0.39, 0.65, 0.8, 0.3, 0.0], hole=True),
    "gap, sure for long at both ends": lambda: _still([0.0] * 10 + [0.68, 0.65, 0.39, 0.65, 0.8, 0.3] + [0.0] * 10, hole=True),
    "gap, one wrong answer after the doubt": lambda: _still([0.0] * 10 + [0.6] * 8 + [0.0] * 4 + [0.97] + [0.0] * 9, hole=True),
    **{
        f"gap, room flashes up in the doubt: {said}": lambda said=said: _still([0.0] * 12 + said + [0.0] * 14, hole=True)
        for said in (
            [0.7, 0, 0.7],
            [0.7, 0, 0, 0.7],
            [0.6, 0.6, 0, 0.6, 0.6],
            [0.6, 0, 0.6, 0, 0.6],
            [0.7] * 3 + [0] * 3 + [0.7] * 3,
        )
    },
    "gap, flashes later than the look-ahead": lambda: _still(
        [0.0] * 12 + [0.6] * 9 + [0.0] * 4 + [0.6] * 3 + [0.0] * 9, hole=True
    ),
    "a hand is dropped beside a gap": _hand_dropped,
    "gap, never sure": lambda: _still([0.6] * 20, hole=True),
    "gap, always 0.85": lambda: _still([0.85] * 20, hole=True),
    "subject, sure at both ends": lambda: _still([0.99, 1.0, 1.0, 0.52, 0.29, 0.26, 1.0]),
    **{
        f"hand {v} {said} {k}": lambda v=v, said=said, c=c: _hand(v, said, *c)
        for k, c in {
            "plain": (SKIN, WALL, 0),
            "close": ((120, 80, 60), (120, 95, 75), 10),
            "shaded": ((225, 180, 155), (210, 190, 170), 18),
        }.items()
        for v in (2.25, 9.0)
        for said in (0.85, 0.6, 0.45)
    },
    "hand, two wrong answers": _hand_with_dropouts,
    **{
        f"hand over a gap {skin} {v} {said}": lambda skin=skin, wall=wall, v=v, said=said: _slides_over(skin, wall, v, said)
        for skin, wall in ((SKIN, WALL), ((230, 195, 175), (235, 220, 200)))
        for v in (1.0, 4.0)
        for said in (0.85, 0.6, 0.35)
    },
    **{
        f"hand creeps in {v} {skin}": lambda skin=skin, wall=wall, v=v: _creeps_in(skin, wall, v)
        for skin, wall in (((110, 75, 58), (125, 95, 70)), ((200, 150, 125), (205, 180, 155)))
        for v in (0.5, 1.0, 3.0)
    },
    **{f"print passes {c} {s}": lambda c=c, s=s: _print_passes(c, s) for c in (WALL, (250, 220, 20)) for s in (0.85, 0.6, 0.3)},
    **{f"opening, room {r}": lambda r=r: _opening(room=r) for r in (CHAIR, WALL, (180, 125, 100))},
    **{
        f"{way}, {what} {much}": lambda what=what, much=much, back=back: _moving_arm(back, shade=(what, much))
        for way, back in (("opening", False), ("closing", True))
        for what, much in (("folds", 0), ("folds", 12), ("curve", 25))
    },
    "opens and shuts beside a dark shirt": lambda: _widths(
        [0] * 12 + [16, 24, 24, 16] + [0] * 14, [None] * 12 + [0.6] * 4 + [None] * 14, shirt=CHAIR
    ),
    "opening, dark sleeve": lambda: _opening(sleeve=(52, 48, 50)),
    "opening, doubted for long": lambda: _widths(
        [0] * 12 + [8, 16, 24, 32] + [40] * 24, [None] * 12 + [*tp.HALF] + [0.6] * 19 + [None] * 4
    ),
    "closes and opens again": lambda: _widths([40] * 8 + [24, 8, 0, 0, 0, 0, 16, 32] + [40] * 2, [None] * 8 + [0.6] * 10),
    "opens and closes, sure for six frames": lambda: _widths(
        [0] * 8 + [40] * 16 + [0] * 8, [None] * 8 + [0.6] * 5 + [None] * 6 + [0.6] * 5 + [None] * 8
    ),
    **{f"shaking camera, {w}": lambda w=w: _shaking(w, 0.6) for w in ("bricks", "books", "television")},
    "shadow on the wall": _shadow,
    **{
        f"sleeve leaves a gap {off} codes apart, {n} frames sure": lambda off=off, n=n: _uncovers(off, n)
        for off in (8, 14)
        for n in (6, 12)
    },
    **{f"sleeve slides off a gap {off} codes apart": lambda off=off: _uncovers(off, 12, 4) for off in (8, 14)},
    "two doubts at once": _two_at_once,
    "the whole subject is lost once": _lost_once,
    "leaning to subject, but for one frame": lambda: _still([0.0] * 10 + [0.85] * 3 + [0.7] + [0.85] * 12, colour=WALL),
}


def test_a_loss_elsewhere_just_before_the_doubt_leaves_it_alone():
    s = _still([1.0] * 14 + [0.4] * 4 + [1.0] * 16)
    settled: list[int] = []
    list(dropout.recovered(zip(tp._low(s.model), s.pictures), settled=settled.append))
    assert settled == [14, 15, 16, 17]  # with nothing else going on
    hand = (np.abs(X - 135) < 18) & (np.abs(Y - 215) < 24)
    for i, said in zip(range(9, 14), (0.02, 0.02, 0.02, 0.3, 0.4)):
        s.model[i] = np.where(hand, said, s.model[i]).astype(np.float32)
    settled.clear()
    list(dropout.recovered(zip(tp._low(s.model), s.pictures), settled=settled.append))
    assert settled == []


def _finished(model, pictures):
    """The matte as the stage delivers it: after its last look for lost parts (`stages.matte`), which repairs them."""
    out = tp._settled(model, pictures)
    shape = dropout.grid(H, W)
    repairs: dict = {}
    small = [dropout.sample(p, shape) for p in pictures]
    dropout.scan([dropout.sample(a, shape) for a in out], lambda a, b: small[a:b], repairs)
    return [np.maximum(a, repairs[i]) if i in repairs else a for i, a in enumerate(out)]


def _plain(monkeypatch, model, pictures):
    with monkeypatch.context() as m:
        m.setattr(pockets, "half_open", lambda _a: None)
        return _finished(model, pictures)


def worse(plain, new, truth, place):
    """What is worse in ``new`` than in ``plain``, as text; empty when nothing is."""
    out = []
    steps = []
    told = [[interior_dips(a)["dip_fraction"] > DIP_FRACTION_LIMIT for a in mattes] for mattes in (plain, new)]
    for i in (i for i in range(len(new)) if told[0][i] and not told[1][i]):
        # the report that is gone also pointed at the frames around it: nothing may be left wrong there without one
        for k in range(max(0, i - dropout.REACH), min(len(new), i + dropout.REACH + 1)):
            left = np.count_nonzero(ndi.binary_opening((np.abs(new[k] - truth[k]) > 0.2) & place[k], iterations=2))
            if left and not told[1][k]:
                out.append(f"frame {i}: no report any more, and {left} px wrong on frame {k}")
    for i, (a, b, t, spot) in enumerate(zip(plain, new, truth, place)):
        changed = np.abs(a - b) > 0.02
        core = ndi.binary_erosion(spot, iterations=3)
        steps.append((a[core].mean(), b[core].mean()) if core.any() else None)
        if not changed.any():
            continue
        off_a, off_b = np.abs(a - t), np.abs(b - t)
        lost = np.count_nonzero(ndi.binary_opening(changed & (off_b > off_a + 0.02), iterations=2))
        if lost:
            out.append(f"frame {i}: {lost} px farther from the truth")
    path = [s for s in steps if s is not None]
    if len(path) > 1:  # it may not flicker more than the model does: one step into the settled stretch and one out of it
        moves = np.abs(np.diff(np.array(path), axis=0)).sum(axis=0)
        if moves[1] > moves[0] + 1.3:
            out.append(f"flickers more: {moves[1]:.1f} against {moves[0]:.1f}")
    return out


@pytest.mark.parametrize("name", SCENES)
def test_settling_is_never_worse_than_leaving_it(name, monkeypatch):
    s = SCENES[name]()
    plain, new = _plain(monkeypatch, s.model, s.pictures), _finished(s.model, s.pictures)
    assert not (bad := worse(plain, new, s.truth, s.place)), bad
    decided: list[int] = []
    out = list(dropout.recovered(zip(tp._low(s.model), s.pictures), settled=decided.append))
    monkeypatch.setattr(pockets, "half_open", lambda _a: None)
    for i, ((a, _), (b, _)) in enumerate(zip(out, dropout.recovered(zip(tp._low(s.model), s.pictures)))):
        assert i in decided or np.array_equal(a, b), f"frame {i} was not settled and is another one"


@pytest.mark.parametrize("name", [k for k in SCENES if k.split(":")[0] in ("solid", "print", "cup like the wall")])
def test_few_wrong_answers_never_make_a_hole_and_keep_the_report(name, monkeypatch):
    """A part of the body that stands still: the matte is the one without settling, to the last bit, unless it is whole."""
    s = SCENES[name]()
    plain, new = _plain(monkeypatch, s.model, s.pictures), _finished(s.model, s.pictures)
    for i, (a, b) in enumerate(zip(plain, new)):
        assert np.array_equal(a, b) or b[s.place[i]].min() > 0.95, i


@pytest.mark.parametrize("name", ["gap, sure for long at both ends", "two doubts at once", "opening, dark sleeve"])
def test_a_known_gap_is_whole_after_the_stages_own_repair_too(name):
    s = SCENES[name]()
    for i, (a, t) in enumerate(zip(_finished(s.model, s.pictures), s.truth)):
        core = ndi.binary_erosion(s.place[i] & (t < 0.5), iterations=3)
        assert not core.any() or a[core].max() < 0.05, i


@pytest.mark.parametrize("seed", [*range(23), 131])
def test_settling_is_never_worse_in_a_scene_drawn_at_random(seed, monkeypatch):
    """A still part, a still gap, one that opens or closes, or a hand that creeps in. The model doubts it for a while, and up to
    twice it is surely wrong for one to four frames, anywhere."""
    r = np.random.default_rng(seed)
    kind, n = ("part", "gap", "opens", "closes", "hand")[seed % 5], 34
    start = int(r.integers(4, 20))
    end = start + int(r.integers(3, 12))
    room = (CHAIR, WALL, (180, 125, 100), (120, 95, 75))[r.integers(4)]
    if kind == "part":
        s = _still([1.0] * n, colour=(None, (250, 220, 20), WALL)[r.integers(3)])
    elif kind == "gap":
        s = _still([0.0] * n, room=room, hole=True)
    elif kind == "hand":
        s, start, end = _creeps_in((200, 150, 125), room, float(r.uniform(1, 6))), 10, 99
    else:
        wide = [min(40, int(r.integers(3, 20)) * max(0, i - start + 1)) for i in range(n)]
        wide = wide if kind == "opens" else [40 - w for w in wide]
        s = _widths(wide, [None] * n, room=room, noise=float(r.uniform(1, 7)))
    said = float(r.uniform(0.15, 0.88))
    model = [np.where(spot, np.clip(said + r.normal(0, 0.12), 0.11, 0.89), m) if start <= i < end else m
             for i, (m, spot) in enumerate(zip(s.truth, s.place))]  # fmt: skip
    for _ in range(int(r.integers(0, 3))):
        first, wrong = int(r.integers(0, len(model))), float(r.choice([0.02, 0.97]))
        for i in range(first, min(len(model), first + int(r.integers(1, 5)))):
            model[i] = np.where(s.place[i], wrong, model[i])
    model = [m.astype(np.float32) for m in model]
    plain, new = _plain(monkeypatch, model, s.pictures), _finished(model, s.pictures)
    assert not (bad := worse(plain, new, s.truth, s.place)), (kind, bad)


@ffmpeg_only
@pytest.mark.parametrize("stride", [1, 2, 3])
@pytest.mark.parametrize("name", ["0.8, once 0.03", "0.6, once 0.03"])
def test_one_wrong_answer_in_the_whole_stage(tmp_path, monkeypatch, name, stride):
    if stride > 1:
        pytest.importorskip("cv2")
    from rushes.engines import EngineCtx

    s = _still(WRONG[name])
    s.pictures = [_noisy(p.astype(float), 50 + i, 3.0) for i, p in enumerate(s.pictures)]  # each picture can be told apart
    n = len(s.pictures)
    clip = tmp_path / "still.mkv"
    write_rgb(clip, s.pictures, tp.FPS)
    decoded = [d[::3, ::3].astype(int) for d in decode_range(clip, 0, n, tp.FPS)]

    def infer(rgb):
        return s.model[int(np.argmin([np.abs(rgb[::3, ::3].astype(int) - d).sum() for d in decoded]))]

    def run(where):
        where.mkdir()
        ctx = EngineCtx("cpu", where, {"temporal": 0.6}, lambda _s: None)
        return list(read_alpha(run_matte(MatteReq(clip, 0, n, tp.FPS, stride=stride), ctx, infer, work_width=W).alpha))

    new = run(tmp_path / "new")
    monkeypatch.setattr(pockets, "half_open", lambda _a: None)
    plain = run(tmp_path / "plain")
    fails = [[interior_dips(a)["dip_fraction"] > DIP_FRACTION_LIMIT for a in out] for out in (plain, new)]
    assert fails[0] == fails[1] and any(fails[1])
    core = ndi.binary_erosion(s.place[0], iterations=3)
    assert all(b[core].min() >= a[core].min() - 1e-3 for a, b in zip(plain, new))
