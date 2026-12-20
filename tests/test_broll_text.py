"""#194: captions over B-roll text (a year counter, chart axes) are lifted clear of it."""

from PIL import Image

from rushes.broll_text import MAX_LIFT, lift_for_text, sample_offsets, span_text, text_in_frame, text_overlap
from rushes.captions_place import cue_box
from rushes.stages.qa import caption_broll_text_gate

CFG = {"size": 0.05, "position": 0.915, "outline": 0.05, "shadow": 0.06, "bold": True, "box": 0.0, "lines": 2}
W, H = 1920, 1080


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
    monkeypatch.setattr(bt, "span_text", lambda s, read, ocr: {0: [b for _, b, _ in AXIS]})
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
