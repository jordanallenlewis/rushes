"""What paired computers hear about the graphics filters, and where skin and blur then run (#1032). A real worker on
loopback; the filters themselves are only pretended."""

import time

import pytest

from rushes import filters, hardware
from rushes.engines import builtin_ports, frames
from rushes.engines import remote as rm
from rushes.engines.ports import EngineError
from rushes.engines.select import select
from rushes.worker import Worker

from .test_remote import TOKEN, Running

STUDIO, ATTIC = "Studio card", "Attic"


@pytest.fixture
def there(tmp_path, monkeypatch):
    """A shared computer with an NVIDIA card and the app; ``state["ready"]``: its filters are added."""
    builtin_ports()
    state = {"ready": False}
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "cache"))
    for eng in (frames.skin_piece, frames.bokeh_piece):
        monkeypatch.setattr(eng, "_probe", lambda b: b == "cpu" or (b == "cuda" and state["ready"]))
    monkeypatch.setattr(filters, "lacking", lambda vendors: "app" if "nvidia" in vendors and not state["ready"] else "")
    cards = {"nvidia": {"devices": ["Example"]}}
    monkeypatch.setattr(hardware, "detect", lambda **kw: {"gpus": cards})
    monkeypatch.setattr(hardware, "graphics", lambda: (cards, []))
    w = Running(Worker(token=TOKEN, root=tmp_path / "worker", engines=["skin/torch", "bokeh/torch"]))
    monkeypatch.setattr(w.worker, "machine", lambda: STUDIO)
    monkeypatch.setenv("RUSHES_REMOTE_URL", w.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    monkeypatch.setattr("rushes.workers.local_name", lambda name="": STUDIO)
    rm.reset_clients()
    yield state, w
    w.stop()
    rm.reset_clients()


def chosen(ctx_factory, monkeypatch, family="bokeh"):
    ctx = ctx_factory()
    ctx.stage, said = family, []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, msg, **kw: said.append(msg))
    return select(family, ctx), said


@pytest.mark.parametrize(("family", "does"), [("bokeh", "blur the background"), ("skin", "smooth skin")])
def test_the_step_goes_to_the_card_once_the_filters_are_there(there, ctx_factory, monkeypatch, family, does):
    state, w = there
    bound, said = chosen(ctx_factory, monkeypatch, family)
    assert not any(b.startswith("remote:") for b in bound.backends)
    assert len(said) == 1 and f"{STUDIO} cannot {does} yet: it needs the graphics filters" in said[0]
    assert "choose Add graphics filters" in said[0]
    state["ready"] = True
    w.worker._probed = None  # the worker looks again after a minute
    rm.reset_clients()
    health = w.worker.health()
    assert health["graphics_filters"] == "" and "cuda" in health["engines"][f"{family}/torch"]["backends"]
    bound, said = chosen(ctx_factory, monkeypatch, family)
    assert bound.backends[0] == "remote:cuda" and not said


def test_the_reason_waits_until_the_other_computer_has_looked_at_its_card(there, ctx_factory, monkeypatch):
    """It names its engines first and its card a moment later. Asked in between, it said "offers it on no GPU backend"."""
    real = hardware.detect
    looked = []

    def slow(**kw):
        time.sleep(0.4)
        looked.append(1)
        return real(**kw)

    monkeypatch.setattr(hardware, "detect", slow)
    _, said = chosen(ctx_factory, monkeypatch)
    assert looked and len(said) == 1 and "it needs the graphics filters" in said[0]


def test_the_computer_that_is_on_is_named_before_the_one_that_is_off(there, ctx_factory, monkeypatch):
    on = rm.config_from_env()
    off = rm.RemoteConfig("http://127.0.0.1:9", token="x")
    monkeypatch.setattr(rm, "configs_from_env", lambda *a, **k: [off, on])
    bound, said = chosen(ctx_factory, monkeypatch)
    assert len(said) == 1
    assert said[0].index(f"{STUDIO} cannot blur the background yet") < said[0].index("does not answer")
    assert [n["reason_kind"] for n in bound.notices] == ["not_offered"]


def test_only_a_computer_that_is_off_is_named_as_that(there, ctx_factory, monkeypatch):
    off = [rm.RemoteConfig(f"http://127.0.0.1:{p}", token="x") for p in (9, 11)]
    monkeypatch.setattr(rm, "configs_from_env", lambda *a, **k: off)
    _, said = chosen(ctx_factory, monkeypatch)
    assert len(said) == 1 and said[0].count("does not answer") == 2 and "filters" not in said[0]


def test_a_card_that_can_never_run_them_is_not_told_to_add_them(there, monkeypatch):
    _, w = there
    monkeypatch.setattr(filters, "lacking", lambda vendors: "")
    client = rm.shared_client(rm.config_from_env())
    row = rm.left_out(frames.bokeh_piece, client)
    assert row["code"] == "not_offered" and "filters" not in row["why"]


def early(ctx_factory, monkeypatch, **values):
    ctx = ctx_factory(**values)
    said = []
    monkeypatch.setattr(ctx.events, "emit", lambda type_, stage, **kw: said.append((type_, stage, kw)))
    monkeypatch.setattr("rushes.picture.bokeh_torch.torch_device", lambda accel="auto": None)
    monkeypatch.setattr("rushes.stages.skin.skin_device", lambda setting="auto", accel="auto": (None, "cpu"))
    ctx._shared["caps"] = {"gpus": {}}
    monkeypatch.setattr(type(ctx), "caps", property(lambda self: {"gpus": {}}))
    frames.say_before_start(ctx, ["skin", "bokeh"])
    return said


def test_it_is_said_before_the_build_starts(there, ctx_factory, monkeypatch):
    state, w = there
    said = early(ctx_factory, monkeypatch)
    assert [(t, s, kw["kind"]) for t, s, kw in said] == [("notice", "skin", "warning"), ("notice", "bokeh", "warning")]
    assert STUDIO in said[1][2]["message"] and "processor" in said[1][2]["message"]
    assert "Add graphics filters" in said[1][2]["fix"]
    assert early(ctx_factory, monkeypatch, **{"hardware.accel": "cpu"}) == []  # the user chose the processor
    assert early(ctx_factory, monkeypatch, **{"hardware.remote": "off"}) == []
    state["ready"] = True
    w.worker._probed = None
    rm.reset_clients()
    assert early(ctx_factory, monkeypatch) == []


def test_looking_ahead_never_stops_a_run(there, ctx_factory, monkeypatch):
    def broken(*a, **k):
        raise EngineError("unavailable", "gone")

    monkeypatch.setattr(rm, "configs_from_env", broken)
    assert early(ctx_factory, monkeypatch) == []
