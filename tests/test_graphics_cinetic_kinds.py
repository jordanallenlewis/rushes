"""Cards the Cinetic engine does not draw go to the built-in renderer instead of failing the run (#317).

Needs no Cinetic install and no skia: the engines are stand-ins.
"""

from __future__ import annotations

import json
import os
import sys

import pytest

from rushes import toolreport
from rushes.engines import graphics_cinetic as gc
from rushes.engines.graphics import GRAPHICS, GraphicsReq, fake_engine
from rushes.engines.ports import EngineError
from rushes.templates import resolve

from .conftest import has_ffmpeg


def test_cinetic_declares_the_kinds_it_draws_and_refuses_the_rest():
    from rushes.engines.graphics import SUPPORTED_KINDS

    assert SUPPORTED_KINDS["graphics/cinetic"] == frozenset(gc.TEXT_KEYS)
    for tpl in ("subscribe/clean", "end-screen/clean", "source-card/clean", "quote-card/clean"):
        with pytest.raises(EngineError) as ei:
            gc.brief_from_request(GraphicsReq(resolve(tpl), {}, 3.0, 30.0, 640, 360), {})
        assert ei.value.kind == "bad_input" and "does not draw" in str(ei.value)


def test_waves_title_takes_its_words_from_the_project():
    from rushes.contract import RushesError
    from rushes.templates import fill_params, load_spec

    path = resolve("title-card/waves")
    spec = load_spec(path)
    assert spec["box"] == {"w": 1, "h": 1}
    params = fill_params(spec, {"title": "A new start", "subtitle": "Day one"})
    brief = gc.brief_from_request(GraphicsReq(path, params, 3, 30, 640, 360), {})
    assert (brief.title, brief.subtitle) == ("A new start", "Day one")
    assert brief.extra["waves"] == ()
    assert brief.palette == (spec["colors"]["accent"],)
    with pytest.raises(RushesError, match="next_word"):
        fill_params(spec, {"next_word": "two words"})


def test_stage_draws_the_subscribe_card_with_the_builtin_renderer_when_cinetic_is_chosen(ctx_factory, monkeypatch):
    """A card kind Cinetic does not draw never fails the run: the built-in renderer takes it, with one notice (#317)."""
    import io

    from rushes.events import Events
    from rushes.stages import graphics as gstage

    from .test_graphics import _ctx as gctx

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    monkeypatch.setattr(gc, "cinetic_status", lambda: {"ok": True, "reason": "", "dir": "", "fix": ""})
    used: list[tuple[str, str]] = []

    def tracking(eid: str):
        """A fake engine that records which engine drew which template kind."""
        eng = fake_engine(eid)
        inner = eng.fn

        def run(req, ectx):
            used.append((eid, req.template.parent.name))
            return inner(req, ectx)

        eng.fn = run
        return eng

    saved = dict(GRAPHICS._engines)  # noqa: SLF001
    try:
        GRAPHICS._engines["graphics/hyperframes"] = tracking("graphics/hyperframes")  # noqa: SLF001
        cin = tracking("graphics/cinetic")
        GRAPHICS._engines["graphics/cinetic"] = cin  # noqa: SLF001
        sents = [
            {"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."},
            {"id": 1, "t0": 17.0, "t1": 19.0, "text": "Setup."},
            {"id": 2, "t0": 27.0, "t1": 29.0, "text": "The first key point."},
        ]
        lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Title", "subtitle": ""}
        ctx = gctx(
            ctx_factory,
            sentences=sents,
            runtime=40.0,
            **{"graphics.engine": "graphics/cinetic", "graphics.lower_third": lt, "graphics.subscribe": True},
            **{"brand_values.card_color": "#F4F1E8"},  # white text does not read on it
        )
        sink = io.StringIO()
        ctx.w("salience.json").write_text(json.dumps({"sentences": [{"sid": 2, "score": 0.8}]}))
        ctx.events = Events(sinks=[sink], throttle_s=0.0, work_file=False)
        ctx.events.start_run(ctx.outdir, ["graphics"], take="take", profile="t")
        ctx.events.stage_start("graphics")
        ctx.stage = "graphics"
        gstage.graphics(ctx)
        doc = json.loads(ctx.w("graphics.json").read_text())
        kinds = {c["kind"] for c in doc["cues"]}
        assert {"subscribe", "lower-third"} <= kinds, doc
        assert ("graphics/cinetic", "lower-third") in used
        assert ("graphics/hyperframes", "subscribe") in used
        assert next(c for c in doc["cues"] if c["kind"] == "subscribe")["cinetic_status"] == "unsupported"
        assert all(e != "graphics/cinetic" or k != "subscribe" for e, k in used)
        evs = [json.loads(x) for x in sink.getvalue().splitlines() if x.strip()]
        notes = [e for e in evs if e["type"] == "notice" and "does not draw" in e["message"]]
        assert len(notes) == 1
        pale = [e for e in evs if e["type"] == "notice" and "template surface kept" in e["message"]]
        assert pale and {e["video_t"] for e in pale} <= {c["out0"] for c in doc["cues"]}  # each says where its card is
    finally:
        GRAPHICS._engines.clear()  # noqa: SLF001
        GRAPHICS._engines.update(saved)  # noqa: SLF001


@pytest.fixture
def serif_install(tmp_path, monkeypatch):
    scripts = tmp_path / "cinetic"
    scripts.mkdir()
    (scripts / "lettering.py").write_text(
        "import os\n"
        "def shape(font, text):\n"
        "    assert font.endswith('.ttf') and text == 'Aa'\n"
        "    raise ValueError(f'A Serif is flagged as serif. Choose a sans face for all on-screen type. Process {os.getpid()}')\n",
        encoding="utf-8",
    )
    (scripts / "kinetic.py").write_text("import lettering as lt\n", encoding="utf-8")
    monkeypatch.setenv(gc.ENV_DIR, str(scripts))
    monkeypatch.setattr(gc, "_find_spec", lambda name: object())
    return scripts


def test_personal_font_check_runs_in_a_child(serif_install, monkeypatch):
    for name in ("kinetic", "lettering"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    message = gc.face_problem({})
    assert "serif" in message and int(message.split()[-1]) != os.getpid()
    assert "kinetic" not in sys.modules and "lettering" not in sys.modules


def test_a_brand_font_cinetic_refuses_sends_every_card_to_the_builtin_renderer(ctx_factory, monkeypatch, serif_install):
    """Cinetic's lettering draws sans faces only: a serif brand keeps its typeface, drawn by the built-in renderer."""
    from rushes.stages import graphics as gstage

    from .test_graphics import _ctx as gctx

    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")

    assert "serif" in gc.face_problem({})
    used: list[str] = []

    def tracking(eid: str):
        eng = fake_engine(eid)
        inner = eng.fn

        def run(req, ectx):
            used.append(eid)
            return inner(req, ectx)

        eng.fn = run
        return eng

    saved = dict(GRAPHICS._engines)  # noqa: SLF001
    try:
        for eid in ("graphics/hyperframes", "graphics/cinetic"):
            GRAPHICS._engines[eid] = tracking(eid)  # noqa: SLF001
        lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Title", "subtitle": ""}
        sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
        ctx = gctx(
            ctx_factory,
            sentences=sents,
            runtime=40.0,
            **{"graphics.engine": "graphics/cinetic", "graphics.lower_third": lt},
        )
        ctx.stage = "graphics"
        gstage.graphics(ctx)
        assert json.loads(ctx.w("graphics.json").read_text())["cues"]
        assert used and set(used) == {"graphics/hyperframes"}
    finally:
        GRAPHICS._engines.clear()  # noqa: SLF001
        GRAPHICS._engines.update(saved)  # noqa: SLF001


@pytest.mark.parametrize("fault", ["crash", "timeout", "empty"])
def test_cinetic_failure_records_the_affected_card(ctx_factory, monkeypatch, fault):
    import subprocess
    from dataclasses import replace

    from rushes.stages import graphics, qa

    from .test_graphics import _ctx

    def broken(req, ectx):
        if fault == "crash":
            raise RuntimeError("crash")
        if fault == "timeout":
            raise subprocess.TimeoutExpired("draw", 1)
        return None

    cin = fake_engine("graphics/cinetic")
    cin.fn = broken
    cin.manifest = replace(cin.manifest, preferred=True)
    monkeypatch.setitem(GRAPHICS._engines, "graphics/cinetic", cin)
    monkeypatch.setitem(GRAPHICS._engines, "graphics/hyperframes", fake_engine("graphics/hyperframes"))
    ctx = _ctx(
        ctx_factory,
        sentences=[{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}],
        **{
            "graphics.engine": "auto",
            "graphics.lower_third": {"template": "lower-third/clean", "at": "first_sentence", "title": "Title", "subtitle": ""},
        },
    )
    ctx.stage = "graphics"
    graphics.graphics(ctx)
    cue = json.loads(ctx.w("graphics.json").read_text())["cues"][0]
    assert cue["engine"] == "graphics/hyperframes" and cue["cinetic_status"] == "failed"
    assert fault in cue["engine_reason"].lower()
    ctx._shared["tool_ready"] = {name: (True, "fix") for name in toolreport.machine(ctx.p)}
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    qa.tools_family(r)
    assert not r.gates["first_choice"] and "Cinetic" in r.info["first_choice"]["jobs"]
