"""#194: captions over B-roll text (a year counter, chart axes) are lifted clear of it."""

import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from rushes.broll_room import Clips, on_features, on_head
from rushes.broll_text import (
    HEADLINE_H,
    MAX_LIFT,
    TEXT_MARGIN,
    TOP_THIRD,
    frame_reader,
    lift_for_text,
    lowest_unread,
    sample_offsets,
    span_text,
    text_in_frame,
    text_overlap,
)
from rushes.caption_scrim import CLIP_FPS
from rushes.captions_place import cue_box, intersection, place_cues
from rushes.fonts import BOLD
from rushes.screen import tesseract_available
from rushes.stages.qa import caption_band_gate, caption_broll_text_gate

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
needs_ocr = pytest.mark.skipif(not (tesseract_available() and shutil.which("ffmpeg")), reason="needs tesseract and ffmpeg")
CFG = {"size": 0.05, "position": 0.915, "outline": 0.05, "shadow": 0.06, "bold": True, "box": 0.0, "lines": 2}
W, H = 1920, 1080


def placed(t0, t1, lines=("in intense rainfall",)):
    c = {"t0": t0, "t1": t1, "lines": list(lines)}
    return c | {"baseline": CFG["position"], "cx": 0.5, "box": cue_box(c, CFG["position"], CFG, W, H)}


def ocr_of(tokens):
    """A fake OCR returning pixel boxes in the crop it is given (the lower part of the frame)."""

    def ocr(img):
        w, h = img.size
        full = H * w / W  # the frame's height in this picture's pixels
        return [
            {"text": t, "box": [x * w, y * full - (full - h), bw * w, bh * full], "confidence": c}
            for t, (x, y, bw, bh), c in tokens
        ], "fake"

    return ocr


AXIS = [("+2", (0.45, 0.89, 0.02, 0.015), 80), ("+4", (0.52, 0.89, 0.02, 0.015), 80), ("+6", (0.6, 0.89, 0.02, 0.015), 80)]


def test_text_in_frame_keeps_type_and_drops_texture():
    img = Image.new("L", (W, H))
    tokens = [
        *AXIS,
        ("1995", (0.61, 0.903, 0.05, 0.03), 90),  # alone on its row, read clearly: kept
        ("GY", (0.4, 0.81, 0.02, 0.02), 50),  # alone, middling confidence: a texture
        ("tf", (0.44, 0.78, 0.08, 0.12), 90),  # too tall for type
        ("=", (0.35, 0.83, 0.02, 0.01), 94),  # speckle
        ("OE", (0.5, 0.82, 0.04, 0.02), 30),  # low confidence
    ]
    got = text_in_frame(img, ocr_of(tokens))
    assert len(got) == 4 and all(abs(b[1] - y) < 2e-3 for b, y in zip(got, (0.89, 0.89, 0.89, 0.903)))


def test_a_headline_is_type_for_the_captions_and_a_tall_shape_is_not():
    """A headline over 6 % of the height counted as free space, and a caption was printed across it."""
    img = Image.new("L", (W, H))
    tokens = [
        ("HEAT", (0.4, 0.8, 0.2, 0.1), 90),
        ("42%", (0.1, 0.6, 0.1, 0.13), 90),
        ("tf", (0.44, 0.45, 0.08, 0.12), 95),  # a pole alone on its row
        ("RISES", (0.7, 0.62, 0.2, 0.1), 70),  # not read clearly
        ("OCEAN", (0.7, 0.2, 0.2, 0.4), 95),  # taller than any headline
    ]
    got = text_in_frame(img, ocr_of(tokens), 0.0, HEADLINE_H)
    assert {round(b[1], 2) for b in got} == {0.8, 0.6}
    assert text_in_frame(img, ocr_of(tokens), 0.0) == []  # the cards of other steps keep their measure
    half = [("HEAT", (0.4, 0.55, 0.2, 0.1), 90), ("ABOVE", (0.4, 0.49, 0.2, 0.08), 90)]
    assert {round(b[1], 2) for b in text_in_frame(img, ocr_of(half), 0.6, HEADLINE_H)} == {0.55}  # also when the limit cuts it


def test_small_type_that_reads_as_one_tall_box_in_the_small_copy_keeps_its_height():
    line, tall = (0.3, 0.82, 0.3, 0.035), ocr_of([("Source", (0.3, 0.78, 0.2, 0.117), 95)])
    img = Image.new("L", (W, H))
    got = text_in_frame(img, ocr_of([("Source", line, 95)]), 0.6, HEADLINE_H, tall)
    assert [b[3] for b in got] == [0.035]
    assert len(text_in_frame(img, ocr_of([]), 0.6, HEADLINE_H, tall)) == 1


@needs_ocr
@pytest.mark.parametrize("line", [(0.85, 3), (0.86, 8)], ids=["divider", "progress bar"])
def test_a_thin_line_is_no_obstacle(tmp_path, line):
    img = Image.new("RGB", (W, H), (18, 18, 22))
    ImageDraw.Draw(img).line([(0.1 * W, line[0] * H), (0.9 * W, line[0] * H)], fill=(230, 230, 230), width=line[1])
    c = put_over(drawn_clip(tmp_path / "clip.mp4", (0.9,), on=img, title=("OCEAN HEAT RISES", 110, 0.11)))
    assert c["slot"] == "lifted" and c["text_overlap"] == 0


def test_thin_letters_are_something_drawn_and_thin_lines_are_not():
    from rushes.broll_room import drawn_on_plain
    from rushes.caption_scrim import busy_share

    def drawn(img):
        reg = np.asarray(img.resize((320, 180), Image.Resampling.BOX))[140:152, 80:240]
        return drawn_on_plain(reg, busy_share(reg.astype(float).mean(axis=2)))

    lines, letters = Image.new("RGB", (W, H), (18, 18, 22)), Image.new("RGB", (W, H), (18, 18, 22))
    ImageDraw.Draw(lines).line([(0, 0.82 * H), (W, 0.82 * H)], fill=(230, 230, 230), width=8)
    for x in range(100, W, 160):
        ImageDraw.Draw(lines).line([(x, 0), (x, H)], fill=(230, 230, 230), width=4)
    for k in range(9):  # the outlines of thin letters, 6 px wide
        x = 500 + 100 * k
        ImageDraw.Draw(letters).ellipse([x, 0.78 * H, x + 70, 0.84 * H], outline=(240, 240, 240), width=6)
    assert drawn(letters) and not drawn(lines) and not drawn(Image.new("RGB", (W, H), (18, 18, 22)))


def test_a_large_figure_alone_is_a_headline_and_a_pole_or_a_ring_is_not():
    read = lambda word: text_in_frame(Image.new("L", (W, H)), ocr_of([(word, (0.4, 0.5, 0.1, 0.15), 95)]), 0.0, HEADLINE_H)  # noqa: E731
    assert all(map(read, ("7", "2.4", "+3", "42%", "No.1", "HEAT"))) and not any(map(read, ("1", "0", "tf", "NO")))


def test_span_text_reads_each_clip(tmp_path):
    clip = tmp_path / "span.mkv"
    clip.write_bytes(b"x")
    seen = []

    def read(path, seconds):
        seen.append((path, seconds))
        return [Image.new("L", (W, H))]

    spans = [{"out0": 1.0, "out1": 4.0, "clip": str(clip)}, {"out0": 5.0, "out1": 6.0}]
    text = span_text(spans, read, ocr_of(AXIS))
    assert list(text) == [0] and len(text[0]) == 3 and seen[0][1] == sample_offsets(3.0)
    assert sample_offsets(0) == [] and len(sample_offsets(60.0)) == 6


def test_cues_over_text_lift_together_clear_of_it():
    spans = [{"out0": 10.0, "out1": 14.0}]
    cues = [placed(9.5, 11.0), placed(11.1, 13.0, ("a longer second cue", "on two rows")), placed(20.0, 21.0)]
    assert text_overlap(cues[0]["box"], [b for _, b, _ in AXIS]) > 0
    n = lift_for_text(cues, spans, {0: [b for _, b, _ in AXIS]}, lambda a, b: [], CFG, W, H)
    assert n == 2 and cues[0]["baseline"] == cues[1]["baseline"] < CFG["position"]  # one baseline per span
    assert all(c["box"][1] + c["box"][3] <= 0.89 for c in cues[:2]) and cues[0]["text_overlap"] == 0.0
    assert cues[2]["baseline"] == CFG["position"] and "text_overlap" not in cues[2]  # not over the B-roll


def test_a_lift_clears_the_chart_text_above_the_axis_too():
    """#694: lifting a cue just over the axis labels must not land it on the legend or data labels above them."""
    spans = [{"out0": 10.0, "out1": 14.0}]
    axis = [b for _, b, _ in AXIS]
    probe = [placed(10.0, 11.0)]
    lift_for_text(probe, spans, {0: axis}, lambda a, b: [], CFG, W, H)
    top = probe[0]["box"][1]  # where the cue lands clear of the axis alone
    legend = (0.47, top + 0.004, 0.1, 0.015)  # a legend row right there, in the cue's columns
    cues = [placed(10.0, 11.0)]
    lift_for_text(cues, spans, {0: [*axis, legend]}, lambda a, b: [], CFG, W, H)
    c = cues[0]
    assert c["text_overlap"] == 0.0 and "warning" not in c, c
    assert c["box"][1] + c["box"][3] <= legend[1] and c["baseline"] < probe[0]["baseline"]  # above the legend too


def test_text_beside_the_captions_moves_nothing():
    cues = [placed(10.0, 11.0)]
    side = [(0.02, 0.86, 0.15, 0.03)]  # a date in the corner
    assert lift_for_text(cues, [{"out0": 10.0, "out1": 12.0}], {0: side}, lambda a, b: [], CFG, W, H) == 0
    assert cues[0]["baseline"] == CFG["position"]


def test_no_lift_into_an_overlay_or_past_the_limit():
    spans = [{"out0": 10.0, "out1": 12.0}]
    cues = [placed(10.0, 11.0)]
    lift_for_text(cues, spans, {0: [b for _, b, _ in AXIS]}, lambda a, b: [(0.0, 0.7, 1.0, 0.2)], CFG, W, H)
    assert cues[0]["baseline"] == CFG["position"] and "no clear baseline" in cues[0]["warning"]
    cues = [placed(10.0, 11.0)]
    high = [(0.4, CFG["position"] - MAX_LIFT - 0.05, 0.2, 0.3)]  # text up most of the frame
    lift_for_text(cues, spans, {0: high}, lambda a, b: [], CFG, W, H)
    assert cues[0]["baseline"] == CFG["position"] and cues[0]["text_overlap"] > 0


# ------------------------------------------------------------------------------------------------ #433: the first clear slot
SPAN = [{"out0": 10.0, "out1": 14.0}]
LOW = [b for _, b, _ in AXIS]  # a line near the bottom
MIDDLE = [(0.35, y / 100, 0.3, 0.03) for y in range(62, 88, 4)]  # a short's own burned-in captions in the middle


def choose(cues, text, whole=(), overlays=(), **kw):
    n = lift_for_text(cues, SPAN, {0: text}, lambda a, b: list(overlays), CFG, W, H, lambda k: [*text, *whole], **kw)
    return n, [c.get("slot") for c in cues]


def test_text_at_the_bottom_and_in_the_middle_sends_the_captions_to_the_top():
    """The lifted captions landed on the other text of the insert, and the run could not go on."""
    cues = [placed(10.0, 11.0), placed(11.1, 13.0, ("a longer second cue", "on two rows"))]
    assert choose(cues, [*LOW, *MIDDLE]) == (2, ["top", "top"])
    for c in cues:
        assert c["text_overlap"] == 0.0 and "warning" not in c and "no clear room" in c["slot_why"]
        assert 0.05 - 1e-6 <= c["box"][1] and c["box"][1] + c["box"][3] <= TOP_THIRD
        assert not any(text_overlap(c["box"], [t]) for t in [*LOW, *MIDDLE])
    r = _QA()
    caption_broll_text_gate(r, {"placement": {"text_probe": "tesseract", "cues": cues}})
    assert r.gates["caption_broll_text"] is True


def test_the_captions_stay_at_the_bottom_when_no_slot_is_clear():
    title = (0.4, 0.1, 0.2, 0.05)
    for blocked in ({"whole": [title]}, {"overlays": [(0.3, 0.0, 0.4, 0.2)]}, {"top_margin": 0.3}):
        cues = [placed(10.0, 11.0)]
        assert choose(cues, [*LOW, *MIDDLE], **blocked) == (0, ["bottom"]), blocked
        assert cues[0]["baseline"] == CFG["position"] and "no other place is clear" in cues[0]["slot_why"]
        assert "no clear baseline" in cues[0]["warning"]


@pytest.mark.parametrize(
    ("text", "large", "slot"),
    [
        ([*LOW, *MIDDLE], (0.07, 0.09, 0.86, 0.46), "bottom"),  # over the top slot
        (LOW, (0.2, 0.5, 0.6, 0.33), "top"),  # over the place just above the text
        (LOW, (0.07, 0.09, 0.86, 0.74), "bottom"),  # over both
        ([*LOW, *MIDDLE], (0.07, 0.18, 0.86, 0.2), "bottom"),  # its letters reach a little out of the box, up to the top slot
        ([*LOW, *MIDDLE], (0.07, 0.4, 0.86, 0.2), "top"),  # over neither
    ],
)
def test_no_caption_is_raised_onto_the_large_spoken_words(text, large, slot):
    """Large type is part of the picture, not a floating card: ``large`` on a cue says where it stands meanwhile."""
    during, after = placed(10.0, 11.0) | {"large": [large]}, placed(11.1, 12.0)
    choose([during], text)
    assert during["slot"] == slot and intersection(during["box"], large) == 0
    choose([after], text)
    assert after["slot"] != "bottom"


@pytest.mark.parametrize("blocked", [0, 1])
@pytest.mark.parametrize("width", [0.5 + i / 20 for i in range(10)])
def test_a_blocked_cue_does_not_block_its_neighbour(blocked, width):
    cues = [placed(10, 11), placed(11.1, 12)]
    cues[blocked]["large"] = [((1 - width) / 2, 0.09, width, 0.46)]
    assert choose(cues, LOW + MIDDLE)[0] == 1
    stuck, clear = cues[blocked], cues[1 - blocked]
    assert stuck["slot"] == "bottom" and "large spoken words" in stuck["warning"]
    assert clear["slot"] == "top" and not clear["text_overlap"] and "warning" not in clear


def test_the_first_clear_slot_wins_and_the_rest_of_the_frame_is_not_read():
    def never(k):
        raise AssertionError("the whole clip was read although a lower slot is clear")

    for text, slot in ((LOW, "lifted"), ([(0.02, 0.86, 0.15, 0.03)], "bottom"), ([], "bottom")):
        cues = [placed(10.0, 11.0)]
        lift_for_text(cues, SPAN, {0: text}, lambda a, b: [], CFG, W, H, never)
        assert cues[0]["slot"] == slot and cues[0]["slot_why"]


def test_a_cue_that_runs_on_over_the_speaker_does_not_go_to_the_top():
    cues = [placed(10.0, 12.0), placed(13.5, 15.0)]
    assert choose(cues, [*LOW, *MIDDLE])[1] == ["top", "bottom"]
    assert "warning" in cues[1]
    a_frame_early = [placed(9.96, 12.0)]
    assert choose(a_frame_early, [*LOW, *MIDDLE])[1] == ["bottom"]


def test_a_caption_over_two_clips_takes_a_place_clear_in_both():
    two = [{"out0": 10.0, "out1": 11.4}, {"out0": 11.4, "out1": 14.0}]
    title = [(0.4, 0.1, 0.2, 0.05)]

    def put(first, second, titles=(), spans=two):
        c = placed(10.4, 12.6)
        lift_for_text([c], spans, {0: first, 1: second}, lambda a, b: [], CFG, W, H, lambda k: titles if k else first)
        return c

    low, high = [(0.35, 0.88, 0.3, 0.03)], [(0.35, 0.84, 0.3, 0.03)]
    c = put(low, high)
    assert c["slot"] == "lifted" and c["text_overlap"] == 0 and c["box"][1] + c["box"][3] <= 0.84
    c = put([*LOW, *MIDDLE], low)  # only the top is clear in both
    assert c["slot"] == "top" and c["text_overlap"] == 0 and "warning" not in c
    c = put([*LOW, *MIDDLE], low, title)  # and not even that
    assert c["slot"] == "bottom" and "warning" in c
    apart = [{"out0": 10.0, "out1": 11.0}, {"out0": 12.0, "out1": 14.0}]  # the speaker shows between them
    assert put([*LOW, *MIDDLE], low, spans=apart)["slot"] == "bottom"


def test_only_a_caption_with_text_under_it_warns():
    wide = [(0.25, 0.88, 0.06, 0.03), *[(0.25, y / 100, 0.06, 0.03) for y in range(62, 88, 4)], (0.4, 0.1, 0.2, 0.05)]
    long, short = placed(10.0, 11.0, ("a much longer caption than the other one",)), placed(11.1, 12.0, ("so",))
    assert choose([long, short], wide)[1] == ["bottom", "bottom"]
    assert "warning" in long and long["text_overlap"] > 0
    assert "warning" not in short and short["text_overlap"] == 0


def test_a_caption_line_near_the_top_is_never_raised_out_of_the_picture():
    cfg = CFG | {"position": 0.12, "size": 0.078}
    c = {"t0": 10.0, "t1": 11.0, "lines": ["in intense rainfall"]}
    c |= {"baseline": 0.12, "cx": 0.5, "box": cue_box(c, 0.12, cfg, W, H)}
    lift_for_text([c], SPAN, {0: [(0.35, 0.09, 0.3, 0.03)]}, lambda a, b: [], cfg, W, H, lambda k: [])
    assert c["baseline"] == 0.12 and c["slot"] == "bottom" and "warning" in c


def test_the_band_check_accepts_the_top_slot_and_nothing_else_up_there():
    from rushes.caption_band import band_for

    band = band_for(CFG | {"max_chars": 32}, W, H).as_dict()
    cues = [placed(10.0, 11.0)]
    choose(cues, [*LOW, *MIDDLE])
    top = {k: cues[0][k] for k in ("t0", "t1", "baseline", "box", "lifted", "slot")}
    assert caption_band_gate({"band": band, "cues": [top]}, [], H)[0] is True
    assert caption_band_gate({"band": band, "cues": [top | {"slot": "lifted"}]}, [], H)[0] is False
    assert caption_band_gate({"band": band, "cues": [top | {"box": [0.3, 0.4, 0.4, 0.1]}]}, [], H)[0] is False
    card = {"id": "c", "layer": "card", "out0": 10.0, "out1": 11.0, "box": {"x": 0.3, "y": 0.05, "w": 0.4, "h": 0.2}}
    assert caption_band_gate({"band": band, "cues": [top]}, [card], H)[0] is False  # a card over the moved caption


def test_every_cue_records_its_slot_and_the_reason():
    from rushes.stages.captions import _slot

    calm = placed(1.0, 2.0)
    assert _slot(calm, CFG, []) == {"slot": "bottom", "slot_why": "the usual place"}
    assert "not read" in _slot(placed(10.0, 11.0), CFG, SPAN)["slot_why"]
    assert _slot(calm | {"baseline": 0.7}, CFG, [])["slot"] == "moved"
    assert _slot(calm | {"slot": "top", "slot_why": "x"}, CFG, []) == {"slot": "top", "slot_why": "x"}


def drawn_clip(path: Path, rows, ground=(18, 18, 22), size=44, title=None, on=None) -> dict:
    """A clip with a line of text at every height in ``rows`` (share of the frame), on a dark ground or the picture
    ``on``. ``title``: (text, size, height) of a headline."""
    img = on.copy() if on is not None else Image.new("RGB", (W, H), ground)
    if title:
        big = ImageFont.truetype(str(BOLD), title[1])
        ImageDraw.Draw(img).text((W / 2, title[2] * H), title[0], font=big, fill=(240, 240, 240), anchor="mm")
    font = ImageFont.truetype(str(BOLD), size)
    for y in rows:
        ImageDraw.Draw(img).text((W / 2, y * H), "Heat waves by region 1995", font=font, fill=(240, 240, 240), anchor="mm")
    img.save(path.with_suffix(".png"))
    cmd = ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(path.with_suffix(".png")), "-t", "3", "-r", "10"]
    subprocess.run([*cmd, "-preset", "ultrafast", "-qp", "0", "-pix_fmt", "yuv420p", str(path)], check=True)
    return {"out0": 10.0, "out1": 13.0, "clip": str(path)}


@pytest.mark.skipif(not (tesseract_available() and shutil.which("ffmpeg")), reason="needs tesseract and ffmpeg")
def test_text_is_read_as_high_as_a_caption_can_be_lifted(tmp_path):
    """Large type on two rows, on the higher line of an upright video: lifted, its top is above the lower 40 %."""
    from rushes.stages.captions import _lift_for_broll_text

    cfg = CFG | {"size": 0.06, "position": 0.8}
    c = {"t0": 10.2, "t1": 11.4, "lines": ["in intense rainfall", "and in the heat"]}
    c |= {"baseline": 0.8, "cx": 0.5, "box": cue_box(c, 0.8, cfg, W, H)}
    span = drawn_clip(tmp_path / "clip.mp4", (0.56, 0.75))  # the lifted rows end up on the upper line
    lower = dict(c)
    _lift_for_broll_text([lower], [span], [], None, cfg, W, H, top_margin=0.1)  # a platform's buttons over the top edge
    assert lower["slot"] == "top" and lower["box"][1] >= 0.1 - 1e-6
    _lift_for_broll_text([c], [span], [], None, cfg, W, H)
    assert c["slot"] == "top" and lowest_unread(cfg) < 0.5
    assert lowest_unread(CFG | {"position": 0.95, "size": 0.03}) == 0.6


@pytest.mark.skipif(not (tesseract_available() and shutil.which("ffmpeg")), reason="needs tesseract and ffmpeg")
@pytest.mark.parametrize(
    ("rows", "slot"),
    [((0.4,), "bottom"), ((0.9,), "lifted"), ((0.66, 0.74, 0.82, 0.9), "top"), ((0.1, 0.66, 0.74, 0.82, 0.9), "bottom")],
)
def test_from_a_drawn_clip_to_the_first_clear_slot(tmp_path, rows, slot):
    from rushes.stages.captions import _lift_for_broll_text

    span = drawn_clip(tmp_path / "clip.mp4", rows)
    cues = [placed(10.2, 11.4), placed(11.5, 12.8)]
    assert _lift_for_broll_text(cues, [span], [], None, CFG, W, H) == "tesseract"
    assert [c["slot"] for c in cues] == [slot] * 2
    assert all((c["text_overlap"] == 0) != (len(rows) == 5) for c in cues)
    json.dumps(cues)  # what goes into captions.json


@pytest.fixture(autouse=True)
def every_picture_is_read_once(monkeypatch):
    """The clips here stand still, and reading takes half a second a frame: one picture, one reading."""
    import rushes.screen as screen

    monkeypatch.setattr(screen, "ocr_boxes", lambda img, *a, real=screen.ocr_boxes: _read_once(img, real))


_READ: dict = {}


def _read_once(img, real):
    key = (img.size, img.tobytes())
    if key not in _READ:
        _READ[key] = real(img)
    return _READ[key]


ROWS = (0.6, 0.66, 0.74, 0.82, 0.9)


def put_over(span, ctx=None):
    from rushes.stages.captions import _lift_for_broll_text

    c = placed(10.2, 12.4, ("Most heat went into oceans.",))
    assert _lift_for_broll_text([c], [span], [], None, CFG, W, H, ctx=ctx) == "tesseract"
    return c


@needs_ocr
@pytest.mark.parametrize("size", [60, 110, 140, 300])
def test_no_caption_is_printed_across_a_headline_at_the_top(tmp_path, size):
    c = put_over(drawn_clip(tmp_path / "clip.mp4", ROWS, title=("OCEAN HEAT RISES", size, 0.11)))
    assert c["slot"] == "bottom" and "at the top" in c["warning"] and "at the top" in c["slot_why"]


@needs_ocr
@pytest.mark.parametrize(("at", "slot"), [(0.88, "lifted"), (0.78, "top")])
def test_a_headline_low_in_the_clip_is_text_like_any_other(tmp_path, at, slot):
    """The same fault lower down: under the usual place, and where a caption lands that makes room for small text."""
    small = (0.9,) if slot == "top" else ()
    span = drawn_clip(tmp_path / "clip.mp4", small, title=("OCEAN HEAT RISES", 140, at), on=wall())
    c = put_over(span, _Finder(tmp_path, []))  # on a wall: over one flat colour the headline would count as drawn
    assert c["slot"] == slot and c["lifted"] == "broll_text" and c["text_overlap"] == 0 and "warning" not in c


@needs_ocr
@pytest.mark.parametrize("text", ["7", "NO", "2.4 m"])
def test_a_single_huge_figure_is_no_free_place(tmp_path, text):
    """At the top, with and without a face finder, and lower down, where a caption rises off the small line."""
    span = drawn_clip(tmp_path / "top.mp4", ROWS, title=(text, 300, 0.14))
    assert put_over(span)["slot"] == put_over(span, _Finder(tmp_path, []))["slot"] == "bottom"
    c = put_over(drawn_clip(tmp_path / "low.mp4", (0.92,), title=(text, 240, 0.76)))
    assert c["slot"] == "top" and "warning" not in c


@needs_ocr
def test_a_headline_that_comes_and_goes_between_two_readings_is_seen(tmp_path):
    parts = [drawn_clip(tmp_path / f"{k}.mp4", (0.92,), title=t) for k, t in enumerate((None, ("OCEAN HEAT", 190, 0.79), None))]
    (tmp_path / "list.txt").write_text("".join(f"file '{Path(p['clip']).name}'\n" * n for p, n in zip(parts, (2, 1, 5))))
    clip = tmp_path / "long.mp4"  # 24 s, read every 4.7 s; the headline shows from 6 to 9 s
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-i", str(tmp_path / "list.txt"), "-c", "copy", str(clip)], check=True
    )
    from rushes.stages.captions import _lift_for_broll_text

    late = placed(16.4, 17.8, ("Most heat went into oceans.",))
    offs = sample_offsets(24.0)
    assert not any(6 <= t < 9 for t in offs), offs
    _lift_for_broll_text([late], [{"out0": 10.0, "out1": 34.0, "clip": str(clip)}], [], None, CFG, W, H)
    assert late["slot"] == "top"


@needs_ocr
def test_a_busy_picture_at_the_top_is_no_free_place(tmp_path):
    """What the reader cannot read is still there: letters of another script, a drawing, a crowd."""
    img = Image.new("RGB", (W, H), (18, 18, 22))
    for k in range(40):
        x = W * (0.2 + 0.015 * k)
        ImageDraw.Draw(img).line([(x, 0.05 * H), (x + 40, 0.17 * H)], fill=(240, 240, 240), width=8)
    c = put_over(drawn_clip(tmp_path / "clip.mp4", ROWS, on=img))
    assert c["slot"] == "bottom" and "busy at the top" in c["slot_why"] and "busy at the top" in c["warning"]


class _Finder:
    """A run with a face finder that sees ``faces`` in every frame, or with none (None)."""

    def __init__(self, tmp_path, faces):
        self.dir, self.found, self.engines, self.asked = tmp_path, faces, self, 0

    def select(self, family):
        assert family == "face"
        if self.found is None:
            raise RuntimeError("no face finder")
        return self

    def run(self, req, ctx):
        from types import SimpleNamespace

        self.asked += 1
        assert req.fps == CLIP_FPS
        rows = [{"t": k / req.fps, "boxes": [[*f, 0.9] for f in self.found]} for k in range(12)]
        (self.dir / "faces.jsonl").write_text("\n".join(map(json.dumps, rows)))
        return SimpleNamespace(path=self.dir / "faces.jsonl")


def wall() -> Image.Image:
    """A calm picture that is not one flat colour: light falling off across a wall."""
    return Image.linear_gradient("L").rotate(90, expand=True).resize((W, H)).point(lambda v: 40 + v // 2).convert("RGB")


@needs_ocr
@pytest.mark.parametrize(
    ("faces", "slot", "why"),
    [
        ([(0.42, 0.08, 0.16, 0.3)], "bottom", "a face is at the top"),
        ([(0.42, 0.2, 0.16, 0.3)], "bottom", "a face is at the top"),  # its hair and forehead
        ([(0.05, 0.05, 0.02, 0.03), (0.42, 0.1, 0.04, 0.06)], "bottom", "a face is at the top"),  # any of several
        ([(0.42, 0.45, 0.1, 0.2)], "top", ""),
        ([(0.02, 0.08, 0.08, 0.15)], "top", ""),  # beside the caption
        ([], "top", ""),
        (None, "bottom", "without a face finder"),
    ],
)
def test_no_caption_goes_over_a_face_at_the_top_of_a_clip(tmp_path, faces, slot, why):
    ctx = _Finder(tmp_path, faces)
    c = put_over(drawn_clip(tmp_path / "clip.mp4", ROWS, on=wall()), ctx)
    assert c["slot"] == slot and why in c["slot_why"], c
    assert ("warning" in c) == (slot == "bottom") and ctx.asked == (faces is not None)  # one look for the whole clip


@needs_ocr
def test_one_flat_colour_holds_no_face_so_no_finder_is_needed(tmp_path):
    img = Image.new("RGB", (W, H), (18, 18, 22))
    for y in (0.1, 0.15, 0.2):  # a grid
        ImageDraw.Draw(img).line([(0, y * H), (W, y * H)], fill=(60, 60, 66), width=2)
    span = drawn_clip(tmp_path / "clip.mp4", ROWS, on=img)
    assert put_over(span, _Finder(tmp_path, None))["slot"] == put_over(span)["slot"] == "top"
    ImageDraw.Draw(img).ellipse([0.46 * W, 0.08 * H, 0.54 * W, 0.3 * H], fill=(150, 110, 90))
    assert put_over(drawn_clip(tmp_path / "head.mp4", ROWS, on=img))["slot"] == "bottom"


@needs_ocr
def test_a_caption_is_not_raised_onto_a_face_either(tmp_path):
    """The same fault one place lower: just above the clip's own subtitles a close-up has its eyes."""
    span = drawn_clip(tmp_path / "clip.mp4", (0.9,), on=wall())
    assert put_over(span, _Finder(tmp_path, []))["slot"] == put_over(span, _Finder(tmp_path, None))["slot"] == "lifted"
    c = put_over(span, _Finder(tmp_path, [(0.35, 0.35, 0.3, 0.6)]))
    assert c["slot"] == "top" and not on_features(tuple(c["box"]), (0.35, 0.35, 0.3, 0.6))
    c = put_over(span, _Finder(tmp_path, [(0.3, 0.05, 0.4, 0.95)]))  # a face everywhere: not back onto the text for it
    assert c["slot"] == "lifted" and c["text_overlap"] == 0 and "face" in c["warning"]


@needs_ocr
def test_over_clips_side_by_side_every_one_is_searched(tmp_path):
    from rushes.stages.captions import _lift_for_broll_text

    one = drawn_clip(tmp_path / "one.mp4", ROWS) | {"out1": 11.4}
    two = drawn_clip(tmp_path / "two.mp4", ROWS, title=("OCEAN HEAT RISES", 140, 0.11)) | {"out0": 11.4, "out1": 14.4}
    busy, calm = placed(10.4, 12.6), placed(10.4, 12.6)
    _lift_for_broll_text([busy], [one, two], [], None, CFG, W, H)
    _lift_for_broll_text([calm], [one, one | {"out0": 11.4, "out1": 14.4}], [], None, CFG, W, H)
    assert (busy["slot"], calm["slot"]) == ("bottom", "top") and "text at the top" in busy["warning"]


def test_what_counts_as_over_a_face():
    face = (0.4, 0.2, 0.2, 0.4)  # its features end at 0.54
    assert on_features((0.3, 0.3, 0.4, 0.08), face) and on_head((0.3, 0.3, 0.4, 0.08), face)
    assert not on_features((0.3, 0.55, 0.4, 0.08), face) and on_head((0.3, 0.55, 0.4, 0.08), face)  # on the chin
    assert on_head((0.3, 0.1, 0.4, 0.05), face) and not on_head((0.3, 0.02, 0.4, 0.05), face)  # the hair


def test_a_clip_nobody_can_read_is_no_free_place(tmp_path):
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"x")
    got = Clips(None, [{"out0": 0.0, "out1": 2.0, "clip": str(broken)}]).closed(0, 0.0, 1.0, (0.3, 0.1, 0.4, 0.1))
    assert "could not be read" in got


# ------------------------------------------------------------------------------------------------ never worse than before
def ramp(a, b, size=(W, H)) -> Image.Image:
    """A smooth ground that goes from colour ``a`` at the top to ``b`` at the bottom."""
    share = np.linspace(0, 1, size[1])[:, None, None]
    return Image.fromarray((np.array(a) * (1 - share) + np.array(b) * share).round().astype(np.uint8).repeat(size[0], axis=1))


SKY, GREEN, SLIDE = ramp((60, 110, 190), (120, 160, 215)), ramp((40, 120, 70), (110, 170, 120)), ramp((18, 18, 22), (18, 18, 22))
WHITE, RED = (240, 240, 240), (220, 70, 50)
SOURCE = ("Source: NOAA 2024", 44, 0.93, WHITE)
FULL = [("Heat waves by region 1995", 44, y, WHITE) for y in (0.6, 0.66, 0.74, 0.82, 0.9)]


def scene(path: Path, on: Image.Image, lines, bar=None) -> tuple[dict, list]:
    """A clip with ``lines`` (text, size, height, colour) and a progress ``bar`` (height, share filled) on the picture
    ``on``, and where its text really is."""
    img, truth = on.copy(), []
    d = ImageDraw.Draw(img)
    if bar:
        d.rectangle([0.1 * W, bar[0] * H, (0.1 + 0.8 * bar[1]) * W, bar[0] * H + 9], fill=(230, 230, 230))
    for text, size, y, colour in lines:
        at = (W / 2, y * H, text, ImageFont.truetype(str(BOLD), size))
        d.text(at[:2], text, font=at[3], fill=colour, anchor="mm")
        x0, y0, x1, y1 = d.textbbox(at[:2], text, font=at[3], anchor="mm")
        truth.append((x0 / W, y0 / H, (x1 - x0) / W, (y1 - y0) / H))
    return drawn_clip(path, (), on=img), truth


def place_before(cue: dict, span: dict) -> dict:
    """Where the caption went before there was a choice of places (kept here as it was): just above the text read in the
    lower 40 % of the clip, or, when that is over ``MAX_LIFT`` up, where it is."""
    import rushes.screen as screen

    c = dict(cue)
    text = span_text([span], frame_reader(), screen.ocr_boxes)[0]
    x0, y0, w, h = c["box"]
    under, below = [t for t in text if t[0] < x0 + w and x0 < t[0] + t[2]], y0 + h - c["baseline"]
    base = None
    while hits := [t for t in under if t[1] + t[3] > y0 + (base or c["baseline"]) - c["baseline"] - TEXT_MARGIN]:
        lower = min(t[1] for t in hits) - TEXT_MARGIN - below
        if base is not None and lower >= base:
            break
        base = lower
        if CFG["position"] - base > MAX_LIFT:
            return c
    return c if base is None or base >= c["baseline"] else c | {"baseline": base, "box": cue_box(c, base, CFG, W, H)}


NEVER_WORSE = {
    **{f"title {c} on the sky": (SKY, [*FULL, ("RECORD HEAT", 110, 0.13, c)], None) for c in (RED, (200, 60, 60), WHITE)},
    "orange title on gray": (ramp((128, 128, 128), (150, 150, 150)), [*FULL, ("RECORD HEAT", 110, 0.13, (214, 110, 40))], None),
    **{f"a lone {g}": (SKY, [*FULL, (g, 110, 0.13, WHITE)], None) for g in "1?"},
    "a lone red 1": (SKY, [*FULL, ("1", 110, 0.13, RED)], None),
    "faint small print at the top": (
        ramp((18, 18, 18), (18, 18, 18)),
        [*FULL, ("Source: World Ocean Database, annual mean", 20, 0.13, (34, 34, 34))],
        None,
    ),
    "small print at the top": (GREEN, [*FULL, ("ap photo", 22, 0.13, (225, 235, 225))], None),
    **{
        f"bar filled {f:.0%}": (SLIDE, [("OCEAN HEAT RISES", 110, 0.12, WHITE), SOURCE], (0.86, f))
        for f in (0.0, 0.4, 0.55, 0.7, 1.0)
    },
    "bar and no title": (SLIDE, [SOURCE], (0.86, 0.5)),
    "44 px line on a gradient": (GREEN, [("Heat waves by region 1995", 44, 0.9, (255, 255, 255))], None),
    "coloured title just above the line": (SKY, [SOURCE, ("RECORD HEAT", 110, 0.8, RED)], None),
    "coloured title over the usual place": (SKY, [("RECORD HEAT", 110, 0.88, RED)], None),
}


@needs_ocr
@pytest.mark.parametrize("case", NEVER_WORSE)
@pytest.mark.parametrize("finder", [True, False], ids=["finder", "no finder"])
def test_the_new_place_is_never_worse_than_the_one_before(tmp_path, case, finder):
    """Both choices on one clip: text that the old place kept clear is not under the new one."""
    span, truth = scene(tmp_path / "clip.mp4", *NEVER_WORSE[case])
    new = put_over(span, _Finder(tmp_path, []) if finder else None)
    old = place_before(placed(10.2, 12.4, ("Most heat went into oceans.",)), span)
    worse = [t for t in truth if intersection(new["box"], t) > 0 and intersection(old["box"], t) == 0]
    assert not worse, (old["baseline"], new)


@needs_ocr
@pytest.mark.parametrize("colour", [RED, (200, 60, 60), WHITE])
def test_no_caption_is_printed_across_a_coloured_headline(tmp_path, colour):
    """Red and blue of one brightness are the same gray: the headline was not there for the reader."""
    span, truth = scene(tmp_path / "clip.mp4", SKY, [*FULL, ("RECORD HEAT", 110, 0.13, colour)])
    c = put_over(span, _Finder(tmp_path, []))
    assert intersection(c["box"], truth[-1]) == 0 and c["slot"] == "bottom" and "at the top" in c["warning"]


@needs_ocr
@pytest.mark.parametrize(("glyph", "colour"), [("1", WHITE), ("?", WHITE), ("I", WHITE), ("1", RED), ("?", RED)])
def test_a_lone_glyph_on_a_gradient_is_no_free_place(tmp_path, glyph, colour):
    span, _ = scene(tmp_path / "clip.mp4", SKY, [*FULL, (glyph, 110, 0.13, colour)])
    c = put_over(span, _Finder(tmp_path, []))
    assert c["slot"] == "bottom" and "warning" in c
    assert put_over(scene(tmp_path / "free.mp4", SKY, FULL)[0], _Finder(tmp_path, []))["slot"] == "top"


@needs_ocr
@pytest.mark.parametrize("fades", [{"fade": 1.0}, {"fade": 0.0, "fade_in": 1.0}, {"fade": 0.0, "fade_out": 1.0}])
def test_while_the_speaker_shows_through_a_fade_the_caption_keeps_its_usual_place(tmp_path, fades):
    span, _ = scene(tmp_path / "clip.mp4", SLIDE, FULL)
    assert put_over(span)["slot"] == "top"
    c = put_over(span | fades)  # it shows from 0.2 s after the start to 0.6 s before the end
    assert c["slot"] == "bottom" and "warning" in c


@needs_ocr
def test_a_clip_too_long_to_look_through_gives_no_new_place(tmp_path, monkeypatch):
    """With a look every second or so, a headline that came between two of them was not seen."""
    from rushes import broll_room

    span, _ = scene(tmp_path / "clip.mp4", SLIDE, FULL)
    monkeypatch.setattr(broll_room, "MOST_LOOKS", 12)
    c = put_over(span)
    assert c["slot"] == "bottom" and "too long" in c["warning"]


def put_with(span, text, faces=None, tmp_path=None) -> dict:
    """The caption's place over the clip ``span`` when the reader finds exactly ``text`` in it."""
    c, ctx = placed(10.2, 12.4, ("Most heat went into oceans.",)), _Finder(tmp_path, faces) if tmp_path else None
    low = [t for t in text if t[1] > 0.6]
    lift_for_text(
        [c], [span], {0: low}, lambda a, b: [], CFG, W, H, lambda k: text, clips=Clips(ctx, [span]), usual_text={0: low}
    )
    return c


@needs_ffmpeg
@pytest.mark.parametrize("filled", [0.4, 0.55, 0.7])
def test_a_half_filled_bar_does_not_put_the_caption_back_on_the_text(tmp_path, filled):
    """The bar was no line right across the place, so the caption went back down onto the credit."""
    span, truth = scene(tmp_path / "clip.mp4", SLIDE, [("OCEAN HEAT RISES", 110, 0.12, WHITE), SOURCE], (0.86, filled))
    c = put_with(span, truth)
    assert c["slot"] == "lifted" and c["lifted"] == "broll_text" and not any(intersection(c["box"], t) for t in truth)
    assert c["box"][1] + c["box"][3] <= 0.86 and "warning" not in c  # there is room above the bar


@needs_ffmpeg
@pytest.mark.parametrize("what", ["dots", "buttons", "logo"])
def test_with_no_clear_place_the_caption_takes_the_usual_place_above_the_text_and_warns(tmp_path, what):
    img = SLIDE.copy()
    d = ImageDraw.Draw(img)
    for row in range(5):  # up to where a caption may be lifted
        y = (0.62 + 0.055 * row) * H
        for x in np.arange(0.3, 0.7, 0.05) * W:
            if what == "dots":
                d.ellipse([x, y, x + 18, y + 18], fill=(230, 230, 230))
            elif what == "buttons":
                d.rounded_rectangle([x, y, x + 60, y + 40], 10, outline=(230, 230, 230), width=4)
            else:
                d.pieslice([x, y, x + 50, y + 50], 30, 300, fill=(230, 60, 60))
    span, truth = scene(tmp_path / "clip.mp4", img, [("OCEAN HEAT RISES", 110, 0.12, WHITE), SOURCE])
    c = put_with(span, truth)
    old = truth[1][1] - TEXT_MARGIN - (cue_box(c, 0.5, CFG, W, H)[1] + cue_box(c, 0.5, CFG, W, H)[3] - 0.5)
    assert c["slot"] == "lifted" and abs(c["baseline"] - old) < 1e-4 and c["text_overlap"] == 0
    assert "10.20-12.40" in c["warning"] and c["warning"].startswith("a figure in the B-roll")


@needs_ocr
def test_a_line_that_the_lower_part_alone_shows_is_read(tmp_path):
    """The reader finds other words in a taller crop: a line on a gradient was found before and not any more."""
    span, truth = scene(tmp_path / "clip.mp4", GREEN, [("Heat waves by region 1995", 44, 0.9, (255, 255, 255))])
    c = put_over(span)
    assert c["slot"] == "lifted" and intersection(c["box"], truth[0]) == 0


class _QA:
    def __init__(self):
        self.info, self.gates = {}, {}


def test_qa_caption_broll_text_gate():
    cue = lambda t0, ov: {"t0": t0, "t1": t0 + 1, "text_overlap": ov}  # noqa: E731
    r = _QA()
    caption_broll_text_gate(r, {"placement": {"text_probe": "tesseract", "cues": [cue(1.0, 0.0), cue(3.0, 0.12)]}})
    assert r.gates["caption_broll_text"] is False and r.info["caption_broll_text"]["covered"][0]["t0"] == 3.0
    r = _QA()
    warn = "text inside the B-roll under the caption at 3.00-4.00 s: no clear baseline"
    caption_broll_text_gate(r, {"placement": {"text_probe": "tesseract", "cues": [cue(3.0, 0.12)], "warnings": [warn]}})
    assert r.gates["caption_broll_text"] is True  # recorded: nothing clear existed
    r = _QA()
    caption_broll_text_gate(r, {"placement": {"text_probe": "none", "cues": []}})
    assert "caption_broll_text" not in r.gates and r.info["caption_broll_text"]["probe"] == "none"
    r = _QA()
    caption_broll_text_gate(r, {})
    assert not r.gates and not r.info


def test_captions_stage_lifts_and_remeasures(monkeypatch, tmp_path):
    import rushes.broll_text as bt
    import rushes.screen as screen
    from rushes.stages.captions import _lift_for_broll_text

    clip = tmp_path / "span.mkv"
    clip.write_bytes(b"x")
    spans = [{"out0": 10.0, "out1": 12.0, "clip": str(clip)}]
    cues = [placed(10.0, 11.0)]
    assert _lift_for_broll_text(cues, [{"out0": 1.0, "out1": 2.0}], [], None, CFG, W, H) == "none"  # no clip
    monkeypatch.setattr(screen, "tesseract_available", lambda: False)
    assert _lift_for_broll_text(cues, spans, [], None, CFG, W, H) == "none"
    monkeypatch.setattr(screen, "tesseract_available", lambda: True)
    monkeypatch.setattr(bt, "span_text", lambda s, read, ocr, *a: {0: [b for _, b, _ in AXIS]})
    activity = lambda t0, t1, box: {"luma": 200.0, "busy": 0.01}  # noqa: E731
    assert _lift_for_broll_text(cues, spans, [], activity, CFG, W, H) == "tesseract"
    assert cues[0]["lifted"] == "broll_text" and cues[0]["style"] == "halo" and cues[0]["busy"] == 0.01


def test_frame_reader_reads_the_clip(tmp_path):
    import shutil
    import subprocess

    import pytest

    from rushes.broll_text import frame_reader

    if not shutil.which("ffmpeg"):
        pytest.skip("needs ffmpeg")
    clip = tmp_path / "c.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=2", str(clip)], check=True
    )
    imgs = frame_reader(160)(clip, [0.2, 1.5])
    assert len(imgs) == 2 and imgs[0].size == (160, 90) and imgs[0].mode == "L"


def test_names_in_the_broll_are_read_with_its_text(monkeypatch, tmp_path):
    """#693: the OCR that finds text under the captions also gives the names that spell them."""
    import rushes.broll_text as bt
    import rushes.screen as screen
    from rushes.stages.captions import _read_broll_text

    clip = tmp_path / "span.mkv"
    clip.write_bytes(b"x")
    row = [("from", 0.5, 90), ("ICESat", 0.4, 90), ("Heights", 0.3, 90), ("M0DlS", 0.6, 60)]
    tokens = [(t, (x, 0.9, 0.05, 0.02), c) for t, x, c in row]
    monkeypatch.setattr(screen, "tesseract_available", lambda: True)
    monkeypatch.setattr(screen, "ocr_boxes", ocr_of(tokens))
    monkeypatch.setattr(bt, "frame_reader", lambda: lambda path, seconds: [Image.new("L", (W, H))])
    (text, small), names = _read_broll_text([{"out0": 0.0, "out1": 2.0, "clip": str(clip)}])
    assert names == ["ICESat"] and len(small[0]) == 4 and set(small[0]) == set(text[0])


def test_the_presenter_inset_keeps_off_a_legend_in_the_broll():
    """#694: the camera card over a B-roll span takes the corner without text, and hides when both have some."""
    from rushes.broll_text import covers_text
    from rushes.picture import camoverlay as C
    from rushes.stages.camoverlay import avoid_text

    cards = {"right": (0.72, 0.62, 0.25, 0.25), "left": (0.03, 0.62, 0.25, 0.25)}
    legend = (0.8, 0.7, 0.12, 0.03)  # the chart's legend, under the right card
    assert covers_text(cards["right"], [legend]) and not covers_text(cards["left"], [legend])
    assert not covers_text(cards["right"], [(0.4, 0.2, 0.1, 0.03)])  # text elsewhere in the frame
    groups = [{"t0": 0.0, "t1": 6.0}, {"t0": 20.0, "t1": 26.0}]
    calm = {"right": [0.0, 0.0], "left": [0.0, 0.0]}
    scores = avoid_text(calm, cards, [[legend], []])
    assert scores == {"right": [1.0, 0.0], "left": [0.0, 0.0]} and calm["right"] == [0.0, 0.0]
    cfg = {"corner": "auto", "busy": 0.05, "calm_ratio": 0.5, "min_dwell": 4.0, "hide_busy": 0.25, "morph_s": 0.35}
    assert C.choose_corners(groups, scores, cfg)[0] == "left"  # off the legend
    take_wide = C.corner_decisions(groups, scores, {**cfg, "consistent": True, "busy": float("inf")})
    assert {d["corner"] for d in take_wide} == {"left"}  # one corner for the take, the one without text
    both = avoid_text(calm, cards, [[legend, (0.1, 0.7, 0.1, 0.03)], []])
    assert both["right"][0] == both["left"][0] == 1.0
    assert C.choose_corners(groups, both, cfg)[0] == "hidden"  # nowhere clear: no card over that chart


# ------------------------------------------------------------------------------------------------ where two clips meet
def sized_clip(path, rows, w=W, h=H, words="ENGINE TEST NUMBER FOUR"):
    """A clip of any shape with a row of text ``(y, size)`` (shares of the frame height) at each of ``rows``, and where the
    letters really are (``drawn``: top and bottom of each row)."""
    img, drawn = Image.new("RGB", (w, h), (18, 18, 22)), []
    for y, size in rows:
        font = ImageFont.truetype(str(BOLD), round(size * h))
        d = ImageDraw.Draw(img)
        d.text((w / 2, y * h), words, font=font, fill="white", anchor="mm")
        drawn.append(tuple(v / h for v in d.textbbox((w / 2, y * h), words, font=font, anchor="mm")[1::2]))
    img.save(path / "f.png")
    cmd = ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", path / "f.png", "-t", "2", "-r", "30"]
    subprocess.run([*cmd, "-preset", "ultrafast", "-pix_fmt", "yuv420p", path / "span.mkv"], check=True)
    return {"out0": 10.0, "out1": 12.0, "clip": str(path / "span.mkv"), "drawn": drawn}


def _covered(cue, span):
    """Whether the cue's box meets a drawn row, whatever the check itself read."""
    return any(cue["box"][1] < y1 and y0 < cue["box"][1] + cue["box"][3] for y0, y1 in span["drawn"])


VERTICAL = {**CFG, "size": 0.056, "position": 0.708, "shadow": 0.0}  # the short-vertical profile


@needs_ocr
@pytest.mark.parametrize(
    ("rows", "slot"),
    [
        ([(0.70, 0.02)], "lifted"),
        ([(0.70, 0.02), (0.56, 0.02)], "lifted"),  # the lift would land where the first reading does not look
        ([(0.70, 0.02), (0.56, 0.02), (0.5, 0.02)], "top"),
        ([(0.60, 0.02)], "lifted"),  # cut in half by the edge of that reading
        ([(0.70, 0.02), (0.56, 0.02), (0.5, 0.02), (0.1, 0.02)], "bottom"),
    ],
)
def test_a_vertical_caption_never_lands_on_text_that_was_not_read(tmp_path, rows, slot):
    from rushes.stages.captions import _lift_for_broll_text

    span = sized_clip(tmp_path, rows, 1080, 1920, "ENGINE TEST FOUR")
    cue = {"t0": 10.2, "t1": 11.8, "lines": ["in intense", "rainfall"]}
    cues = [cue | {"baseline": 0.708, "cx": 0.5, "box": cue_box(cue, 0.708, VERTICAL, 1080, 1920)}]
    assert _lift_for_broll_text(cues, [span], [], None, VERTICAL, 1080, 1920) == "tesseract"
    assert cues[0]["slot"] == slot, cues[0]
    assert _covered(cues[0], span) == (slot == "bottom") == ("warning" in cues[0]) == (cues[0]["text_overlap"] > 0)


@needs_ocr
@pytest.mark.parametrize("size", [0.09, 0.15])
def test_a_big_headline_is_text_too(tmp_path, size):
    """The captions at the top must not cover a headline because its letters are tall, nor a lifted one, nor one at rest."""
    from rushes.stages.captions import _lift_for_broll_text

    low = [(y, 0.04) for y in (0.66, 0.74, 0.82, 0.9)]
    for rows, slot in (([(0.12, size), *low], "bottom"), ([(0.9, 0.04), (0.76, size)], None), ([(0.88, size)], None)):
        cues = [placed(10.2, 11.8)]
        span = sized_clip(tmp_path, rows, words="BIG SALE")
        _lift_for_broll_text(cues, [span], [], None, CFG, W, H)
        assert slot is None or cues[0]["slot"] == slot, (rows, cues[0])
        assert not _covered(cues[0], span) or "warning" in cues[0], (rows, cues[0])


def test_a_cue_over_two_clips_goes_to_the_top_with_its_neighbours():
    spans = [{"out0": 10.0, "out1": 12.0}, {"out0": 12.0, "out1": 14.0}]
    low = [(0.35, y / 100, 0.3, 0.03) for y in range(62, 94, 4)]
    for high, slots in (([], ["top"] * 3), ([(0.4, 0.1, 0.2, 0.05)], ["top", "bottom", "bottom"])):
        cues = [placed(10.5, 11.5), placed(11.5, 12.5), placed(12.6, 13.5)]
        whole = {0: low, 1: [*low, *high]}
        lift_for_text(cues, spans, {0: low, 1: low}, lambda a, b: [], CFG, W, H, whole.__getitem__)
        assert [c["slot"] for c in cues] == slots
    cues = [placed(11.5, 12.5)]  # the speaker between the two clips
    spans[1]["out0"] = 12.3
    lift_for_text(cues, spans, {0: low, 1: low}, lambda a, b: [], CFG, W, H, lambda k: low)
    assert cues[0]["slot"] == "bottom"


def test_a_cue_over_two_clips_keeps_clear_of_the_text_of_both():
    # the first clip lifts it onto the text of the second
    spans = [{"out0": 10.0, "out1": 11.0}, {"out0": 11.0, "out1": 12.0}]
    text = {0: [(0.4, 0.86, 0.2, 0.03)], 1: [(0.4, 0.76, 0.2, 0.03)]}
    cues = [placed(10.5, 11.5)]
    lift_for_text(cues, spans, text, lambda a, b: [], CFG, W, H)
    assert cues[0]["slot"] == "lifted" and cues[0]["text_overlap"] == 0 and cues[0]["box"][1] + cues[0]["box"][3] <= 0.76
    text[1] += [(0.4, y / 100, 0.2, 0.03) for y in range(50, 76, 4)]
    cues = [placed(10.5, 11.5)]
    lift_for_text(cues, spans, text, lambda a, b: [], CFG, W, H)
    assert cues[0]["slot"] == "bottom" and "warning" in cues[0]


HEADLINE = [(0.2, 0.1, 0.6, 0.04)]
LOW_UPRIGHT = [(0.25, y / 100, 0.5, 0.02) for y in range(48, 74, 4)]  # low and in the middle of a vertical frame


def vertical(t0, t1):
    c = {"t0": t0, "t1": t1, "lines": ["in intense", "rainfall"]}
    return c | {"baseline": 0.708, "cx": 0.5, "box": cue_box(c, 0.708, VERTICAL, 1080, 1920)}


def judged(cues, spans, texts):
    """The slots, each cue held against the text of every clip that shows for a whole frame or more of it, and the gate."""
    lower = {k: [b for b in t if b[1] > 0.45] for k, t in enumerate(texts)}
    lift_for_text(cues, spans, lower, lambda a, b: [], VERTICAL, 1080, 1920, texts.__getitem__)
    r = SimpleNamespace(gates={}, info={})
    warnings = [c["warning"] for c in cues if c.get("warning")]
    caption_broll_text_gate(r, {"placement": {"text_probe": "tesseract", "cues": cues, "warnings": warnings}})
    for c in cues:
        under = [k for k, s in enumerate(spans) if min(c["t1"], s["out1"]) - max(c["t0"], s["out0"]) > 0.016]
        assert "warning" in c or not any(text_overlap(c["box"], texts[k]) for k in under), c
    return [c["slot"] for c in cues], r.gates["caption_broll_text"]


@pytest.mark.parametrize("fps", [24000 / 1001, 25.0, 30000 / 1001, 30.0, 60.0])
def test_a_caption_that_starts_or_ends_at_a_seam_belongs_to_one_clip(fps):
    """Caption times are whole milliseconds, clip times are not: at 12.033 the clip that ends at 12.033333 is over."""
    at = lambda f: round(f / fps, 6)  # noqa: E731
    for f in range(300, 360):
        spans = [{"out0": at(f - 90), "out1": at(f)}, {"out0": at(f), "out1": at(f + 90)}]
        after = vertical(round(f / fps, 3), round((f + 24) / fps, 3))
        assert judged([after], spans, [HEADLINE, LOW_UPRIGHT]) == (["top"], True), f
        before = vertical(round((f - 24) / fps, 3), round(f / fps, 3))
        assert judged([before], spans, [LOW_UPRIGHT, HEADLINE]) == (["top"], True), f


@pytest.mark.parametrize("fps", [24000 / 1001, 30.0])
@pytest.mark.parametrize("fade", [1, 2, 6, 10])
def test_a_caption_in_a_crossfade_keeps_clear_of_both_clips(fps, fade):
    """Both clips show there, so the top has to be clear in both; the captions after it go to the top."""
    for f in range(300, 330):
        spans = [{"out0": (f - 90) / fps, "out1": (f + fade) / fps}, {"out0": f / fps, "out1": (f + 90) / fps}]
        cues = [vertical(round(a / fps, 3), round(b / fps, 3)) for a, b in ((f + fade // 2, f + 24), (f + 26, f + 50))]
        assert judged(cues, spans, [HEADLINE, LOW_UPRIGHT]) == (["bottom", "top"], True), f
        assert "warning" in cues[0]
        cues = [vertical(round((f + fade // 2) / fps, 3), round((f + 24) / fps, 3))]
        assert judged(cues, spans, [[], LOW_UPRIGHT]) == (["top"], True), f


def test_a_caption_with_a_frame_of_the_speaker_keeps_out_of_the_top():
    for fps in (24000 / 1001, 30.0, 60.0):
        for a, b, slot in ((10, 40, "top"), (9, 40, "bottom"), (10, 41, "bottom")):
            cue = vertical(round(a / fps, 3), round(b / fps, 3))
            assert judged([cue], [{"out0": 10 / fps, "out1": 40 / fps}], [LOW_UPRIGHT]) == ([slot], True), (fps, a, b)


def test_a_caption_after_the_last_clip_is_not_pinned_to_it():
    face = {"samples": [{"t": 12.2, "box": (0.3, 0.8, 0.4, 0.2)}]}
    cfg = {**CFG, "place": "auto", "candidates": [0.2]}
    cue = {"t0": 12.033, "t1": 13.0, "lines": ["over the speaker"]}
    clip = [(10.0, round(361 / 30, 6))]
    (p,) = place_cues([cue], face, [], None, cfg, W, H, pinned=clip)
    assert not p.get("pinned") and p["baseline"] == 0.2
    (p,) = place_cues([cue | {"t0": 12.0}], face, [], None, cfg, W, H, pinned=clip)
    assert p["pinned"], "one frame over the clip is over the clip"


def test_a_caption_over_two_clips_tries_the_top_when_no_place_low_down_clears_both():
    """The first clip lifts it, and the second has text there and all the way up: only the top is left."""
    spans = [{"out0": 10.0, "out1": 11.0}, {"out0": 11.0, "out1": 12.0}]
    column = [(0.4, y / 100, 0.2, 0.03) for y in range(50, 79, 4)]
    text = {0: [(0.4, 0.86, 0.2, 0.03)], 1: column}
    alone = [placed(10.1, 10.9)]
    lift_for_text(alone, spans, text, lambda a, b: [], CFG, W, H, text.__getitem__)
    assert alone[0]["slot"] == "lifted"  # each clip by itself leaves room low down
    for titles, slot in (([], "top"), ([(0.4, 0.1, 0.2, 0.05)], "bottom")):
        cues = [placed(10.1, 10.9), placed(10.95, 11.5)]
        lift_for_text(cues, spans, text, lambda a, b: [], CFG, W, H, lambda k: [*text[k], *(titles if k else [])])  # noqa: B023
        assert [c["slot"] for c in cues] == ["lifted", slot] and ("warning" in cues[1]) == (slot == "bottom")
        assert (cues[1]["text_overlap"] == 0) == (slot == "top")


def test_over_two_clips_the_usual_place_is_clear_of_the_text_of_both():
    """Nothing is surely clear (the clips cannot be looked through): just above the text of both, not of one."""
    spans = [{"out0": 10.0, "out1": 11.0}, {"out0": 11.0, "out1": 12.0}]
    text = {0: [(0.4, 0.86, 0.2, 0.03)], 1: [(0.4, 0.78, 0.2, 0.03)]}
    unsure = Clips(None, [s | {"clip": "gone.mp4"} for s in spans])
    c = placed(10.5, 11.5)
    lift_for_text([c], spans, text, lambda a, b: [], CFG, W, H, text.__getitem__, clips=unsure)
    assert c["slot"] == "lifted" and c["text_overlap"] == 0 and c["box"][1] + c["box"][3] <= 0.78 and "warning" not in c


def test_a_caption_that_runs_on_over_the_speaker_rises_above_all_the_text_of_the_clip():
    """It never goes to the top, but just above the small text the clip can have more: then above that as well."""
    text = [(0.4, 0.86, 0.2, 0.03), (0.4, 0.8, 0.2, 0.03)]
    c = placed(13.0, 14.6)
    lift_for_text([c], SPAN, {0: text}, lambda a, b: [], CFG, W, H, lambda k: text, usual_text={0: text[:1]})
    assert c["slot"] == "lifted" and c["text_overlap"] == 0 and "warning" not in c and c["box"][1] + c["box"][3] <= 0.8
    column = [(0.4, y / 100, 0.2, 0.03) for y in range(58, 88, 4)]
    c = placed(13.0, 14.6)
    lift_for_text([c], SPAN, {0: column}, lambda a, b: [], CFG, W, H, lambda k: column, usual_text={0: column[-1:]})
    assert c["slot"] == "bottom" and "warning" in c, "with no clear place it stays at the bottom (#433)"


def test_a_caption_with_nothing_under_it_stays_when_its_neighbour_has_to_rise():
    """A headline beside the short caption and under the long one: the short one never leaves its clear place for it."""
    clips = Clips(None, SPAN)
    clips.faces, clips.drawn_on = (lambda k: [(0.44, 0.62, 0.12, 0.25), (0.44, 0.05, 0.12, 0.2)]), (lambda *a: False)
    clips.closed = lambda *a: "a face is at the top"
    text = {0: [(0.15, 0.8, 0.15, 0.07)]}
    short, long = placed(10.0, 11.0, ("short",)), placed(11.0, 12.0, ("a caption line that is really rather long",))
    lift_for_text([short, long], SPAN, text, lambda a, b: [], CFG, W, H, text.__getitem__, clips=clips, usual_text={0: []})
    assert short["slot"] == "bottom" and "warning" not in short
    assert long["slot"] == "bottom" and "text inside" in long["warning"], "nor does the long one go onto a face"


@pytest.mark.parametrize(
    ("small", "headline"), [([], (0.15, 0.8, 0.15, 0.07)), ([(0.45, 0.9, 0.1, 0.02)], (0.15, 0.76, 0.15, 0.08))]
)
def test_captions_over_one_clip_share_a_height_that_is_clear_for_all(small, headline):
    clips = Clips(None, SPAN)
    clips.faces, clips.drawn_on, clips.closed = (lambda k: []), (lambda *a: False), (lambda *a: "the picture is busy at the top")
    text = {0: [*small, headline]}
    long = placed(11.0, 12.0, ("a caption line that is really rather long",))
    cues = [placed(10.0, 11.0, ("short",)), long, placed(12.0, 13.0, ("short",))]
    lift_for_text(cues, SPAN, text, lambda a, b: [], CFG, W, H, text.__getitem__, clips=clips, usual_text={0: small})
    assert len({c["baseline"] for c in cues}) == 1 and all(c["text_overlap"] == 0 and "warning" not in c for c in cues)
