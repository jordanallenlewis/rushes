"""A Short's captions stay inside the upright picture's safe width as drawn, one line at a time, whatever the profile
asked for on the wide video."""

from __future__ import annotations

import re
import subprocess

import numpy as np
import pytest

from rushes.artifacts import write_artifact
from rushes.captions_place import font_file
from rushes.fonts import INTER_DIR
from rushes.render.compose import ass_filter
from rushes.shorts_layout import safe_box
from rushes.stages.captions import caption_cfg
from rushes.stages.shorts import short_caption_subs, vertical_captions, vertical_platforms

from .conftest import has_ffmpeg
from .test_publish import short_cut

W, H = 540, 960
PLAIN = "We actually took the near infrared camera and we took images in different parts of the sky."
LONG_WORD = "This is antidisestablishmentarianistically-overcomplicated for WWWWWWWWWWWWWWWWWWWWWWWWWWWW people."


def _ctx(ctx_factory, tmp_path, text, **values):
    """A run whose own profile sets captions for a wide video: two rows of 44 letters."""
    keys = {
        "captions.mode": "running",
        "captions.lines": 2,
        "captions.max_chars": 44,
        "captions.outline": 0.03,
        "captions.shadow": 0.04,
        "captions.bold": True,
        "captions.max_cps": 17.0,
        "captions.min_duration": 0.83,
        "captions.max_duration": 7.0,
        "captions.min_gap_frames": 2,
        "captions.pause_split": 0.5,
        "captions.max_late": 0.25,
        **values,
    }
    ctx = ctx_factory(**keys)
    ctx.profile.source.update({k: str(tmp_path / "t.toml") for k in keys})
    short_cut(ctx.work, [], duration=10)
    words = [{"t0": round(0.2 + i * 0.32, 3), "t1": round(0.2 + i * 0.32 + 0.28, 3), "w": w} for i, w in enumerate(text.split())]
    write_artifact(ctx.w("words.json"), "words", words)
    return ctx


def _drawn_columns(tmp_path, subs, at_ms):
    """First and last column any part of the captions changes (letters, outline, shadow, box) on a grey picture."""
    ass = tmp_path / "short.ass"
    subs.save(str(ass))
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=gray:s={W}x{H}:r=25:d=60", "-ss", f"{at_ms / 1000:.3f}"]
        + ["-vf", ass_filter(ass, str(INTER_DIR)), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        check=True,
    ).stdout
    img = np.frombuffer(raw, np.uint8).reshape(H, W).astype(int)
    cols = np.flatnonzero((abs(img - img[0, 0]) > 12).any(0))
    return (int(cols[0]), int(cols[-1])) if cols.size else None


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("reframed", [True, False])
@pytest.mark.parametrize(
    ("text", "values"),
    [
        (PLAIN, {}),
        (PLAIN, {"captions.size": 0.042, "brand_values.font": "DejaVu Serif"}),
        (PLAIN, {"captions.size": 0.11}),
        (PLAIN, {"captions.size": 0.07, "captions.box": 0.6, "captions.highlight": "none"}),
        (PLAIN, {"captions.animate": "bounce", "captions.size": 0.08}),
        (LONG_WORD, {}),
        (LONG_WORD, {"captions.size": 0.11, "captions.show": "word"}),
    ],
)
def test_drawn_captions_stay_in_the_safe_width(ctx_factory, tmp_path, text, values, reframed):
    family = values.get("brand_values.font")
    if family and font_file(family, True, "") is None:
        pytest.skip(f"{family} is not installed")
    ctx = _ctx(ctx_factory, tmp_path, text, **values)
    cfg = caption_cfg(ctx, W, H, vertical_captions(ctx))
    x0, _, x1, _ = safe_box(W, H, vertical_platforms(ctx))
    cx = (x0 + x1) // 2 if reframed else None
    runtime = 0.2 + len(text.split()) * 0.32 + 0.5
    subs = short_caption_subs(ctx, 0.0, runtime, cfg, W, H, [], runtime, cx=cx)
    assert len(subs) and not any("\\N" in e.text for e in subs)  # one line at a time
    seen = 0
    for start, end in sorted({(e.start, e.end) for e in subs if e.end - e.start >= 80}):
        for t in {(start + end) // 2, min(end - 40, start + 115)}:  # settled, and at the top of a bounce
            cols = _drawn_columns(tmp_path, subs, t)
            if cols is None:
                continue
            seen += 1
            assert x0 <= cols[0] and cols[1] < x1, (t, cols, (x0, x1))
    assert seen
    if text == PLAIN and "captions.show" not in values:  # long lines became more captions; no word was lost
        plain = [re.sub(r"\{[^}]*\}", "", e.text) for e in subs]
        lines = [t for i, t in enumerate(plain) if i == 0 or t != plain[i - 1]]
        assert " ".join(lines).split() == text.split()


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_drawn_emphasis_card_stays_in_the_safe_width(ctx_factory, tmp_path):
    ctx = _ctx(ctx_factory, tmp_path, PLAIN, **{"captions.mode": "emphasis"})
    words = [[1.0, 1.3, "international"], [1.4, 1.8, "collaboration"], [1.9, 2.4, "breakthroughs"]]
    cue = {"t0": 1.0, "t1": 3.0, "text": "x", "words": words, "accent_i": 1, "w0": 0, "w1": 2}
    write_artifact(ctx.w("captions.json"), "captions", {"mode": "emphasis", "chunks": 1, "lint": [], "cues": [cue]})
    cfg = caption_cfg(ctx, W, H, vertical_captions(ctx))
    x0, _, x1, _ = safe_box(W, H, vertical_platforms(ctx))
    subs = short_caption_subs(ctx, 0.0, 5.0, cfg, W, H, [], 5.0, cx=(x0 + x1) // 2)
    cols = _drawn_columns(tmp_path, subs, 2000)
    assert cols and x0 <= cols[0] and cols[1] < x1


@pytest.mark.parametrize(("start", "end", "shown"), [(0, 0.15, True), (0.15, 0.4, False)])
def test_visibility_uses_displayed_cue_midpoint(ctx_factory, tmp_path, start, end, shown):
    ctx = _ctx(ctx_factory, tmp_path, "Hi", **{"captions.min_duration": 0.5, "captions.subtitles": "on"})
    ctx.profile.values["captions.subtitle_parts"] = [{"from": start, "to": end, "show": False}]
    write_artifact(ctx.w("words.json"), "words", [{"t0": 0, "t1": 0.2, "w": "Hi"}])
    cfg = caption_cfg(ctx, W, H, vertical_captions(ctx))
    events = list(short_caption_subs(ctx, 0, 2, cfg, W, H, [], 2))
    assert bool(events) == shown
    if shown:
        from rushes.stages.captions import frame_ms

        assert events[-1].end == frame_ms(15, 30)
