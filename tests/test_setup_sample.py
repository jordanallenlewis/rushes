"""The setup check times a fresh edit on the bundled take, independently of the export probe."""

import pytest

from rushes import devices, discovery, firstrun, settings, workers

from .conftest import has_ffmpeg
from .test_setup import answers


@pytest.mark.skipif(not has_ffmpeg(), reason="requires ffmpeg")
def test_real_sample_edit_without_export(monkeypatch):
    monkeypatch.setattr(devices, "_check_model", lambda p: devices._row("Model", "CPU", "skipped", ""))
    monkeypatch.setattr(devices, "_check_encode", lambda p: devices._row("Video export", "CPU", "failed", ""))
    check = devices.check(lambda: devices._row("AI", "here", "skipped", ""))
    edit = check["edit"]
    assert edit["state"] == "ok" and edit["where"] == "CPU"
    assert edit["seconds"] > 0 and edit["cuts"] > 0
    assert check["estimate"] is None and not check["ok"]
    assert "10 minutes" in " ".join(firstrun.check_lines(check))


def test_setup_search_and_pair(monkeypatch):
    row = {"name": "Rushes", "address": "https://127.0.0.1:8792", "gpu": "GPU", "version": "1", "memory_gb": 8}
    monkeypatch.setattr(discovery, "search", lambda: {"workers": [row], "note": ""})
    monkeypatch.setattr(devices, "usable_gpu", lambda: None)
    paired = []
    monkeypatch.setattr(workers, "pair", lambda address, code: paired.append((address, code)))
    firstrun.run(answers("find", "1", "123456", "s", "s"))
    assert paired == [(row["address"], "123456")]
    assert settings.read()["hardware.remote"] == "on" and settings.read()["hardware.missing"] == "stop"


def test_check_reports_paired_worker_offline(monkeypatch):
    from rushes.engines import remote

    from .test_lan_runs import _pair

    _pair()
    monkeypatch.setattr(devices, "_check_edit", lambda: {"state": "ok"})
    monkeypatch.setattr(devices, "_check_model", lambda p: {"state": "ok"})
    monkeypatch.setattr(devices, "_check_encode", lambda p: {"state": "ok"})
    monkeypatch.setattr(
        remote, "doctor_probe_config", lambda cfg, **kw: remote.RemoteStatus("unreachable", "offline", worker=cfg.url)
    )
    check = devices.check(lambda: {"state": "skipped"})
    assert not check["ok"] and "offline" in check["rows"][2]["text"]
