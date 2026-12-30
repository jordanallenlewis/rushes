"""The studio and Setup share recipes. No test contacts a publisher."""

import hashlib
import io
import urllib.request
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from rushes import plugin_install as installer
from rushes import plugin_inventory as inv
from rushes import plugin_render, tools, util
from rushes.contract import RushesError

TITLE = "graphics/cinetic"
WORDS = "graphics/hyperframes"


@pytest.fixture
def local(monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "private"))
    monkeypatch.setenv("RUSHES_CINETIC_DIR", str(tmp_path / "personal"))
    personal = tmp_path / "personal" / "scripts"
    personal.mkdir(parents=True)
    for name in ("kinetic.py", "lettering.py"):
        (personal / name).write_bytes(b"my copy")
    monkeypatch.setattr(inv.hardware, "free_memory_bytes", lambda: 6 << 30)
    monkeypatch.setattr(inv.copies, "disk_room", lambda p: (10 << 30, 1 << 30))
    monkeypatch.setattr(tools, "_platform", lambda: "linux-x64")
    monkeypatch.setattr(inv.shutil, "which", lambda name: "installed")
    spec = inv.plugin(TITLE)
    data = b"tested"
    spec["files"] = dict.fromkeys(spec["files"], hashlib.sha256(data).hexdigest())
    spec["licence_sha256"] = hashlib.sha256(data).hexdigest()
    monkeypatch.setattr(inv, "plugin", lambda eid: spec)
    monkeypatch.setattr(installer, "plugin", lambda eid: spec)
    monkeypatch.setattr(inv, "_helpers", lambda eid, path: {"python": "test"})

    class TestServer:
        def open(self, req, timeout):
            assert req.full_url.startswith(f"https://raw.githubusercontent.com/Leonxlnx/cinetic/{spec['revision']}/")
            return io.BytesIO(data)

    monkeypatch.setattr(urllib.request, "build_opener", lambda *args: TestServer())

    def packages(*args):
        assert {"--require-hashes", "--no-deps", "--only-binary=:all:", "--target"} <= set(args)
        assert args[-1] == str(installer.WHEEL_LOCK)

    monkeypatch.setattr(tools, "_packages", packages)

    def test_card(eid, req, scratch):
        assert req.template.name == "clean"
        root = inv.managed_dir(eid)
        assert (root / "scripts" / "kinetic.py").read_bytes() == data
        assert (root / "LICENSE").read_bytes() == data
        assert installer.busy(eid)
        clip = scratch / "clip.mov"
        clip.write_bytes(b"visible title")
        return clip

    monkeypatch.setattr(plugin_render, "sample", test_card)
    return spec


def test_install_and_remove(local, tmp_path, monkeypatch):
    assert not installer.busy(TITLE)
    assert inv.status(TITLE)["personal"]
    assert tools.install_best({"items": [{"id": "cinetic", "name": "Cinetic"}]}) == {}
    assert inv.status(TITLE)["ready"]
    monkeypatch.setattr(installer, "_prepare", lambda *args: pytest.fail("a ready plugin was reinstalled"))
    installer.install(TITLE)
    with installer.use(TITLE):
        assert installer.busy(TITLE)
        for action in (installer.install, installer.remove):
            with pytest.raises(RushesError, match="in use"):
                action(TITLE)
    assert not installer.busy(TITLE)
    installer.remove(TITLE)
    assert inv.status(TITLE)["personal"] and not inv.status(TITLE)["managed"]
    assert (tmp_path / "personal" / "scripts" / "kinetic.py").read_bytes() == b"my copy"
    with pytest.raises(RushesError, match="no copy"):
        installer.remove(TITLE)


@pytest.mark.parametrize("cancelled", [True, False])
def test_failed_update(local, monkeypatch, cancelled):
    installer.install(TITLE)
    before = inv.status(TITLE)
    local["version"] = "3.0.1"
    assert inv.status(TITLE)["state"] == "update"

    def broken(eid, req, scratch):
        if cancelled:
            raise KeyboardInterrupt("Cancelled.")
        raise RushesError("stage_failed", "Blank title.")

    with monkeypatch.context() as m:
        m.setattr(plugin_render, "sample", broken)
        with pytest.raises(KeyboardInterrupt if cancelled else RushesError, match="Cancelled" if cancelled else "Blank title"):
            installer.install(TITLE)
    local["version"] = before["version"]
    assert inv.status(TITLE) == before
    local["version"] = "3.0.1"
    installer.install(TITLE)
    assert inv.status(TITLE)["ready"] and inv.status(TITLE)["installed_version"] == "3.0.1"


def test_refuse_broken_download(local, monkeypatch):
    local["files"]["kinetic.py"] = "0" * 64
    monkeypatch.setattr(plugin_render, "sample", lambda *args: pytest.fail("unchecked download was executed"))
    with pytest.raises(RushesError, match="did not match"):
        installer.install(TITLE)
    assert not inv.status(TITLE)["managed"] and not inv.managed_dir(TITLE).exists()


def test_unknown_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path))
    for action in (installer.install, installer.remove):
        with pytest.raises(ValueError, match="Unknown plugin"):
            action("graphics/../../anything")
    assert not list(tmp_path.iterdir())


def test_browser_reuses_locked_installer(tmp_path, monkeypatch):
    dest = tmp_path / "staging"
    root = tmp_path / "own"
    node = tmp_path / "private-node"
    monkeypatch.setenv("RUSHES_HYPERFRAMES_DIR", str(tmp_path / "personal"))
    monkeypatch.setattr(tools, "find_node", lambda d: (str(node), ""))
    monkeypatch.setattr(tools, "fetch_node", lambda: pytest.fail("already have a compatible Node"))

    def install(*, directory):
        assert directory == dest
        directory.mkdir()
        util.jsave(directory / tools.MANIFEST, {"node": str(node), "chrome": str(dest / "chrome" / "bin")})

    monkeypatch.setattr(tools, "install_hyperframes", install)
    installer._prepare(WORDS, dest, root)
    assert util.jload(dest / tools.MANIFEST)["chrome"] == str(root / "chrome" / "bin")
    assert not tools.install_dir().exists()


@pytest.mark.parametrize("system", ["linux-x64", "win-x64", "darwin-arm64"])
def test_private_browser_runtime(tmp_path, monkeypatch, system):
    from rushes.engines import graphics
    from rushes.engines.ports import EngineCtx
    from rushes.plugin_samples import request

    monkeypatch.setattr(tools, "_platform", lambda: system)
    monkeypatch.setattr(graphics.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    root = tmp_path / "Vidéo privée"
    root.mkdir()
    node = tmp_path / "node"
    node.write_bytes(b"tested node")
    chrome = root / "chrome"
    chrome.write_bytes(b"pinned browser")
    binary = tools.hyperframes_bin(root)
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"pinned")
    util.jsave(binary.parent.parent / "package.json", {"version": tools.HYPERFRAMES_PIN})
    util.jsave(
        root / tools.MANIFEST,
        {"node": str(node), "chrome": str(chrome), "lock_sha256": inv._file(tools.LOCK_DIR / "package-lock.json")},
    )
    scratch = tmp_path / "scratch"
    monkeypatch.setattr(tools, "find_node", lambda *args: pytest.fail("managed jobs must not probe personal programs"))
    monkeypatch.setattr(tools.shutil, "which", lambda name: str(tmp_path / name))
    monkeypatch.setenv("RUSHES_HYPERFRAMES_DIR", str(tmp_path / "personal"))
    monkeypatch.setenv("RUSHES_NODE", str(tmp_path / "other"))
    monkeypatch.setattr(graphics.closed, "closed_command", lambda cmd: nullcontext(SimpleNamespace(command=cmd)))

    def capture(cmd, *, env, **kwargs):
        assert cmd[0] == str(node)
        assert kwargs["creationflags"] == 0x08000000
        assert env.get("RUSHES_RENDER_JOB") == (None if system == "linux-x64" else "1")
        for key in ("CONFIG_DIR", "CACHE_DIR", "HISTORY_ROOT"):
            assert env[f"HYPERFRAMES_{key}"].startswith(str(scratch))
        assert env["HYPERFRAMES_BROWSER_PATH"] == str(chrome)
        assert env["HYPERFRAMES_NO_TELEMETRY"] == "1"
        assert util.jload(scratch / "runtime" / "config" / "config.json")["telemetryEnabled"] is False
        assert not (root / "config").exists()
        raise InterruptedError

    monkeypatch.setattr(graphics.subprocess, "run", capture)
    ctx = EngineCtx("cpu", scratch, {}, lambda msg: None)
    with pytest.raises(InterruptedError):
        graphics._render_hyperframes(request(WORDS), ctx, managed_dir=root)
    node.unlink()
    assert not tools.hyperframes_status(root, recorded_node=True)["ok"]


@pytest.mark.parametrize("system", ["win-x64", "darwin-arm64"])
def test_desktop_helpers(tmp_path, monkeypatch, system):
    from rushes import cinetic_wheels

    monkeypatch.setattr(tools, "_platform", lambda: system)
    dest = tmp_path / "Vidéo du jour"
    monkeypatch.setattr(installer, "_download", lambda *_: None)
    packages = []
    monkeypatch.setattr(tools, "_packages", lambda *args: packages.append(args))
    installer._prepare(TITLE, dest, tmp_path / "final")
    assert packages == [
        (
            "--target",
            str(dest / "python"),
            "--only-binary=:all:",
            "--no-deps",
            "--require-hashes",
            "-r",
            str(cinetic_wheels.build(system).lock),
        )
    ]
    monkeypatch.setattr(cinetic_wheels, "build", lambda _: None)
    with pytest.raises(RushesError, match="no matching"):
        installer._prepare(TITLE, tmp_path / "bad", tmp_path / "final")

    node = tools.private_node_bin(tools.node_pin()["version"], system)
    monkeypatch.setattr(tools, "find_node", lambda *_: pytest.fail("probed a personal Node"))

    def prepare(*, directory):
        util.jsave(directory / tools.MANIFEST, {"node": str(node), "chrome": str(directory / "chrome" / "bin")})

    monkeypatch.setattr(tools, "install_hyperframes", prepare)
    installer._prepare(WORDS, dest, tmp_path / "Café privé")
    assert util.jload(dest / tools.MANIFEST) == {"node": str(node.absolute()), "chrome": str(tmp_path / "Café privé/chrome/bin")}
