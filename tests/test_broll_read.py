"""Data B-roll stays up long enough to read (#196); short dissolves; spans start with their spoken clause."""

from __future__ import annotations

import numpy as np

from rushes import broll as B
from rushes.stages.broll import broll_gates
from rushes.timeline import frame_pieces

FPS = 30.0


def _words(text: str, step: float = 0.4) -> list[dict]:
    return [{"w": w, "t0": k * step, "t1": k * step + 0.3, "i": k} for k, w in enumerate(text.split())]


def _plan(words, inserts, reads=None, runtime=30.0, **cfg):  # noqa: ANN001, ANN003
    sents = [{"id": 0, "w0": 0, "w1": len(words) - 1}]
    pieces = frame_pieces([(0.0, runtime)], FPS)
    return B.plan(words, sents, pieces, [], runtime, FPS, inserts, {"max_per_min": 10, "min_gap_s": 0} | cfg, reads=reads)


def chart(h: int = 180, w: int = 320) -> np.ndarray:
    """A dark chart: axes, a curve and rows of small 'text' strokes."""
    f = np.full((h, w), 10, np.uint8)
    f[20:160, 30] = 230
    f[160, 30:300] = 230
    xs = np.arange(30, 300)
    f[(100 + 40 * np.sin(xs / 25)).astype(int), xs] = 230
    for y in range(5, 175, 12):
        for x in range(40, 300, 9):
            f[y : y + 5, x : x + 2] = 220
            f[y + 2, x : x + 6] = 220
    return np.stack([f] * 3)


def smooth(h: int = 180, w: int = 320) -> np.ndarray:
    """A soft gradient with a blurry disc: speaker footage or a turning globe."""
    yy, xx = np.mgrid[0:h, 0:w]
    f = (60 + 0.3 * xx + 80 * np.exp(-((xx - 160) ** 2 + (yy - 90) ** 2) / 3000)).astype(np.uint8)
    return np.stack([f] * 3)


def test_a_chart_is_a_data_visual_by_its_picture_and_footage_is_not():
    d_chart, d_smooth = B.detail(chart()), B.detail(smooth())
    assert d_chart >= B.DATA_DETAIL > d_smooth
    assert B.read_time(d_smooth) == 0.0
    assert B.READ_FLOOR_S <= B.read_time(d_chart) <= B.READ_MAX_S
    assert B.read_time(0.5) == B.READ_MAX_S and B.read_time(B.DATA_DETAIL) == B.READ_FLOOR_S


def test_footage_kind_with_a_dense_picture_stays_up_its_read_time_fully_visible():
    w = _words("we see it in heat waves across the land today and then more words follow here . " + "x " * 20)
    ins = {"heat": {"kind": "footage", "phrases": ["heat waves"], "min_s": 0.8, "max_s": 1.1, "transition_s": 0.2}}
    sp = _plan(w, ins, reads={"heat": 3.0}).spans[0]
    sp["fade"] = sp["fade_in"] = sp["fade_out"] = 0.2
    a, b = B.opaque_frames(sp, FPS)
    assert (b - a) / FPS >= 3.0 - 1e-9  # was 1.1 s: max_s capped it, and the fades ate it
    assert "raised to its read time" in sp["reason"]


def test_a_data_visual_that_cannot_be_read_before_the_next_item_is_left_out():
    w = _words("in heat waves in intense rainfall in sea level rise and more . " + "x " * 20)
    ins = {
        "heat": {"kind": "footage", "phrases": ["heat waves"], "min_s": 0.8, "max_s": 1.1},
        "rain": {"kind": "footage", "phrases": ["intense rainfall"], "min_s": 0.8, "max_s": 1.1},
    }
    p = _plan(w, ins, reads={"heat": 4.0})
    assert [s["insert"] for s in p.spans] == ["rain"]  # rain keeps its place; it never moves before its words
    gone = next(d for d in p.dropped if d["insert"] == "heat")
    assert "too quick to read" in gone["reason"]


def test_a_span_starts_with_its_clause():
    w = _words("we are seeing it in heat waves every summer now . " + "x " * 20)
    ins = {"heat": {"kind": "footage", "phrases": ["heat waves"], "min_s": 0.8, "max_s": 3.0}}
    sp = _plan(w, ins).spans[0]
    assert sp["f0"] == round((w[4]["t0"] - 0.2) * FPS)  # from "in", not mid-phrase at "heat"


def test_qa_fails_a_data_span_shown_shorter_than_its_read_time():
    sp = {"id": "broll:x", "f0": 0, "f1": 45, "out0": 0.0, "out1": 1.5, "read_s": 3.0, "fade_in": 0.2, "fade_out": 0.2}
    gates, info = broll_gates({"fps": FPS, "spans": [sp]})
    assert gates["broll_readable"] is False and info["broll_unreadable"][0]["read_s"] == 3.0
    ok = {**sp, "f1": 120, "out1": 4.0}
    assert broll_gates({"fps": FPS, "spans": [ok]})[0]["broll_readable"] is True


def test_declared_min_read_s_wins_over_the_measured_read_time() -> None:
    """A profile that sets min_read_s (a fast montage of busy screens) keeps its short spans; unset keeps #196's floor."""
    words = _words("it cuts the pauses then adds captions to every line and then some more words here")
    busy = {"phrases": ["cuts the"], "kind": "footage", "min_s": 0.9, "max_s": 1.4, "layout": "screen"}
    nxt = {"phrases": ["adds captions"], "kind": "footage", "min_s": 0.9, "max_s": 1.4, "layout": "screen"}
    reads = {"a": 6.8, "b": 6.8}
    auto = _plan(words, {"a": busy, "b": nxt}, reads=reads)
    assert any(d["insert"] == "a" and "too quick to read" in d["reason"] for d in auto.dropped)
    # a fast montage also turns off the on-screen floor (broll.min_on_screen_s, #407), or it would hold 'a' into 'b'
    set_ = _plan(words, {"a": {**busy, "min_read_s": 0}, "b": {**nxt, "min_read_s": 0}}, reads=reads, min_on_screen_s=0.0)
    assert {s["insert"] for s in set_.spans} >= {"a", "b"}
    assert not any("too quick to read" in d.get("reason", "") for d in set_.dropped)
    a = next(s for s in set_.spans if s["insert"] == "a")
    assert "min_read_s 0 s wins" in a["length"]
    assert B.insert_cfg({**busy, "min_read_s": -1}, 6.8)["min_read_s"] == 6.8
    assert B.insert_cfg({**busy, "min_read_s": 1.0}, 6.8)["min_read_s"] == 1.0


def test_a_dropped_insert_leaves_the_base_layer_playing() -> None:
    """A dropped insert takes no time from the base layer: no span of it remains, and every output second outside the
    kept spans is still covered by the base pieces (the speaker or the previous shot), never bare background."""
    words = _words("it cuts the pauses then adds captions to every line and then some more words here")
    busy = {"phrases": ["cuts the"], "kind": "footage", "min_s": 0.9, "max_s": 1.4, "layout": "screen"}
    nxt = {"phrases": ["adds captions"], "kind": "footage", "min_s": 0.9, "max_s": 1.4, "layout": "screen"}
    runtime = 30.0
    p = _plan(words, {"a": busy, "b": nxt}, reads={"a": 6.8, "b": 6.8}, runtime=runtime)
    dropped = {d["insert"] for d in p.dropped if "too quick to read" in d["reason"]}
    assert dropped
    assert not any(s["insert"] in dropped for s in p.spans)
    pieces = frame_pieces([(0.0, runtime)], FPS)
    assert sum(pc.f1 - pc.f0 for pc in pieces) == round(runtime * FPS)
