"""The on-screen credit line (graphics.credit, #439): drawn while credited footage is on screen, kept clear of the
caption band and of other overlays, and checked by qa's credit_shown gate."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from rushes import credit as CR
from rushes import overlays
from rushes.artifacts import read_artifact, write_artifact
from rushes.pipeline import load_stages

from .test_graphics import CAPTION_KEYS, _ctx, fake_graphics  # noqa: F401 (a fixture)

TEXT = "Footage: NASA. NASA does not endorse this video."


def _span(insert: str, out0: float, out1: float, layout: str = "screen+cam") -> dict:
    f0, f1 = round(out0 * 30), round(out1 * 30)
    sp = {"id": f"broll:{f0:06d}{f1:06d}", "key": [insert, f0], "insert": insert, "phrase": "x", "src": out0, "f0": f0, "f1": f1}
    return sp | {"out0": out0, "out1": out1, "layout": layout, "playback": "restart", "overrun": "hold", "reason": "test"}


def _broll(ctx, spans: list[dict], credited: set[str]) -> None:  # noqa: ANN001
    inserts = {s["insert"]: {"phrases": ["x"], "credit": s["insert"] in credited} for s in spans}
    write_artifact(ctx.w("broll.json"), "broll", {"spans": spans, "dropped": [], "inserts": inserts})


def _run(ctx) -> dict:  # noqa: ANN001
    ctx.stage = "graphics"
    load_stages()["graphics"].fn(ctx)
    ctx.stage = None
    return read_artifact(ctx.w("graphics.json"), "graphics")


def _gate(ctx):  # noqa: ANN001, ANN202
    from rushes.stages import qa

    r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
    qa.credit_gate(r)
    return r


# ------------------------------------------------------------------------------------------------- intervals
def test_credited_inserts_and_the_main_source_set_where_the_credit_must_show():
    spans = [_span("nasa", 2.0, 6.0), _span("own", 8.0, 10.0), _span("nasa", 6.0, 7.0)]
    spans.append(_span("own", 12.0, 15.0) | {"layout": "screen"})
    inserts = {"nasa": {"credit": True}, "own": {}}
    assert CR.needed(spans, inserts, 20.0, main=False) == [(2.0, 7.0, ("nasa",))]  # touching spans join
    # the main source is on screen whenever a screen span does not hide the camera (a screen+cam span keeps it)
    assert CR.needed(spans, inserts, 20.0, main=True) == [(0.0, 12.0, ("main", "nasa")), (15.0, 20.0, ("main",))]
    assert CR.needed(spans, {}, 20.0, main=False) == []


def test_uncovered_lists_what_no_credit_overlay_covers():
    need = [(2.0, 7.0, ("nasa",))]
    assert CR.uncovered(need, [(2.0, 7.0)], 0.034) == []
    assert CR.uncovered(need, [(2.0, 7.0 - 0.02)], 0.034) == []  # within a frame
    assert CR.uncovered(need, [(3.0, 7.0)], 0.034) == [{"t0": 2.0, "t1": 3.0, "sources": ["nasa"]}]


# ------------------------------------------------------------------------------------------------- the stage
def test_the_credit_shows_over_credited_footage_clear_of_the_caption_band(ctx_factory):
    from rushes.caption_band import reserved

    cfg = {"text": TEXT, "place": "bottom"}
    ctx = _ctx(ctx_factory, runtime=20.0, **{"graphics.credit": cfg}, **CAPTION_KEYS)
    _broll(ctx, [_span("nasa", 2.0, 6.0), _span("own", 8.0, 10.0)], {"nasa"})
    doc = _run(ctx)
    rec = doc["credit"]
    assert [(s["out0"], s["out1"], s["sources"]) for s in rec["shown"]] == [(2.0, 6.0, ["nasa"])] and not rec["skipped"]
    (ov,) = [o for o in overlays.load(ctx) if o["kind"] == "credit"]
    box = tuple(ov["box"][k] for k in ("x", "y", "w", "h"))
    band = reserved(ctx)
    assert band is not None and not band.hits(box)  # lifted above the band
    assert box[0] + box[2] <= 1 - 0.04 + 1e-9 and box[1] >= 0.06  # inside the title-safe area, at its right
    assert box[0] > 0.5
    assert ov["text_px"] == CR.text_size(30, 720)
    im = Image.open(ov["clip"])
    assert im.mode == "RGBA" and (im.width, im.height) == (round(box[2] * 1280), round(box[3] * 720))
    assert _gate(ctx).gates["credit_shown"] is True


@pytest.mark.parametrize("place", ["top", "bottom"])
@pytest.mark.parametrize("size", [(1080, 1920), (720, 1280), (540, 960), (360, 640), (900, 1600)])
@pytest.mark.parametrize("margin", [0.02, 0.13])
def test_the_credit_fits_inside_the_platform_edges(ctx_factory, place, size, margin):
    from rushes import profiles
    from rushes.stages.qa import overlay_gates

    w, h = size
    cfg = {"text": "Images by Ocean Studio", "place": place, "when": "always"}
    keys = {"render.width": w, "render.height": h, "graphics.credit": cfg, "qa.overlay_margin": margin}
    ctx = _ctx(ctx_factory, **keys)
    ctx.profile.platforms = profiles.load("short-vertical").platforms
    (shown,) = _run(ctx)["credit"]["shown"]
    box = shown["box"]
    assert box["y"] >= 150 / 1920 and box["y"] + box["h"] <= 1500 / 1920
    assert box["x"] + box["w"] <= 960 / 1080 + 1e-9
    gates, info = overlay_gates(overlays.load(ctx), [], w, h, margin, list(ctx.profile.platforms.values()))
    assert all(gates.values()), info


def test_a_credit_too_wide_for_the_safe_edges_is_left_out(ctx_factory):
    cfg = {"text": "Images by Ocean Studio", "when": "always"}
    ctx = _ctx(ctx_factory, **{"graphics.credit": cfg, "qa.overlay_margin": 0.13, "render.width": 320, "render.height": 720})
    rec = _run(ctx)["credit"]
    assert not rec["shown"] and not overlays.load(ctx)
    assert "title-safe width" in rec["skipped"][0]["reason"]


def test_always_shows_the_whole_video_and_keeps_clear_of_a_card(ctx_factory, fake_graphics):  # noqa: F811
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Lower third title", "subtitle": "Subtitle"}
    keys = {"graphics.lower_third": lt, "graphics.credit": {"text": "Footage: NASA", "when": "always", "place": "bottom"}}
    ctx = _ctx(ctx_factory, sentences=sents, runtime=12.0, **keys)
    doc = _run(ctx)
    (card,) = doc["cues"]
    (shown,) = doc["credit"]["shown"]
    assert (shown["out0"], shown["out1"]) == (0.0, 12.0)
    a, b = card["box"], shown["box"]
    assert not (a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"])


def test_credited_footage_without_its_credit_fails_the_gate(ctx_factory):
    ctx = _ctx(ctx_factory, runtime=20.0)  # no graphics.credit text
    _broll(ctx, [_span("nasa", 2.0, 6.0)], {"nasa"})
    doc = _run(ctx)
    assert "credit" not in doc
    r = _gate(ctx)
    assert r.gates["credit_shown"] is False
    assert r.info["credit"]["uncovered"] == [{"t0": 2.0, "t1": 6.0, "sources": ["nasa"]}]


def test_a_credit_too_long_for_the_frame_is_skipped_with_the_reason(ctx_factory, monkeypatch):
    ctx = _ctx(ctx_factory, runtime=20.0, **{"graphics.credit": {"text": TEXT * 3}})
    _broll(ctx, [_span("nasa", 2.0, 6.0)], {"nasa"})
    told = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **kw: told.append((message.split(":")[1], kw.get("video_t"))))
    rec = _run(ctx)["credit"]
    assert told == [(" credit not shown", 2.0)]  # and where, for the studio's Watch
    assert not rec["shown"] and "title-safe width" in rec["skipped"][0]["reason"]
    assert _gate(ctx).gates["credit_shown"] is False


def test_no_credited_footage_means_no_credit_and_no_gate(ctx_factory):
    ctx = _ctx(ctx_factory, runtime=20.0, **{"graphics.credit": {"text": TEXT}})
    _broll(ctx, [_span("own", 2.0, 6.0)], set())
    rec = _run(ctx)["credit"]
    assert rec["shown"] == [] and "no credited footage" in rec["reason"]
    assert "credit_shown" not in _gate(ctx).gates


def test_the_main_source_credit_follows_the_camera(ctx_factory):
    ctx = _ctx(ctx_factory, runtime=20.0, **{"graphics.credit": {"text": TEXT, "main": True}})
    _broll(ctx, [_span("own", 5.0, 9.0, "screen") | {"layout": "screen"}], set())
    rec = _run(ctx)["credit"]
    assert [(s["out0"], s["out1"]) for s in rec["shown"]] == [(0.0, 5.0), (9.0, 20.0)]
    assert _gate(ctx).gates["credit_shown"] is True


def test_a_profile_file_sets_the_credit_and_tags_an_insert(tmp_path):
    from rushes import profiles as P

    p = tmp_path / "show.toml"
    p.write_text(
        'extends = "talking-head"\n[graphics]\ncredit = { text = "Footage: NASA", place = "top" }\n'
        '[broll.inserts]\nlaunch = { file = "launch-*", phrases = ["the launch"], credit = true }\n'
    )
    prof = P.load(str(p))
    assert not P.validate(prof)
    assert CR.config(prof.get("graphics.credit")) == CR.DEFAULTS | {"text": "Footage: NASA", "place": "top"}
    assert prof.get("broll.inserts")["launch"]["credit"] is True


def test_a_credit_line_does_not_hide_the_chapter_label():
    from rushes.stages.chapterstrip import _covered

    assert _covered({"owner": "graphics", "kind": "graphic", "box": {"w": 0.3, "h": 0.1}})
    assert not _covered({"owner": "graphics", "kind": CR.KIND, "box": {"w": 0.3, "h": 0.05}})


@pytest.mark.parametrize("size", [30, 48])
def test_the_drawn_line_matches_its_measure(tmp_path, size):
    w, h = CR.draw("Footage: NASA", size, tmp_path / "c.png")
    assert (w, h) == CR.measure("Footage: NASA", size) == Image.open(tmp_path / "c.png").size
