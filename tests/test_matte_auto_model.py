"""``matte.params.model = "auto"`` takes the best model that fits the graphics card and is downloaded (#1005)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rushes import hardware, readiness, toolreport, tools
from rushes.contract import RushesError
from rushes.engines import PORTS, builtin_ports
from rushes.engines import matte_birefnet as mb
from rushes.pipeline import Stage, load_state, preflight_plan, run

FETCH_HR = "rushes models fetch birefnet-hr-matting"


@pytest.fixture
def card(monkeypatch):
    """A faked graphics card and model folder: ``card(48.0, "portrait")``."""
    builtin_ports()
    engine = PORTS["matte"].engines()["matte/birefnet"]
    there: set[str] = set()

    def model_path(model, **_):
        if model not in there:
            raise RushesError("missing_tool", f"model {model} is not downloaded", fix=f"rushes models fetch {model}")
        return Path(f"/{model}")

    def make(gb: float | None, *models: str, backend: str = "cuda") -> set[str]:
        there.clear()
        there.update(mb.MODELS[m] for m in models)
        monkeypatch.setattr(engine, "_probe", lambda b: b in (backend, "cpu"))
        monkeypatch.setattr(hardware, "gpu_vram_gb", lambda b: gb)
        monkeypatch.setattr("rushes.models.model_path", model_path)
        return there

    return make


def _ctx(ctx_factory, **values):
    base = {"hardware.accel": "cuda", "hardware.remote": "off", "hardware.utilization": False, "matte.enabled": True}
    base |= {"matte.engine": "matte/birefnet", "matte.params.model": "auto", "models.auto_fetch_core": False}
    return ctx_factory(**base | values)


def _run(ctx_factory, monkeypatch, tmp_path, **values):
    """A whole run of a matte step that calls the engine once, its model replaced: (ok, record, events, models used)."""
    engine = PORTS["matte"].engines()["matte/birefnet"]
    used: list[tuple[str, str]] = []
    monkeypatch.setattr(engine, "fn", lambda req, ectx: used.append((ectx.backend, ectx.params["model"])) or req)

    def matte(ctx):
        bound = ctx.engines.select("matte")
        for piece in range(2):
            bound.attempt(piece, ctx)

    stages = {"matte": Stage("matte", matte, ["matte"], [], [], "", module="rushes.pipeline", engine="matte")}
    monkeypatch.setattr("rushes.pipeline.load_stages", lambda: stages)
    ctx = _ctx(ctx_factory, **values)
    ok = run(ctx, only=["matte"])
    events = [json.loads(line) for line in ctx.w("events.ndjson").read_text(encoding="utf-8").splitlines()]
    return ok, load_state(ctx)["stages"]["matte"], events, used


@pytest.mark.parametrize(
    ("gb", "there", "takes"),
    [
        (48.0, ["hr-matting", "portrait", "general-lite"], "hr-matting"),
        (48.0, ["portrait", "general-lite"], "portrait"),
        (48.0, ["portrait"], "portrait"),
        (48.0, ["general-lite"], "general-lite"),
        (48.0, [], "hr-matting"),  # none: the run stops and names the best one
        (12.0, ["hr-matting", "general-lite"], "general-lite"),  # never one that does not fit
        (12.0, ["hr-matting"], "portrait"),
        (None, ["hr-matting", "portrait"], "general-lite"),
    ],
)
def test_the_best_model_that_fits_and_is_there(card, gb, there, takes):
    card(gb, *there)
    model, why = mb.downloaded_model("cuda")
    assert model == takes
    best = mb.auto_model("cuda")[0]
    assert (f"rushes models fetch birefnet-{best}" in why) == (takes != best)


def test_a_large_card_takes_the_best_model_that_is_there(card, ctx_factory, monkeypatch, tmp_path):
    """The reported case: a 48 GB card, only ``portrait`` downloaded, no network."""
    card(48.0, "portrait")
    monkeypatch.setattr("rushes.models.fetch", lambda *a, **k: pytest.fail("a run never downloads by itself"))
    ok, rec, events, used = _run(ctx_factory, monkeypatch, tmp_path)
    assert ok, rec
    assert used == [("cuda", "portrait")] * 2
    assert rec["chosen"]["params"]["model"] == "portrait" and FETCH_HR in rec["resolved"]["matte/birefnet"]["why"]
    (note,) = rec["notices"]
    assert (note["kind"], note["from"], note["to"], note["fix"]) == ("better_model", "hr-matting", "portrait", FETCH_HR)
    (said,) = [e for e in events if e["type"] == "notice"]
    assert "hr-matting model fits this graphics card too" in said["message"]
    assert said["fix"] == FETCH_HR and said["models"] == ["birefnet-hr-matting"] and said["stage"] == "matte"
    plan = events[0]["stage_plan"]["matte"]
    assert plan["model"] == "birefnet-portrait"
    # the CPU behind the card would need the small model: that is said, and no reason to stop
    cpu = plan["candidates"][1]
    assert cpu["backend"] == "cpu" and not cpu["available"] and cpu["fix"] == "rushes models fetch birefnet-general-lite"


def test_without_any_model_the_run_stops_and_names_the_best(card, ctx_factory, monkeypatch, tmp_path):
    card(48.0)
    ok, rec, _, used = _run(ctx_factory, monkeypatch, tmp_path)
    assert not ok and used == [] and rec["phase"] == "preflight"
    assert rec["kind"] == "missing_tool" and rec["fix"] == FETCH_HR


def test_a_card_that_fails_without_a_model_for_the_processor_says_what_is_missing(card, ctx_factory, monkeypatch, tmp_path):
    card(48.0, "portrait")
    engine = PORTS["matte"].engines()["matte/birefnet"]
    real = engine.fn

    def fails(req, ectx):
        if ectx.backend == "cuda":
            raise mb.EngineError("unavailable", "the card went away")
        return real(req, ectx)

    stages = {"matte": Stage("matte", lambda c: c.engines.select("matte").attempt(0, c), ["matte"], [], [], "", engine="matte")}
    monkeypatch.setattr(engine, "fn", fails)
    monkeypatch.setattr("rushes.pipeline.load_stages", lambda: stages)
    ctx = _ctx(ctx_factory)
    assert not run(ctx, only=["matte"])
    rec = load_state(ctx)["stages"]["matte"]
    assert rec["fix"] == "rushes models fetch birefnet-general-lite" and rec["fallbacks"][0]["from"] == "cuda"


def test_a_model_the_profile_names_is_never_replaced(card, ctx_factory, monkeypatch, tmp_path):
    card(48.0, "portrait", "general-lite")
    ok, rec, _, used = _run(ctx_factory, monkeypatch, tmp_path, **{"matte.params.model": "hr-matting"})
    assert not ok and used == [] and rec["kind"] == "missing_tool" and rec["fix"] == FETCH_HR
    ok, rec, events, used = _run(ctx_factory, monkeypatch, tmp_path, **{"matte.params.model": "general-lite"})
    assert ok and {m for _, m in used} == {"general-lite"}
    assert not rec.get("notices") and not [e for e in events if e["type"] == "notice"]


def test_the_best_model_needs_no_notice(card, ctx_factory, monkeypatch, tmp_path):
    card(48.0, "hr-matting", "portrait")
    ok, rec, events, used = _run(ctx_factory, monkeypatch, tmp_path)
    assert ok and {m for _, m in used} == {"hr-matting"}
    assert not rec.get("notices") and not [e for e in events if e["type"] == "notice"]


@pytest.mark.parametrize("online", [True, False])
def test_auto_fetch_gets_the_better_one_and_goes_on_without_it(card, ctx_factory, monkeypatch, tmp_path, online):
    there = card(48.0, "portrait")

    def fetch(model, **_):
        if not online:
            raise RushesError("stage_failed", f"{model}: download failed", fix="check the network and retry")
        there.add(model)

    monkeypatch.setattr("rushes.models.fetch", fetch)
    ok, rec, _, used = _run(ctx_factory, monkeypatch, tmp_path, **{"models.auto_fetch_core": True})
    assert ok and {m for _, m in used} == {"hr-matting" if online else "portrait"}
    assert bool(rec.get("notices")) != online


def test_a_step_that_borrows_the_engine_says_nothing(card, ctx_factory):
    """The thumbnails cut out with a model of their own choice."""
    card(48.0, "portrait")
    ctx = _ctx(ctx_factory)
    assert not ctx.for_stage("thumbnails").engines.select("matte").notices
    assert ctx.for_stage("matte").engines.select("matte").notices


def test_a_worker_is_never_judged_by_the_models_of_this_computer(card):
    engine = PORTS["matte"].engines()["matte/birefnet"]
    card(48.0, "portrait")
    out, _ = engine.remote_resolve_params({"model": "auto"}, "cuda", {})
    assert out["model"] == "hr-matting"
    assert readiness.requirements("matte/birefnet", "cuda", {"cuda": 48.0})[1] == ["birefnet-hr-matting"]


def test_doctor_and_the_tool_report_know_the_model_that_runs(card, ctx_factory, monkeypatch):
    card(48.0, "portrait")
    assert readiness.requirements("matte/birefnet", "cuda", {"cuda": 48.0}, local=True)[1] == ["birefnet-portrait"]
    assert tools.birefnet_model("cuda") == "birefnet-hr-matting"  # what setup offers
    assert tools.birefnet_model("cuda", downloaded=True) == "birefnet-portrait"
    assert mb.missing_model("auto", "cuda") is None
    plan = preflight_plan(_ctx(ctx_factory), {"matte": Stage("matte", print, ["matte"], [], [], "", engine="matte")}, ["matte"])
    assert plan["matte"]["model"] == "birefnet-portrait"
    monkeypatch.setattr("rushes.models.listing", lambda: [{"id": "birefnet-portrait", "status": "fetched"}])
    ready = toolreport.machine({"hardware.accel": "cuda"}.get)["BiRefNet cut-out"]
    assert ready[1] in ("rushes models fetch birefnet-portrait", "rushes tools install best")
