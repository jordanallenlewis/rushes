"""Explicit local model choices use the existing preparation, locks and destination approval."""

from __future__ import annotations

import hashlib
import io
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from rushes import __version__, filters, model_choices, model_devices, models, readiness, speech_model, workers

from .test_readiness import until

GIB = 1 << 30
SPEECH = "asr/faster-whisper"
MATTE = "matte/birefnet"


def _model(name):
    return next(m for m in model_choices.catalogue() if m.model == name)


@pytest.fixture
def destination(monkeypatch):
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    monkeypatch.setattr(readiness, "available", lambda *_: 20 * GIB)
    monkeypatch.setattr(readiness, "PAUSE_S", (0.02,))
    monkeypatch.setattr(
        readiness, "inventory", lambda local: dict(version=__version__, method="python", parts=[], tasks=[], summary={})
    )
    worker = SimpleNamespace(
        pairing=SimpleNamespace(pairs=lambda: [{"id": "one"}, {"id": "second"}]),
        _closed=False,
        active={},
        running=0,
        busy_check=lambda: "",
        trials=SimpleNamespace(busy=lambda: False),
        _probe_lock=threading.Lock(),
        _probed=None,
        health=lambda: {"engines": {SPEECH: {"backends": ["cuda"]}, MATTE: {"backends": ["cuda"]}}},
    )
    machine = dict(
        ram=16 * GIB,
        cards={"cuda": {"total": 16 * GIB, "shared": False}},
        engines={SPEECH: ["cuda"], MATTE: ["cuda"]},
        installed={},
    )
    monkeypatch.setattr(model_devices, "local", Mock(return_value=machine))
    monkeypatch.setattr(models, "fetch", Mock())
    monkeypatch.setattr(speech_model, "fetch_reviewed", Mock())
    owner = readiness.Preparation(worker)
    owner.notify = Mock()
    return owner


@pytest.mark.parametrize("choices", [False, True])
def test_a_paired_download_request_does_not_wait_for_graphics(destination, monkeypatch, choices):
    mid = "birefnet-portrait"
    go = threading.Event()
    device = model_devices.local.return_value

    def delayed(*_):
        go.wait(3)
        return device if choices else {"parts": [dict(id=mid, name="Portrait", licence="MIT", download=True, size=1)]}

    if choices:
        monkeypatch.setattr(model_devices, "worker_reading", delayed)
    else:
        monkeypatch.setattr(readiness, "inventory", delayed)
    try:
        with pytest.raises(ValueError, match="not known yet"):
            destination.request([mid], "one", choices=choices)
    finally:
        go.set()
    assert not destination.job
    destination.last.clear()
    assert destination.request([mid], "one", choices=choices)["state"] == "waiting"


def test_approval_waits_for_the_destination(destination):
    m = _model("medium.en")
    mid = readiness.choice_id(m)
    assert mid == speech_model.entry(m.model)["id"] and m.revision in mid
    destination.worker.running = 1
    job = destination.request([mid], "one", choices=True)
    assert job["state"] == "waiting" and m.name in destination.notify.call_args.args[0]
    assert model_devices.local.call_args.args[1] == destination.worker.health()["engines"]
    assert "job" not in destination.report("second")
    speech_model.fetch_reviewed.assert_not_called()
    destination.decide(job["key"], True)
    until(destination, "paused")
    destination.worker.trials.busy = Mock(return_value=True)
    destination.worker.running = 0
    destination.wake.set()
    for _ in range(100):
        if destination.worker.trials.busy.called:
            break
        threading.Event().wait(0.01)
    assert destination.worker.trials.busy.called
    speech_model.fetch_reviewed.assert_not_called()
    destination.worker.trials.busy.return_value = False
    destination.wake.set()
    until(destination, "done")
    speech_model.fetch_reviewed.assert_called_once()
    assert speech_model.fetch_reviewed.call_args.args == (m.model,)
    final = readiness.remote_report(destination.report("one"))["job"]
    assert final["key"] == job["key"] and final["files"] == {mid: m.size}
    assert final["done"] == final["total"] == m.size


@pytest.mark.parametrize("reason", ["absent", "no_memory", "installed", "space", "guarded"])
def test_the_destination_can_refuse_even_with_standing_permission(destination, monkeypatch, reason):
    m = _model("birefnet-portrait")
    device = model_devices.local.return_value
    if reason == "absent":
        device["engines"] = {}
    elif reason == "no_memory":
        device["cards"]["cuda"]["total"] = GIB
    elif reason == "installed":
        device["installed"] = {m.model: m.revision}
    elif reason == "space":
        monkeypatch.setattr(readiness, "available", lambda *_: m.size)  # its CUDA copy needs room too
    else:
        monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    destination.allow_all(True)
    with pytest.raises(ValueError):
        destination.request([m.model], "one", choices=True)
    models.fetch.assert_not_called()


@pytest.mark.parametrize(
    "ids",
    [[], [filters.ID], ["someone/model"], ["tiny"], ["video-depth-anything-small"], ["yunet"], ["ced-base-onnx"] * 2, [{}]],
)
def test_pair_cannot_supply_a_source_filter_local_only_or_unreviewed_model(destination, ids):
    with pytest.raises(ValueError):
        destination.request(ids, "one", choices=True)
    assert not destination.job
    models.fetch.assert_not_called()
    speech_model.fetch_reviewed.assert_not_called()


def test_denial_expiry_and_standing_permission_belong_to_the_owner(destination):
    ids = [readiness.choice_id(_model("tiny"))]
    with pytest.raises(ValueError):
        readiness.validate(ids)  # never legal on the Hardware route
    key = destination.request(ids, "one", choices=True)["key"]
    destination.expires = 0
    with pytest.raises(ValueError):
        destination.decide(key, True)
    assert destination.report("one")["job"]["message"] == readiness.SAY["expired"]
    key = destination.request(ids, "second", choices=True)["key"]
    destination.decide(key, False)
    assert destination.poll("second")["job"]["state"] == "declined"
    destination.last.clear()
    with pytest.raises(ValueError, match="ten minutes"):
        destination.request(ids, "second", choices=True)
    speech_model.fetch_reviewed.assert_not_called()
    destination.allow_all(True)
    destination.request(ids, "one", choices=True)
    until(destination, "done")
    speech_model.fetch_reviewed.assert_called_once()


@pytest.mark.parametrize("stop", [True, False])
def test_only_the_requesting_pair_can_pause_and_the_owner_can_stop(destination, monkeypatch, stop):
    m = _model("tiny.en")
    mid = readiness.choice_id(m)
    entered, paused, release = threading.Event(), threading.Event(), threading.Event()

    def receive(model, progress):
        progress(mid, "model.bin", 123, m.size)
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
            try:
                progress(mid, "model.bin", 456, m.size)
            finally:
                paused.set()

    speech_model.fetch_reviewed.side_effect = receive
    monkeypatch.setattr(speech_model, "drop_partial", Mock())
    destination.allow_all(True)
    key = destination.request([mid], "one", choices=True)["key"]
    assert entered.wait(5)
    with pytest.raises(ValueError):
        destination.pause(True, pair="second")
    destination.pause(True, pair="one")
    release.set()
    assert paused.wait(5)
    job = readiness.remote_job(destination.poll("one")["job"])
    assert job["manual"] and job["state"] == "paused" and job["files"] == {mid: 123}
    with pytest.raises(ValueError):
        destination.pause(False, pair="second")
    if stop:
        destination.stop(key)
        assert until(destination, "failed")["message"] == readiness.SAY["ended"]
        speech_model.drop_partial.assert_called_once_with(m.model)
        destination.last.clear()
        with pytest.raises(ValueError, match="ten minutes"):
            destination.request([mid], "one", choices=True)
    else:
        destination.pause(False, pair="one")
        until(destination, "done")
        assert speech_model.fetch_reviewed.call_count == 2
        speech_model.drop_partial.assert_not_called()


def test_group_failure_keeps_verified_progress_for_the_earlier_choice(destination):
    matte, speech = _model("birefnet-general-lite"), _model("base.en")
    ids = [readiness.choice_id(matte), readiness.choice_id(speech)]
    speech_model.fetch_reviewed.side_effect = OSError("private details")
    request = destination.request(ids, "one", choices=True)
    destination.decide(request["key"], True)
    until(destination, "failed")
    job = readiness.remote_report(destination.report("one"))["job"]
    assert job["done"] == matte.size and job["files"] == {ids[0]: matte.size, ids[1]: 0}
    assert job["message"] == readiness.SAY["failed"] and "ids" not in job
    assert destination.allowed["one"] == set(ids)
    destination.last.clear()
    speech_model.fetch_reviewed.side_effect = None
    assert destination.request(ids[1:], "one", choices=True)["state"] == "downloading"
    until(destination, "done")
    assert not destination.allowed
    models.fetch.assert_called_once()


def test_only_ids_travel_over_the_pinned_connection_and_polling_reconnects(destination, monkeypatch):
    peer = dict(url="https://example.invalid", pin="p", token="t")
    monkeypatch.setattr(workers, "find", lambda wid: peer)
    monkeypatch.setattr(workers, "_checked", lambda url: [url])
    m = _model("medium")
    mid = readiness.choice_id(m)

    def post(url, route, body, pin, token, method):
        assert (url, pin, token) == (peer["url"], peer["pin"], peer["token"])
        if method == "POST":
            assert route == "/v1/prepare-models" and body == {"ids": [mid]}
            destination.request(body["ids"], "one", choices=True)
        else:
            assert route == "/v1/readiness" and body == {}
        return destination.poll("one")

    monkeypatch.setattr(workers, "_post", post)
    local = readiness.Preparation()
    job = readiness.check("one", local, [mid], choices=True)["job"]
    assert job["state"] == "waiting"
    with monkeypatch.context() as mp:
        mp.setattr(workers, "_post", Mock(side_effect=workers.PairError("offline")))
        assert "offline" in readiness.check("one", local)["message"].lower()
    destination.decide(job["key"], True)
    until(destination, "done")
    resumed = readiness.check("one", local)["job"]
    assert resumed["state"] == "done" and resumed["key"] == job["key"]
    assert resumed["files"] == {mid: m.size}
    for extra in (dict(key="not a key"), dict(files={"untrusted": 0}), dict(files={mid: -1}), dict(files={mid: True})):
        with pytest.raises(ValueError):
            readiness.remote_job(resumed | extra)


def test_local_speech_runs_the_verified_installer_and_only_counts_missing_bytes(tmp_path, monkeypatch):
    constants = pytest.importorskip("huggingface_hub.constants")
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", False)
    bodies = {"config.json": b"{}", "tokenizer.json": b"{}", "vocabulary.txt": b"one", "model.bin": b"test"}
    files = tuple((name, len(body), hashlib.sha256(body).hexdigest()) for name, body in bodies.items())
    m = _model("tiny")
    monkeypatch.setitem(speech_model.PACKAGES, m.model, (m.revision, files))
    monkeypatch.setitem(speech_model.SIZES, m.model, sum(map(len, bodies.values())))
    monkeypatch.setattr(model_devices, "local", lambda *a: dict(ram=4 * GIB, cards={}, engines={SPEECH: ["cpu"]}, installed={}))
    monkeypatch.setattr(readiness, "inventory", lambda local: dict(parts=[]))
    entry = speech_model.entry(m.model)
    mid = entry["id"]
    kept = models.models_dir() / mid / "config.json.part"
    kept.parent.mkdir(parents=True)
    kept.write_bytes(bodies["config.json"])
    models._identity(kept).write_text(models._pin(entry, entry["files"][0]))
    remaining = speech_model.remaining(m.model)
    monkeypatch.setattr(readiness, "available", lambda *_: remaining)

    def fetch(req, timeout):
        name = req.full_url.rsplit("/", 1)[1]
        assert name != "config.json" and not req.has_header("Authorization")
        return io.BytesIO(bodies[name])

    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *_: SimpleNamespace(open=fetch))
    prep = readiness.Preparation()
    key = readiness.check("local", prep, [mid], choices=True)["job"]["key"]
    until(prep, "done")
    final = readiness.check("local", prep)["job"]
    assert final["key"] == key and final["files"][mid] == remaining + kept.with_suffix("").stat().st_size
    assert speech_model.verified_path(m.model) == kept.parent and not kept.exists()
