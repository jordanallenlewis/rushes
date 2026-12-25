"""#194: captions over B-roll text (a year counter, chart axes) are lifted clear of it."""

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

import rushes
from rushes.broll_text import MAX_LIFT, lift_for_text, sample_offsets, span_text, text_in_frame, text_overlap
from rushes.captions_place import cue_box, place_cues
from rushes.screen import tesseract_available
from rushes.stages.qa import caption_broll_text_gate

CFG = {"size": 0.05, "position": 0.915, "outline": 0.05, "shadow": 0.06, "bold": True, "box": 0.0, "lines": 2}
W, H = 1920, 1080
FONTS = Path(rushes.__file__).parent / "data" / "fonts"


def placed(t0, t1, lines=("in intense rainfall",)):
    c = {"t0": t0, "t1": t1, "lines": list(lines)}
    return c | {"baseline": CFG["position"], "cx": 0.5, "box": cue_box(c, CFG["position"], CFG, W, H)}


def ocr_of(tokens):
    """A fake OCR returning pixel boxes in the crop it is given (the lower part of the frame)."""

    def ocr(img):
        w, h = img.size
        top = H - h
        return [
            {"text": t, "box": [x * w, y * H - top, bw * w, bh * H], "confidence": c} for t, (x, y, bw, bh), c in tokens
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


MIDDLE = [(0.35, y / 100, 0.3, 0.03) for y in range(62, 88, 4)]  # burned captions in the middle of the insert


def test_text_at_the_bottom_and_in_the_middle_sends_the_captions_to_the_top():
    """#433: the lifted cue must not land on the clip's other text; one slot for the whole span, and the reason is kept."""
    spans, axis = [{"out0": 10.0, "out1": 14.0}], [b for _, b, _ in AXIS]
    low = [*axis, *MIDDLE]
    cues = [placed(10.0, 11.0), placed(11.1, 13.0, ("two rows", "of text"))]
    assert lift_for_text(cues, spans, {0: low}, lambda a, b: [], CFG, W, H, lambda k: low) == 2
    for c in cues:
        assert c["slot"] == "top" and c["slot_why"] and c["text_overlap"] == 0 and "warning" not in c
        assert c["box"][1] >= 0.05 - 1e-6 and c["box"][1] + c["box"][3] < 0.3
    # text at the top as well: nothing is clear, the captions stay where they belong and say so
    cues = [placed(10.0, 11.0)]
    lift_for_text(cues, spans, {0: low}, lambda a, b: [], CFG, W, H, lambda k: [*low, (0.4, 0.1, 0.2, 0.05)])
    assert cues[0]["slot"] == "bottom" and cues[0]["baseline"] == CFG["position"] and "no clear" in cues[0]["slot_why"]
    assert "no clear baseline" in cues[0]["warning"]
    # the speaker's own card at the top counts too, and so does a cue that runs on over the speaker
    cues = [placed(10.0, 11.0)]
    lift_for_text(cues, spans, {0: low}, lambda a, b: [(0.3, 0.0, 0.4, 0.2)], CFG, W, H, lambda k: low)
    assert cues[0]["slot"] == "bottom"
    cues = [placed(13.5, 15.0)]
    lift_for_text(cues, spans, {0: low}, lambda a, b: [], CFG, W, H, lambda k: low)
    assert cues[0]["slot"] == "bottom"


def test_the_first_clear_slot_is_taken_and_the_rest_of_the_frame_is_not_read():
    def never(k):
        raise AssertionError("read the whole frame although a lower slot is clear")

    cues = [placed(10.0, 11.0)]
    lift_for_text(cues, [{"out0": 10.0, "out1": 12.0}], {0: [b for _, b, _ in AXIS]}, lambda a, b: [], CFG, W, H, never)
    assert cues[0]["slot"] == "lifted"
    cues = [placed(10.0, 11.0)]
    lift_for_text(cues, [{"out0": 10.0, "out1": 12.0}], {0: []}, lambda a, b: [], CFG, W, H, never)
    assert cues[0]["slot"] == "bottom"


def test_the_band_check_accepts_the_top_slot_and_nothing_else_up_there():
    from rushes.caption_band import band_for
    from rushes.stages.qa import caption_band_gate

    band = band_for(CFG | {"max_chars": 32}, W, H).as_dict()
    cue = placed(10.0, 11.0) | {"baseline": 0.16, "lifted": "broll_text"}
    assert caption_band_gate({"band": band, "cues": [cue | {"slot": "top"}]}, [], H)[0] is True
    assert caption_band_gate({"band": band, "cues": [cue]}, [], H)[0] is False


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
    monkeypatch.setattr(bt, "span_text", lambda s, read, ocr, **_: {0: [b for _, b, _ in AXIS]})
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
    text, names = _read_broll_text([{"out0": 0.0, "out1": 2.0, "clip": str(clip)}])
    assert names == ["ICESat"] and len(text[0]) == 4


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


def _drawn_clip(path, rows, w=W, h=H, words="ENGINE TEST NUMBER FOUR"):
    """A clip with a row of text ``(y, size)`` (shares of the frame height) at each of ``rows``."""
    from PIL import ImageDraw, ImageFont

    img = Image.new("RGB", (w, h), (18, 18, 22))
    for y, size in rows:
        font = ImageFont.truetype(str(FONTS / "inter" / "Inter-700.ttf"), round(size * h))
        ImageDraw.Draw(img).text((w / 2, y * h), words, font=font, fill="white", anchor="mm")
    img.save(path / "f.png")
    clip = path / "span.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-loop",
            "1",
            "-i",
            path / "f.png",
            "-t",
            "2",
            "-r",
            "30",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            clip,
        ],
        check=True,
    )
    return {"out0": 10.0, "out1": 12.0, "clip": str(clip)}


def _covered(cue, rows):
    """Whether the cue's box meets a drawn row, whatever the check itself read."""
    return any(cue["box"][1] < y + size / 2 and y - size / 2 < cue["box"][1] + cue["box"][3] for y, size in rows)


VERTICAL = {**CFG, "size": 0.056, "position": 0.708, "shadow": 0.0}  # the short-vertical profile


@pytest.mark.skipif(not (tesseract_available() and shutil.which("ffmpeg")), reason="needs tesseract and ffmpeg")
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

    span = _drawn_clip(tmp_path, rows, 1080, 1920, "ENGINE TEST FOUR")
    cue = {"t0": 10.2, "t1": 11.8, "lines": ["in intense", "rainfall"]}
    cues = [cue | {"baseline": 0.708, "cx": 0.5, "box": cue_box(cue, 0.708, VERTICAL, 1080, 1920)}]
    assert _lift_for_broll_text(cues, [span], [], None, VERTICAL, 1080, 1920) == "tesseract"
    assert cues[0]["slot"] == slot, cues[0]
    assert _covered(cues[0], rows) == (slot == "bottom") == ("warning" in cues[0]) == (cues[0]["text_overlap"] > 0)


@pytest.mark.skipif(not (tesseract_available() and shutil.which("ffmpeg")), reason="needs tesseract and ffmpeg")
@pytest.mark.parametrize("size", [0.09, 0.15])
def test_a_big_headline_is_text_too(tmp_path, size):
    """The captions at the top must not cover a headline because its letters are tall, nor a lifted one, nor one at rest."""
    from rushes.stages.captions import _lift_for_broll_text

    low = [(y, 0.04) for y in (0.66, 0.74, 0.82, 0.9)]
    for rows, slot in (([(0.12, size), *low], "bottom"), ([(0.9, 0.04), (0.76, size)], None), ([(0.88, size)], None)):
        cues = [placed(10.2, 11.8)]
        span = _drawn_clip(tmp_path, rows, words="BIG SALE")
        _lift_for_broll_text(cues, [span], [], None, CFG, W, H)
        assert slot is None or cues[0]["slot"] == slot, (rows, cues[0])
        assert not _covered(cues[0], rows) or "warning" in cues[0], (rows, cues[0])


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
LOW = [(0.25, y / 100, 0.5, 0.02) for y in range(48, 74, 4)]  # low and in the middle of a vertical frame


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
        assert judged([after], spans, [HEADLINE, LOW]) == (["top"], True), f
        before = vertical(round((f - 24) / fps, 3), round(f / fps, 3))
        assert judged([before], spans, [LOW, HEADLINE]) == (["top"], True), f


@pytest.mark.parametrize("fps", [24000 / 1001, 30.0])
@pytest.mark.parametrize("fade", [1, 2, 6, 10])
def test_a_caption_in_a_crossfade_keeps_clear_of_both_clips(fps, fade):
    """Both clips show there, so the top has to be clear in both; the captions after it go to the top."""
    for f in range(300, 330):
        spans = [{"out0": (f - 90) / fps, "out1": (f + fade) / fps}, {"out0": f / fps, "out1": (f + 90) / fps}]
        cues = [vertical(round(a / fps, 3), round(b / fps, 3)) for a, b in ((f + fade // 2, f + 24), (f + 26, f + 50))]
        assert judged(cues, spans, [HEADLINE, LOW]) == (["bottom", "top"], True), f
        assert "warning" in cues[0]
        cues = [vertical(round((f + fade // 2) / fps, 3), round((f + 24) / fps, 3))]
        assert judged(cues, spans, [[], LOW]) == (["top"], True), f


def test_a_caption_with_a_frame_of_the_speaker_keeps_out_of_the_top():
    for fps in (24000 / 1001, 30.0, 60.0):
        for a, b, slot in ((10, 40, "top"), (9, 40, "bottom"), (10, 41, "bottom")):
            cue = vertical(round(a / fps, 3), round(b / fps, 3))
            assert judged([cue], [{"out0": 10 / fps, "out1": 40 / fps}], [LOW]) == ([slot], True), (fps, a, b)


def test_a_caption_after_the_last_clip_is_not_pinned_to_it():
    face = {"samples": [{"t": 12.2, "box": (0.3, 0.8, 0.4, 0.2)}]}
    cfg = {**CFG, "place": "auto", "candidates": [0.2]}
    cue = {"t0": 12.033, "t1": 13.0, "lines": ["over the speaker"]}
    clip = [(10.0, round(361 / 30, 6))]
    (p,) = place_cues([cue], face, [], None, cfg, W, H, pinned=clip)
    assert not p.get("pinned") and p["baseline"] == 0.2
    (p,) = place_cues([cue | {"t0": 12.0}], face, [], None, cfg, W, H, pinned=clip)
    assert p["pinned"], "one frame over the clip is over the clip"


@pytest.mark.skipif(not (tesseract_available() and shutil.which("ffmpeg")), reason="needs tesseract and ffmpeg")
@pytest.mark.parametrize(
    ("rows", "slot"), [((0.9,), "lifted"), ((0.66, 0.74, 0.82, 0.9), "top"), ((0.1, 0.66, 0.74, 0.82, 0.9), "bottom")]
)
def test_a_drawn_clip_read_by_ocr_gives_the_first_clear_slot(tmp_path, rows, slot):
    """#433 from picture to slot: a clip with its own burned captions low, in the middle and at the top."""
    from rushes.stages.captions import _lift_for_broll_text

    span = _drawn_clip(tmp_path, [(y, 44 / H) for y in rows])
    cues = [placed(10.2, 11.8)]
    assert _lift_for_broll_text(cues, [span], [], None, CFG, W, H) == "tesseract"
    assert cues[0]["slot"] == slot, cues[0]
    assert (cues[0]["text_overlap"] == 0) == (slot != "bottom")
