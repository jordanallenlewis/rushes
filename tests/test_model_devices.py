"""The choice page asks for hardware and file status, never a model load or a live transfer."""

import json
import time

import pytest

from rushes import __version__, hardware, model_choices, runplan
from rushes import model_devices as md
from rushes.engines import model_pin, remote, room
from rushes.worker import worker_engines


def test_local_limits_and_reservations(monkeypatch):
    monkeypatch.setattr(md, "_engines", lambda *_: ({"example": ["cuda", "coreml"]}, {}))
    monkeypatch.setattr(md, "_files", lambda *_: ({}, {}))
    monkeypatch.setattr(md.compute, "available_cores", lambda: 6)
    monkeypatch.setattr(md.readiness, "available", lambda: 1300)
    monkeypatch.setattr(hardware, "total_ram_gb", lambda: 10)
    monkeypatch.setattr(hardware, "free_memory_bytes", lambda: 4000 * md.MIB)
    monkeypatch.setattr(hardware, "gpu_memory_mib", lambda _: (12000, 16000))
    monkeypatch.setattr(hardware, "graphics", lambda: ({"nvidia": {"devices": ["First, 1", "Second, 2"]}}, []))
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "1,0")
    with (
        room.reservations.hold("cpu", 1024, lambda _: 4000) as ram,
        room.reservations.hold("cuda", 4096, lambda _: 12000) as card,
    ):
        ram.resident(512)
        card.resident(2048)
        (row,) = md.readings({"hardware.remote": "off", "hardware.threads": 3})
    assert row["at"] <= time.time() and row["online"] and row["id"] == "local"
    assert (row["cores"], row["threads"], row["disk"]) == (6, 3, 1300)
    assert row["ram"] == 5 * md.GIB and row["free"] == (4000 - 512) * md.MIB
    assert row["cards"]["cuda"] == dict(
        name="Second", driver="2", total=16000 * md.MIB, free=(12000 - 2048) * md.MIB, shared=False
    )
    assert row["cards"]["coreml"]["shared"] and row["cards"]["coreml"]["free"] == row["free"]


def test_rocm_reads_only_the_requested_card(monkeypatch):
    monkeypatch.setenv("HIP_VISIBLE_DEVICES", "3")
    monkeypatch.setattr(hardware, "which", lambda _: True)

    def query(command, **kwargs):
        assert command[1:3] == ["-d", "3"]
        return json.dumps({"card3": {"VRAM Total Memory (B)": 8000, "VRAM Total Used Memory (B)": 500}})

    monkeypatch.setattr(hardware, "_cmd", query)
    assert md._rocm() == (7500, 8000)
    monkeypatch.setattr(hardware, "_cmd", lambda *a, **kw: "unavailable")
    assert md._rocm() is None


def test_missing_face_weights_do_not_hide_a_runnable_choice(monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path))
    monkeypatch.setattr(md.readiness, "installed", lambda module: module == "onnxruntime")
    monkeypatch.setattr(md, "mediapipe_available", lambda: False)
    choices = [m for m in model_choices.catalogue() if m.job == "face"]
    engines, _ = md._engines(choices, None)
    assert engines == {"face/yunet": ["cpu"]}
    installed, remaining = md._files(choices)
    assert not installed and remaining["yunet"] == next(m.size for m in choices if m.model == "yunet")


def test_worker_reports_only_its_offered_engines(monkeypatch):
    monkeypatch.setattr(md.readiness, "installed", lambda module: True)
    monkeypatch.setattr(md.devices, "gpu_ready", lambda backend: True)
    monkeypatch.setattr(md, "_cards", lambda *args: {})
    monkeypatch.setattr(md.speech_model, "cached", lambda mid: mid == "tiny.en")
    monkeypatch.setattr(md.settings, "read", lambda: {"llm.model": "private", "hardware.max_memory_gb": 1})
    result = md.worker_reading({"asr/faster-whisper": {"backends": ["cuda", "cpu"]}})
    assert result["engines"] == {"asr/faster-whisper": ["cuda"]}
    assert set(result["installed"]) == {"tiny.en"}
    assert result["ram"] <= md.GIB and "private" not in json.dumps(result)


def test_only_a_live_allowed_compatible_worker_can_offer_a_model(monkeypatch):
    monkeypatch.delenv("RUSHES_AGENT_GUARD", raising=False)
    monkeypatch.delenv(remote.SERVING_ENV, raising=False)
    monkeypatch.setattr(md, "local", lambda p: {})
    monkeypatch.setattr(md.workers, "find", lambda _: {"name": "Desktop"})
    choice = next(m for m in model_choices.catalogue() if m.model == "small.en")
    eid = choice.engine
    version = worker_engines([eid])[eid].manifest.version
    pin = [choice.revision, model_pin.digest(eid, choice.model)]
    meta = {"version": version, "backends": ["cpu", "cuda"], "model_digests": {choice.model: pin}}
    health = dict(
        version=__version__,
        hub_models=True,
        engines={eid: meta},
        busy=True,
        local_models=dict(
            at=int(time.time()),
            ram=900,
            disk=300,
            free=850,
            threads=5,
            cores=8,
            installed={choice.model: choice.revision, "private": "other"},
            remaining={},
            engines={eid: ["cuda"]},
            cards={"cuda": {"name": "Card", "total": 1200, "private": 1}},
        ),
    )
    config = remote.RemoteConfig("", pin="test", worker_id="paired")
    monkeypatch.setattr(remote, "configs_from_env", lambda: [config])

    def paired(*, timed, models, answer_s):
        assert not timed and models and answer_s == 5
        return [dict(runplan._offer(health), id="paired", name="Other", upload_mb_s=8)]

    monkeypatch.setattr(runplan, "paired", paired)

    def read():
        return md.readings({})[1]

    result = read()
    assert result["paired"] and result["online"] and result["busy"] and result["queue"] > 0
    assert result["name"] == "Desktop" and result["upload"] == 8e6
    assert result["engines"] == {eid: ["cuda"]} and result["installed"] == {choice.model: choice.revision}
    assert result["hub_models"]
    raw = health["local_models"]
    installed = raw.pop("installed")
    raw["installed"] = {}
    raw["remaining"] = {choice.model: 0}
    assert read()["remaining"] == {choice.model: 0} and not read()["installed"]
    raw["remaining"] = {choice.model: False}
    assert not read()["remaining"]
    raw["installed"] = installed
    meta["model_digests"][choice.model] = [choice.revision, "old"]
    assert not read()["installed"]
    del meta["model_digests"]
    assert not read()["engines"]
    meta["model_digests"] = {choice.model: pin}
    assert "private" not in json.dumps(result)
    assert md.readings({"hardware.remote_families": ["matte"]})[1]["engines"] == {}
    config = remote.RemoteConfig("", pin="test", worker_id="paired", off=frozenset({"cuda"}))
    assert not read()["engines"]
    config = remote.RemoteConfig("", pin="test", worker_id="paired")
    meta["version"] = "wrong"
    assert not read()["engines"]
    meta["version"] = version
    inventory = health.pop("local_models")
    assert read()["checking"] and not read()["online"] and not read()["engines"]
    health["local_models"] = inventory
    health["version"] = "0.0.1"
    assert not read()["online"]
    monkeypatch.setattr(runplan, "paired", lambda **kw: [dict(id="paired", state="unavailable")])
    assert not read()["online"] and not read()["engines"] and not read()["checking"]


@pytest.mark.parametrize("profile", [{"hardware.remote": "off"}, {"hardware.accel": "cpu"}, {}])
def test_no_poll_when_disabled_or_guarded(monkeypatch, profile):
    monkeypatch.setattr(md, "local", lambda p: {})
    monkeypatch.setattr(remote, "configs_from_env", lambda: pytest.fail("must stay local"))
    if not profile:
        monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    assert [r["id"] for r in md.readings(profile)] == ["local"]
