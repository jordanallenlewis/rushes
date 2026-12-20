"""The caption box follows the text as libass draws it; a scrim lives only while the busy picture is behind it; phrases
that carry a number stay in one cue (issue: backing box far wider than the text, phrase splitting)."""

from __future__ import annotations

import subprocess

import numpy as np
import pytest

from rushes import caption_scrim as cs
from rushes.captions_place import TEXT_SIDE, cue_box, text_measurer
from rushes.fonts import INTER_DIR
from rushes.render.compose import ass_filter
from rushes.stages.captions import Reading, build_subs, chunk_words, split_lines

from .conftest import has_ffmpeg

W, H = 1920, 1080
CAP = {
    "place": "band",
    "mode": "running",
    "style": "clean",
    "position": 0.915,
    "size": 0.05,
    "lines": 2,
    "max_chars": 32,
    "bold": True,
    "outline": 0.05,
    "shadow": 0.06,
    "box": 0.0,
    "max_cps": 17.0,
    "min_duration": 0.83,
    "max_duration": 7.0,
    "min_gap_frames": 2,
    "pause_split": 0.5,
    "max_late": 0.25,
}


def _words(text, start=0.0, step=0.3):
    return [[round(start + i * step, 3), round(start + i * step + 0.25, 3), w] for i, w in enumerate(text.split())]


# ------------------------------------------------------------------------------------------------ box = measured text
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize(
    "lines",
    [["And we have seen", "this rise of temperature,"], ["which is a really big deal"], ["MMMM WWWW"], ["illicit liliil"]],
)
@pytest.mark.parametrize("bold", [True, False])
def test_box_width_matches_the_rendered_text_within_the_margin(tmp_path, lines, bold, monkeypatch):
    """Rendered with libass on black: the bright ink spans the box minus the clearance on each side (the old per-character
    estimate was about 1.5 times too wide for ordinary text)."""
    # On fontconfig systems the render must work even with an empty system font catalogue.
    config = tmp_path / "fonts.conf"
    config.write_text("<fontconfig></fontconfig>")
    monkeypatch.setenv("FONTCONFIG_FILE", str(config))
    measure = text_measurer("Inter", bold)
    assert measure is not None
    cfg = CAP | {"place": "off", "bold": bold}
    subs = build_subs([_words(" ".join(lines))], {"captions": cfg, "brand": {}}, W, H, placed=None)
    subs.events[:] = subs.events[:1]
    subs.events[0].text = "{\\an2\\pos(960,988)}" + "\\N".join(lines)
    subs.events[0].start, subs.events[0].end = 0, 2000
    ass = tmp_path / "c.ass"
    subs.save(str(ass))
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=1920x1080:r=25:d=2", "-ss", "1.0"]
        + ["-vf", ass_filter(ass, str(INTER_DIR)), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True,
        check=True,
    ).stdout
    img = np.frombuffer(raw, np.uint8).reshape(1080, 1920)
    _ys, xs = np.nonzero(img > 128)
    assert xs.size > 500, "no text rendered"
    ink0, ink1 = int(xs.min()), int(xs.max()) + 1
    fitted = cue_box({"lines": lines}, 0.915, cfg | {"_measure": measure}, W, H)
    estimate = cue_box({"lines": lines}, 0.915, cfg, W, H)
    left, right = fitted[0] * W, (fitted[0] + fitted[2]) * W
    clear = TEXT_SIDE * round(0.05 * H)  # the box's clearance beside the ink
    assert abs((ink0 - left) - clear) <= 10, (ink0 - left, clear)  # even margin on the left ...
    assert abs((right - ink1) - clear) <= 10, (right - ink1, clear)  # ... and on the right
    assert abs((ink1 - ink0) - (fitted[2] * W - 2 * clear)) <= 12  # rendered and measured width agree
    if lines[0][0] in "Aw":  # ordinary text: the old estimate was far wider than the text
        assert estimate[2] > fitted[2] * 1.2


def test_a_measured_box_follows_the_font_and_size():
    measure = text_measurer("Inter", True)
    assert measure is not None
    narrow = cue_box({"lines": ["iiiiiiiiii"]}, 0.9, CAP | {"_measure": measure}, W, H)
    wide = cue_box({"lines": ["WWWWWWWWWW"]}, 0.9, CAP | {"_measure": measure}, W, H)
    assert wide[2] > 2 * narrow[2]  # the estimate gives both the same width
    assert cue_box({"lines": ["iiiiiiiiii"]}, 0.9, CAP, W, H)[2] == cue_box({"lines": ["WWWWWWWWWW"]}, 0.9, CAP, W, H)[2]


def test_without_a_measurer_the_estimate_stays():
    box = cue_box({"lines": ["hello"]}, 0.9, CAP, W, H)  # no measurer: the estimate, as before
    assert box[2] > 0


# ------------------------------------------------------------------------------------------------ scrim only where busy
def _busy():
    rng = np.random.default_rng(3)
    return rng.integers(0, 255, (180, 320), dtype=np.uint8)


def _calm():
    return np.full((180, 320), 90, np.uint8)


def test_scrim_window_is_the_broll_part_when_the_presenter_is_calm():
    spans = [(12.9, 22.4)]
    frame_at = lambda t: _busy() if 12.9 <= t < 22.4 else _calm()  # noqa: E731
    box = (0.2, 0.7, 0.5, 0.2)
    assert cs.scrim_window(frame_at, spans, 11.2, 14.0, box, 0.12) == (12.9, 14.0)
    assert cs.scrim_window(frame_at, spans, 21.4, 23.0, box, 0.12) == (21.4, 22.4)
    assert cs.scrim_window(frame_at, spans, 5.0, 6.0, box, 0.12) == (5.0, 6.0)  # no span near: unchanged
    assert cs.scrim_window(lambda t: _busy(), spans, 11.2, 14.0, box, 0.12) == (11.2, 14.0)  # busy presenter: whole cue


def test_scrim_event_covers_only_its_window_and_fades_with_the_broll():
    ws = _words("This sits over the map and then the speaker")
    chunks = chunk_words(ws, 32, 2)
    assert len(chunks) == 1
    rules = Reading()
    box = cue_box({"lines": ["This sits over the map", "and then the speaker"]}, 0.915, CAP, W, H)
    placed = [
        {
            "baseline": 0.915,
            "box": box,
            "style": "plain",
            "scrim": 0.55,
            "scrim_t0": 1.5,
            "scrim_t1": 2.5,
            "scrim_fade": [0.3, 0.2],
        }
    ]
    subs = build_subs(chunks, {"captions": CAP, "brand": {}}, W, H, placed, rules)
    shape = next(e for e in subs.events if "\\p1" in e.text)
    assert (shape.start, shape.end) == (1500, 2500) or abs(shape.start - 1500) <= 40 and abs(shape.end - 2500) <= 40
    assert "\\fad(300,200)" in shape.text


def test_legibility_gate_counts_the_scrim_only_inside_its_window():
    from rushes.stages.qa import caption_legibility_check

    busy = _busy()
    cue = {"t0": 0.0, "t1": 4.0, "box": [0.1, 0.5, 0.8, 0.4], "scrim": 0.55, "scrim_t0": 2.0, "scrim_t1": 4.0}
    ok, info = caption_legibility_check([cue], lambda t: busy, [(2.0, 4.0)], 0.12, 3.0)
    assert ok is False and info["illegible"][0]["at"] < 2.0  # the unscrimmed part is held to the gate on its own


# ------------------------------------------------------------------------------------------------ phrase splitting
def _rows(c):
    return [" ".join(x[2] for x in r) for r in split_lines(c, 32, 2)]


def test_a_number_phrase_and_x_of_y_stay_in_one_cue():
    ws = _words("and so we've already warmed two degrees Fahrenheit a fifth of an ice age")
    texts = [" ".join(x[2] for x in c) for c in chunk_words(ws, 32, 2)]
    assert any("a fifth of an ice age" in t for t in texts), texts
    assert any("two degrees Fahrenheit" in t for t in texts), texts


def test_rows_never_split_a_number_from_its_unit():
    ws = _words("were only about 10 degrees Fahrenheit colder")
    (chunk,) = chunk_words(ws, 32, 2)
    rows = _rows(chunk)
    assert len(rows) == 2 and rows[1].startswith("10 degrees Fahrenheit"), rows


def test_only_real_numerals_hold_a_phrase_together():
    from rushes.stages.captions import _quantity_word

    assert all(_quantity_word(w) for w in ("10", "2023,", "19th", "$5", "12%", "two", "fifth"))
    assert not any(_quantity_word(w) for w in ("w5", "route66", "cat", "of"))
