"""Hardware names the older computer and gives a remedy for each part it cannot download."""

import pytest

import rushes
from rushes import filters, readiness, worker, workers
from rushes.engines import remote


@pytest.mark.parametrize(
    ("ours", "theirs", "side"),
    [
        ("0.4.0b2", "0.4.1", "this computer"),
        ("0.4.0b2", " 0.4.1 ", "this computer"),
        ("0.4.1", "0.4.2", "this computer"),
        ("0.4.10", "0.4.2", "the other device"),
        ("0.4.2", "0.4.2-beta.1", "the other device"),
    ],
)
def test_worker_and_parts_agree_on_the_older_copy(monkeypatch, ours, theirs, side):
    monkeypatch.setattr(rushes, "__version__", ours)
    monkeypatch.setattr(workers, "find", lambda _: {})
    status = remote.RemoteStatus("busy", version=theirs, mismatches=["other engine"])
    monkeypatch.setattr(remote, "doctor_probe_config", lambda *a, **kw: status)
    row = workers.row(remote.RemoteConfig("https://192.0.2.3", worker_id="one"))
    assert row["state"] == "update" and row["update"] == side
    assert ours in row["why"] and theirs in row["why"]
    notice = readiness.update_notice(row["update"], "menu")
    assert notice["can_update"] == (side == "this computer")
    assert notice["message"].startswith("This computer" if notice["can_update"] else "The paired device")


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path))
    monkeypatch.setenv("RUSHES_DESKTOP", "cpu")
    monkeypatch.setenv("RUSHES_MANAGED", "1")
    monkeypatch.setenv("RUSHES_GRAPHICS_MB", "1800")
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    monkeypatch.setattr(readiness, "installed", lambda _: False)
    monkeypatch.setattr(readiness, "probe", lambda: ({"encode/ffmpeg": []}, {"nvidia": {}}, {}))
    monkeypatch.setattr(filters, "refusal", lambda _: "")


def parts():
    report = readiness.inventory(True)
    by_id = {p["id"]: p for p in report["parts"]}
    for task in report["tasks"]:
        for mid in task["missing"]:
            assert by_id[mid]["download"] or by_id[mid]["fix"]
    return by_id


def test_ffmpeg_and_nvidia_use_local_desktop_actions(desktop):
    here = parts()
    assert "Hardware" in here["ffmpeg"]["fix"] and "Hardware" in here[readiness.NVIDIA]["fix"]
    assert here[readiness.NVIDIA]["size"] == 1_800_000_000
    assert not here["ffmpeg"]["download"] and here[filters.ID]["download"]
    assert "desktop engine" in here["onnxruntime"]["fix"]
    with pytest.raises(ValueError):
        readiness.validate(["ffmpeg"])


def test_optional_graphics_do_not_block_the_local_processor(desktop, monkeypatch):
    backends = {"bokeh/torch": ["cpu"], "asr/faster-whisper": ["cpu"]}
    monkeypatch.setattr(readiness, "probe", lambda: (backends, {"nvidia": {}}, {}))
    monkeypatch.setattr(readiness, "installed", lambda module: module != "torch")
    monkeypatch.setattr(readiness, "speech_cached", lambda: True)
    here = readiness.inventory(True)
    assert {filters.ID, readiness.NVIDIA} <= {p["id"] for p in here["parts"]}
    assert all(t["state"] == "ready" and not t["missing"] for t in here["tasks"] if t["id"] in backends)
    there = readiness.inventory(False)
    assert all(t["state"] == "missing" for t in there["tasks"] if t["id"] in backends)


def test_ffprobe_is_needed_even_with_a_working_encoder(monkeypatch):
    caps = {"ffmpeg": {"present": True, "working_encoders": {"h264_nvenc": True}}, "tools": {"ffprobe": None}}
    monkeypatch.setattr(worker, "worker_engines", lambda _: {})
    monkeypatch.setattr(readiness.hardware, "detect", lambda **_: caps)
    assert not readiness._probe.__wrapped__(0)[0]["encode/ffmpeg"]


def test_pci_card_without_driver_tools_has_no_desktop_download(desktop, monkeypatch):
    monkeypatch.setattr(readiness.hardware, "which", lambda _: None)
    monkeypatch.setattr(readiness.hardware, "_pci_vendors", lambda: {"0x10de"})
    gpus, _ = readiness.hardware.graphics()
    monkeypatch.setattr(readiness, "probe", lambda: ({}, gpus, {}))
    here = parts()
    for pid in (readiness.NVIDIA, filters.ID):
        assert not here[pid]["finish"] and "NVIDIA driver" in here[pid]["fix"]
    assert here[readiness.NVIDIA]["size"] is None


def test_external_and_previous_engines_do_not_promise_desktop_downloads(desktop, monkeypatch):
    monkeypatch.delenv("RUSHES_MANAGED")
    for pid in ("ffmpeg", readiness.NVIDIA, filters.ID):
        assert "different build" in parts()[pid]["fix"]
    monkeypatch.setenv("RUSHES_DESKTOP", "external")
    other = parts()
    assert "ffprobe" in other["ffmpeg"]["fix"]
    assert "external" in other[filters.ID]["fix"] and "rushes[cuda]" in other[readiness.NVIDIA]["fix"]
    monkeypatch.delenv("RUSHES_DESKTOP")
    assert "pip install" in parts()["onnxruntime"]["fix"]


def test_hidden_and_unsupported_components_are_explained(desktop, monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "-1")
    monkeypatch.setattr(readiness.platform, "machine", lambda: "ARM64")
    monkeypatch.setattr(readiness.platform, "system", lambda: "Windows")
    hidden = parts()
    for pid in (readiness.NVIDIA, filters.ID):
        assert not hidden[pid]["finish"] and "CUDA_VISIBLE_DEVICES" in hidden[pid]["fix"]
    assert "YuNet" in hidden["mediapipe"]["fix"]
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES")
    monkeypatch.delenv("RUSHES_GRAPHICS_MB")
    assert "no NVIDIA download" in parts()[readiness.NVIDIA]["fix"]
    monkeypatch.setenv("RUSHES_DESKTOP", "cuda")
    assert "installed" in parts()[readiness.NVIDIA]["fix"]


def test_peer_reason_is_a_code_and_never_becomes_an_instruction(desktop):
    item = {"id": readiness.NVIDIA, "reason": "hidden", "fix": "peer text"}
    wire = {"parts": [item], "method": "menu", "tasks": []}
    fix = readiness.remote_report(wire)["parts"][0]["fix"]
    assert "CUDA_VISIBLE_DEVICES" in fix and "peer text" not in fix
    item["reason"] = "peer text"
    with pytest.raises(ValueError):
        readiness.remote_report(wire)


def test_removed_and_restricted_model_remedies_differ():
    model = {"id": "example", "licence": "Example", "size": 100, "tier": "plugin"}
    removed = readiness.model_part(model | {"status": "unavailable"})
    restricted = readiness.model_part(model | {"status": "missing"})
    assert not removed["finish"] and "removed" in removed["fix"]
    assert not restricted["download"] and "example --accept-licence" in restricted["fix"]
