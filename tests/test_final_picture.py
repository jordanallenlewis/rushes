"""The video never ends on a half-finished animation, and the speaker card never shows with the large speaker."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from rushes.stages.camoverlay import trim_sources
from rushes.stages.qa import final_picture_family, final_picture_gate, sharpness

from .conftest import has_ffmpeg


def _card(sharp: bool) -> np.ndarray:
    rng = np.random.default_rng(0)
    g = rng.integers(0, 255, (90, 160), dtype=np.uint8)  # text-like detail
    if not sharp:  # a blurred title: neighbouring pixels agree
        for _ in range(6):
            g = ((g.astype(np.int16) + np.roll(g, 1, 0) + np.roll(g, 1, 1) + np.roll(g, -1, 1)) // 4).astype(np.uint8)
    return g


def _doc(settled: bool, f1: int = 300, full: bool = True) -> dict:
    box = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0} if full else {"x": 0.6, "y": 0.1, "w": 0.3, "h": 0.2}
    cue = {"id": "gfx-005-end-card", "kind": "end-card", "f0": 210, "f1": f1, "box": box}
    return {"cues": [cue | ({"end_settled": True} if settled else {})]}


def test_a_blurred_frozen_last_frame_fails_and_a_sharp_one_passes():
    ref = _card(True)
    assert sharpness(_card(False)) < 0.5 * sharpness(ref)
    g, info = final_picture_gate(_doc(True), 300, ref, _card(False))
    assert g == {"final_picture_settled": False} and "blurred" in info["final_picture"]["bad"][0]["why"]
    assert final_picture_gate(_doc(True), 300, ref, ref)[0] == {"final_picture_settled": True}


def test_a_graphic_that_reaches_the_end_must_be_rendered_settled():
    g, info = final_picture_gate(_doc(False, full=False), 300, None, None)
    assert g == {"final_picture_settled": False} and "exit" in info["final_picture"]["bad"][0]["why"]
    assert final_picture_gate(_doc(True, full=False), 300, None, None)[0] == {"final_picture_settled": True}
    assert final_picture_gate(_doc(False, f1=200), 300, None, None) == ({}, {})  # ends before the video does: nothing to check


def test_trim_sources_drops_head_and_tail_across_runs():
    srcs = [
        {"path": "a", "f0": 100, "frames": 30, "alpha_f0": 7},
        {"path": "a", "f0": 400, "frames": 40, "alpha_f0": 0, "dissolve": True},
        {"path": "a", "f0": 900, "frames": 20, "alpha_f0": 3},
    ]
    out = trim_sources(
        srcs, 35, 25
    )  # the first run and 5 frames of the second go from the front, the last run and 5 more from the back
    assert [(s["f0"], s["frames"], s["alpha_f0"]) for s in out] == [(405, 30, 5)]
    assert "dissolve" not in out[0]  # it now starts the card: nothing to mix with
    assert srcs[1]["dissolve"] is True and srcs[0]["frames"] == 30  # inputs are not changed
    assert sum(s["frames"] for s in trim_sources(srcs, 10, 10)) == 90 - 20
    assert trim_sources(srcs, 0, 0) == srcs


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize(("fade_s", "blur", "ok"), [(0.5, False, True), (0.0, False, True), (0.5, True, False)])
def test_the_edits_own_fade_to_black_is_not_a_blurred_card(tmp_path, fade_s, blur, ok):
    """``cut.edge_fade`` dims the whole last picture on purpose; a card that really blurs away before it still fails."""
    master = tmp_path / "m.mp4"
    vf = "gblur=sigma=12:enable='gte(t,2.2)'" if blur else "null"
    vf += f",fade=t=out:st={3 - fade_s}:d={fade_s}" if fade_s else ""
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=3,noise=alls=80:all_seed=1", "-vf", vf]
    subprocess.run([*cmd, "-pix_fmt", "yuv420p", str(master)], check=True)
    r = SimpleNamespace(
        art=lambda *_a: _doc(True, f1=90),
        master_json={"frames": 90},
        edl={"runtime": 3.0, "fade_out_s": fade_s},
        fps=30.0,
        master=master,
        gates={},
        info={},
    )
    final_picture_family(r)
    assert r.gates == {"final_picture_settled": ok}, r.info
