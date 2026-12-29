"""One measured face for the player and the film, or the complete external subtitles."""

import hashlib
import io
from pathlib import Path
from types import SimpleNamespace

import pysubs2
import pytest

from rushes import caption_fonts, models
from rushes.artifacts import write_artifact
from rushes.contract import RushesError
from rushes.fonts import BOLD
from rushes.serve import live_plan
from rushes.stages import captions, render

from .test_captions_edited_words import caption_take  # noqa: F401


@pytest.mark.parametrize(
    "tag,text,pack",
    [
        ("hi-IN", "धीरे धीरे चलो।", "noto-hi"),
        ("ar", "السّاعة 12:34", "noto-ar"),
        ("ko", "오늘은 맑아요.", "noto-ko"),
        ("ja", "東京", "noto-ja"),
        ("", "えーと、今日は晴れです。", "noto-ja"),
        ("zh", "你好。", "noto-zh-hans"),
        ("zh-Hans-TW", "你好。", "noto-zh-hans"),
        ("zh-Hant", "你好。", "noto-zh-hant"),
        ("zh-TW", "你好。", "noto-zh-hant"),
        ("ru", "Всё хорошо.", ""),
        ("es-MX", "¿Lo ves?", ""),
    ],
)
def test_pack_choice(tag, text, pack):
    assert caption_fonts.pack_for(tag, text) == pack
    if pack:
        entry = next(e for e in models.load() if e["id"] == pack)
        assert entry["licence"] == "OFL-1.1" and not entry.get("core_set")
        assert entry["files"][-1]["name"] == "OFL.txt"
        assert all(entry["pinned_version"] in f["url"] for f in entry["files"][:-1])


def test_offline_keeps_complete_text_without_drawing_boxes(caption_take, monkeypatch):  # noqa: F811
    ctx = caption_take
    ctx.profile.values["transcribe.language"] = "ja"
    text = "えーと、今日は晴れです。"
    write_artifact(ctx.w("words.json"), "words", [{"i": 0, "w": text, "t0": 0, "t1": 1.5}])
    monkeypatch.setattr(models, "fetch", lambda *a, **kw: pytest.fail("a run without permission went online"))
    captions.captions(ctx)
    ass = ctx.w("captions.ass")
    assert caption_fonts.header(ass) == ("", True)
    assert not pysubs2.load(str(ass)).events
    assert all(text in ctx.o("captions." + ext).read_text(encoding="utf-8") for ext in ["srt", "vtt"])
    assert any("noto-ja" in msg for msg in ctx.model_notices)
    assert not caption_fonts.inputs(ctx)


def test_bad_font_pin_never_reaches_the_renderer(ctx_factory, monkeypatch):
    ctx = ctx_factory(**{"models.auto_fetch_core": True})
    entry = next(e for e in models.load() if e["id"] == "noto-hi")
    entry["files"][0].update(size=3, sha256=hashlib.sha256(b"yes").hexdigest())
    monkeypatch.setattr(models, "load", lambda: [entry])
    monkeypatch.setattr(
        models.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=lambda *a, **kw: io.BytesIO(b"bad"))
    )
    result = caption_fonts.prepare(ctx, {"brand": {}, "captions": {}}, [[[0.0, 1.0, "है।"]]], "hi")
    assert result["external"] and not caption_fonts.installed("noto-hi")
    assert not list(models.models_dir().rglob("*.ttf"))


def test_incomplete_coverage_needs_external_tracks(ctx_factory):
    ctx = ctx_factory()
    chunks = [[[0, 1, "अ"]]]
    assert not caption_fonts.covers(BOLD, {"अ"}, "noto-hi")
    with pytest.raises(RushesError, match="caption font"):
        caption_fonts.prepare(ctx, {"brand": {}, "captions": {"srt": False, "vtt": False}}, chunks, "hi")


def test_arabic_direction_reaches_the_player(tmp_path):
    subs = pysubs2.SSAFile()
    subs.events.append(pysubs2.SSAEvent(start=0, end=1000, text="السّاعة 12:34"))
    caption_fonts.finish(subs, {"pack": "noto-ar"})
    path = tmp_path / "captions.ass"
    subs.save(str(path))
    assert caption_fonts.header(path) == ("noto-ar", False)
    assert pysubs2.load(str(path)).styles["Default"].encoding == -1
    plan = live_plan.captions(path, lambda *_: "face", lambda _: [1, 0.8, 0.2])
    assert plan["styles"]["Default"]["rtl"]
    assert plan["events"][0]["spans"][0]["text"] == "السّاعة 12:34"


@pytest.mark.slow
@pytest.mark.parametrize(
    "code,text",
    [
        ("hi", "धीरे धीरे चलो। ठीक है।"),
        ("ar", "السّاعة 12:34"),
        ("ja", "今日は晴れです。"),
        ("zh-Hans", "今天是晴天。"),
        ("zh-Hant", "今天天氣很好。"),
        ("ko", "오늘은 맑아요."),
    ],
)
def test_local_packs_measure_and_draw_the_same_face(ctx_factory, code, text):
    pack = caption_fonts.pack_for(code, text)
    if not (folder := caption_fonts.installed(pack)):
        pytest.skip("requires the optional caption pack")
    ctx = ctx_factory(**{"transcribe.language": code})
    words = [[[0, 1, text]]]
    cfg = caption_fonts.prepare(ctx, {"brand": {}, "captions": {"bold": True}}, words, code)
    assert cfg["pack"] == pack and cfg["brand"]["font_dir"] == str(folder)
    subs = pysubs2.SSAFile()
    subs.styles["Default"].fontname = cfg["brand"]["font"]
    subs.styles["Default"].bold = True
    subs.events.append(pysubs2.SSAEvent(start=0, end=1000, text=text))
    caption_fonts.finish(subs, cfg)
    ass = ctx.w("captions.ass")
    subs.save(str(ass))
    plans = live_plan.Plans()
    plan = live_plan.captions(ass, lambda fam, bold: plans.font(fam, bold, str(folder)), plans.metrics)
    face = plans.fonts[plan["styles"]["Default"]["font"]]
    ctx.w("words.json").write_text(text, encoding="utf-8")
    assert face in caption_fonts.inputs(ctx)
    assert (Path(render.burn_fontsdir(ctx)) / face.name).read_bytes() == face.read_bytes()
