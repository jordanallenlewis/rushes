"""The studio, doctor and CLI start from the same closed list of graphics jobs."""

import subprocess

import pytest

from rushes import cli, deps, plugin_catalogue, tools
from rushes.engines.graphics_cinetic import KINDS
from rushes.engines.subprocess_adapter import PROTOCOL


def test_manifest(monkeypatch):
    monkeypatch.setattr(tools, "_platform", lambda: "linux-x64")
    cin, hf, film = plugin_catalogue.catalogue()
    assert cin["version"] == "3.0.0" and set(cin["files"]) == {"kinetic.py", "lettering.py"}
    assert {name.split("/")[0] for name in cin["templates"]} == KINDS
    assert hf["version"] == tools.HYPERFRAMES_PIN and hf["files"]["chrome"] == tools.CHROME_PIN
    assert film["explicit_only"] and film["licence"] == "MIT" and film["systems"] == ["linux-x64", "win-x64", "darwin-arm64"]
    assert set(film["files"]["contents"]) == {"film", "LICENSE", "THIRD-PARTY-NOTICES.md"}
    assert film["jobs"]["3d-scene"]["params"]["order"]["default"] == "123"
    for row in (cin, hf, film):
        assert row["protocol"] == PROTOCOL and row["terms"] and row["cost"] == row["vram_gb"] == 0
        assert row["isolation"] == "subprocess" and row["output"]["alpha"] == "straight"
        assert row == plugin_catalogue.plugin(row["id"])
        assert len(row["jobs"]) == 2
        for job in row["jobs"].values():
            assert row["templates"][job["template"]]
            if row is not film:
                assert job["params"]["title"]["maxLength"] > 0


@pytest.mark.parametrize(
    "os_name,machine,target,size,sha256",
    [
        ("Linux", "x86_64", "linux-x64", 706661, "7e598f09c5f975383aaf2a081d16c14a7e5e55ef4e9dfa91ad630ee06ece40ed"),
        ("Windows", "AMD64", "windows-x64", 774498, "c35a7cbface9c242536a30e076bd013d1ab4a6976a6cb610b4c5f5be31bfae51"),
        ("Darwin", "arm64", "macos-arm64", 602533, "57328ade5a251f8505a7a4b0e934147bcb8b66895835b8efeeb0b206bcc58003"),
    ],
)
def test_bloodshot_packages(monkeypatch, os_name, machine, target, size, sha256):
    system = tools._platform(os_name, machine)
    program = "film.exe" if os_name == "Windows" else "film"
    monkeypatch.setattr(tools, "_platform", lambda: system)
    spec = plugin_catalogue.plugin("graphics/bloodshot")
    package = plugin_catalogue.bloodshot_packages()[system]
    pins = spec["files"]
    assert pins["reviewed"] is package["reviewed"] is (system in {"linux-x64", "win-x64"})
    assert pins["name"] == package["name"] == f"bloodshot-scenes-{target}.zip"
    assert spec["download_bytes"] == package["download_bytes"] == size
    assert spec["installed_estimate_bytes"] == package["installed_estimate_bytes"]
    assert pins["archive_sha256"] == package["archive_sha256"] == sha256
    assert pins["contents"][program] == package["program_sha256"]
    assert pins["contents"]["THIRD-PARTY-NOTICES.md"] == package["notices_sha256"]
    assert set(pins["contents"]) == {program, "LICENSE", "THIRD-PARTY-NOTICES.md"}
    assert ("GNU C Library 2.27+" in spec["dependencies"]) == (os_name == "Linux")
    assert spec["backends"] == ["cpu"]


def test_only_reviewed_jobs(monkeypatch):
    row = next(c for c in deps.load() if c["id"] == "cinetic")
    rows = [dict(row, id="new"), dict(row, licence_fit_for_core="reference"), dict(row, licence="GPL-3.0-only")]
    monkeypatch.setattr(deps, "load", lambda _: rows)
    assert plugin_catalogue.catalogue() == []
    with pytest.raises(ValueError, match="Unknown plugin"):
        plugin_catalogue.manifest("graphics/new")
    rows.append(row)
    row["studio_plugin"]["jobs"]["3d"] = "film"
    with pytest.raises(ValueError, match="Unsupported plugin contract"):
        plugin_catalogue.catalogue()


def test_offline_listing(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: pytest.fail("listing launched a process"))
    env, rc = cli.call(["plugins", "list"])
    assert rc == 0
    assert {row["id"] for row in env["data"]["plugins"]} == {"graphics/cinetic", "graphics/hyperframes", "graphics/bloodshot"}


@pytest.mark.parametrize("style", ["clean", "night"])
def test_bounds_and_templates(tmp_path, style):
    from dataclasses import replace

    from rushes import templates
    from rushes.engines.graphics import GraphicsReq
    from rushes.engines.ports import EngineError

    m = plugin_catalogue.manifest("graphics/hyperframes")
    req = GraphicsReq(templates.resolve(f"phrase-card/{style}"), {"title": "Our words", "onsets": "0,0.4"}, 1, 30, 320, 56)
    plugin_catalogue.check_request(m, req)
    for change in (
        dict(template=tmp_path),
        dict(fps=float("nan")),
        dict(width=True),
        dict(height=10000),
        dict(params={"script": "anything"}),
        dict(params={"title": "Our words", "onsets": "0,.."}),
        dict(assets={"index.html": tmp_path}),
    ):
        with pytest.raises(EngineError) as exc:
            plugin_catalogue.check_request(m, replace(req, **change))
        assert exc.value.kind == "bad_input"
    with pytest.raises(EngineError, match="unsupported"):
        plugin_catalogue.check_request(plugin_catalogue.manifest("graphics/cinetic"), req)


@pytest.mark.parametrize(
    "system,download,expanded",
    [("win-x64", 199_565_356, 514_254_289), ("darwin-arm64", 165_309_753, 512_555_220)],
)
def test_text_builds(monkeypatch, system, download, expanded):
    from rushes import cinetic_wheels

    monkeypatch.setattr(tools, "_platform", lambda: system)
    cin, hf, _ = plugin_catalogue.catalogue()
    assert cin["systems"] == hf["systems"] == ["linux-x64", "win-x64", "darwin-arm64"]
    wheels = cinetic_wheels.build(system)
    assert wheels and cin["wheel_lock_sha256"] == plugin_catalogue.digest(wheels.lock)
    assert cin["download_bytes"] == wheels.download_bytes
    assert cin["installed_estimate_bytes"] == wheels.installed_estimate_bytes
    assert (hf["download_bytes"], hf["installed_estimate_bytes"]) == (download, expanded)
    build = tools.HYPERFRAMES_BUILDS[system]
    assert hf["files"]["browser_sha256"] == [build["browser_sha256"]]
    assert hf["files"]["archive_sha256"] == build["archive_sha256"]
    assert hf["files"]["node_sha256"] == build["node_sha256"]
    assert hf["files"]["chrome"] == tools.CHROME_PIN
    assert hf["files"]["node"] == tools.node_pin()["version"]
