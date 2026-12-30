"""Offline checks for the private tools and the setup offer."""

import hashlib
import io
import os
from collections import defaultdict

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

    monkeypatch.setattr(tools.shutil, "which", lambda _: "installed")
    monkeypatch.setattr(tools, "_platform", lambda: "linux-x64")
    monkeypatch.setattr(hardware, "free_memory_bytes", lambda: 6 << 30)
    monkeypatch.setattr("rushes.copies.disk_room", lambda _: (10 << 30, 1 << 30))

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
                "Bloodshot",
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
        "bloodshot",
        "earshot",
        "ffmpeg-normalize",
        "birefnet-general-lite",
    }
    assert all(i["size"] and i["licence"] for i in plan["items"])
    assert "docs/how-to/wangp.md" in str(plan["guides"])
    monkeypatch.setattr(hardware, "gpu_vram_gb", lambda _: 16)
    monkeypatch.setattr("rushes.generate.scene.total_ram_gb", lambda: 16.0)
    assert "flux2-klein" in {i["id"] for i in tools.best_plan()["items"]}
    monkeypatch.setattr("rushes.generate.scene.total_ram_gb", lambda: 4.0)  # said here, before 20 GB are downloaded
    plan = tools.best_plan()
    assert "flux2-klein" not in {i["id"] for i in plan["items"]}
    assert "needs a machine with 8 GB of system memory and this one has 4.0 GB" in str(plan["guides"])


def test_best_skips_local_film_awaiting_release(monkeypatch):
    from rushes import hardware, plugin_inventory, toolreport

    row = plugin_inventory.plugin("graphics/bloodshot")
    row["files"]["reviewed"] = False
    row.update(ready=False, installable=True, reason="This copy is for testing.")
    monkeypatch.setattr(plugin_inventory, "inventory", lambda: [row])
    monkeypatch.setattr(hardware, "gpu_vram_gb", lambda _: 0)
    monkeypatch.setattr(toolreport, "machine", lambda *_: defaultdict(lambda: (True, ""), Bloodshot=(False, "")))
    plan = tools.best_plan()
    assert not any(item["id"] == "bloodshot" for item in plan["items"])
    assert any(row["reason"] in guide for guide in plan["guides"])


def test_setup_uses_the_same_film_installer(monkeypatch):
    from rushes import plugin_install

    installed = []
    monkeypatch.setattr(plugin_install, "install", installed.append)
    tools._install_best_item("bloodshot")
    assert installed == ["graphics/bloodshot"]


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


@pytest.mark.skipif(os.name != "posix", reason="shell stand-in for the bundled executable")
def test_desktop_install_without_path_tools(tmp_path, monkeypatch):
    import sys
    import venv

    from rushes import hardware, toolreport
    from rushes.engines import graphics_cinetic

    venv.create(tmp_path / "private", with_pip=False)
    python = tmp_path / "private/bin/python"
    uv = tmp_path / "rushes-uv"
    args = tmp_path / "args"
    uv.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{args}"\n')
    uv.chmod(0o700)
    monkeypatch.setenv("RUSHES_UV", str(uv))
    monkeypatch.setenv("PATH", str(python.parent))
    monkeypatch.setattr(sys, "executable", str(python))
    monkeypatch.setattr(hardware, "gpu_vram_gb", lambda _: 0)
    monkeypatch.setattr(graphics_cinetic, "cinetic_status", lambda: {"dir": None, "ok": False})

    monkeypatch.setattr(
        toolreport,
        "machine",
        lambda *_: defaultdict(lambda: (True, ""), {name: (False, "") for name in ("Cinetic", "earshot", "ffmpeg-normalize")}),
    )
    plan = tools.best_plan()
    assert [i["id"] for i in plan["items"]] == ["ffmpeg-normalize"]
    assert any("earshot" in g and "Git" in g for g in plan["guides"])
    assert any("Cinetic" in g and ("FFmpeg" in g or "no tested build" in g) for g in plan["guides"])
    assert tools.install_best(plan) == {}
    argv = args.read_text().splitlines()
    assert argv[:4] == ["pip", "install", "--python", str(python)]
    assert argv[4].startswith("ffmpeg-normalize==")


def test_bundled_uv_installs_offline_into_the_private_python(tmp_path, monkeypatch):
    import shutil
    import subprocess
    import sys
    import venv
    import zipfile

    from rushes import cli, deps

    binary = shutil.which("uv")
    if not binary:
        pytest.skip("needs uv to stand in for the desktop sidecar")
    uv = tmp_path / ("rushes-uv.exe" if os.name == "nt" else "rushes-uv")
    shutil.copy2(binary, uv)
    env = venv.EnvBuilder(with_pip=False)
    env.create(tmp_path / "private")
    python = env.ensure_directories(tmp_path / "private").env_exe
    version = next(c["pinned_version"] for c in deps.load() if c["id"] == "ffmpeg-normalize")
    name = f"ffmpeg_normalize-{version}"
    with zipfile.ZipFile(tmp_path / f"{name}-py3-none-any.whl", "w") as wheel:
        info = name + ".dist-info/"
        wheel.writestr(info + "WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        wheel.writestr(info + "METADATA", f"Metadata-Version: 2.1\nName: ffmpeg-normalize\nVersion: {version}\n")
        wheel.writestr(info + "RECORD", "")
    monkeypatch.setenv("PATH", "")
    monkeypatch.setenv("RUSHES_UV", str(uv))
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_NO_INDEX", "1")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("UV_FIND_LINKS", tmp_path.as_uri())
    monkeypatch.setattr(sys, "executable", python)
    assert not any(shutil.which(name) for name in ("git", "uv", "pip"))
    item = {"id": "ffmpeg-normalize", "name": "ffmpeg-normalize", "size": "1 kB", "licence": "MIT"}
    monkeypatch.setattr(tools, "best_plan", lambda: {"items": [item], "guides": []})
    assert cli.main(["tools", "install", "best", "--yes", "--json"]) == 0
    subprocess.run(
        [
            python,
            "-I",
            "-c",
            f"from importlib import metadata,util; assert not util.find_spec('pip'); assert metadata.version('ffmpeg-normalize') == {version!r}",
        ],
        check=True,
    )
