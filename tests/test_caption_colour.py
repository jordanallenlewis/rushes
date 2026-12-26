"""#998: a highlighted word is measured with its own colour against the picture under it, and captions keep clear of what a
data clip draws. From drawn charts through the captions stage and libass to the qa gates."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pysubs2
import pytest
from PIL import Image, ImageDraw, ImageFont

from rushes import caption_colour as cc
from rushes import caption_scrim as cs
from rushes.broll_text import MAX_LIFT, TOP_THIRD, lift_for_text
from rushes.captions_place import cue_box
from rushes.fonts import BOLD
from rushes.screen import tesseract_available
from rushes.stages.captions import active_colour, build_subs, plain_words, word_colours, word_look
from rushes.stages.qa import caption_alignment_errors, caption_legibility_check

from .conftest import has_ffmpeg

W, H = 1920, 1080
GOLD, YELLOW, DARK = "#FFD34D", (255, 212, 0), (24, 26, 32)
CAP = {
    "place": "band",
    "highlight": "spoken",
    "position": 0.879,
    "size": 0.078,
    "lines": 1,
    "max_chars": 32,
    "bold": True,
    "outline": 0.05,
    "shadow": 0.0,
    "box": 0.0,
    "halo_above": 255,
    "scrim": "off",
}
WORDS = [[10.4, 10.8, "most"], [10.8, 11.2, "heat"], [11.2, 11.6, "went"], [11.6, 12.0, "into"], [12.0, 12.5, "oceans."]]
TEXT = " ".join(w[2] for w in WORDS)
needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
needs_ocr = pytest.mark.skipif(not (has_ffmpeg() and tesseract_available()), reason="needs ffmpeg and tesseract")


def ground(colour, w=320, h=180) -> np.ndarray:
    return np.full((h, w, 3), colour, np.uint8)


def pictures(rgb):
    """``frame_at`` as `caption_scrim.picture_sampler` gives it in colour, of one still picture."""
    frame_at = lambda t: np.rint(rgb @ cs.LUMA).astype(np.uint8)  # noqa: E731
    frame_at.colour = lambda t: rgb
    return frame_at


def cue(**kw) -> dict:
    c = {"t0": 10.4, "t1": 12.6, "lines": [TEXT]}
    return (
        c | {"box": list(cue_box(c, CAP["position"], CAP, W, H)), "baseline": CAP["position"], "cx": 0.5, "style": "plain"} | kw
    )


def check(rgb, c, cap=CAP, brand=None, paint=None):
    colours = paint if paint is not None else word_colours(cap, brand or {}, False)
    return caption_legibility_check(
        [c], pictures(rgb), [], 0.12, 3.0, edge_contrast=18.0, look=word_look(cap, brand or {}, H), colours=lambda _c: colours
    )


# ------------------------------------------------------------------------------------------------ the measure
@pytest.mark.parametrize(
    ("under", "reads"),
    [
        ((255, 212, 0), False),  # yellow
        ((255, 193, 7), False),  # amber
        ((255, 165, 0), False),  # orange
        ((255, 152, 0), False),  # the orange of many charts
        ((205, 220, 57), False),  # lime
        ((253, 231, 37), False),  # the bright end of a map's colour scale
        ((249, 115, 22), True),  # a deep orange
        ((255, 255, 255), True),
        ((128, 128, 128), True),
        ((77, 208, 225), True),  # light blue: as bright as gold, and plainly another colour
        ((224, 172, 105), True),  # skin
        ((255, 225, 170), True),  # cream: a white word stands out no better there, so nothing is won without the highlight
        ((245, 222, 179), True),  # wheat
        ((230, 205, 160), True),  # sand
        ((210, 180, 140), True),  # a tan wall
        ((250, 210, 130), False),  # a wall in yellow light: white is three times as far from it as gold
        (DARK, True),
    ],
)
def test_a_gold_word_is_judged_by_the_colour_under_it(under, reads):
    ok, info = check(ground(under), cue())
    assert ok is reads, info
    if not reads:
        (bad,) = info["illegible"]
        assert bad["word_colour"] == GOLD and bad["close"] >= cc.CLOSE_SHARE and "contrast" in bad and "busy" in bad


def test_the_outline_no_longer_hides_the_fault_and_the_plain_colour_repairs_it():
    """The white words have a dark outline and pass on yellow; the gold one did too, unmeasured."""
    assert check(ground(YELLOW), cue(), paint=[])[0] is True
    assert check(ground(YELLOW), cue())[0] is False


def test_the_worst_word_counts_wherever_it_stands():
    """One yellow bar under the last word: every word is highlighted once, that one too."""
    rgb = ground(DARK)
    x0, _y, w, _h = cue()["box"]
    right = int((x0 + w) * 320)
    rgb[:, right - 40 : right - 8] = YELLOW
    assert check(rgb, cue())[0] is False
    thin = ground(DARK)
    thin[:, right - 40 : right - 37] = YELLOW  # a thin line behind a word hides nothing
    assert check(thin, cue())[0] is True


def test_a_scrim_or_a_box_behind_the_words_counts():
    assert check(ground(YELLOW), cue(scrim=0.55))[0] is True
    assert check(ground(YELLOW), cue(scrim=0.55, scrim_t0=10.4, scrim_t1=11.0))[0] is False  # it is gone by the middle
    assert check(ground(YELLOW), cue(), CAP | {"box": 0.7})[0] is True


def test_every_painted_colour_is_measured_with_its_own():
    brand = {"accent_color": "#38BDF8"}
    assert check(ground((60, 190, 250)), cue(), brand=brand)[0] is False  # a blue brand on blue
    assert check(ground(YELLOW), cue(), brand=brand)[0] is True
    both = CAP | {"highlight": "both", "keyword_colour": "#7CFC8A"}
    assert word_colours(both, {}, True) == [active_colour({}), "#7CFC8A"] and word_colours(both, {}, False) == [GOLD]
    assert check(ground((120, 250, 140)), cue(), paint=word_colours(both, {}, True))[0] is False
    assert word_colours(CAP | {"highlight": "none"}, {}, True) == []
    assert word_colours(CAP | {"highlight": "keywords"}, {}, False) == []
    assert word_colours(CAP | {"show": "word"}, {}, False) == []  # one word at a time, in the text colour


# ------------------------------------------------------------------------------------------------ the captions stage
def test_a_caption_over_its_own_colour_keeps_the_plain_one_and_the_timing_check_still_works():
    act = cs.composite_activity(pictures(ground(YELLOW)), [])
    look, limits = word_look(CAP, {}, H), (0.12, 3.0)
    p = cue()
    why = plain_words(p, [GOLD], look, act, limits)
    assert why["word_colour"] == GOLD
    assert plain_words(p, [GOLD], look, cs.composite_activity(pictures(ground(DARK)), []), limits) is None
    assert plain_words(p, [], look, act, limits) is None and plain_words(p, [GOLD], look, None, limits) is None

    cfg = {"captions": CAP, "brand": {}}
    lit, plain = (build_subs([WORDS], cfg, W, H, [q]) for q in (p, p | {"highlight": "plain"}))
    gold = "&H004DD3FF&"
    assert gold in "".join(e.text for e in lit) and gold not in "".join(e.text for e in plain)
    assert [(e.start, e.end, e.plaintext) for e in lit] == [(e.start, e.end, e.plaintext) for e in plain]
    kept = [(p["t0"], True)]
    assert caption_alignment_errors(plain, WORDS, GOLD, True, plain=kept) == []
    assert caption_alignment_errors(plain, WORDS, GOLD, True)  # a highlight that is missing without a reason is a fault
    assert caption_alignment_errors(lit, WORDS, GOLD, True, plain=kept)  # and so is one that should not be there
    late = [[a + 0.5, b + 0.5, w] for a, b, w in WORDS]
    assert caption_alignment_errors(plain, late, GOLD, True, plain=kept)  # the times are still checked


def test_marked_words_stay_plain_too():
    cap = CAP | {"highlight": "keywords", "accent_words": ["heat"]}
    texts = [build_subs([WORDS], {"captions": cap, "brand": {}}, W, H, [q])[0].text for q in (cue(), cue(highlight="plain"))]
    assert "&H004DD3FF&" in texts[0] and "\\1c" not in texts[1]


# ------------------------------------------------------------------------------------------------ what a clip draws
def bars(tops, x0=0.12, colour=YELLOW, base=0.96) -> Image.Image:
    """A bar chart on a flat dark ground: bars from ``base`` up to each height in ``tops``, thin gray grid lines."""
    img = Image.new("RGB", (W, H), DARK)
    d = ImageDraw.Draw(img)
    for y in range(1, 10):
        d.line([(0.08 * W, y * H / 10), (0.94 * W, y * H / 10)], fill=(58, 60, 66), width=2)
    step = (0.92 - x0) / len(tops)
    for k, top in enumerate(tops):
        d.rectangle([(x0 + k * step) * W, top * H, (x0 + (k + 0.8) * step) * W, base * H], fill=colour)
    return img


def test_what_a_clip_draws_is_told_from_its_ground():
    f = np.asarray(bars([0.7] * 6).resize((640, 360)))
    mask = cc.drawn_part([f])
    assert cc.covered(mask, (0.13, 0.8, 0.05, 0.1)) > 0.95  # a bar
    assert cc.covered(mask, (0.1, 0.05, 0.8, 0.5)) < 0.005  # the grid above the bars is no drawing
    curve = Image.new("RGB", (W, H), (250, 250, 250))
    ImageDraw.Draw(curve).line([(0, 0.9 * H), (W, 0.8 * H)], fill=(220, 40, 40), width=8)
    assert cc.covered(cc.drawn_part([np.asarray(curve.resize((640, 360)))]), (0.3, 0.75, 0.4, 0.2)) > cc.CLOSE_SHARE / 20
    grown = cc.drawn_part([np.asarray(bars([t] * 6).resize((640, 360))) for t in (0.9, 0.5)])
    assert cc.covered(grown, (0.13, 0.55, 0.05, 0.1)) > 0.95  # a bar that grows counts at its tallest


def test_footage_and_a_map_that_fills_the_frame_have_no_ground():
    rng = np.random.default_rng(2)
    assert cc.drawn_part([rng.integers(0, 255, (180, 320, 3), dtype=np.uint8)]) is None
    sky = np.tile(np.linspace(60, 220, 180)[:, None, None], (1, 320, 3)).astype(np.uint8)
    assert cc.drawn_part([sky]) is None and cc.drawn_part([]) is None


SPAN = [{"out0": 10.0, "out1": 14.0}]


def choose(tops, text=(), whole=(), overlays=(), t=(10.4, 12.6), **chart):
    mask = cc.drawn_part([np.asarray(bars(tops, **chart).resize((640, 360)))])
    p = cue(t0=t[0], t1=t[1])
    lift_for_text(
        [p], SPAN, {0: list(text)}, lambda a, b: list(overlays), CAP, W, H, lambda k: [*text, *whole], drawn=lambda k: mask
    )
    return p


def test_captions_keep_clear_of_the_drawn_part():
    p = choose([0.86] * 6)  # low bars: just above them
    assert p["slot"] == "lifted" and p["lifted"] == "broll_data" and "draws" in p["slot_why"]
    assert p["box"][1] + p["box"][3] <= 0.87 and CAP["position"] - p["baseline"] <= MAX_LIFT
    p = choose([0.45] * 6)  # tall bars: the top
    assert p["slot"] == "top" and p["box"][1] + p["box"][3] <= TOP_THIRD
    p = choose([0.45] * 6, x0=0.12, base=0.6)  # nothing drawn under the captions: they stay
    assert p["slot"] == "bottom" and "warning" not in p and "lifted" not in p


def test_with_the_drawing_everywhere_the_text_of_the_clip_still_decides():
    p = choose([0.05] * 6)
    assert p["slot"] == "bottom" and "no other place is clear" in p["slot_why"] and "warning" not in p
    axis = [(0.2 + 0.1 * k, 0.9, 0.03, 0.02) for k in range(6)]
    p = choose([0.05] * 6, text=axis)  # clear of the numbers at least, as over any clip
    assert p["slot"] == "lifted" and p["lifted"] == "broll_text" and p["text_overlap"] == 0
    p = choose([0.45] * 6, whole=[(0.3, 0.1, 0.4, 0.05)])  # a title at the top: that is no free place
    assert p["slot"] == "bottom"
    p = choose([0.45] * 6, overlays=[(0.3, 0.0, 0.4, 0.2)])  # nor under the speaker's card
    assert p["slot"] == "bottom"
    p = choose([0.45] * 6, t=(13.0, 15.0))  # nor for a caption that runs on over the speaker
    assert p["slot"] == "bottom"


def test_a_flat_panel_is_the_best_place_for_captions_and_no_drawing():
    """A white page with a dark lower third: the captions stay on it, they do not go to the white page."""
    page = Image.new("RGB", (W, H), (250, 250, 250))
    d = ImageDraw.Draw(page)
    d.rectangle([0, 0.72 * H, W, H], fill=(16, 32, 72))
    d.rectangle([0.2 * W, 0.2 * H, 0.4 * W, 0.6 * H], fill=(200, 40, 40))
    mask = cc.drawn_part([np.asarray(page.resize((640, 360)))])
    p = cue()
    assert cc.covered(mask, tuple(p["box"])) == 0 and cc.covered(mask, (0.25, 0.3, 0.1, 0.2)) == 1
    assert lift_for_text([p], SPAN, {0: []}, lambda a, b: [], CAP, W, H, lambda k: [], drawn=lambda k: mask) == 0


def test_an_area_under_a_curve_is_data_also_when_it_fills_the_width():
    area = Image.new("RGB", (W, H), DARK)
    ImageDraw.Draw(area).polygon([(0, H), (0, 0.75 * H), (W, 0.6 * H), (W, H)], fill=YELLOW)
    assert cc.covered(cc.drawn_part([np.asarray(area.resize((640, 360)))]), tuple(cue()["box"])) > 0.95


@needs_ffmpeg
def test_only_a_chart_counts_as_one_whatever_it_is_called(tmp_path):
    """A clip declared as data counts, and so does one full of fine detail; plain footage on a flat ground does not."""
    from rushes.stages.captions import _drawn_in

    plain = clip_of(tmp_path / "plain.mp4", bars([0.6] * 3))
    dense = bars([0.6] * 3)
    font = ImageFont.truetype(str(BOLD), 30)
    for k in range(56):
        at = ((0.1 + 0.11 * (k % 8)) * W, (0.05 + 0.07 * (k // 8)) * H)
        ImageDraw.Draw(dense).text(at, "1995 +2.4", font=font, fill=(255, 255, 255))
    full = clip_of(tmp_path / "dense.mp4", dense)
    span = {"out0": 0.0, "out1": 4.0, "clip": str(plain), "kind": "footage", "ease": "linear"}
    kinds = [span, span | {"kind": "data"}, span | {"ease": "smooth"}, span | {"clip": str(full)}, span | {"clip": "gone.mp4"}]
    drawn = _drawn_in(kinds)
    assert [drawn(k) is not None for k in range(5)] == [False, True, True, True, False]


def test_a_halo_does_not_count_as_an_outline():
    rng = np.random.default_rng(5)
    noise = np.where(rng.random((180, 320, 1)) > 0.5, 255, 0).astype(np.uint8).repeat(3, axis=2)
    look = word_look(CAP, {}, H)
    gray = noise[..., 0]
    assert look.fault(gray, noise, cue(style="halo"), GOLD, 0.0, 0.12, 3.0)["contrast"] < 3
    assert look.fault(gray, noise, cue(), GOLD, 0.0, 0.12, 3.0) is None


def test_only_a_caption_within_the_chart_is_raised_off_its_bars():
    p = choose([0.86] * 6, t=(13.0, 15.0))  # it runs on over the speaker, whose face may be up there
    assert p["slot"] == "bottom" and "warning" not in p


def test_a_place_free_of_one_chart_is_not_on_the_text_of_the_next_clip():
    mask = cc.drawn_part([np.asarray(bars([0.86] * 6).resize((640, 360)))])
    line = [(0.3, 0.75, 0.4, 0.04)]
    p = cue()
    two = [{"out0": 10.0, "out1": 11.4}, {"out0": 11.4, "out1": 14.0}]
    lift_for_text([p], two, {0: line, 1: []}, lambda a, b: [], CAP, W, H, lambda k: [], drawn=lambda k: mask if k else None)
    assert p["text_overlap"] == 0


# ------------------------------------------------------------------------------------------------ from the clip to the picture
def clip_of(path: Path, img: Image.Image, title: str = "") -> Path:
    if title:
        ImageDraw.Draw(img).text(
            (W / 2, 0.09 * H), title, font=ImageFont.truetype(str(BOLD), 54), fill=(240, 240, 240), anchor="mm"
        )
    img.save(path.with_suffix(".png"))
    cmd = ["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", str(path.with_suffix(".png")), "-t", "4", "-r", "10"]
    subprocess.run([*cmd, "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


def type_doc(large, said) -> dict:
    """work/type.json with these blocks of large type."""
    groups = [
        {"id": f"type:{w0}", "scene": "s", "sentence": 0, "w0": w0, "w1": w1, "f0": f0, "f1": f1, "box": list(box), "clear": 0.0}
        | {"t0": f0 / 30, "t1": said[w1][1], "at": f0 / 30}
        | {"words": [{"w": w0, "text": "x", "f": f0, "level": "big", "line": 0, "x": 0.1, "y": 0.5, "width": 0.5, "size": 0.2}]}
        for w0, w1, f0, f1, box in large
    ]
    return {"where": "key", "reason": None, "scenes": [], "groups": groups, "skipped": []}


def run_stage(tmp_path, chart: Image.Image, title="", kind="data", large=(), until=14.0, **values):
    """The captions stage over 14 s of a gray speaker picture with a B-roll clip of ``chart`` from 10 s ``until`` 14 s, and
    the qa families on what it wrote (``large``: blocks of large type as (first word, last word, first frame, end, box)) -> (captions.json, the picture with the captions burned in at 11 s, the qa run)."""
    import soundfile as sf

    from rushes.artifacts import read_artifact, write_artifact
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.render.compose import ass_filter
    from rushes.stages import qa
    from rushes.stages.captions import captions

    prof = load("talking-head", hardware="cpu")
    prof.values.update({"render.width": W, "render.height": H, "captions.accent_numbers": False} | values)
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    take = tmp_path / "take.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x606060:s=320x180:r=30:d=14",
            "-pix_fmt",
            "yuv420p",
            str(take),
        ],
        check=True,
    )
    clip = clip_of(tmp_path / "chart.mp4", chart, title)
    said = [[1.0, 1.4, "We"], [1.4, 1.8, "looked."], *WORDS]
    write_artifact(ctx.w("words.json"), "words", [{"i": i, "w": w, "t0": a, "t1": b} for i, (a, b, w) in enumerate(said)])
    piece = {"rush": "main", "src0": 0.0, "src1": 14.0, "out0": 0.0, "out1": 14.0, "f0": 0, "f1": 420}
    edl = {
        "engine": "words",
        "fps": 30.0,
        "out_fps": 30.0,
        "runtime": 14.0,
        "source": str(take),
        "source_duration": 14.0,
        "pieces": [piece],
    }
    edl |= {"cut_sentences": [], "kept_sentences": [0], "chapters": [], "topic": "", "reject": [], "warnings": []}
    write_artifact(ctx.w("edl.json"), "edl", edl)
    write_artifact(
        ctx.w("ingest.json"), "ingest", {"main": str(take), "duration": 14.0, "fps": 30.0, "width": 320, "height": 180}
    )
    span = {
        "id": "broll:0123456789",
        "key": [],
        "insert": "chart",
        "phrase": "",
        "src": 10.0,
        "f0": 300,
        "f1": round(30 * until),
        "kind": kind,
    }
    span |= {
        "out0": 10.0,
        "out1": until,
        "layout": "screen",
        "playback": "restart",
        "overrun": "hold",
        "reason": "",
        "clip": str(clip),
    }
    write_artifact(ctx.w("broll.json"), "broll", {"spans": [span]})
    if large:
        prof.values["graphics.type"] = {"where": "key"}
        write_artifact(ctx.w("type.json"), "type", type_doc(large, said))
    sf.write(ctx.w("voice.wav"), np.zeros(16000 * 14, np.float32), 16000)
    captions(ctx)
    ass = ctx.w("captions.ass")
    shot = tmp_path / "shot.png"
    vf = "setpts=PTS+10/TB," + ass_filter(ass, str(BOLD.parent))
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-vf", vf + ",select=gte(t\\,11)", "-frames:v", "1", str(shot)],
        check=True,
    )
    r = qa.QARun(ctx=ctx, Q={}, master=take, probe={})
    r._arts["out/master.json"] = {"captions_burned": True}
    cj = read_artifact(ctx.w("captions.json"), "captions")
    qa.caption_legibility_family(r)
    qa.caption_policy_gate(r, cj)
    qa.caption_band_family(r)
    qa.caption_broll_text_gate(r, cj)
    return cj, np.asarray(Image.open(shot).convert("RGB")), r


def ink(shot: np.ndarray, box, colour, within=12) -> int:
    x, y, w, h = box
    reg = shot[int(y * H) : int((y + h) * H), int(x * W) : int((x + w) * W)].astype(int)
    return int((np.abs(reg - np.array(colour)).max(axis=2) <= within).sum())


GATES = ("caption_legibility", "caption_alignment", "caption_band", "caption_broll_text")


@needs_ocr
def test_a_yellow_area_under_a_gold_word_is_burned_in_the_plain_colour(tmp_path):
    """The fault as seen: a map in yellow and orange that fills the frame, a gold word on it."""
    full = Image.new("RGB", (W, H), YELLOW)
    ImageDraw.Draw(full).rectangle([0, 0, W / 2, H], fill=(255, 165, 0))
    cj, shot, r = run_stage(tmp_path, full)
    calm, over = cj["placement"]["cues"]
    assert "highlight" not in calm and over["highlight"] == "plain" and over["highlight_why"]["word_colour"] == GOLD
    assert cj["placement"]["highlight_plain"] == 1 and over["slot"] == "bottom"
    assert ink(shot, over["box"], cc.rgb_of(GOLD)) == 0 and ink(shot, over["box"], (255, 255, 255)) > 5000
    assert {g: r.gates[g] for g in GATES} == dict.fromkeys(GATES, True), r.info
    events = [e for e in pysubs2.load(str(tmp_path / "run/work/captions.ass")) if e.layer == 1]
    assert any("&H004DD3FF&" in e.text for e in events if e.start < 5000)  # over the speaker the highlight stays


@needs_ocr
def test_on_a_cream_wall_the_highlight_stays_and_the_check_agrees(tmp_path):
    cj, shot, r = run_stage(tmp_path, Image.new("RGB", (W, H), (255, 225, 170)), kind="footage")
    over = cj["placement"]["cues"][1]
    assert "highlight" not in over and cj["placement"]["highlight_plain"] == 0
    assert ink(shot, over["box"], cc.rgb_of(GOLD)) > 1000
    assert {g: r.gates[g] for g in GATES} == dict.fromkeys(GATES, True), r.info


@needs_ocr
@pytest.mark.parametrize(("faces", "slot"), [([(0.42, 0.08, 0.16, 0.3)], "bottom"), ([], "top")])
def test_the_stage_looks_for_faces_before_it_sends_a_caption_to_the_top(tmp_path, monkeypatch, faces, slot):
    """From the profile's face finder to ``captions.json``: rows of text on a wall, with and without a face at the top."""
    from rushes.engines.select import Engines

    from .test_broll_text import ROWS, _Finder, wall

    finder = _Finder(tmp_path, faces)
    monkeypatch.setattr(Engines, "select", lambda self, family, **kw: finder.select(family))
    img = wall()
    font = ImageFont.truetype(str(BOLD), 44)
    for y in ROWS:
        ImageDraw.Draw(img).text((W / 2, y * H), "Heat waves by region", font=font, fill=(240, 240, 240), anchor="mm")
    cj, _shot, r = run_stage(tmp_path, img, kind="footage")
    over = cj["placement"]["cues"][1]
    assert over["slot"] == slot and ("a face is at the top" in over["slot_why"]) == bool(faces), over
    assert {g: r.gates[g] for g in GATES} == dict.fromkeys(GATES, True), r.info


@needs_ocr
def test_over_a_chart_the_caption_moves_to_a_free_place_and_keeps_its_highlight(tmp_path):
    cj, shot, r = run_stage(tmp_path, bars([0.42, 0.5, 0.4, 0.45, 0.55, 0.4]))
    over = cj["placement"]["cues"][1]
    assert over["slot"] == "top" and over["lifted"] == "broll_data" and "highlight" not in over
    assert cj["placement"]["data_lifted"] == 1
    assert ink(shot, over["box"], cc.rgb_of(GOLD)) > 1000  # one gold word on the dark ground
    assert {g: r.gates[g] for g in GATES} == dict.fromkeys(GATES, True), r.info


@needs_ocr
@pytest.mark.parametrize(
    ("words", "until", "slot"),
    [((0, 1), 330, "bottom"), ((0, 1), 311, "top"), ((2, 3), 345, "top")],
    ids=["still up", "gone before the caption", "the caption's own words"],
)
def test_no_caption_is_printed_across_the_large_spoken_words(tmp_path, words, until, slot):
    """The sentence before stands there as large type while the next caption begins. The caption's own large words are no
    obstacle: its line shows only when they are gone."""
    box = [0.07, 0.09, 0.86, 0.46]
    chart = bars([0.42, 0.5, 0.4, 0.45, 0.55, 0.4])
    cj, _shot, r = run_stage(tmp_path, chart, large=[(*words, 300, until, box)])
    over = cj["placement"]["cues"][1]
    assert over["slot"] == slot, over
    assert ("large spoken words" in over["slot_why"]) == (slot == "bottom")
    assert (over["box"][1] < box[1] + box[3]) == (slot == "top")
    if words == (2, 3):  # no line while its words are shown large
        assert [10.0, 11.5] == pytest.approx([min(a for a, _ in cj["aside"]), max(b for _, b in cj["aside"])], abs=0.5)
    assert r.gates["caption_band"] is True and r.gates["caption_broll_text"] is True, r.info


@needs_ocr
def test_the_end_of_a_line_that_runs_on_keeps_off_the_large_words(tmp_path):
    """The clip ends inside the last word: with ``max_late`` the line goes on over the speaker, where its own last words
    stand large, and that end does not step aside."""
    large = [(5, 6, 348, 390, [0.07, 0.09, 0.86, 0.46])]
    chart = bars([0.42, 0.5, 0.4, 0.45, 0.55, 0.4])
    cj, _shot, _r = run_stage(tmp_path, chart, large=large, until=12.4, **{"captions.max_late": 0.25})
    ends = [e for e in pysubs2.load(str(tmp_path / "run/work/captions.ass")) if e.layer == 1 and e.start >= 12390]
    assert ends and cj["placement"]["cues"][1]["slot"] == "bottom"


def test_the_large_words_that_a_line_meets_are_found():
    from rushes.stages.captions import large_boxes

    spans, frames = [(0, 1), (2, 4), None], [(0, 30, []), (40, 80, []), (82, 120, [])]
    group = lambda w0, w1, f0, f1: {"w0": w0, "w1": w1, "f0": f0, "f1": f1, "box": [0.1, 0.3, 0.5, 0.2], "words": []}  # noqa: E731
    meets = lambda k, g, tails=(): bool(large_boxes(k, spans, frames, dict(tails), [g], 2))  # noqa: E731
    before = group(0, 1, 5, 45)
    assert not meets(0, before) and meets(1, before) and not meets(2, before)
    assert not meets(1, group(0, 1, 5, 40)) and not meets(1, group(4, 9, 50, 60))  # gone in time; its own words
    assert meets(1, group(9, 9, 81, 90)) and not meets(1, group(9, 9, 82, 90))  # it may last until the next one starts
    assert meets(2, group(5, 6, 82, 90))  # a line whose words are not known does not step aside
    ends = group(0, 1, 5, 36)  # the end of the first line, over the next picture, stands where the second one goes
    assert not meets(1, ends) and meets(1, ends, {0: (30, 38)}) and not meets(1, ends, {0: (36, 38)})
    own = group(5, 6, 121, 130)  # the last line has no next place: its end runs on in its own
    assert not meets(2, own) and meets(2, own, {2: (120, 126)})
    for first, up in (("Über", 0.1), ("år", 0.1), ("E\u0301lan", 0.1), ("it’s", 0.0)):  # the marks stand above the block
        words = [{"text": first, "line": 0, "size": 0.2}, {"text": "É", "line": 1, "size": 0.3}]
        (box,) = large_boxes(1, spans, frames, {}, [before | {"words": words}], 2)
        assert box == pytest.approx([0.1, 0.3 - up, 0.5, 0.2 + up]), first


@needs_ocr
def test_with_no_free_place_over_the_chart_the_word_stays_plain(tmp_path):
    cj, _shot, r = run_stage(tmp_path, bars([0.3, 0.4, 0.3, 0.35, 0.3, 0.4]), title="Heat stored by region")
    over = cj["placement"]["cues"][1]
    assert over["slot"] == "bottom" and over["highlight"] == "plain"
    assert {g: r.gates[g] for g in GATES} == dict.fromkeys(GATES, True), r.info


@needs_ffmpeg
def test_the_gate_finds_the_fault_in_a_track_without_the_repair(tmp_path, monkeypatch):
    from rushes.stages import captions as stage

    monkeypatch.setattr(stage, "plain_words", lambda *a, **k: None)
    _cj, _shot, r = run_stage(tmp_path, Image.new("RGB", (W, H), YELLOW))
    assert r.gates["caption_legibility"] is False
    assert r.info["caption_legibility"]["illegible"][0]["word_colour"] == GOLD


@needs_ffmpeg
def test_one_reading_of_the_picture_gives_gray_and_colour(tmp_path):
    clip = clip_of(tmp_path / "c.mp4", bars([0.6] * 5))
    spans = [{"out0": 0.0, "out1": 4.0, "clip": str(clip)}]
    gray = cs.picture_sampler([1.0], spans, None, lambda t: None, 2.0, 320)
    both = cs.picture_sampler([1.0], spans, None, lambda t: None, 2.0, 320, True)
    assert both.colour(1.0).shape == (90, 160, 3) and both(1.0).dtype == np.uint8
    assert np.abs(gray(1.0).astype(int) - both(1.0).astype(int)).mean() < 6
    assert both.colour(9.0) is None and both(9.0) is None


def test_the_first_word_after_large_type_may_be_lit_from_the_pause_before_it():
    """The caption came back a little before its word, as in every caption, and the check knew no word before it."""
    import pysubs2

    words = [[0.0, 0.5, "Large."], [1.0, 1.4, "Small."]]
    subs = pysubs2.SSAFile()
    text = "{\\an2}{\\1c&H004DD3FF&}Small.{\\1c&H00FFFFFF&}"
    subs.append(pysubs2.SSAEvent(start=800, end=1500, layer=1, text=text))
    assert caption_alignment_errors(subs, words, GOLD, True, aside=[[0.0, 0.8]]) == []
    subs[0].start = 600  # further than any sound before its letter
    assert caption_alignment_errors(subs, words, GOLD, True, aside=[[0.0, 0.6]])
