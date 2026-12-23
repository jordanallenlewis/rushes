"""#663: a card's words stay up long enough to read, at a calm reading speed."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from rushes.lint import MAX_CPS, card_reading
from rushes.pipeline import Ctx, run
from rushes.profiles import load
from rushes.stages.captions import Reading
from rushes.stages.qa import card_reading_gate

from .conftest import SAMPLE_SET, has_ffmpeg


def card(seconds, chars=60, kind="title-card", **params):
    return {"id": f"gfx-{kind}", "kind": kind, "out0": 2.0, "out1": 2.0 + seconds, "params": {"title": "x" * chars, **params}}


def test_sixty_characters_need_more_than_a_second():
    [short] = card_reading([card(1.0)], MAX_CPS, 0.3)
    assert (short["t0"], short["seconds"], short["chars"]) == (2.0, 1.0, 60) and short["need_s"] == pytest.approx(3.83, abs=0.01)
    assert card_reading([card(4.0)], MAX_CPS, 0.3) == []


def test_every_text_on_the_card_counts_and_settings_do_not():
    assert card_reading([card(3.0, 40, subtitle="y" * 30)], MAX_CPS, 0.3)[0]["chars"] == 71  # both lines and the break
    assert card_reading([card(1.0, 5, band="0.1,0.2,0.3,0.4" * 9, scrim=0.4)], MAX_CPS, 0.3) == []
    assert card_reading([{"id": "s", "kind": "subscribe", "out0": 0.0, "out1": 0.1, "params": {}}], MAX_CPS, 0.3) == []


def test_a_card_is_read_calmly_even_when_captions_keep_pace_with_fast_speech():
    assert Reading().max_cps == MAX_CPS < load("base", hardware="cpu").get("captions.max_cps")
    r = gate([card(2.5)], **{"captions.max_cps": 28.0})  # 60 characters: enough at 28 a second, not at 17
    assert r.info["card_reading_time"]["max_cps"] == MAX_CPS and r.info["card_reading_time"]["short"]


def gate(cues, **keys):
    values = {"captions.max_cps": 17.0, "qa.card_reading_margin_s": 0.3, **keys}
    Q = {k[3:]: v for k, v in values.items() if k.startswith("qa.")}
    r = SimpleNamespace(ctx=SimpleNamespace(p=lambda k, d=None: values.get(k, d)), Q=Q, gates={}, info={}, warn_only=set())
    r.fps, r.art = 30.0, lambda *_: {"cues": cues}
    card_reading_gate(r)
    return r


def test_the_gate_warns_and_fails_an_end_card_only_on_request():
    assert gate([]).gates == {}
    assert gate([card(4.0)]).gates == {"card_reading_time": True}
    assert gate([card(4.0)], **{"captions.max_cps": 10.0}).gates == {"card_reading_time": False}  # the captions' own limit
    end, title = card(1.0, kind="end-card"), card(1.0)
    assert gate([end]).gates == {"card_reading_time": False} and gate([end]).warn_only == {"card_reading_time"}
    must = {"qa.end_card_must_read": True}
    assert gate([title, end], **must).warn_only == set()
    assert gate([title], **must).warn_only == {"card_reading_time"}
    assert gate([title, end], **must).info["card_reading_time"]["short"][0]["kind"] == "end-card"  # the failure first


@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_short_hold_on_the_sample_take_is_reported(sample_take, tmp_path):
    from rushes.engines.graphics import GRAPHICS, fake_engine

    title = {
        "template": "title-card/clean",
        "title": "A title that takes a while",
        "subtitle": "and a second line under it, longer",
    }
    toml = ", ".join(f'{k} = "{v}"' for k, v in title.items())
    keys = ["graphics.enabled=true", "graphics.hold=1.0", f"graphics.title_card={{{toml}}}"]
    engine = fake_engine()
    GRAPHICS.register(engine)
    try:
        prof = load("talking-head", hardware="cpu", overrides=[*SAMPLE_SET, *keys])
        run(Ctx(take=sample_take, outdir=tmp_path / "out", profile=prof), stop="qa")
    finally:
        GRAPHICS._engines.pop(engine.manifest.id, None)  # noqa: SLF001
    qa = json.loads((tmp_path / "out" / "out" / "qa.json").read_text())
    assert qa["gates"]["card_reading_time"] is False
    assert "card_reading_time" in qa["warned"] and "card_reading_time" not in qa["failed"]
    [short] = qa["info"]["card_reading_time"]["short"]
    assert short["kind"] == "title-card" and short["seconds"] < short["need_s"]
