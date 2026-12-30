"""Clean installations on hosted runners. Only the explicit platform job downloads anything."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import subprocess
import time
import zipfile
from importlib.machinery import PathFinder
from pathlib import Path

import numpy as np
import pytest

from rushes import (
    __version__,
    plugin_catalogue,
    plugin_install,
    plugin_inventory,
    plugin_render,
    plugin_samples,
    templates,
    tools,
    updates,
    util,
    versions,
)
from rushes import update_catalogue as catalogue
from rushes.engines.graphics import GraphicsReq

from .test_graphics import _ssim
from .test_plugin_launcher import check_browser_children

SYSTEM = os.environ.get("RUSHES_TEST_PLUGIN_SYSTEM")
TEST_VERSION = "99.0.0-test"


def _compare(name, actual, reference):
    # Graphics' golden comparison plus a colour and a coverage limit for each picture. Bloodshot draws without system fonts and
    # stays within 0.001. A browser smooths letters and lines with the system it runs on: on Windows the same words come out a
    # little bolder: similarity 0.988 and colour 0.0057 in this small picture. Without any one of its five words the similarity
    # is 0.977 or less, so the limit of 0.98 stays (test_a_missing_word_is_seen).
    srgb = np.arange(256) / 255
    linear = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    scores, errors = [], []
    for a, b in zip(actual, reference, strict=True):
        scores.append(_ssim(a, b))
        rgb = np.abs(linear[a[..., :3]] - linear[b[..., :3]]).mean(axis=(0, 1))
        coverage = np.abs(srgb[a[..., 3]] - srgb[b[..., 3]]).mean()
        errors.append([*rgb, coverage])
    error = np.array(errors)
    worst = int(np.argmin(scores))
    print(
        f"{name} minimum SSIM {scores[worst]:.6f} on frame {worst}, max mean linear RGBA errors {error.max(axis=0)} on frames {error.argmax(axis=0)}"
    )
    assert scores[worst] >= 0.98, f"{name} differs from Linux on frame {worst}"
    assert (error <= [0.008, 0.008, 0.008, 0.0001]).all(), f"{name} differs from Linux in colour or coverage"


def test_comparison_checks_even_one_changed_mask():
    frames = np.zeros((4, 16, 16, 4), dtype=np.uint8)
    changed = frames.copy()
    changed[2, :, :, 3] = 255
    _compare("same", frames, frames)
    with pytest.raises(AssertionError, match="frame 2"):
        _compare("mask", frames, changed)
    frames.fill(255)
    for channel in (0, 3):
        changed = frames.copy()
        changed[1, :, :, channel] -= 1
        with pytest.raises(AssertionError, match="colour or coverage"):
            _compare("edge", frames, changed)


def test_a_missing_word_is_seen():
    frames = np.zeros((2, 180, 320, 4), dtype=np.uint8)
    frames[..., 3] = 255
    for x in range(60, 260, 10):  # five words of four letters
        if (x - 60) % 50 != 40:
            frames[:, 85:109, x : x + 5, :3] = 230
    bolder = frames.copy()
    bolder[:, 85:109, 65:260:10, :3] = np.maximum(bolder[:, 85:109, 65:260:10, :3], 90)  # smoothed a little wider
    _compare("bolder", bolder, frames)
    changed = bolder.copy()
    changed[1, 85:109, 60:101, :3] = 0
    with pytest.raises(AssertionError, match="frame 1"):
        _compare("word", changed, frames)


def _frames(clip, req):
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(clip), "-f", "rawvideo", "-pix_fmt", "rgba", "-"])
    return np.frombuffer(raw, np.uint8).reshape(round(req.fps * req.duration), req.height, req.width, 4)


def _scene(name):
    # The offline previews loop. Draw the corresponding project templates with the same word times on each runner.
    params = {
        "cinetic": {"title": "Find your rhythm", "next_word": "voice", "last_word": "flow"},
        "hyperframes": {"title": "Then the sky came alive", "onsets": "0.1,0.6,1.1,1.6,2.1", "accent": "4"},
    }
    spec = plugin_catalogue.manifest("graphics/" + name)
    template = spec.jobs[plugin_samples.EXAMPLES[name]]["template"]
    req = GraphicsReq(templates.resolve(template), params[name], 5.0, 60, 320, 180)
    plugin_catalogue.check_request(spec, req)
    return req


@pytest.mark.parametrize("name", ["cinetic", "hyperframes"])
def test_scene_uses_reviewed_template(name):
    record = util.jload(plugin_samples.SAMPLES / "manifest.json")["renders"]["graphics/" + name]
    req = _scene(name)
    assert plugin_catalogue.template_digest(req.template) == record["template_sha256"]


def _release(spec, root, path):
    """Repackage this exact install as a local test upgrade. Updates carry their own browser and Node."""
    files = {name: root / name for name in plugin_inventory._files(root)[0] if name != tools.MANIFEST}
    if spec["id"] == "graphics/hyperframes":
        installed = util.jload(root / tools.MANIFEST)
        browser = Path(installed["chrome"]).parent
        node = Path(installed["node"])
        files = {
            "runtime/browser/" + p.relative_to(browser).as_posix() if p.is_relative_to(browser) else name: p
            for name, p in files.items()
        }
        files["runtime/" + node.name] = node
        files["runtime/LICENSE"] = tools.private_node_dir(tools.node_pin()["version"]) / "LICENSE"
    hashes = {}
    with zipfile.ZipFile(path, "w") as archive:
        for name, source in files.items():
            if name == "node_modules/hyperframes/package.json":
                data = json.dumps(util.jload(source) | {"version": TEST_VERSION}).encode()
                archive.writestr(name, data)
                hashes[name] = hashlib.sha256(data).hexdigest()
            else:
                # zipfile.write follows npm's relative .bin links. Signed releases contain only regular files.
                archive.write(source, name)
                hashes[name] = plugin_inventory._file(source)
        size = sum(entry.file_size for entry in archive.infolist())
    package = {
        "name": "plugin.zip",
        "url": "https://example.org/plugin.zip",
        "size": path.stat().st_size,
        "sha256": plugin_catalogue.digest(path),
    }
    return {
        **{k: spec[k] for k in ("id", "adapter", "licence", "terms")},
        "system": tools._platform(),
        "rushes": __version__,
        "from": spec["version"],
        "version": TEST_VERSION,
        "notes": "Test the same drawing from a private update.",
        "tree_sha256": catalogue.fingerprint(hashes),
        "unpacked_bytes": size,
        "files": [package],
    }


def _cache_update(monkeypatch, release, path):
    """Use an ephemeral signing key in the test process and its isolated adapter. No release credentials in CI."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    public = base64.b64encode(b"Edtest-key" + key.public_key().public_bytes_raw()).decode()
    monkeypatch.setattr(catalogue, "PUBLIC_KEY", public)
    program = plugin_render.program

    def with_test_key(*args, **kwargs):
        engine = program(*args, **kwargs)
        index = engine.cmd.index("-m")
        setup = (
            f"from rushes import update_catalogue, plugin_render; update_catalogue.PUBLIC_KEY={public!r}; plugin_render.main()"
        )
        engine.cmd[index : index + 2] = ["-c", setup]
        return engine

    monkeypatch.setattr(plugin_render, "program", with_test_key)
    doc = {
        "schema": "rushes.catalogue/1",
        "serial": 1,
        "expires": int(time.time()) + 3600,
        "releases": [release],
        "withdrawn": [],
    }
    signature = b"EDtest-key" + key.sign(hashlib.blake2b(catalogue.canonical(doc)).digest())
    envelope = {"catalogue": doc, "signature": base64.b64encode(signature).decode()}
    monkeypatch.setattr(catalogue, "_fetch", lambda: envelope)
    catalogue.check()
    folder = versions.directory(catalogue.fingerprint(release))
    folder.mkdir(parents=True)
    path.rename(folder / "plugin.zip")


def test_signed_update_includes_runtime_and_npm_links(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    eid = "graphics/hyperframes"
    root = tmp_path / "Vidéo privée"
    node = tools.private_node_bin(tools.node_pin()["version"], tools._platform())
    browser = root / "chrome" / ("chrome-headless-shell.exe" if os.name == "nt" else "chrome-headless-shell")
    cli = tools.hyperframes_bin(root)
    for item in (cli, browser, node, tools.private_node_dir(tools.node_pin()["version"]) / "LICENSE", root / "package-lock.json"):
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_bytes(b"fixture")
    util.jsave(root / tools.MANIFEST, {"chrome": str(browser), "node": str(node)})
    util.jsave(cli.parents[1] / "package.json", {"version": tools.HYPERFRAMES_PIN})
    if os.name != "nt":
        link = root / "node_modules/.bin/hyperframes"
        link.parent.mkdir()
        link.symlink_to(os.path.relpath(cli, link.parent))
    path = tmp_path / "plugin.zip"
    row = _release(plugin_catalogue.plugin(eid), root, path)
    _cache_update(monkeypatch, row, path)
    slot = updates._prepare(row, catalogue.saved()["verified"], offline=True)
    dest = versions.directory(slot) / "files"
    if os.name != "nt":
        copied = dest / link.relative_to(root)
        assert not copied.is_symlink() and copied.read_bytes() == cli.read_bytes()
    assert plugin_render.program(eid, dest).manifest.version == TEST_VERSION
    assert tools.hyperframes_status(dest, recorded_node=True)["ok"]


@pytest.mark.skipif(SYSTEM is None, reason="explicit network install in the text plugin workflow")
@pytest.mark.parametrize("name", ["cinetic", "hyperframes"])
def test_clean_install(tmp_path_factory, monkeypatch, name):
    assert tools._platform() == SYSTEM
    # Keep headroom for the 64-character update ID and deeply nested npm paths on Windows.
    data = tmp_path_factory.mktemp("data" if SYSTEM == "linux-x64" else f"Été {name[0]}")
    monkeypatch.setenv("RUSHES_DATA", str(data))
    monkeypatch.delenv("RUSHES_NODE", raising=False)
    eid = "graphics/" + name
    before = plugin_inventory.status(eid)
    assert before["installable"] and not before["managed"], before["reason"]
    root = plugin_inventory.managed_dir(eid)
    assert not root.exists()
    sample = plugin_render.sample
    films = []

    def keep_film(key, req, scratch):
        clip = sample(key, req, scratch)
        films.append(_frames(clip, req))
        return clip

    monkeypatch.setattr(plugin_render, "sample", keep_film)
    plugin_install.install(eid)
    installed = plugin_inventory.status(eid)
    assert installed["ready"] and installed["managed"], installed["reason"]
    assert len(films) == 1
    print(f"{name} on {SYSTEM} installed {installed['installed_bytes']} bytes, sample SHA-256 {installed['sample_sha256']}")
    if name == "cinetic":
        for module in ("skia", "uharfbuzz"):
            assert PathFinder.find_spec(module, [str(root / "python")]), f"Missing private {module}"
        scripts = sum((root / path).stat().st_size for path in ("scripts/kinetic.py", "scripts/lettering.py", "LICENSE"))
        print(f"Cinetic scripts and licence {scripts} bytes, private Python files {installed['installed_bytes'] - scripts} bytes")
        if SYSTEM != "linux-x64":
            # The two scripts and licence must fit in the whole MB shown for the wheels in Setup.
            assert math.ceil((before["download_bytes"] + scripts) / 1e6) == math.ceil(before["download_bytes"] / 1e6)
    scene = _scene(name)
    scratch = data / "Scene"
    scratch.mkdir()
    pictures = _frames(sample(eid, scene, scratch), scene)
    reference = Path("plugin-films") / f"{name}.rgba"
    full = reference.with_suffix(".scene.rgba")
    if SYSTEM == "linux-x64":
        reference.parent.mkdir(exist_ok=True)
        films[0].tofile(reference)
        pictures.tofile(full)
        return

    if name == "hyperframes":
        private = tools.private_node_bin(tools.node_pin()["version"], SYSTEM)
        assert Path(util.jload(root / tools.MANIFEST)["node"]).samefile(private)
        check_browser_children(data, str(private))
    expected = np.fromfile(reference, np.uint8).reshape(films[0].shape)
    linux = np.fromfile(full, np.uint8).reshape(pictures.shape)
    # When the comparison fails, the workflow keeps every 30th picture of both systems.
    np.savez_compressed(reference.with_suffix(f".{SYSTEM}.npz"), linux=linux[29::30], here=pictures[29::30])
    _compare(name + " scene", pictures, linux)
    _compare(name, films[0], expected)
    path = data / "plugin.zip"
    _cache_update(monkeypatch, _release(installed, root, path), path)
    updates.apply(eid, offline=True)
    current = plugin_inventory.status(eid)
    assert current["ready"] and current["installed_version"] == TEST_VERSION
    assert plugin_inventory.managed_dir(eid) != root
    updates.apply(eid, undo=True, offline=True)
    restored = plugin_inventory.status(eid)
    assert restored["ready"] and restored["installed_version"] == installed["installed_version"]
    assert restored["files_sha256"] == installed["files_sha256"] and plugin_inventory.managed_dir(eid) == root
    assert len(films) == 3
    _compare(name + " updated", films[1], expected)
    _compare(name + " restored", films[2], expected)
    plugin_install.remove(eid)
    assert not root.exists()
