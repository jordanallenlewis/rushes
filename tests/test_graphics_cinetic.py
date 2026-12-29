"""graphics/cinetic: the optional Cinetic renderer for cards (#271) and the YouTube end-screen geometry (#273).

Cinetic Studio is never part of this repository. Most tests load a small stand-in with the same calls Rushes makes
(``lettering.shape(...).width`` and ``.place``, ``kinetic.Phrase(...).read``, ``Reading.draw``); one test uses the
real install when the machine has it.
"""

from __future__ import annotations

import json
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest

from rushes import endscreen
from rushes.engines import graphics_cinetic as gc
from rushes.engines.graphics import GRAPHICS, GraphicsReq, fake_engine
from rushes.engines.ports import EngineCtx, EngineError
from rushes.media import count_frames, probe, video_stream
from rushes.templates import resolve

from .conftest import has_ffmpeg

skia = pytest.importorskip("skia", reason="the cinetic extra (skia-python) or its system libEGL is missing", exc_type=ImportError)
ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")

# A stand-in for Cinetic Studio's kinetic.py / lettering.py: the same call shapes, drawn with plain Skia text.
STAND_IN_LETTERING = """
import skia as sk


class Line:
    def __init__(self, file, text):
        self.file, self.text = file, text

    def width(self, size):
        return sk.Font(sk.Typeface.MakeFromFile(self.file), size).measureText(self.text)

    def place(self, size, x, y, *, align=0.0, center_ink=False):
        return Run(self.file, self.text, size, x, y)


class Run:
    def __init__(self, file, text, px, cx, cy):
        self.font = sk.Font(sk.Typeface.MakeFromFile(file), px)
        self.text, self.px, self.cx, self.cy = text, px, cx, cy
        self.left = cx - self.font.measureText(text) / 2

    def fits(self, box):
        return self.left >= box[0] and self.left + self.font.measureText(self.text) <= box[2]


def shape(file, text, **kw):
    return Line(file, text)
"""
STAND_IN_KINETIC = """
import skia as sk
import lettering as lt


class Part:
    def __init__(self, run, word, x):
        self.run, self.word, self.x = run, word, x


class Reading:
    def __init__(self, part, dy, remaining):
        self.part, self.dy, self.remaining = part, dy, remaining

    @property
    def box(self):
        f = self.part.run.font
        w = f.measureText(self.part.word)
        return (self.part.x, self.part.run.cy - self.part.run.px * 0.7 + self.dy, self.part.x + w,
                self.part.run.cy + self.part.run.px * 0.25 + self.dy)

    def draw(self, canvas, color, *, start_color=None, blur=0):
        canvas.drawString(self.part.word, self.part.x, self.part.run.cy + self.dy, self.part.run.font,
                          sk.Paint(AntiAlias=True, Color=color))


class Phrase:
    def __init__(self, run, groups=None):
        self.run, x, parts = run, run.left, []
        for word in run.text.split():
            parts.append(Part(run, word, x))
            x += run.font.measureText(word + " ")
        self.parts = tuple(parts)

    def read(self, t, starts, *, half, offset=(0.0, 0.0), balance=False, lead=0.0):
        out = []
        for part, s in zip(self.parts, starts):
            if t < s:
                break
            u = max(0.0, 1 - (t - s) / (7 * half))
            out.append(Reading(part, offset[1] * u, u))
        return tuple(out)


def title(*_a, **_k):
    raise ValueError("This face looks heavy or narrow at this setting.")
"""


def _font() -> str:
    f = gc.find_font({})
    if not f:
        pytest.skip("no TrueType sans-serif font on this machine")
    return f


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    d = tmp_path / "cinetic-studio" / "scripts"
    d.mkdir(parents=True)
    (d / "lettering.py").write_text(STAND_IN_LETTERING)
    (d / "kinetic.py").write_text(STAND_IN_KINETIC)
    monkeypatch.setenv(gc.ENV_DIR, str(d.parent))
    monkeypatch.setattr(gc, "_LOADED", {})
    for name in ("kinetic", "lettering"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    yield d
    for name in ("kinetic", "lettering"):
        sys.modules.pop(name, None)


def _rgba(clip: Path, n: int) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clip), "-vf", f"select=eq(n\\,{n})", "-frames:v", "1"]
        + ["-f", "rawvideo", "-pix_fmt", "rgba", "-"],
        capture_output=True,
        check=True,
    ).stdout
    vs = video_stream(probe(clip))
    return np.frombuffer(raw, np.uint8).reshape(int(vs["height"]), int(vs["width"]), 4)


# ------------------------------------------------------------------------------------------------- end-screen geometry
@pytest.mark.parametrize("layout", endscreen.LAYOUTS)
@pytest.mark.parametrize("size", [(1920, 1080), (3840, 2160)])
def test_endscreen_slots_fit_the_frame_and_leave_a_band_on_top(layout, size):
    W, H = size
    ss = endscreen.slots(layout, W, H)
    assert {s.kind for s in ss} == {"video", "subscribe"}
    for s in ss:
        x0, y0, x1, y1 = s.box()
        assert 0 <= x0 < x1 <= W and 0 <= y0 < y1 <= H
    for i, a in enumerate(ss):  # slots never overlap each other
        for b in ss[i + 1 :]:
            p0, q0, p1, q1 = a.box()
            r0, s0, r1, s1 = b.box()
            assert not (p0 < r1 and r0 < p1 and q0 < s1 and s0 < q1)
    band = endscreen.free_band(layout, W, H)
    assert band[3] - band[1] >= 0.15 * H
    assert not endscreen.overlaps(band, layout, W, H)
    v = next(s for s in ss if s.kind == "video")
    assert endscreen.overlaps(v.box(), layout, W, H)
    assert v.w / W >= 0.34  # a watch-next element big enough to click on a phone


def test_endscreen_rejects_an_unknown_layout():
    with pytest.raises(ValueError, match="layout"):
        endscreen.slots("three-videos", 1920, 1080)


# ------------------------------------------------------------------------------------------------- finding Cinetic
def test_status_without_cinetic_is_unavailable_with_the_upstream_fix(tmp_path, monkeypatch):
    monkeypatch.setenv(gc.ENV_DIR, str(tmp_path / "nowhere"))
    monkeypatch.setattr(gc.Path, "home", lambda: tmp_path)
    st = gc.cinetic_status()
    assert not st["ok"] and "not installed" in st["reason"]
    assert gc.UPSTREAM in st["fix"] and "rushes[cinetic]" in st["fix"]


def test_existing_private_install_without_override(stand_in, monkeypatch):
    monkeypatch.delenv(gc.ENV_DIR, raising=False)
    monkeypatch.setenv("RUSHES_DATA", str(stand_in.parent.parent))
    monkeypatch.setattr(gc, "_find_spec", lambda m: object())
    assert gc.cinetic_status()["dir"] == str(stand_in)
    assert gc.cinetic.probe("cpu")


def test_status_names_the_missing_extra(stand_in, monkeypatch):
    real = gc._find_spec
    monkeypatch.setattr(gc, "_find_spec", lambda m: None if m == "uharfbuzz" else real(m))
    st = gc.cinetic_status()
    assert not st["ok"] and "uharfbuzz" in st["reason"] and st["dir"] == str(stand_in)


def test_status_finds_an_install_by_env_and_loads_it(stand_in, monkeypatch):
    monkeypatch.setattr(gc, "_find_spec", lambda m: object())
    st = gc.cinetic_status()
    assert st["ok"] and st["dir"] == str(stand_in)
    k = gc.load_cinetic(st["dir"])
    assert Path(k.__file__).parent == stand_in
    assert gc.load_cinetic(st["dir"]) is k  # loaded once


def test_a_broken_install_is_unavailable_not_a_crash(tmp_path, monkeypatch):
    d = tmp_path / "scripts"
    d.mkdir()
    (d / "lettering.py").write_text("raise ImportError('broken')\n")
    (d / "kinetic.py").write_text("import lettering\n")
    monkeypatch.setattr(gc, "_LOADED", {})
    for name in ("kinetic", "lettering"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    with pytest.raises(EngineError) as e:
        gc.load_cinetic(str(d))
    assert e.value.kind == "unavailable"


# ------------------------------------------------------------------------------------------------- brief and plan
def test_snap_and_onsets_follow_the_beat_only_when_close():
    assert gc.snap(0.1, (0.2,), 30.0) == 0.2  # 3 frames away: snapped
    assert gc.snap(0.1, (0.5,), 30.0) == 0.1  # 12 frames away: left alone
    assert gc.snap(0.1, (), 30.0) == 0.1
    on = gc.onsets(3, 30.0, (0.2,))
    assert on[0] == 0.2 and on[1] == pytest.approx(0.2 + 3.5 / 30) and on[2] > on[1]


@pytest.mark.parametrize(
    ("template", "params", "want"),
    [
        ("lower-third/clean", {"title": "Ana Diaz", "subtitle": "Host"}, ("", "Ana Diaz", "Host")),
        ("chapter-card/clean", {"eyebrow": "Chapter 2", "title": "Context"}, ("Chapter 2", "Context", "")),
        ("link-card/clean", {"label": "Docs", "url": "example.org/docs"}, ("", "Docs", "example.org/docs")),
        ("stat-card/clean", {"title": "+2°F", "subtitle": "since 1880"}, ("", "+2°F", "since 1880")),
    ],
)
def test_templates_map_onto_briefs(template, params, want):
    req = GraphicsReq(resolve(template), params, 3.0, 30.0, 640, 240)
    b = gc.brief_from_request(req, {})
    assert (b.eyebrow, b.title, b.subtitle) == want
    assert b.palette == gc.DEFAULT_PALETTE and not b.endscreen_layout


def test_brief_uses_the_brand_accent_and_profile_palette():
    req = GraphicsReq(resolve("lower-third/clean"), {"title": "A", "colors": {"accent": "#5965f2"}}, 3.0, 30.0, 640, 240)
    assert gc.brief_from_request(req, {}).palette == ("#5965f2",)
    assert gc.brief_from_request(req, {"palette": ["#ff0000", "#00ff00"]}).palette == ("#ff0000", "#00ff00")


def test_an_empty_title_is_bad_input():
    req = GraphicsReq(resolve("lower-third/clean"), {"title": "  "}, 3.0, 30.0, 640, 240)
    with pytest.raises(EngineError) as e:
        gc.brief_from_request(req, {})
    assert e.value.kind == "bad_input"


def test_explicit_end_screen_layout_keeps_the_slots_clear():
    req = GraphicsReq(resolve("end-card/clean"), {"title": "Thanks for watching"}, 8.0, 30.0, 1920, 1080)
    b = gc.brief_from_request(req, {"endscreen_layout": "2videos+subscribe"})
    assert b.endscreen_layout == "2videos+subscribe"
    lay = gc.plan(b, 1920, 1080)
    assert lay.panel is None
    assert not endscreen.overlaps(lay.band, b.endscreen_layout, 1920, 1080)
    small = GraphicsReq(resolve("end-card/clean"), {"title": "Thanks"}, 8.0, 30.0, 880, 300)
    assert not gc.brief_from_request(small, {}).endscreen_layout  # a box, not the frame: a card


def test_hex_colours_are_checked():
    assert gc.hex_rgba("#ff8000") == (255, 128, 0, 255)
    assert gc.hex_rgba("#15181de6")[3] == 0xE6
    with pytest.raises(EngineError):
        gc.hex_rgba("orange")


def test_unpremultiply_restores_straight_alpha():
    px = np.array([[[64, 32, 0, 128], [0, 0, 0, 0]]], np.uint8)
    out = gc.unpremultiply(px)
    assert tuple(out[0, 0]) == (128, 64, 0, 128) and tuple(out[0, 1]) == (0, 0, 0, 0)


# ------------------------------------------------------------------------------------------------- rendering
def _ctx(tmp_path: Path, params: dict | None = None) -> EngineCtx:
    s = tmp_path / "scratch"
    s.mkdir(exist_ok=True)
    return EngineCtx(backend="cpu", scratch=s, params=params or {}, log=lambda m: None)


@ffmpeg_only
@pytest.mark.parametrize(
    ("template", "params", "size"),
    [
        ("lower-third/clean", {"title": "Ana Diaz", "subtitle": "Host"}, (480, 160)),
        ("chapter-card/clean", {"eyebrow": "Chapter 2", "title": "Context"}, (520, 180)),
        ("stat-card/clean", {"title": "+2°F", "subtitle": "since 1880"}, (400, 200)),
    ],
)
def test_cards_render_exact_frames_with_alpha_and_exit(stand_in, monkeypatch, tmp_path, template, params, size):
    monkeypatch.setattr(gc, "_find_spec", lambda m: object())
    _font()
    w, h = size
    req = GraphicsReq(resolve(template), params, 1.5, 30.0, w, h)
    res = gc.cinetic.run(req, _ctx(tmp_path))
    assert res.frames == 45 and count_frames(res.clip) == 45
    assert "kinetic" not in sys.modules and "lettering" not in sys.modules
    first, mid, last = _rgba(res.clip, 0), _rgba(res.clip, 25), _rgba(res.clip, 44)
    assert first[..., 3].max() < 255  # it arrives
    assert mid[..., 3].max() == 255 and (mid[..., 3] == 0).any()  # a card on a transparent box
    assert last[..., 3].sum() < mid[..., 3].sum()  # and leaves


@ffmpeg_only
def test_settled_cards_open_drawn_and_hold_to_the_end(stand_in, monkeypatch, tmp_path):
    monkeypatch.setattr(gc, "_find_spec", lambda m: object())
    _font()
    req = GraphicsReq(
        resolve("title-card/clean"), {"title": "Opening"}, 1.0, 30.0, 480, 200, start_settled=True, end_settled=True
    )
    res = gc.cinetic.run(req, _ctx(tmp_path))
    np.testing.assert_array_equal(_rgba(res.clip, 0), _rgba(res.clip, 29))


@ffmpeg_only
@pytest.mark.parametrize(("w", "h"), [(640, 360), (360, 640), (480, 480)])
def test_plain_end_card_centres_both_lines_over_an_even_scrim(stand_in, monkeypatch, tmp_path, w, h):
    monkeypatch.setattr(gc, "_find_spec", lambda m: object())
    params = {"title": "Thank you", "subtitle": "Watch again", "colors": {"surface": "#281643"}}
    req = GraphicsReq(resolve("end-card/clean"), params, 1.6, 30, w, h, end_settled=True)
    defaults = gc.cinetic.manifest.param_defaults()
    brief = gc.brief_from_request(req, defaults)
    layout = gc.plan(brief, w, h)
    assert not brief.endscreen_layout and not layout.stroke_y
    assert layout.title_y < 0.5 < layout.second_y
    assert gc.plan(gc.Brief("end-card", "Bye"), w, h).title_y == 0.5
    clip = gc.cinetic.run(req, _ctx(tmp_path, defaults)).clip
    opening, arriving, held = (_rgba(clip, i) for i in (3, 9, 47))
    assert 0 < opening[..., 3].max() < arriving[..., 3].min() < held[..., 3].min()
    assert 0.85 <= held[..., 3].min() / 255 <= 0.90
    np.testing.assert_allclose(held[0, 0, :3], [40, 22, 67], atol=3)
    y, x = np.where(held[..., 3] > 245)
    assert abs((x.min() + x.max()) / 2 - w / 2) < w * 0.03
    assert abs((y.min() + y.max()) / 2 - h / 2) < h * 0.03
    assert held[: h // 2, :, 3].max() == held[h // 2 :, :, 3].max() == 255


def test_closing_credit_never_shrinks_below_the_advertised_text_size(monkeypatch):
    """The closing card's second line is fitted to the template's minimum size, so QA's text size is the real one."""

    class Stop(Exception):
        pass

    asked = []

    def spy(kinetic, font, text, px, w, h, cy, band, min_px=0.0):
        asked.append((text, min_px))
        if len(asked) == 2:
            raise Stop

    monkeypatch.setitem(sys.modules, "skia", types.ModuleType("skia"))
    monkeypatch.setattr(gc, "_fit", spy)
    brief = gc.Brief("end-card", "Thank you", subtitle="Footage and music credits", font="x.ttf", min_px=30.0, duration=2.0)
    with pytest.raises(Stop):
        gc.render_brief(brief, 640, 360, 30.0, Path("unused.mov"), object())
    assert asked[1] == ("Footage and music credits", 30.0)


@ffmpeg_only
def test_end_screen_keeps_every_slot_transparent(stand_in, monkeypatch, tmp_path):
    monkeypatch.setattr(gc, "_find_spec", lambda m: object())
    _font()
    W, H = 640, 360
    req = GraphicsReq(resolve("end-card/clean"), {"title": "Thanks for watching", "subtitle": "More below"}, 1.0, 30.0, W, H)
    res = gc.cinetic.run(req, _ctx(tmp_path, {"endscreen_layout": "video+subscribe"}))
    for n in (5, 20):
        a = _rgba(res.clip, n)[..., 3]
        assert a.max() == 255
        for s in endscreen.slots("video+subscribe", W, H):
            x0, y0, x1, y1 = (int(v) for v in s.box())
            assert a[y0:y1, x0:x1].max() == 0, s


def test_engine_without_cinetic_is_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv(gc.ENV_DIR, str(tmp_path / "nowhere"))
    monkeypatch.setattr(gc.Path, "home", lambda: tmp_path)
    req = GraphicsReq(resolve("lower-third/clean"), {"title": "A"}, 1.0, 30.0, 320, 120)
    with pytest.raises(EngineError) as e:
        gc.cinetic.run(req, _ctx(tmp_path))
    assert e.value.kind == "unavailable" and not gc.cinetic.probe("cpu")


@ffmpeg_only
@pytest.mark.skipif(not gc.cinetic_status()["ok"], reason="Cinetic Studio is not installed on this machine")
def test_waves_title(tmp_path):
    params = {"title": "Choose wide", "next_word": "i", "last_word": "wider"}
    req = GraphicsReq(resolve("title-card/waves"), params, 2, 12, 320, 180)
    res = gc.cinetic.run(req, _ctx(tmp_path))
    assert res.frames == 24 and count_frames(res.clip) == 24
    first, second, third = [_rgba(res.clip, n) for n in (0, 8, 16)]
    assert first[..., 3].min() == 255
    assert not np.array_equal(first[:40], second[:40])  # the strands move above the title
    # The middle word occupies only a sliver of the original slot.
    widths = [np.count_nonzero((frame[80:135, :, 2] > 220).any(axis=0)) for frame in (first, second, third)]
    assert 0 < widths[1] < widths[0] / 2 < widths[2]


@ffmpeg_only
@pytest.mark.skipif(not gc.cinetic_status()["ok"], reason="Cinetic Studio is not installed on this machine")
def test_real_cinetic_install_renders_a_lower_third(tmp_path):
    _font()
    req = GraphicsReq(resolve("lower-third/clean"), {"title": "Ana Diaz", "subtitle": "Host"}, 1.0, 30.0, 640, 200)
    res = gc.cinetic.run(req, _ctx(tmp_path))
    assert count_frames(res.clip) == 30 and _rgba(res.clip, 20)[..., 3].max() == 255


# ------------------------------------------------------------------------------------------------- the stage falls back
def test_stage_falls_back_to_the_builtin_renderer_with_a_notice(ctx_factory, monkeypatch, tmp_path):
    import io

    from rushes.events import Events
    from rushes.stages import graphics as gstage

    from .test_graphics import _ctx as gctx

    monkeypatch.setenv(gc.ENV_DIR, str(tmp_path / "nowhere"))
    monkeypatch.setattr(gc.Path, "home", lambda: tmp_path)
    builtin = fake_engine("graphics/hyperframes")
    saved = GRAPHICS._engines.get("graphics/hyperframes")  # noqa: SLF001
    GRAPHICS._engines["graphics/hyperframes"] = builtin  # noqa: SLF001
    try:
        sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
        lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Title", "subtitle": ""}
        ctx = gctx(
            ctx_factory, sentences=sents, runtime=12.0, **{"graphics.engine": "graphics/cinetic", "graphics.lower_third": lt}
        )
        sink = io.StringIO()
        ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
        ctx.events.start_run(ctx.outdir, ["graphics"], take="take", profile="t")
        ctx.events.stage_start("graphics")
        ctx.stage = "graphics"
        if not has_ffmpeg():
            pytest.skip("needs ffmpeg")
        gstage.graphics(ctx)
        evs = [json.loads(x) for x in sink.getvalue().splitlines() if x.strip()]
        (n,) = [e for e in evs if e["type"] == "notice"]
        assert "Cinetic renderer is not ready" in n["message"] and gc.UPSTREAM in n["fix"]
        doc = json.loads(ctx.w("graphics.json").read_text())
        assert [c["kind"] for c in doc["cues"]] == ["lower-third"]
    finally:
        if saved is not None:
            GRAPHICS._engines["graphics/hyperframes"] = saved  # noqa: SLF001


def test_select_can_override_the_profile_choice(ctx_factory):
    from rushes.engines.select import select

    eng = fake_engine("graphics/other")
    GRAPHICS.register(eng)
    try:
        ctx = ctx_factory(**{"graphics.engine": "graphics/nope-not-here"})
        assert select("graphics", ctx, choice="graphics/other").manifest.id == "graphics/other"
    finally:
        GRAPHICS._engines.pop("graphics/other", None)  # noqa: SLF001


def test_auto_draws_with_cinetic_where_it_is_installed_else_with_another(ctx_factory, monkeypatch):
    from rushes.engines import graphics_cinetic as gc
    from rushes.engines.select import select

    st = {"ok": True, "reason": "", "dir": "", "fix": ""}
    monkeypatch.setattr(gc, "cinetic_status", lambda: st)
    saved = dict(GRAPHICS._engines)  # noqa: SLF001
    try:
        GRAPHICS._engines.clear()  # noqa: SLF001
        GRAPHICS.register(fake_engine("graphics/other"))  # registered first: the order does not decide
        GRAPHICS._engines["graphics/cinetic"] = gc.cinetic  # noqa: SLF001
        ctx = ctx_factory(**{"graphics.engine": "auto"})
        assert select("graphics", ctx).manifest.id == "graphics/cinetic"
        assert select("graphics", ctx, choice="graphics/other").manifest.id == "graphics/other"
        st["ok"] = False
        assert select("graphics", ctx).manifest.id == "graphics/other"
    finally:
        GRAPHICS._engines.clear()  # noqa: SLF001
        GRAPHICS._engines.update(saved)  # noqa: SLF001


def test_auto_never_picks_an_explicit_only_engine(ctx_factory):
    from rushes.engines.select import select

    saved = dict(GRAPHICS._engines)  # noqa: SLF001
    try:
        GRAPHICS._engines.clear()  # noqa: SLF001
        named = fake_engine("graphics/named")
        object.__setattr__(named.manifest, "explicit_only", True)
        GRAPHICS.register(named)
        GRAPHICS.register(fake_engine("graphics/other"))
        ctx = ctx_factory(**{"graphics.engine": "auto"})
        assert select("graphics", ctx).manifest.id == "graphics/other"
        assert select("graphics", ctx, choice="graphics/named").manifest.id == "graphics/named"
    finally:
        GRAPHICS._engines.clear()  # noqa: SLF001
        GRAPHICS._engines.update(saved)  # noqa: SLF001


@ffmpeg_only
def test_closing_scrim_survives_stage_and_blank_frame_qa(ctx_factory, stand_in, monkeypatch):
    from types import SimpleNamespace

    from rushes import overlays
    from rushes.artifacts import read_artifact
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages import qa
    from rushes.stages.graphics import graphics_gates

    from .test_graphics import END
    from .test_graphics import _ctx as graphics_ctx

    monkeypatch.setattr(gc, "_find_spec", lambda m: object())
    ctx = graphics_ctx(
        ctx_factory,
        runtime=8,
        face=[0.4, 0.3, 0.2, 0.3],
        **{
            "graphics.engine": "graphics/cinetic",
            "graphics.end_card": END,
            "render.width": 640,
            "render.height": 360,
            "graphics.params.endscreen_layout": "video+subscribe",
        },
    )
    assert run_stage(ctx, load_stages()["graphics"])
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    (cue,) = doc["cues"]
    assert "auto_trim" not in cue and cue["end_settled"]
    assert 0.85 <= cue["text_surface_alpha"] <= 0.9
    assert graphics_gates(doc)[0]["end_card_face_clear"]
    monkeypatch.setattr(qa, "_master_frame", lambda *_: np.zeros((360, 640, 3), np.uint8))
    run = SimpleNamespace(art=lambda *_: doc, edl={"fps": 30}, fps=30, Q={}, master=None)
    ok, info, heal = qa.overlays_not_blank(run, overlays.load(ctx))
    assert ok and not heal, info
