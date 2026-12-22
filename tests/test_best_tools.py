"""Offline checks for the private tools and the setup offer."""

import hashlib
import io
import os

import pytest

from rushes import tools, util
from rushes.contract import RushesError


def test_official_programs():
    pin = tools.deepfilternet_pin()
    assert pin["version"] == "v0.5.6"
    assert set(pin["files"]) == {"linux-x64", "linux-arm64", "darwin-x64", "darwin-arm64", "win-x64"}
    for f in pin["files"].values():
        assert f["url"].startswith("https://github.com/Rikorose/DeepFilterNet/releases/download/v0.5.6/deep-filter-0.5.6-")
        assert len(f["sha256"]) == 64 and f["size"] > 26000000


def test_private_denoiser(tmp_path, monkeypatch):
    monkeypatch.setattr(util, "user_data_dir", lambda: tmp_path)
    monkeypatch.setattr(tools.shutil, "which", lambda _: "system")
    assert util.find_deep_filter() == "system"
    content = b"program"
    calls = []

    def download(req, timeout):
        calls.append(req.full_url)
        return io.BytesIO(content)

    monkeypatch.setattr(tools.urllib.request, "urlopen", download)
    pin = tools.deepfilternet_pin()
    f = dict(pin["files"]["linux-x64"], size=len(content))
    monkeypatch.setattr(tools, "deepfilternet_pin", lambda: dict(pin, files={tools.node_platform(): f}))
    with pytest.raises(RushesError, match="sha256"):
        tools.install_deepfilternet()
    assert not any(p.is_file() for p in tmp_path.rglob("*"))
    f["sha256"] = hashlib.sha256(content).hexdigest()
    exe = tools.install_deepfilternet()
    assert exe.read_bytes() == content and os.access(exe, os.X_OK)
    assert util.find_deep_filter() == str(exe)
    assert tools.install_deepfilternet() == exe and len(calls) == 2


def test_best_plan_is_offline_and_hardware_aware(monkeypatch):
    from rushes import hardware, toolreport

    monkeypatch.setattr(hardware, "gpu_vram_gb", lambda _: 0)
    monkeypatch.setattr(
        toolreport,
        "machine",
        lambda *_: {
            name: (False, "fix")
            for name in (
                "DeepFilterNet",
                "HyperFrames",
                "Cinetic",
                "earshot",
                "ffmpeg-normalize",
                "BiRefNet cut-out",
                "a local scene model",
                "a video generator",
            )
        },
    )
    plan = tools.best_plan()
    assert {i["id"] for i in plan["items"]} == {
        "deepfilternet",
        "hyperframes",
        "cinetic",
        "earshot",
        "ffmpeg-normalize",
        "birefnet-general-lite",
    }
    assert all(i["size"] and i["licence"] for i in plan["items"])
    assert "docs/how-to/wangp.md" in str(plan["guides"])
    monkeypatch.setattr(hardware, "gpu_vram_gb", lambda _: 16)
    assert "flux2-klein" in {i["id"] for i in tools.best_plan()["items"]}


@pytest.mark.parametrize("yes", [True, False])
def test_best_asks_once_then_continues(monkeypatch, capsys, yes):
    import sys

    from rushes import cli, models

    items = [{"id": name, "name": name, "size": "1 MB", "licence": "MIT"} for name in ("deepfilternet", "birefnet-portrait")]
    monkeypatch.setattr(tools, "best_plan", lambda: {"items": items, "guides": []})
    calls = []

    def broken():
        calls.append("deepfilternet")
        raise OSError("bad download")

    monkeypatch.setattr(tools, "install_deepfilternet", broken)
    monkeypatch.setattr(models, "fetch", calls.append)
    monkeypatch.setattr(tools, "_packages", lambda *_: None)
    monkeypatch.setattr(sys, "stdin", io.StringIO("yes\n"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    assert cli.main(["tools", "install", "best"] + (["--yes"] if yes else [])) != 0
    assert calls == ["deepfilternet", "birefnet-portrait"]
    out = capsys.readouterr()
    assert "1 MB" in out.err and "MIT" in out.err and out.err.count("[y/N]") == int(not yes)
    assert "deepfilternet" in out.err and "bad download" in out.err


def test_setup_offer_is_optional(monkeypatch):
    from rushes import firstrun

    plan = {"items": [{"id": "earshot", "name": "earshot", "size": "~10 MB", "licence": "MIT"}], "guides": []}
    monkeypatch.setattr(tools, "best_plan", lambda: plan)
    installed = []
    monkeypatch.setattr(tools, "install_best", lambda p: installed.append(p) or {})
    for answer in ("", "yes"):
        answers = iter(["no", answer])
        firstrun._check(lambda _, answers=answers: next(answers))
    assert installed == [plan]


def test_cli_and_audio_use_the_private_copy(tmp_path, monkeypatch):
    from rushes import cli, hardware
    from rushes.stages import audio

    monkeypatch.setattr(util, "user_data_dir", lambda: tmp_path)
    exe = tools.deep_filter_path()

    def install():
        exe.parent.mkdir()
        exe.write_bytes(b"program")
        exe.chmod(0o700)
        return exe

    monkeypatch.setattr(tools, "install_deepfilternet", install)
    env, rc = cli.call(["tools", "install", "deepfilternet"])
    assert rc == 0 and env["data"]["path"] == str(exe)
    seen = []
    monkeypatch.setattr(hardware, "_cmd", lambda args, timeout: seen.append(args) or "deep-filter 0.5.6")
    rep = {"stages": {"denoise": "denoise: DeepFilterNet"}}
    audio._record_versions(rep)
    assert rep["denoise_version"] == "deep-filter 0.5.6" and seen == [[str(exe), "--version"]]
