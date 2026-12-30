"""The native film receives numbers only, even when a project has other assets."""

from dataclasses import replace

import pytest

from rushes import contracts, plugin_samples, templates
from rushes.engines import bloodshot
from rushes.engines.graphics import GraphicsReq
from rushes.engines.ports import EngineError


@pytest.mark.parametrize("backend", ["cpu", "gpu"])
def test_command(tmp_path, backend):
    req = plugin_samples.request("graphics/bloodshot")
    params = {"order": "312", "spacing": 0.5, "colors": {"surface": "#000011", "text": "#ff0000", "accent": "#0000ff"}}
    cmd = bloodshot.command(tmp_path, backend, replace(req, params=params, fps=30000 / 1001))
    flags = contracts.invocation("bloodshot")["argv"]
    expected = contracts.filled(flags, backend=backend, params="[260,260,75,0.5,17,255,16711680]")
    assert cmd[0] == str(tmp_path / bloodshot.PROGRAM) and len(cmd) == 5
    assert contracts.argv_mismatches(cmd, expected) == []
    assert contracts.argv_mismatches(cmd[:-1], expected)


def test_orbit_command(tmp_path):
    req = GraphicsReq(templates.resolve("orbit/clean"), {"colors": {"accent": "#0000ff"}}, 5, 60, 960, 540)
    cmd = bloodshot.command(tmp_path, "cpu", req)
    flags = contracts.invocation("bloodshot")["argv"]
    expected = contracts.filled(flags, backend="cpu", params=f"[960,540,300,255,{0xCAE2FF},{0xE5F3FF}]")
    assert contracts.argv_mismatches(cmd, expected) == []
    for change in ({"params": {"order": "123"}}, {"params": {"spacing": 0.45}}, {"assets": {"file": tmp_path}}):
        with pytest.raises(EngineError, match="Bloodshot"):
            bloodshot.command(tmp_path, "cpu", replace(req, **change))
    with pytest.raises(EngineError, match="processor"):
        bloodshot.command(tmp_path, "gpu", req)


def test_reject_parameters_and_assets(tmp_path):
    req = plugin_samples.request("graphics/bloodshot")
    bad = [
        {"order": "112"},
        {"order": None},
        {"spacing": True},
        {"spacing": float("nan")},
        {"spacing": 0.61},
        {"colors": {"surface": "red"}},
        {"colors": {"file": "#000000"}},
        {"script": "custom.blood"},
        {"executable": "other"},
    ]
    for changes in [*[{"params": req.params | p} for p in bad], {"assets": {"frame": tmp_path}}, {"duration": 9}]:
        with pytest.raises(EngineError) as error:
            bloodshot.command(tmp_path, "cpu", replace(req, **changes))
        assert error.value.kind == "bad_input"
