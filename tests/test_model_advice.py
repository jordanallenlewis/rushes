import time

import pytest

from rushes import model_choices, profiles
from rushes.model_advice import GIB, advise


def device(wid="local", **kwargs):
    backend = "cpu" if wid == "local" else "cuda"
    return (
        dict(
            id=wid,
            online=True,
            name=wid.title(),
            at=time.time(),
            cpu="CPU",
            threads=4,
            paired=wid != "env",
            ram=16 * GIB,
            free=12 * GIB,
            disk=20 * GIB,
            installed={},
            remaining={},
            engines={m.engine: [backend] for m in model_choices.catalogue()},
            cards={"cuda": dict(name="Card", total=16 * GIB, free=16 * GIB, shared=False)},
            queue=0,
            busy=False,
            upload=2_000_000,
        )
        | kwargs
    )


def row(*devices, job="speech", overrides=None, prefs=None):
    result = advise(profiles.load("base", overrides=overrides), list(devices), {"languages": ["en"]} if prefs is None else prefs)
    return next(r for r in result["rows"] if r["job"] == job)


def timed(seconds, load=0, backend="cpu", model="small.en"):
    return {("speech", model, backend): dict(seconds=seconds, load=load, workload="Speech.")}


def test_unknown_speed_and_mixed_languages():
    automatic = row(device(), prefs={})["suggested"]
    assert automatic["model"] == "small" and automatic["quality"] is None and automatic["speed"] is None
    english = row(device())["suggested"]
    assert english["model"] == "small.en" and english["quality"] == 78.6 and english["speed"] is None
    prefs = dict(languages=["en", "es"], choices={"speech": english})
    mixed = row(device(), prefs=prefs)
    assert all(not o["model"].endswith(".en") for o in mixed["options"])
    assert mixed["suggested"]["model"] == "small" and not mixed["current"] and mixed["reason"]
    assert not row(device(), job="align", prefs=prefs)["enabled"]
    comparable = row(device(cpu="i7-12700K", threads=8), prefs=prefs)["suggested"]
    assert comparable["speed"] == 7.8 and comparable["evidence"] == "Estimated"


def test_default_can_be_changed_and_profile_wins():
    saved = next(m for m in model_choices.catalogue() if m.model == "base.en").choice("local")
    prefs = {"choices": {"speech": saved}, "languages": ["en"]}
    r = row(device(), prefs=prefs)
    assert r["current"]["model"] == "base.en" and r["suggested"]["model"] == "small.en"
    r = row(device(), prefs=prefs, overrides=["transcribe.model=medium"])
    assert r["current"]["model"] == "medium.en" and r["saved"] == saved
    saved["revision"] = "old"
    assert not row(device(), prefs=prefs)["current"]


def test_queue_transfer_and_load_change_the_winner():
    local = device(timings=timed(8, 1))
    peer = device("peer", timings=timed(4, 1, "cuda"), queue=1)
    best = row(local, peer)["suggested"]
    assert best["computer"] == "peer" and best["speed"] == 7
    for change in (dict(upload=100_000), dict(queue=10), dict(at=time.time() - 400), dict(online=False), dict(busy=True)):
        assert row(peer | change, local)["suggested"]["computer"] == "local"
    assert row(peer, local, overrides=["hardware.where.transcribe=cpu"])["suggested"]["computer"] == "local"
    assert row(peer, local, overrides=["hardware.remote=off"])["suggested"]["computer"] == "local"


def test_a_pending_inventory_is_visible_but_cannot_be_chosen():
    peer = device("peer", online=False, checking=True)
    result = advise(profiles.load("base"), [peer], {})
    assert result["devices"][0]["checking"]
    assert not any(r["options"] for r in result["rows"])
    saved = next(m for m in model_choices.catalogue() if m.model == "small.en").choice("peer")
    choice = row(peer, prefs={"choices": {"speech": saved}, "languages": ["en"]})
    assert "not known yet" in choice["reason"]


def test_ties_and_slow_models():
    a, b = (device(k, timings=timed(100, backend="cuda")) for k in ("alpha", "beta"))
    assert row(b, a)["suggested"] == row(a, b)["suggested"]
    assert row(b, a)["suggested"]["computer"] == "alpha"
    b["timings"] = timed(80, backend="cuda", model="medium.en")
    winner = row(a, b)["suggested"]
    assert winner["slow"] and winner["computer"] == "beta"
    a["timings"].update(timed(10, backend="cuda", model="small"))
    b["timings"] = timed(20, backend="cuda")
    assert row(a, b)["suggested"]["quality"] == 78.6


@pytest.mark.parametrize(("free", "busy"), [(None, True), (2 * GIB, True), (3 * GIB, False)])
def test_capacity_and_current_pressure(free, busy):
    peer = device("peer")
    card = peer["cards"]["cuda"]
    card["free"] = free
    assert row(peer)["current"]["busy"] is busy
    card.update(shared=True, free=None)
    peer["ram"] = 3 * GIB
    assert row(peer)["current"]["model"] == "small.en"
    peer["ram"] = GIB
    assert not row(peer)["current"]


def test_installed_only_on_unpaired_and_disk():
    env = device("env")
    assert not row(env)["options"]
    speech = row(device())["current"]
    env["installed"] = {speech["model"]: speech["revision"]}
    assert row(env)["current"]["extra"] == 0
    assert not row(device(disk=1))["current"]
    assert row(device(disk=1, remaining={"small.en": 1}))["current"]["extra"] == 1
