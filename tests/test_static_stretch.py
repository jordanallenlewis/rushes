"""static_stretch (#409): with qa.max_static_s set, no stretch of the output longer than that goes by without a
picture event (a B-roll shot, a card or graphic, a layout change starting or ending, a camera move that is not the
slow flow, a cut cover)."""

from __future__ import annotations

from pathlib import Path

import pytest

from rushes import overlays as overlays_mod
from rushes.failed_checks import failed_checks
from rushes.stages import qa

FPS = 30.0


def _run(ctx_factory, monkeypatch, *, runtime=60.0, overlays=(), moves=(), limit=20.0):
    ctx = ctx_factory()
    monkeypatch.setattr(overlays_mod, "load", lambda _ctx, owners=None: [dict(o) for o in overlays])
    Q = {"max_static_s": limit} if limit is not None else {}
    r = qa.QARun(ctx=ctx, Q=Q, master=Path("unused.mp4"), probe={})
    pieces = [{"rush": "main", "src0": 0.0, "src1": runtime, "out0": 0.0, "out1": runtime}]
    r._arts["work/edl.json"] = {"fps": FPS, "out_fps": FPS, "runtime": runtime, "pieces": pieces}
    r._arts["work/moves.json"] = {"moves": list(moves)}
    qa.static_stretch_gate(r)
    return r


def test_one_long_stretch_fails(ctx_factory, monkeypatch):
    broll = [{"id": "b1", "kind": "broll", "out0": 5.0, "out1": 9.0}]
    r = _run(ctx_factory, monkeypatch, overlays=broll)
    assert r.gates["static_stretch"] is False
    info = r.info["static_stretch"]
    assert info["longest_s"] == pytest.approx(51.0) and info["stretches"] == [{"t0": 9.0, "t1": 60.0, "s": 51.0}]


def test_an_event_every_12_s_passes(ctx_factory, monkeypatch):
    cards = [{"id": f"c{k}", "kind": "graphic", "out0": 12.0 * k, "out1": 12.0 * k + 3} for k in range(1, 5)]
    punch = [{"kind": "punch-in", "f0": int(57 * FPS), "f1": int(59 * FPS)}]
    r = _run(ctx_factory, monkeypatch, overlays=cards, moves=punch)
    assert r.gates["static_stretch"] is True and r.info["static_stretch"]["stretches"] == []
    assert r.info["static_stretch"]["longest_s"] <= 12.0


def test_slow_flow_moves_are_no_change(ctx_factory, monkeypatch):
    flow = [{"kind": "drift", "flow": True, "f0": int(k * 10 * FPS), "f1": int((k * 10 + 8) * FPS)} for k in range(6)]
    r = _run(ctx_factory, monkeypatch, moves=flow)
    assert r.gates["static_stretch"] is False and r.info["static_stretch"]["longest_s"] == pytest.approx(60.0)


def test_off_by_default(ctx_factory, monkeypatch):
    r = _run(ctx_factory, monkeypatch, limit=None)
    assert "static_stretch" not in r.gates
    r = _run(ctx_factory, monkeypatch, limit=0.0)
    assert "static_stretch" not in r.gates


def test_the_failed_check_names_the_stretch_and_the_keys(ctx_factory, monkeypatch):
    r = _run(ctx_factory, monkeypatch, overlays=[{"id": "b1", "kind": "broll", "out0": 5.0, "out1": 9.0}])
    (check,) = failed_checks(["static_stretch"], r.info, {"max_static_s": 20.0}, offset=0.5, fps=FPS, duration=60.5)
    assert check["time"] == pytest.approx(9.5)  # master time: the edit time plus the lead-in
    assert (check["value"], check["limit"]) == (51.0, 20.0)
    assert all(k in check["fix"] for k in ("broll.max_per_min", "moves.max_per_min", "graphics.callouts"))
