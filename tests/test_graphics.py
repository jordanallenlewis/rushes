"""graphics: HTML templates rendered as alpha clips by a pinned, telemetry-free HyperFrames (DESIGN 10.13, ADR 0008)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes import overlays, tools
from rushes.artifacts import read_artifact, write_artifact
from rushes.engines.graphics import BUNDLED_FONTS, GRAPHICS, GraphicsReq, fake_engine, prepare_project
from rushes.media import count_frames, probe, video_stream
from rushes.pipeline import LAYERS, STAGE_NAMES, load_stages, run_stage
from rushes.templates import BUILTIN_DIR, resolve
from rushes.templates.lint import lint_template

from .conftest import has_ffmpeg

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
GOLDEN = Path(__file__).parent / "golden"
FPS = 30.0
KINDS = (
    "lower-third", "link-card", "chapter-card", "end-card", "source-card", "subscribe", "title-card", "stat-card", "phrase-card",
    "quote-card",
)  # fmt: skip


@pytest.fixture
def fake_graphics():
    eng = fake_engine()
    GRAPHICS.register(eng)
    yield eng
    GRAPHICS._engines.pop(eng.manifest.id, None)  # noqa: SLF001


def _copy(name: str, tmp_path: Path) -> Path:
    dst = tmp_path / name.replace("/", "-")
    shutil.copytree(resolve(name), dst)
    return dst


# ------------------------------------------------------------------------------------------------- template lint
def _builtin_templates(base: Path = BUILTIN_DIR) -> list[str]:
    """Every built-in ``<kind>/<style>`` folder (the engine's ``_runtime`` aside)."""
    return sorted(
        f"{k.name}/{s.name}"
        for k in base.iterdir()
        if k.is_dir() and not k.name.startswith("_")
        for s in k.iterdir()
        if s.is_dir()
    )


@pytest.mark.parametrize("name", _builtin_templates())
def test_builtin_templates_lint_clean(name):
    assert lint_template(BUILTIN_DIR / name) == []


def test_lower_third_bar_is_a_second_style_with_neutral_text(ctx_factory):
    from rushes.stages.graphics import cues
    from rushes.templates import load_spec

    bar, clean = load_spec(resolve("lower-third/bar")), load_spec(resolve("lower-third/clean"))
    assert bar["kind"] == "lower-third" and bar["name"] == "lower-third/bar"
    assert {k: v["default"] for k, v in bar["params"].items()} == {k: v["default"] for k, v in clean["params"].items()}
    assert bar["box"] != clean["box"]  # a different look, not a copy
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    lt = {"template": "lower-third/bar", "at": "first_sentence", "title": "A name", "subtitle": "A role"}
    (cue,) = cues(_ctx(ctx_factory, sentences=sents, runtime=12.0, **{"graphics.lower_third": lt}))
    assert cue["template"] == "lower-third/bar" and cue["size"] == (bar["box"]["w"], bar["box"]["h"])


def test_template_lint_covers_every_style_folder(tmp_path):
    """A new style folder is linted without being listed anywhere, and one with a network reference fails."""
    assert {f"{k}/clean" for k in KINDS} <= set(_builtin_templates())
    base = tmp_path / "templates"
    shutil.copytree(BUILTIN_DIR / "lower-third" / "clean", base / "lower-third" / "remote")
    (base / "_runtime").mkdir()
    html = base / "lower-third" / "remote" / "index.html"
    html.write_text(html.read_text().replace("</body>", '<img src="http://cdn.example.com/logo.png"></body>'))
    assert _builtin_templates(base) == ["lower-third/remote"]
    assert any("remote URL http://cdn.example.com/logo.png" in e for e in lint_template(base / "lower-third" / "remote"))


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize("opening", [True, False])
def test_card_motion_starts_with_text(tmp_path, opening):
    from rushes.engines.graphics import prepare_project

    template = resolve("title-card/clean" if opening else "stat-card/clean")
    req = GraphicsReq(template, {"title": "Test"}, 3, 30000 / 1001, 640, 240, start_settled=opening)
    project = tmp_path / "card"
    prepare_project(req, project)
    # Run the shipped seek handler with a surface, rule and title.
    script = """
    global.window = {addEventListener() {}};
    const parts = ["heavy", "light", "heavy"].map((weight, i) => ({
        style: {}, querySelector: () => null, getAttribute: () => weight,
        hasAttribute: key => key === "data-surface" && i === 0
    }));
    global.document = {documentElement: {style: {setProperty() {}}}, querySelector: () => null,
        querySelectorAll: selector => selector === "[data-part]" ? parts : []};
    require("./vars.js");
    require("./rushes-motion.js");
    console.log(JSON.stringify(parts.map(p => p.style)));
    """
    parts = json.loads(subprocess.check_output(["node", "-e", script], cwd=project))
    assert all(p["visibility"] == "visible" for p in parts)
    assert all((p["filter"] == "none") == opening for p in parts)


def test_template_lint_rejects_remote_url(tmp_path):
    d = _copy("lower-third/clean", tmp_path)
    html = d / "index.html"
    html.write_text(html.read_text().replace("</body>", '<img src="https://cdn.example.com/logo.png"></body>'))
    errs = lint_template(d)
    assert any("remote" in e and "https://cdn.example.com/logo.png" in e for e in errs), errs

    d2 = _copy("lower-third/clean", tmp_path / "b")
    css = "<style>@font-face { font-family: X; src: url(http://fonts.example.org/x.woff2); }</style></head>"
    (d2 / "index.html").write_text((d2 / "index.html").read_text().replace("</head>", css))
    assert any("remote" in e for e in lint_template(d2))


def test_template_lint_rejects_linear_ease(tmp_path):
    d = _copy("lower-third/clean", tmp_path)
    spec = json.loads((d / "params.json").read_text())
    spec["motion"]["arrive"]["ease"] = "linear"
    (d / "params.json").write_text(json.dumps(spec))
    errs = lint_template(d)
    assert any("linear" in e and "arrive" in e for e in errs), errs

    d2 = _copy("lower-third/clean", tmp_path / "b")
    css = "<style>.x { background: linear-gradient(#000, #111); transition: transform 0.2s linear; }</style></head>"
    (d2 / "index.html").write_text((d2 / "index.html").read_text().replace("</head>", css))
    errs2 = lint_template(d2)
    assert len([e for e in errs2 if "linear" in e]) == 1, errs2  # the gradient is fine, the timing function is not

    d3 = _copy("lower-third/clean", tmp_path / "c")
    spec = json.loads((d3 / "params.json").read_text())
    spec["motion"]["exit"]["ease"] = "power4.out"  # an exit must mirror the arrival: power4.in
    spec["motion"]["weights"]["heavy"]["travel"] = 0.3  # over 12 % of the frame
    (d3 / "params.json").write_text(json.dumps(spec))
    errs3 = lint_template(d3)
    assert any("exit" in e and "power4.in" in e for e in errs3), errs3
    assert any("travel" in e for e in errs3), errs3


# ------------------------------------------------------------------------------------------------- cues and placement
def _ctx(ctx_factory, *, words=(), sentences=(), chapters=(), runtime=60.0, face=None, **values):  # noqa: ANN001
    from rushes.stages.cut import timeline

    vals = {"graphics.enabled": True, "graphics.engine": "graphics/fake", "render.width": 1280, "render.height": 720}
    vals |= {"stages.skip": [], "graphics.min_gap": 20.0, "graphics.hold": 5.0, "graphics.style": "clean"}
    vals |= {"graphics.link_cards": False, "graphics.chapter_cards": False, "graphics.links": {}}
    vals |= {"graphics.lower_third": {"template": "", "at": "first_sentence", "title": "", "subtitle": ""}}
    vals |= {"graphics.end_card": {"template": "", "title": "", "subtitle": ""}}
    ctx = ctx_factory(**{**vals, **values})
    main = ctx.take / "take.mp4"
    main.write_bytes(b"")
    ing = {"main": str(main), "cam": None, "audio_file": None, "duration": runtime, "width": 1280, "height": 720}
    ing |= {"fps": FPS, "codec": "h264", "rotation": 0, "audio_streams": 0, "offsets": {}, "warnings": []}
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    pieces = [{"src0": 0.0, "src1": runtime, "sids": [s["id"] for s in sentences]}]
    timeline(pieces, FPS)
    edl = {"engine": "words", "fps": FPS, "out_fps": FPS, "source": str(main), "pieces": pieces, "runtime": runtime}
    edl |= {"source_duration": runtime, "cut_sentences": [], "kept_sentences": [s["id"] for s in sentences]}
    edl |= {"chapters": list(chapters), "reject": [], "warnings": []}
    write_artifact(ctx.w("edl.json"), "edl", edl)
    write_artifact(ctx.w("words.json"), "words", list(words))
    write_artifact(ctx.w("sentences.json"), "sentences", list(sentences))
    if face is not None:
        rows = [
            {"t": float(t), "box": face, "score": 0.9, "yaw": 0.0, "pitch": 0.0, "frontal": True, "n": 1}
            for t in range(int(runtime))
        ]
        rush = {"rush": main.name, "offset": 0.0, "samples": len(rows), "size": [1280, 720], "face_engine": "face/fake"}
        rush |= {"face_reason": None, "faces": rows, "scenes": [], "activity": []}
        rush["face_stats"] = {"samples": len(rows), "found": 1.0, "present": 1.0, "median_box": face, "jitter": 0.0}
        rush["frontal"] = {"share": 1.0, "of_faces": 1.0, "yaw_max": 0.35, "pitch_max": 0.5}
        write_artifact(ctx.w("analysis.json"), "analysis", {"fps": 1.0, "width": 320, "rushes": {"main": rush}})
    return ctx


def _said(text: str, t0: float, step: float = 0.3) -> list[dict]:
    return [{"w": w, "t0": round(t0 + i * step, 3), "t1": round(t0 + i * step + 0.25, 3)} for i, w in enumerate(text.split())]


def test_link_card_once_per_link_and_min_gap(ctx_factory):
    from rushes.stages.graphics import cues

    words = (
        _said("see the example docs page", 5.0)
        + _said("and the sample repo too", 12.0)
        + _said("again the sample repo here", 30.0)
        + _said("the example docs once more", 40.0)
    )
    links = {
        "example docs": {"label": "Example docs", "url": "https://example.org/docs"},
        "sample repo": {"label": "Sample repo", "url": "https://example.org/repo"},
    }
    ctx = _ctx(ctx_factory, words=words, runtime=60.0, **{"graphics.link_cards": True, "graphics.links": links})
    got = [(c["params"]["label"], round(c["out0"], 2)) for c in cues(ctx) if c["kind"] == "link-card"]
    # example docs at 5.6 s; sample repo first said 7 s later (< min_gap), so its next mention (30.6 s); never twice
    assert got == [("Example docs", 5.6), ("Sample repo", 30.6)]
    for c in cues(ctx):
        assert "://" not in c["params"]["url"]  # shown without the scheme
        assert c["template"] == "link-card/clean"
        assert c["f1"] - c["f0"] == round(c["out1"] * FPS) - round(c["out0"] * FPS)  # on the output frame grid


def test_link_mention_that_cannot_show_does_not_use_up_the_link(ctx_factory, monkeypatch):
    from rushes.stages import graphics as gs

    real, calls = gs.load_spec, {"n": 0}

    def first_link_card_cannot_fit(d):  # noqa: ANN001
        spec = real(d)
        if spec["kind"] == "link-card":
            calls["n"] += 1
            if calls["n"] == 1:  # the first mention is skipped (its card cannot be shown)
                spec = {**spec, "hold": {"min": 59.0, "max": 60.0}}
        return spec

    monkeypatch.setattr(gs, "load_spec", first_link_card_cannot_fit)
    words = _said("see the example docs page", 5.0) + _said("the example docs again", 30.0)
    links = {"example docs": {"label": "Example docs", "url": "https://example.org/docs"}}
    ctx = _ctx(ctx_factory, words=words, runtime=60.0, **{"graphics.link_cards": True, "graphics.links": links})
    got = [round(c["out0"], 2) for c in gs.cues(ctx) if c["kind"] == "link-card"]
    assert got == [30.3]  # neither marked shown nor counted for min_gap by the skipped mention


def test_subscribe_uses_first_salient_sentence_end_after_twenty_percent(ctx_factory):
    from rushes.stages.graphics import cues

    sents = [
        {"id": 0, "t0": 17.0, "t1": 19.0, "text": "Setup."},
        {"id": 1, "t0": 22.0, "t1": 24.0, "text": "Useful, but not the key point."},
        {"id": 2, "t0": 27.0, "t1": 29.0, "text": "The first key point."},
        {"id": 3, "t0": 34.0, "t1": 36.0, "text": "A later key point."},
    ]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=100.0, **{"graphics.subscribe": True})
    ctx.w("salience.json").write_text(
        json.dumps({"sentences": [{"sid": 1, "score": 0.69}, {"sid": 2, "score": 0.8}, {"sid": 3, "score": 0.95}]})
    )
    got = [c for c in cues(ctx) if c["kind"] == "subscribe"]
    assert len(got) == 1
    assert got[0]["out0"] == pytest.approx(29.0)
    assert got[0]["out1"] == pytest.approx(32.0)
    assert got[0]["anchor"] == {"sid": 2}
    assert "salience 0.80" in got[0]["why"]


def test_subscribe_without_salience_snaps_thirty_percent_to_sentence_end(ctx_factory):
    from rushes.stages.graphics import cues

    sents = [
        {"id": 0, "t0": 22.0, "t1": 27.0, "text": "Before the target."},
        {"id": 1, "t0": 28.0, "t1": 31.0, "text": "Nearest the target."},
        {"id": 2, "t0": 38.0, "t1": 40.0, "text": "Later."},
    ]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=100.0, **{"graphics.subscribe": True})
    (cue,) = [c for c in cues(ctx) if c["kind"] == "subscribe"]
    assert cue["out0"] == pytest.approx(31.0)
    assert cue["anchor"] == {"sid": 1}
    assert "30%" in cue["why"]


def test_subscribe_ignores_cut_sentences(ctx_factory):
    from rushes.stages.graphics import cues

    sents = [
        {"id": 0, "t0": 27.0, "t1": 30.0, "text": "This sentence is cut."},
        {"id": 1, "t0": 37.0, "t1": 40.0, "text": "This sentence is kept."},
    ]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=100.0, **{"graphics.subscribe": True})
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["cut_sentences"] = [0]
    edl["kept_sentences"] = [1]
    write_artifact(ctx.w("edl.json"), "edl", edl)

    (cue,) = [c for c in cues(ctx) if c["kind"] == "subscribe"]
    assert cue["out0"] == pytest.approx(40.0)
    assert cue["anchor"] == {"sid": 1}


def test_subscribe_requires_pause_after_sentence_end(ctx_factory):
    from rushes.stages.graphics import cues

    sents = [
        {"id": 0, "t0": 27.0, "t1": 30.0, "text": "A sentence boundary without a pause."},
        {"id": 1, "t0": 30.05, "t1": 34.0, "text": "Speech continues immediately."},
        {"id": 2, "t0": 38.0, "t1": 40.0, "text": "Then there is a pause."},
    ]
    words = [
        {"w": "boundary", "t0": 29.7, "t1": 30.0},
        {"w": "speech", "t0": 30.05, "t1": 30.3},
        {"w": "immediately", "t0": 33.7, "t1": 34.0},
        {"w": "pause", "t0": 39.7, "t1": 40.0},
    ]
    ctx = _ctx(ctx_factory, words=words, sentences=sents, runtime=100.0, **{"graphics.subscribe": True})

    (cue,) = [c for c in cues(ctx) if c["kind"] == "subscribe"]
    assert cue["out0"] == pytest.approx(34.0)
    assert cue["anchor"] == {"sid": 1}


def test_subscribe_moves_past_broll_and_other_graphics(ctx_factory):
    from rushes.stages.graphics import cues

    sents = [
        {"id": 0, "t0": 26.0, "t1": 30.0, "text": "Target under B-roll."},
        {"id": 1, "t0": 32.0, "t1": 35.0, "text": "Target under a chapter card."},
        {"id": 2, "t0": 39.0, "t1": 42.0, "text": "First clear sentence."},
    ]
    ctx = _ctx(
        ctx_factory,
        sentences=sents,
        chapters=[{"t": 0.0, "title": "Opening"}, {"t": 35.0, "title": "Next"}],
        runtime=100.0,
        **{"graphics.subscribe": True, "graphics.chapter_cards": True},
    )
    span = {
        "id": "broll:0123456789",
        "key": ["insert", 28000],
        "insert": "insert",
        "phrase": "target",
        "src": 28.0,
        "f0": 840,
        "f1": 990,
        "out0": 28.0,
        "out1": 33.0,
        "layout": "screen",
        "playback": "restart",
        "overrun": "hold",
        "reason": "test span",
    }
    write_artifact(ctx.w("broll.json"), "broll", {"spans": [span], "dropped": []})
    (cue,) = [c for c in cues(ctx) if c["kind"] == "subscribe"]
    assert cue["out0"] == pytest.approx(42.0)
    assert cue["anchor"] == {"sid": 0}  # decision id stays tied to the value point when collision avoidance moves it
    assert "clear" in cue["why"]


def test_subscribe_short_video_is_skipped_with_reason(ctx_factory):
    from rushes.stages.graphics import _cues

    sents = [{"id": 0, "t0": 17.0, "t1": 20.0, "text": "A point."}]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=32.0, **{"graphics.subscribe": True})
    todo, skipped = _cues(ctx)
    assert not [c for c in todo if c["kind"] == "subscribe"]
    (reason,) = [s["reason"] for s in skipped if s["kind"] == "subscribe"]
    assert "first and last 15 s" in reason


def test_subscribe_feedback_time_override_moves_same_anchor(ctx_factory):
    from rushes.stages.graphics import cues

    sents = [
        {"id": 0, "t0": 26.0, "t1": 30.0, "text": "The value point."},
        {"id": 1, "t0": 44.0, "t1": 47.0, "text": "Later."},
    ]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=100.0, **{"graphics.subscribe": True})
    (ctx.take / "edits.json").write_text(
        json.dumps({"schema": "rushes.edits/2", "graphics": [{"kind": "subscribe", "sid": 0, "time": 42.5}]})
    )
    (cue,) = [c for c in cues(ctx) if c["kind"] == "subscribe"]
    assert cue["out0"] == pytest.approx(42.5)
    assert cue["anchor"] == {"sid": 0}


def test_subscribe_edits_overlay_suppresses_automatic_cue(ctx_factory):
    from rushes.stages.graphics import cues

    sents = [
        {"id": 0, "t0": 18.0, "t1": 22.0, "text": "An explicit subscribe point."},
        {"id": 1, "t0": 27.0, "t1": 30.0, "text": "The automatic target."},
        {"id": 2, "t0": 38.0, "t1": 40.0, "text": "A later point."},
    ]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=100.0, **{"graphics.subscribe": True})
    (ctx.take / "edits.json").write_text(
        json.dumps(
            {
                "schema": "rushes.edits/2",
                "overlays": [{"sid": 0, "kind": "subscribe", "params": {}}],
            }
        )
    )

    got = [c for c in cues(ctx) if c["kind"] == "subscribe"]
    assert len(got) == 1
    assert got[0]["anchor"] == {"sid": 0, "k": 0}


@ffmpeg_only
def test_subscribe_template_renders_and_registers_for_caption_avoidance(ctx_factory, fake_graphics):
    sents = [
        {"id": 0, "t0": 15.5, "t1": 18.0, "text": "The first useful point."},
        {"id": 1, "t0": 25.0, "t1": 27.0, "text": "More detail."},
    ]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=60.0, **{"graphics.subscribe": True})
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    (cue,) = doc["cues"]
    assert cue["kind"] == "subscribe" and cue["template"] == "subscribe/clean"
    assert cue["frames"] == round(3.0 * FPS) and cue["reason"]
    (overlay,) = [o for o in overlays.load(ctx) if o["owner"] == "graphics"]
    assert overlay["id"] == cue["id"] and overlay["out0"] == cue["out0"] and overlay["out1"] == cue["out1"]


def test_a_card_on_a_portrait_frame_keeps_its_landscape_shape():
    from rushes.stages.graphics import MARGIN_X, box_pixels, place

    assert box_pixels((0.46, 0.28), 1920, 1080) == (884, 302)  # landscape: shares of the frame, as before
    w, h = box_pixels((0.46, 0.28), 1080, 1920)
    assert (w, h) == (884, 302)  # portrait: the shape and size it has on a 16:9 frame of the same short side
    assert box_pixels((0.7, 0.2), 1080, 1920)[0] <= 1080 * (1 - 2 * MARGIN_X)  # never wider than title-safe
    assert box_pixels((1.0, 1.0), 1080, 1920) == (1080, 1920)  # a full-frame card stays the whole frame
    box = place({"kind": "title-card", "size": (0.46, 0.28), "anchors": ["top-left"]}, [], [], 1080, 1920)
    assert box is not None and box[2] * 1080 == 884 and round(box[3] * 1920) == 302


def test_the_brand_card_colour_becomes_the_card_surface_when_the_text_reads_on_it():
    from rushes import templates
    from rushes.stages.graphics import _extra_for

    tdir = templates.resolve("end-card/clean")
    cue = {"id": "gfx-001-end-card", "template": "end-card/clean", "template_dir": str(tdir)}
    alpha = (json.loads((tdir / "params.json").read_text())["colors"]["surface"] + "  ")[7:9].strip()
    dark = _extra_for(cue, {"scale": 1.0, "colors": {"card": "#2A0E3D", "accent": "#FFD400"}})
    assert dark["colors"] == {"surface": "#2A0E3D" + alpha, "accent": "#FFD400"} and dark["scale"] == 1.0
    pale = _extra_for(cue, {"colors": {"card": "#F4F1E8"}})  # white text would not read on it: the template's kept
    assert "colors" not in pale
    assert _extra_for(cue, {"scale": 1.0}) == {"scale": 1.0}


def test_a_brand_card_colour_with_an_alpha_byte_sets_the_cards_transparency_too():
    from rushes import templates
    from rushes.stages.graphics import _extra_for

    tdir = templates.resolve("lower-third/clean")  # a see-through surface (#15181de6)
    cue = {"id": "gfx-001-lower-third", "template": "lower-third/clean", "template_dir": str(tdir)}
    assert _extra_for(cue, {"colors": {"card": "#2A0E3DCC"}})["colors"] == {"surface": "#2A0E3DCC"}
    assert _extra_for(cue, {"colors": {"card": "#2A0E3D"}})["colors"] == {"surface": "#2A0E3De6"}  # the template's alpha


def test_a_brand_colour_the_template_cannot_take_is_a_run_warning_not_a_silent_drop():
    from rushes import templates
    from rushes.stages.graphics import _extra_for

    tdir = templates.resolve("end-card/clean")
    cue = {"id": "gfx-001-end-card", "template": "end-card/clean", "template_dir": str(tdir)}
    warned: list[str] = []
    assert "colors" not in _extra_for(cue, {"colors": {"card": "#F4F1E8"}}, warn=warned.append)
    assert len(warned) == 1 and "template surface kept" in warned[0]


def test_the_brand_templates_dir_shadows_a_builtin_template(ctx_factory, tmp_path):
    from rushes.stages.graphics import _inputs, cues

    own = tmp_path / "brand-templates"
    d = _copy("lower-third/clean", own / "lower-third")
    d.rename(own / "lower-third" / "clean")
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}, {"id": 1, "t0": 4.5, "t1": 9.0, "text": "More."}]
    lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Lower third title", "subtitle": ""}
    vals = {"graphics.lower_third": lt, "brand_values.templates_dir": str(own)}
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, **vals)
    (c,) = [c for c in cues(ctx) if c["kind"] == "lower-third"]
    assert Path(c["template_dir"]) == own / "lower-third" / "clean"
    assert own / "lower-third" / "clean" / "index.html" in _inputs(ctx)  # editing the brand's template re-runs the stage


def test_graphic_avoids_face_and_camoverlay(ctx_factory, fake_graphics):
    from rushes.stages.graphics import place

    cue = {"kind": "lower-third", "size": (0.4, 0.2), "anchors": ["bottom-left", "bottom-right", "top-left", "top-right"]}
    face = (0.02, 0.6, 0.3, 0.38)  # bottom-left
    cam = (0.66, 0.66, 0.3, 0.3)  # a camera picture-in-picture, bottom-right
    box = place(cue, [face], [cam], 1280, 720)
    assert box is not None
    assert not _overlap(box, face) and not _overlap(box, cam)
    assert box[1] < 0.5  # both bottom corners are taken: a top corner
    assert place(cue, [(0, 0, 1, 1)], [], 1280, 720) is None  # nowhere clear

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}, {"id": 1, "t0": 4.5, "t1": 9.0, "text": "More."}]
    lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Lower third title", "subtitle": "Subtitle"}
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, face=list(face), **{"graphics.lower_third": lt})
    ctx.stage = "camoverlay"  # V6 is not built yet: a registered box stands in for it
    overlays.register(ctx, "cam-0000", "camoverlay", 0.0, 12.0, cam, None, 10)
    ctx.stage = None
    stages = load_stages()
    assert run_stage(ctx, stages["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    assert [c["kind"] for c in doc["cues"]] == ["lower-third"]
    assert doc["cues"][0]["anchor"] == {"sid": 0}  # kept for the review pack's decision id
    mine = [o for o in overlays.load(ctx) if o["owner"] == "graphics"]
    assert len(mine) == 1
    b = mine[0]["box"]
    placed = (b["x"], b["y"], b["w"], b["h"])
    assert not _overlap(placed, face) and not _overlap(placed, cam)
    assert mine[0]["out0"] == pytest.approx(1.0) and Path(mine[0]["clip"]).is_file()
    assert any(o["owner"] == "camoverlay" for o in overlays.load(ctx))  # the other stage's file is untouched


CAPTION_KEYS = {"captions.position": 0.915, "captions.size": 0.05, "captions.lines": 2, "captions.max_chars": 32}
CAPTION_KEYS |= {"captions.bold": True, "captions.outline": 0.05, "captions.shadow": 0.06, "captions.box": 0.0}


def test_a_lower_third_goes_above_the_caption_band_never_into_it():
    from rushes.caption_band import GAP, Band
    from rushes.stages.graphics import place

    band = Band(0.18, 0.79, 0.64, 0.155, 0.915)
    cue = {"kind": "lower-third", "size": (0.4, 0.2), "anchors": ["bottom-left", "top-left"]}
    notes = []
    box = place(cue, [], [], 1920, 1080, band, notes)
    assert box is not None and not band.hits(box)
    assert box[0] == pytest.approx(0.04, abs=1e-3) and box[1] + box[3] <= band.y - GAP + 1e-9  # same side, just above
    assert notes == [{"anchor": "bottom-left", "how": "lift", "from": notes[0]["from"], "to": box}]
    assert place(cue, [], [], 1920, 1080, None) != box  # without a band it sits at the bottom


@pytest.mark.parametrize("size", [(0.3, 0.12), (0.5, 0.3), (0.9, 0.5), (0.12, 0.08)])
@pytest.mark.parametrize("anchor", ["bottom-left", "bottom-right", "bottom-center", "center", "top-right"])
def test_no_anchor_places_a_card_in_the_caption_band(size, anchor):
    from rushes.caption_band import Band
    from rushes.stages.graphics import place

    band = Band(0.18, 0.79, 0.64, 0.155, 0.915)
    box = place({"kind": "x", "size": size, "anchors": [anchor]}, [], [], 1920, 1080, band)
    assert box is None or not band.hits(box)


@pytest.mark.parametrize("template", ["lower-third/clean", "lower-third/bar", "stat-card/clean", "title-card/clean"])
def test_every_builtin_card_template_stays_out_of_the_default_caption_band(template):
    from rushes.caption_band import band_for
    from rushes.stages.graphics import place
    from rushes.templates import load_spec

    spec = load_spec(resolve(template))
    C = {"position": 0.915, "size": 0.05, "lines": 2, "max_chars": 32, "bold": True, "outline": 0.05, "shadow": 0.06}
    for W, H in ((1920, 1080), (3840, 2160), (1080, 1920)):
        band = band_for(C, W, H)
        size = (float(spec["box"]["w"]), float(spec["box"]["h"]))
        # every anchor on its own, so no fallback hides a box that would enter the band
        for a in spec["anchors"]:
            box = place({"kind": "x", "size": size, "anchors": [a]}, [], [], W, H, band)
            assert box is None or not band.hits(box), (template, a, W, H)


def test_graphics_stage_keeps_the_band_and_records_the_move(ctx_factory, fake_graphics):
    from rushes.caption_band import reserved

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")

    class Recorder:
        def __init__(self) -> None:
            self.calls: list = []

        def __getattr__(self, name: str):  # noqa: ANN204
            return lambda *a, **k: self.calls.append((name, a, k))

    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Lower third title", "subtitle": "Subtitle"}
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, **{"graphics.lower_third": lt}, **CAPTION_KEYS)
    ctx.events = Recorder()  # type: ignore[assignment]
    ctx.stage = "graphics"
    load_stages()["graphics"].fn(ctx)
    band = reserved(ctx)
    [mine] = [o for o in overlays.load(ctx) if o["owner"] == "graphics"]
    assert band is not None and not band.hits(tuple(mine["box"][k] for k in ("x", "y", "w", "h")))
    [dec] = [c for c in ctx.events.calls if c[0] == "decided"]
    assert "lifted above the caption band" in dec[1][0] and "captions" in dec[1][1]


def _overlap(a, b) -> bool:  # noqa: ANN001
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def test_graphics_stage_sits_before_captions_and_is_off_by_default(ctx_factory):
    assert STAGE_NAMES.index("skin") < STAGE_NAMES.index("graphics") < STAGE_NAMES.index("captions")
    assert LAYERS["graphics"] == "picture"
    ctx = _ctx(ctx_factory, **{"graphics.enabled": False})
    ctx.stage = "graphics"
    overlays.register(ctx, "gfx-old", "graphic", 0.0, 1.0, (0, 0, 0.1, 0.1), None, 20)  # left from an earlier run
    ctx.stage = None
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    assert doc["cues"] == [] and "graphics.enabled" in doc["reason"]
    assert overlays.load(ctx) == []  # the stage owns its file: cleared at start


def test_graphics_ignores_corrupt_later_overlay_manifest(ctx_factory):
    from rushes.stages.graphics import _overlay_boxes

    ctx = _ctx(ctx_factory, **{"chapters.strip": True})
    manifest = ctx.w("overlays") / "chapterstrip.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text("{not valid json")

    assert _overlay_boxes(ctx, 0.0, 10.0) == []


# ------------------------------------------------------------------------------------------------- engines
@ffmpeg_only
def test_fake_engine_clip_has_alpha_and_exact_frames(tmp_path):
    from rushes.engines.ports import EngineCtx

    eng = fake_engine()
    fps = 30000 / 1001
    req = GraphicsReq(resolve("lower-third/clean"), {"title": "Lower third title"}, 1.3, fps, 320, 96)
    res = eng.run(req, EngineCtx(backend="cpu", scratch=tmp_path, params={}, log=lambda s: None))
    assert res.frames == round(1.3 * fps) == 39
    assert count_frames(res.clip) == 39
    vs = video_stream(probe(res.clip))
    assert vs["pix_fmt"] in ("yuva444p10le", "yuva444p12le", "yuva420p") and (vs["width"], vs["height"]) == (320, 96)
    first, mid, last = _rgba(res.clip, 0), _rgba(res.clip, 20), _rgba(res.clip, 38)
    assert mid[..., 3].max() == 255 and mid[0, 0, 3] == 0  # the card is on, its surroundings stay transparent
    top = lambda a: int(np.argmax(a[..., 3].max(axis=1) > 0)) if a[..., 3].any() else a.shape[0]
    assert top(first) > top(mid)  # it arrives from below (binary opacity: on, displaced, at its first frame)
    assert top(last) <= top(mid)  # and exits onward, upward


@ffmpeg_only
def test_conform_pads_short_render_with_transparent_frame_and_fails_beyond(tmp_path):
    from rushes.engines.graphics import conform
    from rushes.engines.ports import EngineCtx, EngineError

    req = GraphicsReq(resolve("lower-third/clean"), {"title": "T"}, 1.0, FPS, 160, 64)
    res = fake_engine().run(req, EngineCtx(backend="cpu", scratch=tmp_path, params={}, log=lambda s: None))
    assert res.frames == 30 and _rgba(res.clip, 29)[..., 3].max() == 255  # the card is visible on its last frame
    assert conform(res.clip, 31, FPS) == 30
    assert count_frames(res.clip) == 31
    assert _rgba(res.clip, 30)[..., 3].max() == 0  # the added frame is transparent, not a clone of the card
    with pytest.raises(EngineError) as e:
        conform(res.clip, 34, FPS)  # 3 frames short
    assert e.value.envelope_kind == "gate_failed"


def test_template_lint_checks_accent_text_contrast_and_exit_wrapper(tmp_path):
    d = _copy("chapter-card/clean", tmp_path)
    spec = json.loads((d / "params.json").read_text())
    spec["colors"]["accent"] = "#2a2d33"  # dark accent on a dark surface: the eyebrow text vanishes
    (d / "params.json").write_text(json.dumps(spec))
    assert any("accent contrast" in e for e in lint_template(d))
    d2 = _copy("lower-third/clean", tmp_path / "b")
    spec = json.loads((d2 / "params.json").read_text())
    spec["colors"]["accent"] = "#2a2d33"  # the lower third uses the accent only for its bar: allowed
    (d2 / "params.json").write_text(json.dumps(spec))
    assert lint_template(d2) == []
    (d2 / "index.html").write_text((d2 / "index.html").read_text().replace(" data-exit", ""))
    assert any("data-exit" in e for e in lint_template(d2))


def test_status_asks_for_reinstall_when_lockfile_changed(tmp_path, monkeypatch):
    d = tmp_path / "hf"
    (d / "node_modules" / "hyperframes" / "bin").mkdir(parents=True)
    (d / "node_modules" / "hyperframes" / "package.json").write_text(json.dumps({"version": tools.HYPERFRAMES_PIN}))
    tools.hyperframes_bin(d).write_text("")
    exe = d / "chrome" / "chrome-headless-shell"
    exe.parent.mkdir()
    exe.write_text("")
    man = {"chrome": str(exe), "lock_sha256": "0" * 64}
    (d / tools.MANIFEST).write_text(json.dumps(man))
    monkeypatch.setenv("RUSHES_HYPERFRAMES_DIR", str(d))
    monkeypatch.setattr(tools, "find_node", lambda d=None: ("/usr/bin/node", ""))
    st = tools.hyperframes_status()
    assert not st["ok"] and "reinstall" in st["reason"]
    man["lock_sha256"] = tools._sha256(tools.LOCK_DIR / "package-lock.json")  # noqa: SLF001
    (d / tools.MANIFEST).write_text(json.dumps(man))
    assert tools.hyperframes_status()["ok"]


def _rgba(clip: Path, n: int) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clip), "-vf", f"select=eq(n\\,{n})", "-frames:v", "1"]
        + ["-f", "rawvideo", "-pix_fmt", "rgba", "-"],
        capture_output=True,
        check=True,
    ).stdout
    vs = video_stream(probe(clip))
    return np.frombuffer(raw, np.uint8).reshape(int(vs["height"]), int(vs["width"]), 4)


def test_hyperframes_env_disables_telemetry(tmp_path, monkeypatch):
    from rushes.engines import graphics as g
    from rushes.engines.ports import EngineCtx

    inst = tmp_path / "hf"
    monkeypatch.setattr(
        tools, "hyperframes_status", lambda: {"ok": True, "dir": str(inst), "node": "/usr/bin/node", "reason": ""}
    )
    env = tools.hyperframes_env(inst)
    assert env["HYPERFRAMES_NO_TELEMETRY"] == "1" and env["DO_NOT_TRACK"] == "1"
    seen = {}

    class Captured(Exception):
        pass

    real_run = subprocess.run

    def fake_run(cmd, **kw):  # noqa: ANN001, ANN003
        if "render" not in [str(c) for c in cmd]:  # node --version probes and the like
            return real_run(cmd, **kw)
        seen["cmd"], seen["env"] = [str(c) for c in cmd], kw.get("env") or {}
        assert (kw["encoding"], kw["errors"]) == ("utf-8", "replace")  # Node's messages, whatever the code page
        raise Captured

    monkeypatch.setattr(g.subprocess, "run", fake_run)
    req = GraphicsReq(resolve("lower-third/clean"), {"title": "T"}, 2.0, FPS, 320, 96)
    with pytest.raises(Captured):
        g.hyperframes.run(req, EngineCtx(backend="cpu", scratch=tmp_path / "s", params={}, log=lambda s: None))
    assert seen["env"]["HYPERFRAMES_NO_TELEMETRY"] == "1" and seen["env"]["DO_NOT_TRACK"] == "1"
    assert "render" in seen["cmd"]
    for arg in seen["cmd"]:
        assert "@latest" not in arg and "npx" not in Path(arg).name
        assert arg not in ("cloud", "auto", "share", "publish", "upload", "login")
    assert seen["cmd"][seen["cmd"].index("render") - 1] == str(tools.hyperframes_bin(inst))  # the pinned one, never a global


def test_a_template_and_a_font_with_any_letters_are_copied_as_utf8(tmp_path):
    """On Windows a file is read in the system's code page unless told otherwise, which has no closing quote mark."""
    template, fonts = tmp_path / "vorlage gr\u00f6\u00dfe", tmp_path / "fonts"
    shutil.copytree(resolve("lower-third/clean"), template)
    page = template / "index.html"
    said = "<p>\u201ctyped\u201d \u4f60\u597d</p></body>"
    page.write_text(page.read_text(encoding="utf-8").replace("</body>", said), encoding="utf-8")
    fonts.mkdir()
    shutil.copyfile(BUNDLED_FONTS[0][0], fonts / "Gr\u00f6\u00dfe.ttf")
    params = {"title": "\u201cT\u201d", "font_family": "Gr\u00f6\u00dfe \u4f60", "font_dir": str(fonts)}
    prepare_project(GraphicsReq(template, params, 1.0, FPS, 320, 96), tmp_path / "project")
    assert said in (tmp_path / "project" / "index.html").read_text(encoding="utf-8")
    css = (tmp_path / "project" / "fonts.css").read_text(encoding="utf-8")
    assert 'font-family: "Gr\u00f6\u00dfe \u4f60"' in css and "fonts/Gr\u00f6\u00dfe.ttf" in css


# ------------------------------------------------------------------------------------------------- golden (node)
def _ssim(a: np.ndarray, b: np.ndarray) -> float:
    """Mean SSIM over channels (7x7 box windows), on 0..255 arrays of the same shape."""
    from scipy.ndimage import uniform_filter

    a, b = a.astype(np.float64), b.astype(np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    out = []
    for ch in range(a.shape[2]):
        x, y = a[..., ch], b[..., ch]
        mx, my = uniform_filter(x, 7), uniform_filter(y, 7)
        vx, vy = uniform_filter(x * x, 7) - mx * mx, uniform_filter(y * y, 7) - my * my
        cxy = uniform_filter(x * y, 7) - mx * my
        s = ((2 * mx * my + c1) * (2 * cxy + c2)) / ((mx * mx + my * my + c1) * (vx + vy + c2))
        out.append(float(s.mean()))
    return float(np.mean(out))


@pytest.mark.node
def test_hyperframes_lower_third_golden(tmp_path):
    st = tools.hyperframes_status()
    if not st["ok"] or not has_ffmpeg():
        pytest.skip(f"HyperFrames not installed ({st['reason'] or 'no ffmpeg'}): rushes tools install hyperframes")
    from rushes.engines.graphics import hyperframes
    from rushes.engines.ports import EngineCtx

    params = {"title": "Lower third title", "subtitle": "Subtitle line", "scale": 0.5}
    req = GraphicsReq(resolve("lower-third/clean"), params, 2.0, FPS, 384, 112)
    res = hyperframes.run(req, EngineCtx(backend="cpu", scratch=tmp_path, params={}, log=lambda s: None))
    assert res.frames == 60 and count_frames(res.clip) == 60
    assert "a" in video_stream(probe(res.clip))["pix_fmt"].removeprefix("yuv")[:2]  # yuva...
    still = _rgba(res.clip, 30)
    golden = GOLDEN / "graphics_lower_third.png"
    if not golden.exists():  # first run on a new pin: write it, review it by eye, commit it
        golden.parent.mkdir(exist_ok=True)
        Image.fromarray(still, "RGBA").save(golden)
    ref = np.asarray(Image.open(golden).convert("RGBA"))
    assert ref.shape == still.shape
    score = _ssim(ref, still)
    # the reference was drawn on Linux; Windows smooths the edges of the same letters a little differently (0.973)
    assert score >= (0.965 if sys.platform == "win32" else 0.98), f"SSIM {score:.4f} against {golden.name}"


def test_cues_record_their_take_time_anchor(ctx_factory):
    from rushes.stages.graphics import cues

    words = _said("hello and welcome all", 1.0) + _said("um so", 10.0) + _said("see the example docs page", 20.0)
    sents = [
        {"id": 0, "t0": 1.0, "t1": 2.2, "text": "Hello."},
        {"id": 1, "t0": 10.0, "t1": 10.6, "text": "Um so."},
        {"id": 2, "t0": 20.0, "t1": 21.5, "text": "Docs."},
    ]
    links = {"example docs": {"label": "Example docs", "url": "https://example.org/docs"}}
    lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "T", "subtitle": ""}
    ec = {"template": "end-card/clean", "title": "Bye", "subtitle": ""}
    ctx = _ctx(
        ctx_factory,
        words=words,
        sentences=sents,
        # the plan put "Docs" at sentence 1; it was cut, so the cut stage opened the chapter on sentence 2
        chapters=[{"t": 0.0, "title": "Intro", "id": 0}, {"t": 19.75, "title": "Docs", "id": 2}],
        runtime=60.0,
        **{"graphics.link_cards": True, "graphics.links": links, "graphics.chapter_cards": True},
        **{"graphics.lower_third": lt, "graphics.end_card": ec},
    )
    edl = read_artifact(ctx.w("edl.json"), "edl")
    write_artifact(ctx.w("edl.json"), "edl", {**edl, "kept_sentences": [0, 2], "cut_sentences": [1]})
    write_artifact(ctx.w("plan.json"), "plan", {"chapters": [{"id": 0, "title": "Intro"}, {"id": 1, "title": "Docs"}]})
    two = [{"sid": 2, "kind": "lower-third", "params": {"title": f"Card {k}"}} for k in range(2)]
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "overlays": two}))
    got = [(c["kind"], c.get("anchor")) for c in cues(ctx)]
    assert ("lower-third", {"sid": 0}) in got
    assert ("chapter-card", {"sid": 1}) in got  # the plan's sentence, as the review pack's chapter entry
    assert ("link-card", {"t": pytest.approx(20.6)}) in got  # take time of the mention's first word
    assert ("end-card", {"end": True}) in got
    assert [a for k, a in got if a and "k" in a] == [{"sid": 2, "k": 0}, {"sid": 2, "k": 1}]  # edits.json order


def test_chapter_card_without_a_sentence_has_no_anchor(ctx_factory):
    from rushes.stages.graphics import cues

    ctx = _ctx(
        ctx_factory,
        chapters=[{"t": 0.0, "title": "Intro"}, {"t": 19.75, "title": "Later"}],
        runtime=60.0,
        **{"graphics.chapter_cards": True},
    )
    cards = [c for c in cues(ctx) if c["kind"] == "chapter-card"]
    assert cards and "anchor" not in cards[0]


# ------------------------------------------------------------------------------------------------- HyperFrames missing
def test_graphics_on_without_hyperframes_is_a_loud_notice_not_silence(ctx_factory, monkeypatch):
    """Clean-install finding 32: graphics enabled, cues to draw, HyperFrames not ready (Node 20): a `notice` event (kind
    warning) with the fix, a WARNING, and the record says why; never a silent empty result."""
    import io

    from rushes.events import Events
    from rushes.stages import graphics as gstage

    monkeypatch.setattr(tools, "node_candidates", lambda d=None: [("/usr/bin/node", (20, 19, 2))])
    logs: list[str] = []
    monkeypatch.setattr(gstage, "log", logs.append)
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Title", "subtitle": ""}
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, **{"graphics.engine": "auto", "graphics.lower_third": lt})
    sink = io.StringIO()
    ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
    ctx.events.start_run(ctx.outdir, ["graphics"], take="take", profile="t")
    ctx.events.stage_start("graphics")
    ctx.stage = "graphics"
    gstage.graphics(ctx)
    evs = [json.loads(x) for x in sink.getvalue().splitlines() if x.strip()]
    (n,) = [e for e in evs if e["type"] == "notice"]
    assert n["kind"] == "warning" and n["fix"] == "rushes tools install hyperframes"
    assert n["video_t"] == 1.0
    assert "Node 20 is too old (need 22.19+)" in n["message"]
    assert any(x.startswith("WARNING") and "rushes tools install hyperframes" in x for x in logs)
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    assert doc["cues"] == [] and "Node 20 is too old" in doc["reason"]
    assert [s["kind"] for s in doc["skipped"]] == ["lower-third"]


def test_graphics_other_engine_unavailable_is_not_blamed_on_hyperframes(ctx_factory, monkeypatch):
    from rushes.stages import graphics as gstage

    eng = fake_engine("graphics/nope")
    eng.prober(lambda b: False)  # registered, but no backend passes here
    GRAPHICS.register(eng)
    try:
        sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
        lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Title", "subtitle": ""}
        ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, **{"graphics.engine": "graphics/nope", "graphics.lower_third": lt})
        ctx.stage = "graphics"
        with pytest.raises(Exception) as e:
            gstage.graphics(ctx)
        assert "graphics/nope" in str(e.value) and "Node" not in str(e.value)
    finally:
        GRAPHICS._engines.pop("graphics/nope", None)  # noqa: SLF001


# ------------------------------------------------------------------------------------------------- title card, callouts
def test_title_card_opens_the_video_for_its_own_hold(ctx_factory):
    from rushes.stages.graphics import cues

    tc = {"template": "title-card/clean", "title": "The year of finding out", "subtitle": "Climate, 2023", "hold": 3.5}
    ctx = _ctx(ctx_factory, runtime=60.0, **{"graphics.title_card": tc})
    got = [c for c in cues(ctx) if c["kind"] == "title-card"]
    assert len(got) == 1
    assert got[0]["out0"] == 0.0 and got[0]["out1"] == pytest.approx(3.5)
    assert got[0]["params"] == {"title": "The year of finding out", "subtitle": "Climate, 2023"}
    assert got[0]["anchor"] == {"t": 0.0}  # the take time the edit opens on: a review veto finds it


def test_waves_title_rolls_only_the_words_in_the_project(ctx_factory):
    from rushes.stages.graphics import cues

    title = {"template": "title-card/waves", "title": "Find your rhythm", "hold": 5.0}
    ctx = _ctx(ctx_factory, **{"graphics.title_card": title})
    words = {"next_word": "voice", "last_word": "flow"}
    edit = {"schema": "rushes.edits/2", "graphics": [{"kind": "title-card", "t": 0, "params": words}]}
    (ctx.take / "edits.json").write_text(json.dumps(edit), encoding="utf-8")
    (cue,) = cues(ctx)
    assert cue["template"] == title["template"] and cue["out1"] == 5.0
    assert cue["params"] == {"title": title["title"], "subtitle": "", **words}


@ffmpeg_only
def test_opening_title_is_settled_from_frame_zero(ctx_factory, fake_graphics):
    tc = {"template": "title-card/clean", "title": "Opening", "subtitle": "First line", "hold": 3.5}
    ctx = _ctx(ctx_factory, runtime=10.0, **{"graphics.title_card": tc})
    assert run_stage(ctx, load_stages()["graphics"])
    (cue,) = read_artifact(ctx.w("graphics.json"), "graphics")["cues"]
    clip = Path(cue["clip"])
    first = _rgba(clip, 0)
    assert first[..., 3].max() == 255
    np.testing.assert_array_equal(first, _rgba(clip, 20))


def test_no_title_card_without_template_or_title(ctx_factory):
    from rushes.stages.graphics import cues

    for tc in ({"template": "", "title": "T"}, {"template": "title-card/clean", "title": ""}):
        assert not [c for c in cues(_ctx(ctx_factory, **{"graphics.title_card": tc})) if c["kind"] == "title-card"]


def test_lower_third_after_title_waits_for_the_title_card(ctx_factory):
    from rushes.stages.graphics import cues

    sents = [
        {"id": 0, "t0": 0.8, "t1": 4.0, "text": "First."},
        {"id": 1, "t0": 5.0, "t1": 9.0, "text": "Second."},
    ]
    tc = {"template": "title-card/clean", "title": "Title", "subtitle": "", "hold": 3.5}
    lt = {"template": "lower-third/clean", "at": "after_title", "title": "Climate scientist", "subtitle": ""}
    ctx = _ctx(ctx_factory, sentences=sents, **{"graphics.title_card": tc, "graphics.lower_third": lt})
    got = {c["kind"]: c for c in cues(ctx)}
    assert got["lower-third"]["out0"] == pytest.approx(5.0) and got["lower-third"]["anchor"] == {"sid": 1}
    # without a title card it is the first sentence, as before
    ctx2 = _ctx(ctx_factory, sentences=sents, **{"graphics.lower_third": lt})
    assert [c["out0"] for c in cues(ctx2) if c["kind"] == "lower-third"] == [pytest.approx(0.8)]


def test_callout_shows_a_stat_card_at_the_first_mention(ctx_factory):
    from rushes.stages.graphics import cues

    words = (
        _said("over two degrees fahrenheit since the 19th century", 10.0)
        + _said("about 10 degrees fahrenheit colder", 20.0)
        + _said("again two degrees fahrenheit since then", 40.0)
    )
    callouts = {
        "two degrees fahrenheit since": {"title": "+2°F", "subtitle": "since the 1800s"},
        "10 degrees fahrenheit colder": {"title": "~10°F", "subtitle": "colder: the last ice age", "hold": 3.0},
        "never said at all": {"title": "x", "subtitle": ""},
    }
    ctx = _ctx(ctx_factory, words=words, runtime=60.0, **{"graphics.callouts": callouts})
    got = [
        (c["kind"], c["template"], c["params"]["title"], round(c["out0"], 2), round(c["out1"] - c["out0"], 2)) for c in cues(ctx)
    ]
    assert got == [
        ("stat-card", "stat-card/clean", "+2°F", 10.3, 5.0),  # graphics.hold
        ("stat-card", "stat-card/clean", "~10°F", 20.3, 3.0),  # its own hold
    ]
    from rushes.stages.graphics import _cues

    skipped = _cues(ctx)[1]
    assert any(s["kind"] == "stat-card" and "never said" in s["reason"] for s in skipped)


@pytest.mark.parametrize(
    ("said", "phrase"),
    [
        ("this is Rushes 0.3. it ships", "Rushes 0.3"),  # a dotted version number
        ("we cut the B-roll first", "the B-roll"),  # a hyphenated word
        ("nine of thirty-nine passed", "nine of thirty-nine"),  # a hyphenated number
        ("about 1,000 frames", "1,000 frames"),
    ],
)
def test_callout_matches_words_with_inner_punctuation(ctx_factory, said, phrase):
    from rushes.stages.graphics import _cues

    callouts = {phrase: {"title": "x", "subtitle": ""}}
    links = {phrase: {"label": "L", "url": "https://example.org"}}
    keys = {"graphics.callouts": callouts, "graphics.links": links, "graphics.link_cards": True}
    out, skipped = _cues(_ctx(ctx_factory, words=_said(said, 10.0), runtime=60.0, **keys))
    assert sorted(c["kind"] for c in out) == ["link-card", "stat-card"], skipped
    assert not any("never said" in s["reason"] for s in skipped)


def _quote_ctx(ctx_factory, quotes: dict, **extra):  # noqa: ANN001, ANN003, ANN202
    a = _said("We started small.", 2.0)
    b = _said("Somewhere something incredible is waiting to be known.", 10.0)
    c = _said("That is why we keep looking, and something incredible keeps turning up.", 30.0)
    sents = [{"id": i, "t0": w[0]["t0"], "t1": w[-1]["t1"], "text": " ".join(x["w"] for x in w)} for i, w in enumerate((a, b, c))]
    return _ctx(ctx_factory, words=a + b + c, sentences=sents, runtime=60.0, **{"graphics.quotes": quotes, **extra})


def test_quote_card_at_the_first_sentence_containing_the_phrase(ctx_factory):
    from rushes.stages.graphics import _cues

    quotes = {
        "something incredible": {"subtitle": "A scientist"},  # no title: the sentence itself
        "keep looking": {"title": "We keep looking.", "subtitle": "Mission team", "hold": 6.0},
        "never said at all": {"title": "x"},
    }
    out, skipped = _cues(_quote_ctx(ctx_factory, quotes))
    got = [(c["kind"], c["template"], c["params"]["title"], c["params"]["subtitle"], c["out0"], c["why"]) for c in out]
    assert got[0] == (
        "quote-card",
        "quote-card/clean",
        "Somewhere something incredible is waiting to be known.",
        "A scientist",
        10.0,  # the start of the first sentence that says it, not the second mention
        "quote 'something incredible': sentence 1",
    )
    assert got[1][2:5] == ("We keep looking.", "Mission team", 30.0)
    assert out[1]["out1"] - out[1]["out0"] == pytest.approx(6.0)
    assert any(s["kind"] == "quote-card" and "never said in the edit" in s["reason"] for s in skipped)


def test_a_quote_too_long_for_the_card_needs_its_own_title(ctx_factory):
    from rushes.stages.graphics import _cues
    from rushes.templates import load_spec

    n = load_spec(resolve("quote-card/clean"))["params"]["title"]["maxLength"]
    long = " ".join(["word"] * (n // 4)) + " keep looking"
    ctx = _ctx(
        ctx_factory,
        words=_said(long, 5.0),
        sentences=[{"id": 0, "t0": 5.0, "t1": 30.0, "text": long}],
        runtime=60.0,
        **{"graphics.quotes": {"keep looking": {"subtitle": "Team"}}},
    )
    out, skipped = _cues(ctx)
    assert not out
    assert any(s["kind"] == "quote-card" and "set a title" in s["reason"] for s in skipped)


def test_quote_card_with_no_clear_box_is_skipped_with_the_reason(ctx_factory, fake_graphics):
    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    quotes = {"keep looking": {"title": "We keep looking.", "subtitle": "Team"}}
    ctx = _quote_ctx(ctx_factory, quotes, face=[0.0, 0.0, 1.0, 1.0])  # a face that fills the frame
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    assert not doc["cues"]
    (sk,) = [s for s in doc["skipped"] if s["kind"] == "quote-card"]
    assert sk["reason"].startswith("quote 'keep looking': sentence 2: no anchor clear of the face")


def test_quote_card_renders_and_registers_like_any_card(ctx_factory, fake_graphics):
    from rushes.stages.graphics import graphics_gates

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    ctx = _quote_ctx(ctx_factory, {"keep looking": {"title": "We keep looking.", "subtitle": "Team"}})
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    (cue,) = doc["cues"]
    assert cue["kind"] == "quote-card" and cue["text_px"] >= 30 * 720 / 1080 - 1e-6
    assert [o["id"] for o in overlays.load(ctx) if o["owner"] == "graphics"] == [cue["id"]]
    assert graphics_gates(doc)[0] == {}


def test_an_edits_overlay_can_ask_for_a_quote_card(ctx_factory):
    from rushes.stages.graphics import cues

    ctx = _quote_ctx(ctx_factory, {})
    ov = {"sid": 2, "kind": "quote-card", "params": {"title": "We keep looking.", "subtitle": "Team"}}
    (ctx.take / "edits.json").write_text(json.dumps({"overlays": [ov]}))
    (cue,) = cues(ctx)
    assert cue["template"] == "quote-card/clean" and cue["out0"] == 30.0 and cue["anchor"] == {"sid": 2, "k": 0}


def test_a_callout_at_a_moment_of_the_recording_needs_no_words(ctx_factory):
    """``at``: seconds of the recording (take time), placed where the edit shows that moment; one the edit left out is
    skipped with the reason. Footage with no speech still gets its labels."""
    from rushes.stages.cut import timeline
    from rushes.stages.graphics import _cues

    callouts = {
        "orbit": {"title": "400 km", "subtitle": "above the Pacific", "at": 130.0, "hold": 3.0},
        "sunrise": {"title": "Sunrise", "subtitle": "", "at": 50.0},  # in the part the edit leaves out
    }
    ctx = _ctx(ctx_factory, runtime=200.0, **{"graphics.callouts": callouts})
    edl = read_artifact(ctx.w("edl.json"), "edl")
    pieces = [{"src0": 0.0, "src1": 20.0, "sids": []}, {"src0": 120.0, "src1": 160.0, "sids": []}]
    edl["runtime"] = timeline(pieces, FPS)
    edl["pieces"] = pieces
    write_artifact(ctx.w("edl.json"), "edl", edl)
    got, skipped = _cues(ctx)[:2]
    (card,) = [c for c in got if c["kind"] == "stat-card"]
    assert card["params"]["title"] == "400 km" and card["out0"] == pytest.approx(30.0)  # 20 s + (130 - 120)
    assert card["out1"] - card["out0"] == pytest.approx(3.0) and card["anchor"] == {"t": 130.0}
    assert any("'sunrise'" in s["reason"] and "not in the edit" in s["reason"] for s in skipped)


def test_callout_template_names_its_kind(ctx_factory):
    from rushes.stages.graphics import cues

    words = _said("see the example docs page", 5.0)
    callouts = {"example docs": {"title": "Docs", "subtitle": "read them", "template": "title-card/clean"}}
    ctx = _ctx(ctx_factory, words=words, **{"graphics.callouts": callouts})
    got = [c for c in cues(ctx)]
    assert [(c["kind"], c["anchor"]) for c in got] == [("title-card", {"t": pytest.approx(5.6)})]


# ------------------------------------------------------------------------------------------------- end card, text size
END = {"template": "end-card/clean", "title": "Warming is already here", "subtitle": "Footage: public domain archive"}


def test_end_card_is_a_full_frame_card_over_the_face():
    """A full-frame template takes the whole frame: the face, the other overlays and the caption band do not move it."""
    from rushes.caption_band import Band
    from rushes.stages.graphics import place
    from rushes.templates import load_spec

    spec = load_spec(resolve("end-card/clean"))
    assert (spec["box"]["w"], spec["box"]["h"]) == (1.0, 1.0)
    cue = {"kind": "end-card", "size": (1.0, 1.0), "anchors": spec["anchors"]}
    band = Band(x=0.1, y=0.82, w=0.8, h=0.15, baseline=0.95)
    assert place(cue, [(0.3, 0.1, 0.4, 0.6)], [(0.7, 0.7, 0.25, 0.25)], 1920, 1080, band) == (0.0, 0.0, 1.0, 1.0)


def test_end_card_starts_after_the_last_word_when_it_can(ctx_factory):
    from rushes.stages.graphics import cues

    words = _said("and that is the end", 40.0)  # the last word ends at 41.45 s
    ctx = _ctx(ctx_factory, words=words, runtime=50.0, **{"graphics.end_card": END})
    (ec,) = [c for c in cues(ctx) if c["kind"] == "end-card"]
    assert ec["out1"] == pytest.approx(50.0) and ec["out0"] == pytest.approx(45.0)  # graphics.hold before the end
    late = _said("and that is the end", 46.0)  # ends at 47.45: the card waits for it (3 s template minimum)
    ctx2 = _ctx(ctx_factory, words=late, runtime=50.0, **{"graphics.end_card": END})
    (ec2,) = [c for c in cues(ctx2) if c["kind"] == "end-card"]
    assert ec2["out0"] == pytest.approx(47.0) and ec2["out1"] == pytest.approx(50.0)


@ffmpeg_only
def test_end_card_stage_registers_a_full_frame_card_that_fades_in(ctx_factory, fake_graphics):
    from rushes.stages.graphics import graphics_gates

    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, face=[0.35, 0.1, 0.3, 0.5], **{"graphics.end_card": END})
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    (cue,) = [c for c in doc["cues"] if c["kind"] == "end-card"]
    assert cue["box"] == {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    assert cue["params"]["subtitle"] == END["subtitle"] and cue["want"] == {k: END[k] for k in ("title", "subtitle")}
    (ov,) = [o for o in overlays.load(ctx) if o["id"] == cue["id"]]
    assert ov["box"] == cue["box"] and "fade" not in ov  # the clip already fades in
    g, _ = graphics_gates(doc)
    assert g["end_card_full_frame"] is True
    assert cue["params"]["scrim"] == 0.4 and cue["face_under_text"]
    assert not g["end_card_face_clear"]  # the fake draws only a small panel
    cue["text_surface_alpha"] = 0.88
    assert graphics_gates(doc)[0]["end_card_face_clear"]
    del cue["text_surface_alpha"]
    assert not graphics_gates(doc)[0]["end_card_face_clear"]


@ffmpeg_only
def test_end_card_face_clearance_is_measured_at_the_first_text_frame(ctx_factory, fake_graphics, monkeypatch):
    from rushes.stages import graphics as stage

    seen = []
    monkeypatch.setattr(stage, "_slot_alpha", lambda clip, frame, slots, W, H: seen.append(frame) or 1.0)
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, face=[0.35, 0.1, 0.3, 0.5], **{"graphics.end_card": END})
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    (cue,) = [c for c in doc["cues"] if c["kind"] == "end-card"]
    assert cue["params"]["scrim"] == 0.4 and cue["face_under_text"]
    assert seen == [round(0.4 * FPS)]  # not the midpoint of the clip, after the fade-in


def test_end_card_gate_fails_a_lower_third_sized_end_card_or_a_lost_credit():
    from rushes.stages.graphics import graphics_gates

    want = {"title": "Warming is already here", "subtitle": "Footage: public domain archive"}
    cue = {"id": "gfx-004-end-card", "kind": "end-card", "params": dict(want), "want": want, "out0": 55.0, "out1": 60.0}
    full = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
    small = {"x": 0.04, "y": 0.06, "w": 0.46, "h": 0.28}  # the reviewed render: a lower third over the speaker
    assert graphics_gates({"cues": [cue | {"box": full}], "skipped": []})[0] == {"end_card_full_frame": True}
    g, info = graphics_gates({"cues": [cue | {"box": small}], "skipped": []})
    assert g == {"end_card_full_frame": False} and info["end_card"]["bad"][0]["id"] == "gfx-004-end-card"
    cut = cue | {"box": full, "params": {**want, "subtitle": "Footage: public…"}}
    assert graphics_gates({"cues": [cut], "skipped": []})[0] == {"end_card_full_frame": False}
    lost = {"cues": [], "skipped": [{"kind": "end-card", "reason": "end: no anchor clear of the face and overlays"}]}
    assert graphics_gates(lost)[0] == {"end_card_full_frame": False}
    hidden = {"cues": [], "skipped": [{"kind": "end-card", "reason": "end: hidden by edits.json"}]}
    assert graphics_gates(hidden)[0] == {}  # a review veto is not a failure
    assert graphics_gates({"cues": [], "skipped": []})[0] == {}  # no end card configured: no gate


@pytest.mark.parametrize("name", [n for n in _builtin_templates() if not n.startswith("source-card/")])
def test_every_card_template_meets_the_minimum_text_size(name):
    """Every graphics card's smallest text is at least the lower third's second line (30 px at 1080 lines)."""
    from rushes.stages.qa import MIN_TEXT_PX
    from rushes.templates import text_px

    if name in {"three-layers/clean", "orbit/clean"}:
        assert text_px(resolve(name), 1.0) is None  # Bloodshot draws geometry without labels.
        return
    lt = text_px(resolve("lower-third/clean"), 1.0)
    assert lt == 30.0 and MIN_TEXT_PX == lt
    assert text_px(resolve(name), 1.0) >= MIN_TEXT_PX
    assert text_px(resolve(name), 2.0) == 2 * text_px(resolve(name), 1.0)  # scales with height


def test_text_px_reads_scaled_and_plain_font_sizes(tmp_path):
    from rushes.templates import text_px

    d = _copy("lower-third/clean", tmp_path)
    html = d / "index.html"
    html.write_text(html.read_text().replace("</style>", ".tiny { font-size: 14px; }</style>"))
    assert text_px(d, 2.0) == 14.0  # a plain px size is drawn as is at any scale
    (d / "index.html").write_text("<html><body>no css</body></html>")
    assert text_px(d, 1.0) is None


@ffmpeg_only
def test_graphics_stage_records_each_cards_text_size(ctx_factory, fake_graphics):
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Lower third title", "subtitle": "Subtitle"}
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, **{"graphics.lower_third": lt})
    assert run_stage(ctx, load_stages()["graphics"])
    (ov,) = [o for o in overlays.load(ctx) if o["owner"] == "graphics"]
    assert ov["text_px"] == pytest.approx(30.0 * 720 / 1080)  # the lower third's second line at 720 lines


@pytest.mark.parametrize(
    ("next_word", "at", "end", "reason"),
    [
        ("three", 4.025, 4, "ended before"),
        ("3", 2.5, 3, "kept minimum 2s despite"),
        ("a fifth", 4.5, 4.5, "ended before"),
        ("ten", 4.5, 6, "callout '10 miles'"),
    ],
)
def test_stat_card_ends_at_a_different_number(ctx_factory, next_word, at, end, reason):
    from rushes.stages.graphics import cues

    words = _said("10 miles", 1) + _said("ten again", 2) + _said(next_word, at)
    ctx = _ctx(ctx_factory, words=words, **{"graphics.callouts": {"10 miles": {"title": "10"}}})
    (card,) = cues(ctx)
    assert card["f1"] == end * FPS
    assert reason in card["why"]
    if end < 6:
        assert f"{at:.3f}s" in card["why"]


# ------------------------------------------------------------------------------------------------- the last picture holds
@ffmpeg_only
def test_end_card_holds_settled_to_its_last_frame(ctx_factory, fake_graphics):
    """The clip of a card that is the last picture of the video never exits: the master holds its final frame after the
    edit, so an exit animation would freeze mid-motion (a half-blurred title)."""
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, face=[0.35, 0.1, 0.3, 0.5], **{"graphics.end_card": END})
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    (end,) = [c for c in doc["cues"] if c["kind"] == "end-card"]
    assert end["end_settled"] is True and end["f1"] == 12 * 30
    clip = Path(end["clip"])
    last, held = _rgba(clip, end["frames"] - 1), _rgba(clip, end["frames"] - 20)
    np.testing.assert_array_equal(last, held)  # the final frame is the settled card


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize("last", [True, False])
def test_card_motion_exits_only_when_something_follows(tmp_path, last):
    from rushes.engines.graphics import prepare_project

    req = GraphicsReq(resolve("end-card/clean"), {"title": "Done"}, 3, 30000 / 1001, 640, 240, end_settled=last)
    project = tmp_path / "card"
    prepare_project(req, project)
    script = """
    global.window = {addEventListener() {}};
    const group = {style: {}};
    const parts = ["light", "heavy", "normal"].map(w => ({style: {}, querySelector: () => null, getAttribute: () => w,
        hasAttribute: () => false}));
    global.document = {documentElement: {style: {setProperty() {}}}, querySelector: s => s === "[data-exit]" ? group : null,
        querySelectorAll: s => s === "[data-part]" ? parts : []};
    require("./vars.js");
    require("./rushes-motion.js");
    window.__rushesRenderAt(3 - 1 / 29.97);
    console.log(JSON.stringify({group: group.style, parts: parts.map(p => p.style)}));
    """
    got = json.loads(subprocess.check_output(["node", "-e", script], cwd=project))
    held = got["group"].get("filter") in (None, "none") and "-" not in str(got["group"].get("transform", "translate3d(0,0px,0)"))
    assert held is last, got
    assert all(p["visibility"] == "visible" for p in got["parts"])


# ------------------------------------------------------------------------------------------------- cards avoid B-roll text (#290)
def _broll_with_text(ctx, monkeypatch, tmp_path, boxes, out0=0.0, out1=12.0):  # noqa: ANN001
    """A B-roll span over ``[out0, out1]`` whose clip reads as ``boxes`` of text (no OCR engine needed)."""
    from rushes.stages.graphics import _BrollText

    clip = tmp_path / "chart.mp4"
    clip.write_bytes(b"")
    span = {"id": "broll:0123456789", "key": ["insert", 1000], "insert": "insert", "phrase": "chart", "src": 1.0}
    span |= {"f0": round(out0 * FPS), "f1": round(out1 * FPS), "out0": out0, "out1": out1, "layout": "screen"}
    span |= {"playback": "restart", "overrun": "hold", "reason": "test span", "clip": str(clip), "kind": "data"}
    write_artifact(ctx.w("broll.json"), "broll", {"spans": [span], "dropped": []})
    monkeypatch.setattr("rushes.screen.tesseract_available", lambda: True)

    def read(self, k):  # noqa: ANN001, ANN202
        self.probe = "tesseract"
        return self.read.setdefault(k, list(boxes))

    monkeypatch.setattr(_BrollText, "_boxes", read)


def _credit_ctx(ctx_factory, **extra):  # noqa: ANN001, ANN202
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Footage", "subtitle": "NASA, public domain"}
    return _ctx(ctx_factory, sentences=sents, runtime=12.0, **{"graphics.lower_third": lt, **extra})


AXIS = [(0.05, 0.9, 0.4, 0.03), (0.55, 0.9, 0.4, 0.03)]  # year labels along the bottom of a line chart


@ffmpeg_only
def test_credit_moves_off_the_axis_labels_of_a_chart(ctx_factory, fake_graphics, monkeypatch, tmp_path):
    ctx = _credit_ctx(ctx_factory)
    _broll_with_text(ctx, monkeypatch, tmp_path, AXIS)
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    [cue] = doc["cues"]
    box = (cue["box"]["x"], cue["box"]["y"], cue["box"]["w"], cue["box"]["h"])
    assert not any(_overlap(box, t) for t in AXIS) and cue["text_overlap"] == 0 and doc["text_probe"] == "tesseract"
    from rushes.stages.graphics import graphics_gates

    assert graphics_gates(doc)[0]["card_broll_text"] is True


@ffmpeg_only
def test_credit_shows_only_while_no_chart_is_on_screen(ctx_factory, fake_graphics, monkeypatch, tmp_path):
    ctx = _credit_ctx(ctx_factory)  # cue 1.0-6.0 s; text everywhere from 4 s: no corner is clear then
    _broll_with_text(ctx, monkeypatch, tmp_path, [(0.0, 0.0, 1.0, 1.0)], out0=4.0)
    assert run_stage(ctx, load_stages()["graphics"])
    [cue] = read_artifact(ctx.w("graphics.json"), "graphics")["cues"]
    assert cue["out0"] == pytest.approx(1.0) and cue["out1"] == pytest.approx(4.0) and cue["text_trimmed"] is True
    assert "text_overlap" not in cue  # no clip with text is on screen while it shows


@ffmpeg_only
def test_credit_is_skipped_when_no_clear_stretch_is_long_enough(ctx_factory, fake_graphics, monkeypatch, tmp_path):
    ctx = _credit_ctx(ctx_factory)
    _broll_with_text(ctx, monkeypatch, tmp_path, [(0.0, 0.0, 1.0, 1.0)], out0=2.0)  # 1 s clear, the template needs 2.5
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    assert doc["cues"] == [] and "text inside the B-roll" in doc["skipped"][0]["reason"]


@ffmpeg_only
def test_card_broll_text_gate_fails_when_avoiding_is_off(ctx_factory, fake_graphics, monkeypatch, tmp_path):
    from rushes.stages.graphics import graphics_gates

    ctx = _credit_ctx(ctx_factory, **{"graphics.avoid_text": False})
    _broll_with_text(ctx, monkeypatch, tmp_path, [(0.0, 0.5, 1.0, 0.5)])  # the lower half is text
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    assert doc["cues"][0]["text_overlap"] > 0
    gates, info = graphics_gates(doc)
    assert gates["card_broll_text"] is False and info["card_broll_text"]["covered"][0]["overlap"] > 0


def test_card_broll_text_gate_is_not_judged_without_a_probe():
    from rushes.stages.graphics import graphics_gates

    assert graphics_gates({"cues": [], "skipped": [], "text_probe": "none"}) == ({}, {})
    assert graphics_gates({"cues": [], "skipped": []}) == ({}, {})


def test_clear_window_and_card_blocks():
    from rushes.broll_text import TEXT_MARGIN, card_blocks, clear_window

    assert clear_window(1.0, 6.0, [(4.0, 12.0)], 2.5) == (1.0, 4.0)
    assert clear_window(1.0, 6.0, [(2.0, 12.0)], 2.5) is None
    assert clear_window(1.0, 9.0, [(3.0, 4.0), (5.0, 6.0)], 1.0) == (6.0, 9.0)
    spans = [{"out0": 0.0, "out1": 3.0}, {"out0": 8.0, "out1": 9.0}]
    [(a, b, box)] = card_blocks(spans, {0: [(0.1, 0.9, 0.2, 0.03)], 1: [(0.0, 0.0, 0.1, 0.1)]}, 1.0, 6.0)
    assert (a, b) == (0.0, 3.0) and box[0] == pytest.approx(0.1 - TEXT_MARGIN) and box[2] == pytest.approx(0.2 + 2 * TEXT_MARGIN)


@pytest.mark.parametrize("surface", ["#281643", "#737373", "#ffffff"])
def test_end_card_contrast_includes_the_picture_under_the_scrim(tmp_path, surface):
    from rushes.engines.graphics import prepare_project
    from rushes.templates.lint import surface_contrast

    params = {"title": "Thanks", "subtitle": "Credits", "colors": {"surface": surface}}
    req = GraphicsReq(resolve("end-card/clean"), params, 3, 30, 360, 640)
    project = tmp_path / "project"
    colors = prepare_project(req, project)["colors"]
    if surface == "#281643":
        assert colors["surface"][:7] == surface
    assert 0.85 <= int(colors["surface"][7:], 16) / 255 <= 0.90
    assert surface_contrast(colors["text"], colors["surface"]) >= 4.5
    html = (project / "index.html").read_text()
    assert "opacity" not in html and "rule" not in html and "data-scrim" in html


def test_end_card_uses_the_final_face_sample_over_a_held_tail(ctx_factory):
    from rushes.stages.graphics import _faces
    from rushes.timeline import frame_pieces

    face = (0.3, 0.1, 0.25, 0.3)
    ctx = _ctx(ctx_factory, runtime=12, face=list(face))
    pieces = frame_pieces([(0, 12)], 30)
    assert _faces(read_artifact(ctx.w("analysis.json"), "analysis"), pieces, 12.6, 17, held=True) == [face]


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize("template", ["end-card/clean", "end-screen/clean"])
def test_html_closing_text_waits_for_the_scrim(tmp_path, template):
    from rushes.engines.graphics import prepare_project

    params = {"title": "Thanks", "subtitle": "Credits"}
    if template == "end-screen/clean":
        params["scrim"] = 0.4
    req = GraphicsReq(resolve(template), params, 5, 30, 640, 360, end_settled=True)
    project = tmp_path / "card"
    prepare_project(req, project)
    script = """
    global.window = {addEventListener() {}};
    const bg = {style: {}};
    const parts = ["heavy","normal"].map(w => ({style: {}, querySelector: () => null,
        getAttribute: () => w, hasAttribute: () => false}));
    global.document = {documentElement: {style: {setProperty() {}}},
        querySelector: s => s === "[data-scrim]" ? bg : null,
        querySelectorAll: s => s === "[data-part]" ? parts : []};
    require("./vars.js");
    require("./rushes-motion.js");
    console.log(JSON.stringify([0,0.1,0.3,1.5,4.99].map(t => {
        window.__rushesRenderAt(t);
        return [+bg.style.opacity,...parts.map(p => p.style.visibility)];
    })));
    """
    rows = json.loads(subprocess.check_output(["node", "-e", script], cwd=project))
    assert [r[0] for r in rows] == pytest.approx([0, 0.578125, 0.984375, 1, 1])
    assert all(r[1:] == ["hidden", "hidden"] for r in rows[:3])
    assert all(r[1:] == ["visible", "visible"] for r in rows[3:])


@ffmpeg_only
def test_how_each_card_was_closed_is_recorded_and_warned_about_once(ctx_factory, fake_graphics, monkeypatch):
    import dataclasses
    import io

    from rushes import closed
    from rushes.events import Events

    draw = fake_graphics.fn
    why = "network namespace unavailable (Operation not permitted)"
    monkeypatch.setattr(fake_graphics, "fn", lambda q, c: dataclasses.replace(draw(q, c), network="settings", network_why=why))
    monkeypatch.setattr(closed.sys, "platform", "linux")
    tc = {"template": "title-card/clean", "title": "Opening", "subtitle": "", "hold": 3.0}
    chapters = [{"t": 0.0, "title": "Intro"}, {"t": 20.0, "title": "Later"}]
    ctx = _ctx(ctx_factory, runtime=60.0, chapters=chapters, **{"graphics.title_card": tc, "graphics.chapter_cards": True})
    sink = io.StringIO()
    ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
    ctx.events.start_run(ctx.outdir, ["graphics"], take="take", profile="t")
    assert run_stage(ctx, load_stages()["graphics"])
    cues = read_artifact(ctx.w("graphics.json"), "graphics")["cues"]
    assert len(cues) == 2 and all((c["network"], c["network_why"]) == ("settings", why) for c in cues)
    said = [e for e in map(json.loads, sink.getvalue().splitlines()) if e["type"] == "notice" and why in e["message"]]
    assert len(said) == 1 and said[0]["kind"] == "warning" and "What a card can reach" in said[0]["fix"]


def test_without_any_renderer_only_the_missing_cards_are_told(ctx_factory, monkeypatch, tmp_path):
    """To say that the built-in renderer is used would be untrue where that one is missing as well."""
    from rushes.engines import graphics_cinetic as gc
    from rushes.engines.ports import EngineError
    from rushes.stages import graphics as stage

    def missing(self, family, choice=None, **kw):
        raise EngineError("unavailable", "it is not installed")

    monkeypatch.setenv(gc.ENV_DIR, str(tmp_path / "nowhere"))
    monkeypatch.setattr(gc.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(stage.tools, "hyperframes_status", lambda *a, **k: {"ok": False, "reason": "it is not installed"})
    monkeypatch.setattr(stage.tools, "graphics_status", lambda st: {"reason": st["reason"], "fix": "install it"})
    lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Title", "subtitle": ""}
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, **{"graphics.engine": "graphics/cinetic", "graphics.lower_third": lt})
    monkeypatch.setattr(type(ctx.engines), "select", missing)
    told = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **kw: told.append(message))
    stage.graphics(ctx)
    (message,) = told
    assert message.startswith("graphics: off")
