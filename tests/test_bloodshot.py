"""Offscreen tests for both reviewed scenes. No compiler, network, models or card needed."""

import hashlib
import io
import os
import shutil
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import (
    models,
    plugin_catalogue,
    plugin_install,
    plugin_inventory,
    plugin_proof,
    plugin_render,
    plugin_samples,
    templates,
    util,
    versions,
)
from rushes.contract import RushesError
from rushes.engines import bloodshot
from rushes.engines.graphics import GraphicsReq
from rushes.engines.ports import EngineCtx, EngineError
from rushes.storyboard import plugins
from rushes.templates.lint import lint_template

EID = "graphics/bloodshot"


def test_install(tmp_path, monkeypatch):
    """A cached archive still needs both notices and all three file hashes."""
    spec = plugin_catalogue.plugin(EID)
    archive = util.user_data_dir() / "downloads/bloodshot/bloodshot-scenes-linux-x64.zip"
    archive.parent.mkdir(parents=True)
    monkeypatch.setattr(models, "_download", lambda *_a, **_kw: pytest.fail("unexpected network access"))

    def cache(names):
        with zipfile.ZipFile(archive, "w") as release:
            for name in names:
                release.writestr(name, name.encode())
        spec["files"]["archive_sha256"] = plugin_catalogue.digest(archive)
        spec["download_bytes"] = archive.stat().st_size

    for i, missing in enumerate(("LICENSE", "THIRD-PARTY-NOTICES.md")):
        cache(bloodshot.FILES - {missing})
        with pytest.raises(RushesError, match="missing"):
            bloodshot.install(spec, tmp_path / str(i))
    cache([*bloodshot.FILES, "../other"])
    with pytest.raises(RushesError, match="missing"):
        bloodshot.install(spec, tmp_path / "invalid")
    assert not (tmp_path / "other").exists()
    cache(bloodshot.FILES)
    with pytest.raises(RushesError, match="reviewed"):
        bloodshot.install(spec, tmp_path / "wrong")
    spec["files"]["contents"] = {name: hashlib.sha256(name.encode()).hexdigest() for name in bloodshot.FILES}
    root = tmp_path / "managed"
    bloodshot.install(spec, root)
    files = plugin_inventory._files(root)[0]
    assert plugin_inventory._pinned(spec, files, root)
    (root / bloodshot.PROGRAM).write_bytes(b"different film")
    assert not plugin_inventory._pinned(spec, plugin_inventory._files(root)[0], root)


def test_straight_alpha():
    plate = np.array([[1, 0, 0.2, 1], [0.25, 0, 0.05, 0.25], [1, 1, 1, 0]], dtype="<f4")
    out = bloodshot.straight(plate.tobytes(), 3)
    assert out.tolist() == [[255, 0, 124, 255], [255, 0, 124, 64], [0, 0, 0, 0]]
    for background in (0, 255):
        edge = (64 * out[1, :3].astype(float) + 191 * background) / 255
        assert np.allclose(edge, 0.25 * out[0, :3] + 0.75 * background, atol=1)


def test_invalid_plate():
    for mask in ([0, 0, 0], [1, 1, 1], [0, 0, 1], [0, np.nan, 1], [0, -0.2, 1]):
        plate = np.zeros((3, 4), dtype="<f4")
        plate[:, 3] = mask
        with pytest.raises(EngineError, match="mask"):
            bloodshot.straight(plate.tobytes(), 3)
    with pytest.raises(EngineError, match="complete frame"):
        bloodshot.straight(b"", 3)


def test_orbit():
    req = GraphicsReq(templates.resolve("orbit/clean"), {}, 5, 60, 160, 90)
    assert not lint_template(req.template)
    assert templates.load_spec(req.template)["box"] == {"w": 1, "h": 1}
    finish = bloodshot._orbit(req, 300)
    plate = np.zeros((90, 160, 4), dtype="<f4")
    with pytest.raises(EngineError, match="mask"):
        finish(plate.tobytes(), 0)
    plate[25:65, 60:100] = [0.2, 0.4, 0.6, 1]
    plate[24, 60:100] = [0.1, 0.2, 0.3, 0.5]
    data = plate.tobytes()
    start, later = finish(data, 0), finish(data, 75)
    assert np.all(start[..., 3] == 255)
    assert start[45, 80, 2] > start[45, 80, 0] > start[0, 0, 0]
    assert not np.array_equal(start, later)
    assert np.array_equal(start[25:65, 60:100], later[25:65, 60:100])
    assert np.array_equal(start, finish(data, 300))


def test_probe_checks_the_actual_device_and_mask(tmp_path, monkeypatch):
    for name in bloodshot.FILES:
        (tmp_path / name).write_bytes(b"reviewed")
    (tmp_path / bloodshot.PROGRAM).chmod(0o755)
    data = np.ones((64 * 64, 4), dtype="<f4")
    header = b"gpu\n"

    def run(cmd, *, stdout):
        assert stdout and cmd[1:3] == ["--backend", "gpu"]
        return SimpleNamespace(stdout=io.BytesIO(header + data.tobytes()), finish=lambda: (0, ""), abort=lambda: None)

    monkeypatch.setattr(bloodshot, "Pipe", run)
    assert not bloodshot.available(tmp_path, "gpu")  # opaque WGSL output
    data[:2, 3] = [0, 0.5]
    assert bloodshot.available(tmp_path, "gpu")
    header = b"cpu\n"
    assert not bloodshot.available(tmp_path, "gpu")  # driver fell back to software


def test_devices(ctx_factory, monkeypatch):
    """Probe only an approved mask-capable film. Cache what it actually used, including a processor fallback."""
    slot = "a" * 64
    versions.publish({EID: {"current": "", "tested": {"0.1.1": slot}}})
    root = versions.directory(slot) / "files"
    root.mkdir(parents=True)
    for name in bloodshot.FILES:
        (root / name).write_bytes(b"reviewed")
    (root / bloodshot.PROGRAM).chmod(0o755)
    (root.parent / "tested.json").touch()
    marker = root / "gpu-overlay"
    marker.write_bytes(b"1\n")
    row = {"version": "0.1.1", "tree_sha256": plugin_inventory._digest(plugin_inventory._files(root)[0])}
    choice = {"id": EID, "version": "0.1.1", "files_sha256": row["tree_sha256"]}
    probes = []
    monkeypatch.setattr(versions, "release_at", lambda path, _eid: row if path == root else {})
    monkeypatch.setattr(plugin_render, "status", lambda _: {**choice, "ready": True})
    monkeypatch.setattr(plugins, "verify", lambda *_args: None)

    def program(eid, folder):
        assert eid == EID and folder == root
        return SimpleNamespace(probe=lambda device: probes.append(device) is None)

    monkeypatch.setattr(plugin_render, "program", program)
    assert not plugin_render.ManagedGraphics(EID).probe("gpu")
    cpu = ctx_factory(**{"hardware.accel": "cpu"})
    auto = ctx_factory(**{"hardware.accel": "auto"})
    assert not plugin_proof.devices(auto, drawn=False)
    for ctx in (cpu, auto):
        util.jsave(ctx.work / "pins/graphics.json", {"asks": [{"key": "layers", "plugin": choice}]})
    assert plugin_proof.devices(cpu, drawn=False) == {"layers": "cpu"}
    assert not probes
    assert plugin_proof.devices(auto, drawn=False) == {"layers": "gpu"}
    assert probes == ["gpu"]
    orbit = {"key": "orbit", "plugin": choice | {"job": "3d-orbit"}}
    util.jsave(auto.work / "pins/graphics.json", {"asks": [orbit]})
    assert plugin_proof.devices(auto, drawn=False) == {"orbit": "cpu"}
    util.jsave(auto.work / "pins/graphics.json", {"asks": [{"key": "layers", "plugin": choice}]})
    util.jsave(auto.work / "graphics.json", {"cues": [{"ask": "layers", "receipt": {"id": EID, "backend": "cpu"}}]})
    assert plugin_proof.devices(auto, drawn=True) == {"layers": "cpu"}
    (root / bloodshot.PROGRAM).write_bytes(b"changed")
    assert "backends" not in versions.plugin_fields(root, EID)
    marker.write_bytes(b"1 ")
    row["tree_sha256"] = plugin_inventory._digest(plugin_inventory._files(root)[0])
    assert "backends" not in versions.plugin_fields(root, EID)
    assert probes == ["gpu"]


@pytest.mark.smoke
def test_candidate_layout():
    """Inspect the optional build without executing it or looking for a device."""
    if not (folder := os.getenv("RUSHES_TEST_BLOODSHOT_CANDIDATE")):
        pytest.skip("needs a Linux card candidate on the release builder")
    root = Path(folder)
    assert {p.name for p in root.iterdir()} == {
        "film",
        "LICENSE",
        "THIRD-PARTY-NOTICES.md",
        "LICENSE.wgpu-native",
        "LICENSE.libunwind",
    }
    pins = plugin_catalogue.plugin(EID)["files"]["contents"]
    for name in ("LICENSE", "THIRD-PARTY-NOTICES.md"):
        assert plugin_catalogue.digest(root / name) == pins[name]
    data = (root / "film").read_bytes()
    assert data.count(b"pixel.next.w+=select(0.,1.,s.id<3u);") == 1
    assert b"no hardware adapter" in data and b"unexpected matte group" in data
    assert b"libavcodec.so" not in data


@pytest.mark.smoke
def test_cpu_film(tmp_path, monkeypatch):
    """Run on the release builder with a reviewed archive. Exercise the same path as an offline edit."""
    from .test_graphics import _rgba

    archive = os.getenv("RUSHES_TEST_BLOODSHOT")
    if not archive:
        pytest.skip("needs the reviewed Linux film archive")
    target = util.user_data_dir() / "downloads/bloodshot/bloodshot-scenes-linux-x64.zip"
    target.parent.mkdir(parents=True)
    shutil.copyfile(archive, target)
    monkeypatch.setattr(models, "_download", lambda *_a, **_kw: pytest.fail("unexpected network access"))
    plugin_install.install(EID)
    assert plugin_inventory.status(EID)["ready"]
    assert not plugin_render.permitted(set())
    film = plugin_render.permitted({EID})[EID]
    assert film.probe("cpu")
    req = replace(plugin_samples.request(EID), width=160, height=144, duration=1.2, fps=24)
    result = film.run(req, EngineCtx("cpu", tmp_path / "job", {}, lambda _: None))
    assert result.frames == 29 and film.receipt["backend"] == "cpu"
    assert film.receipt["version"] == plugin_catalogue.plugin(EID)["version"]
    start = _rgba(result.clip, 0)
    held = _rgba(result.clip, 18)
    assert held[..., 3].sum() > 1.5 * start[..., 3].sum()
    assert held[0, :, 3].max() == held[:, 0, 3].max() == 0
    alpha = held[..., 3]
    assert np.count_nonzero((alpha > 20) & (alpha < 230)) > 80

    orbit = GraphicsReq(templates.resolve("orbit/clean"), {}, 1, 24, 256, 144)
    scene = film.run(orbit, EngineCtx("cpu", tmp_path / "orbit", {}, lambda _: None))
    assert scene.frames == 24 and film.receipt["template_sha256"] == plugin_catalogue.template_digest(orbit.template)
    start, later = _rgba(scene.clip, 0), _rgba(scene.clip, 6)
    assert start[..., 3].min() == 255
    assert start[72, 128, 2] > 100 and start[0, 0, 2] < 30
    assert np.mean(np.abs(start.astype(float) - later)) > 5
    assert plugin_inventory.status(EID)["ready"]
