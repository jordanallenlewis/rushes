"""The whole flight search against the original one-path-at-a-time rule."""

from __future__ import annotations

from dataclasses import asdict

import numpy as np
import pytest

from rushes import native
from rushes.cache import fingerprint_modules
from rushes.native import tableau
from rushes.scenes.tableau import check
from rushes.scenes.tableau import direct as d
from tests.native_decisions import built, modes, same


def _trial(rng, case):
    fps = (24, 25, 30000 / 1001, 24000 / 1001, 60)[case % 5]
    art = d.Art({}, {}, {}, {}, {"fruit": float(rng.uniform(0.35, 1.0))})
    win = d.window((360, 640) if case % 2 else (640, 360), 0.85)
    director = d.Director({"steps": []}, [], [], int(2 * fps), fps, art, None, window=win)
    stage = director.set
    stage.moves.append(d.Move(1, fps, float(rng.uniform(-150, 150)), 1.1))
    for i in range(case % 4):
        stage.words.append(
            d.Words(
                ("早安", "café", "ثلاثة")[i],
                76,
                float(rng.uniform(-350, 50)),
                float(rng.uniform(110, 740)),
                i * 0.15 * fps,
                until=fps * 1.4,
                box=(-10, -80, 310, 15),
                par=(0, 0.86, 1)[i],
            )
        )
    for i in range(case % 6):
        item = d.Item()
        director.k = 1 + case * 6 + i
        a = float(rng.uniform(0, 320)), float(rng.uniform(100, 800))
        b = float(rng.uniform(-250, 250)), 815.0
        way = d.Way(
            float(rng.uniform(-2, 12)),
            fps * 0.6,
            a,
            b,
            min(a[1], b[1]) - 100,
            (np.float64(25), np.float64(94)),
            0.0,
            0.0,
            820.0 if case % 3 else b[1],
            bounce=fps * 0.22,
            glide=i == 3,
        )
        crown = [(float(x), float(y)) for x, y in rng.uniform(-190, 190, size=((1, 7, 400)[case % 3], 2))]
        source = {"x": 100.0, "row": 430.0, "crown": crown}
        item.ways.append(way)
        item.other.append(
            (director.falls(way, None), director.arcs(way, 100), director.falls(way, source), director.lower(way))[i % 4]
        )
        stage.things.append(d.Thing("fruit", 1.0, item))
    return director


def _paths(stage):
    return [[asdict(w) for w in th.pose.ways] for th in stage.things if isinstance(th.pose, d.Item)]


def _streams(director):
    return [o.rng.bit_generator.state for th in director.set.things for o in th.pose.other if o.rng is not None]


def _scalar(director):
    stage = director.set
    t = np.arange(2 * stage.frames + 1) / 2
    cam = np.array([stage.camera(f) for f in t]).T
    for th in stage.things:
        way = th.pose.ways[0]
        sl = slice(int(2 * max(0, way.f)), int(2 * min(stage.frames, way.f + way.d + way.bounce)) + 2)
        times = t[sl]
        walls = [(*d.box_of(w, cam[:, sl]), (times >= w.f - 1) & (times <= w.until + director.s(d.GONE_S))) for w in stage.words]
        for k in range(160):
            x, y, h = way.at(times)
            y = np.where(times > way.f + way.d, y - 16.0, y)
            x, y, z = d.seen(x, y - 0.40 * h, cam[:, sl])
            r = h * z * director.art.reach[th.art] + d.ROOM
            if not any(
                (visible & (np.hypot(x - np.clip(x, l, right), y - np.clip(y, top, bottom)) < r)).any()
                for l, top, right, bottom, visible in walls
            ):
                break
            way = th.pose.other[0](k)
        else:
            if way.ground != way.b[1]:
                th.pose.ways.clear()
                continue
        th.pose.ways[0] = way


@built
def test_whole_flight_search(monkeypatch):
    calls = []
    search = tableau.search

    def counted(*args):
        got = search(*args)
        assert got is not None
        calls.append(len(got))
        return got

    monkeypatch.setattr(tableau, "search", counted)
    for case in range(900):

        def trial(seed=case):
            return _trial(np.random.default_rng(27_000 + seed), seed)

        ref = trial()
        monkeypatch.setenv("RUSHES_NATIVE", "off")
        ref.settle()
        scalar = trial()
        _scalar(scalar)
        same(_paths(ref.set), _paths(scalar.set))
        got = trial()
        calls.clear()
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        got.settle()
        assert calls == ([case % 6] if case % 6 and case % 4 else [])
        same(_paths(got.set), _paths(ref.set))
        same(_streams(got), _streams(scalar))


@built
def test_tables_from_real_cutouts_and_font_boxes(monkeypatch, tmp_path):
    from tests import test_scenes_tableau as scenes

    for name, prompt in {"many": "Four", "takes": "from a little above", "one": ""}.items():
        scenes.picture(prompt).save(tmp_path / f"{name}.png")
    for name, size in (("tree", scenes.SMALL), ("coffee", scenes.UPRIGHT)):
        monkeypatch.setenv("RUSHES_NATIVE", "shadow")
        monkeypatch.delitem(native.differences, "tableau", raising=False)
        made, *_ = scenes.scene(tmp_path, name, size=size)
        assert made.film.set.words
        assert native.differences["tableau"] == 0
        monkeypatch.setenv("RUSHES_NATIVE", "only")
        got, *_ = scenes.scene(tmp_path, name, size=size)
        same(_paths(got.film.set), _paths(made.film.set))
        same(got.facts, made.facts)


@built
def test_tableau_modes_limits_and_tangency(monkeypatch):
    cam = np.array([[0.0], [1.0], [0.0]])
    wall = [(0.0, 0.0, tuple(np.array([x]) for x in (980, -10, 1000, 10)))]
    director = _trial(np.random.default_rng(8), 1)
    item = d.Item()
    w = d.Way(0.0, 1.0, (0.0, 0.0), (0.0, 0.0), -1.0, (10.0, 10.0), 0.0, 0.0, 0.0)
    item.ways.append(w)
    flights = [(item, 0, 1.0, director.lower(w))]
    modes(monkeypatch, "tableau", lambda: tableau.search(flights, cam, wall))
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    assert tableau.search(flights, cam, wall) == [0]
    assert tableau.search([], cam, []) == []
    assert tableau.search(flights * 4097, cam, wall) is None
    assert tableau.search(flights, cam * np.nan, wall) is None


def test_checker_never_loads_tableau(monkeypatch):
    monkeypatch.setenv("RUSHES_NATIVE", "only")
    monkeypatch.setattr(native, "_load", lambda *_: pytest.fail("checker loaded Blood"))
    assert check.problems(d.Set(10, 30.0), {}, []) == []
    assert "rushes.native.tableau" not in fingerprint_modules("rushes.scenes.tableau.direct")
