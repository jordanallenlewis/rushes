"""The studio, doctor and CLI start from the same closed list of graphics jobs."""

import subprocess

import pytest

from rushes import cli, deps, plugin_catalogue, tools
from rushes.engines.graphics_cinetic import KINDS
from rushes.engines.subprocess_adapter import PROTOCOL


def test_manifest():
    cin, hf, film = plugin_catalogue.catalogue()
    assert cin["version"] == "3.0.0" and set(cin["files"]) == {"kinetic.py", "lettering.py"}
    assert {name.split("/")[0] for name in cin["templates"]} == KINDS
    assert hf["version"] == tools.HYPERFRAMES_PIN and hf["files"]["chrome"] == tools.CHROME_PIN
    assert film["explicit_only"] and film["licence"] == "MIT" and film["systems"] == ["linux-x64"]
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
