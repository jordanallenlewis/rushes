"""An approved storyboard of a highlights edit whose cuts go on the beat of the music (#849, #223): the approved moments and
their order stay, only edges move, by no more than the check of the storyboard allows."""

import numpy as np
import pytest

from rushes import on_beat
from rushes.artifacts import read_artifact
from rushes.stages.cut import build_edl
from rushes.storyboard import bind, check, pins

from .conftest import has_ffmpeg
from .test_beats import clicks, steady
from .test_highlights import JOINS, _ride_ctx
from .test_on_beat import _library
from .test_storyboard_bind import approved, part

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
MOMENTS = [(95.0, 98.4), (12.0, 14.3), (60.2, 63.0), (120.0, 121.9), (30.0, 34.1)]


def _music(ctx):
    return read_artifact(ctx.w("music.json"), "music")


def cut(tmp_path, moments=MOMENTS, bpm=126, words=(), **values):
    over = _library(tmp_path, clicks(steady(bpm, 90), 90), bpm=bpm)
    ctx = _ride_ctx(tmp_path, **over, **{"render.fps": 30.0, "graphics.end_screen": False, "sound.ambience": "none"}, **values)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    doc = approved([part(i, a, b, file="") for i, (a, b) in enumerate(moments, 1)], [])
    for p in doc["parts"]:
        clip = next(c for c in reversed(ing["clips"]) if p["t0"] >= c["t0"])
        p |= {"file": clip["file"], "t0": p["t0"] - clip["t0"], "t1": p["t1"] - clip["t0"], "seen": {"kind": "picture"}}
    rows = bind.fit(doc, list(words), ing)
    pins.write(ctx.work, bind.pins_of(doc, rows))
    edl = build_edl(ctx)
    said = {"cut": read_artifact(ctx.work / "followed/cut.json", "followed")["rows"]}
    result = check.match(
        doc, {"edl": edl, "words": list(words), "ingest": ing}, said, None, {}, skipped={"audio", "graphics", "broll"}
    )
    return ctx, edl, result


@pytest.mark.parametrize("bpm", [96, 126, 170])
def test_the_approved_moments_stay_and_their_edges_go_to_the_beat(tmp_path, bpm):
    ctx, edl, result = cut(tmp_path, bpm=bpm)
    pieces = edl["pieces"]
    assert len(pieces) == len(MOMENTS), "nothing is chosen anew, left out or put in another order"
    for p, (a, b) in zip(pieces, MOMENTS):
        assert abs(p["src0"] - a) <= 0.25 and abs(p["src1"] - b) <= 0.25 and abs((p["src1"] - p["src0"]) - (b - a)) <= 0.25
    doc = _music(ctx)
    ends, true = [p["f1"] for p in pieces], steady(bpm, 90)
    on = [f for f in ends if f not in doc.get("as_approved", [])]
    assert (
        doc["on_beat"] and [c["frame"] for c in doc["cuts"]] == on and len(on) >= (2 if bpm == 96 else 4)
    )  # a beat of 0.63 s is often out of reach
    for f in on:
        assert np.abs(true - doc["start_s"] - f / 30).min() <= 0.5 / 30 + 0.006
    assert result["as_approved"] == 5 and not [d for d in result["differences"] if d["part"]], result["text"]


def test_a_slow_track_leaves_cuts_where_they_were_approved_and_says_so(tmp_path):
    ctx, edl, result = cut(tmp_path, moments=[(10.0, 11.0), (30.0, 31.5), (60.0, 61.0)], bpm=62)
    doc = _music(ctx)
    ends = [p["f1"] for p in edl["pieces"]]
    assert set(doc.get("as_approved", [])) | {c["frame"] for c in doc["cuts"]} == set(ends) and doc["as_approved"]
    assert any("stay where you approved them" in w for w in edl["warnings"]) and result["as_approved"] == 3


def test_a_stretch_never_grows_over_a_join_damage_or_the_next_part():
    times = np.arange(0, 20, 0.5)
    down = np.arange(40) % 4 == 0
    limits = {"fps": 30.0, "reach_s": 0.25}
    spans = [(8.1, 10.0), (10.0, 11.9), (15.0, 16.9)]
    got = on_beat.nudge(spans, [0, 1, 2], times, down, blocked=[(16.9, 18.0), (14.0, 15.0)], ends=[0.0, 8.1, 40.0], **limits)
    assert got.spans[0][0] >= 8.1 - 1e-6 and got.spans[0][1] <= 10.0 + 1e-6
    assert got.spans[1][0] >= 10.0 - 1e-6 and got.spans[2][0] >= 15.0 - 1e-6 and got.spans[2][1] <= 16.9 + 1e-6
    fixed = on_beat.nudge([(0.0, 1.9), (5.0, 7.0)], [None, 1], times, down, **limits)
    assert fixed.spans[0] == (0.0, 1.9) and fixed.kept == [57] and fixed.frames[-1] == 120


def test_two_stretches_of_one_part_share_what_may_change():
    times = np.arange(0, 20, 60 / 126)
    got = on_beat.nudge([(1.0, 3.2), (5.0, 7.2), (9.0, 11.2)], [0, 0, 0], times, np.arange(len(times)) % 4 == 0, fps=30.0, reach_s=0.25)  # fmt: skip
    assert sum(abs((b - a) - 2.2) for a, b in got.spans) <= 0.25 + 1e-6


def test_without_the_setting_the_approved_cut_is_untouched(tmp_path):
    ctx, edl, _ = cut(tmp_path, **{"cut.on_beat": "off"})
    assert [(round(p["src0"], 2), round(p["src1"], 2)) for p in edl["pieces"]] == [(round(a, 2), round(b, 2)) for a, b in MOMENTS]
    assert not ctx.w("music.json").exists() and JOINS
