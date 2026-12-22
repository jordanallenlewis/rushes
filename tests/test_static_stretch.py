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


def _rhythm(ctx_factory, lengths, tail=0):
    pieces = []
    t = 0
    for length in lengths:
        pieces.append({"src0": 0, "src1": length, "out0": t, "out1": t + length})
        t += length
    r = qa.QARun(ctx=ctx_factory(), Q={}, master=Path("unused.mp4"), probe={})
    r._arts["work/edl.json"] = {"out_fps": FPS, "pieces": pieces, "runtime": t, "tail_pad_s": tail}
    assert qa.shot_rhythm_gate in qa.GATE_FAMILIES
    qa.shot_rhythm_gate(r)
    assert "shot_rhythm" in r.warn_only
    return r


def test_shot_rhythm_warns_on_low_spread_without_a_run(ctx_factory):
    r = _rhythm(ctx_factory, [4, 4.8, 4, 4.8, 4])
    assert not r.gates["shot_rhythm"]
    info = r.info["shot_rhythm"]
    assert info["p90_p10"] == 1.2 and info["warnings"] == ["low_spread"]


def test_shot_rhythm_finds_four_similar_pieces_among_varied_ones(ctx_factory):
    r = _rhythm(ctx_factory, [1, 4, 4.1, 3.9, 4, 7])
    assert not r.gates["shot_rhythm"]
    info = r.info["shot_rhythm"]
    assert info["warnings"] == ["equal_run"] and info["run_start_piece"] == 2


def test_shot_rhythm_allows_tail_hold_and_ignores_empty_pieces(ctx_factory):
    lengths = [2, 2, 2, 6, 1, 0]
    r = _rhythm(ctx_factory, lengths)
    assert not r.gates["shot_rhythm"] and r.info["shot_rhythm"]["warnings"] == ["short_final"]
    assert _rhythm(ctx_factory, lengths, tail=2).gates["shot_rhythm"]


def test_review_lists_every_static_range_in_master_time_and_rhythm_warnings(ctx_factory, monkeypatch):
    from rushes.review import gate_table, gates_markdown

    r = _run(ctx_factory, monkeypatch, overlays=[{"kind": "graphic", "out0": 25, "out1": 27}])
    rhythm = _rhythm(ctx_factory, [2] * 5)
    doc = {"pass": False, "gates": r.gates | rhythm.gates, "info": r.info | rhythm.info, "warned": ["shot_rhythm"]}
    table = gate_table(doc, set(), offset=0.5)
    spans = table["gates"][0]["detail"]["stretches"]
    assert [(s["t0"], s["t1"]) for s in spans] == [(0.5, 25.5), (27.5, 60.5)]
    assert r.info["static_stretch"]["stretches"][0]["t0"] == 0
    md = gates_markdown(table)
    assert "0.500–25.500 s" in md and "27.500–60.500 s" in md
    assert "master time" in md and "p90/p10" in md and "pieces 1–4" in md and "end card" in md
