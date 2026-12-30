"""The local owner may prepare one plugin. The studio cannot supply a command or a source."""

from types import SimpleNamespace

import pytest

from rushes import cli, plugin_install, plugin_inventory, plugin_render, plugin_samples, tools, util
from rushes.engines.graphics import GraphicsRes
from rushes.engines.ports import EngineError

EID = "graphics/cinetic"


@pytest.fixture()
def studio(tmp_path, monkeypatch):
    from .test_serve_api import AUTH, make_client

    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    monkeypatch.setattr(tools, "_platform", lambda: "linux-x64")
    monkeypatch.setattr(plugin_inventory, "_why", lambda *_: "")
    root = tmp_path / "takes"
    root.mkdir()
    util.jsave(root / "Interview" / "_rushes" / "simple" / "storyboard.json", {"parts": [{"plugin": {"id": EID}}]})
    client = make_client(root)
    client.headers.update(AUTH)
    return client


def test_installs_share_one_job(studio, monkeypatch):
    from rushes.serve.runs import Runs

    seen = []

    def start(self, *args):
        seen.append(args)
        return SimpleNamespace(view=lambda: {"run_id": "same"})

    monkeypatch.setattr(Runs, "start", start)
    post = {"id": EID, "action": "install"}
    for bad in (
        {**post, "url": "x"},
        {**post, "id": "graphics/unknown"},
        {"id": EID, "action": "update"},
        {"id": EID, "action": "launch"},
    ):
        assert studio.post("/api/plugins", json=bad).status_code == 400
    assert studio.post("/api/plugins", json=post, headers={"X-Forwarded-For": "remote"}).status_code == 403
    assert studio.post("/api/plugins", json=post).status_code == 202
    assert seen == [("setup", "tools", util.user_data_dir() / "install", ["plugins", "install", EID, "--yes"], False)]
    data = studio.get("/api/plugins").json()["data"]
    assert data["owner"] and data["plugins"][0]["projects"] == ["Interview · simple"]


def test_setup_plan_is_local(studio, monkeypatch):
    monkeypatch.setattr(plugin_inventory, "_runtime_problem", lambda _: "")
    monkeypatch.setattr(plugin_inventory.copies, "disk_room", lambda _: (10 << 30, 1 << 30))
    monkeypatch.setattr(plugin_inventory, "_personal", lambda _: False)
    data = studio.get("/api/plugins").json()["data"]
    assert data["owner"] and all(r["setup_suggested"] for r in data["plugins"])
    remote = studio.get("/api/plugins", headers={"X-Forwarded-For": "remote"}).json()["data"]
    assert not remote["owner"] and all("setup_disk" not in r and "setup_suggested" not in r for r in remote["plugins"])


def test_setup_runtime(monkeypatch, tmp_path):
    monkeypatch.setattr(plugin_inventory.sys, "platform", "linux")
    monkeypatch.setattr(plugin_inventory.os, "confstr", lambda _: "glibc 2.27", raising=False)
    assert "2.28" in plugin_inventory._runtime_problem(EID)
    assert not plugin_inventory._runtime_problem("graphics/bloodshot")
    monkeypatch.setattr(plugin_inventory.os, "confstr", lambda _: "glibc 2.28")
    monkeypatch.setenv("LD_LIBRARY_PATH", str(tmp_path))
    monkeypatch.setattr(plugin_inventory.Path, "is_file", lambda p: p.parent == tmp_path and p.exists())
    assert "NSS" in plugin_inventory._runtime_problem("graphics/hyperframes")
    for name in ("libnspr4.so", "libnss3.so", "libnssutil3.so"):
        (tmp_path / name).touch()
    assert not plugin_inventory._runtime_problem("graphics/hyperframes")
    assert "libegl1" in plugin_inventory._runtime_problem("graphics/cinetic")
    (tmp_path / "libEGL.so.1").touch()
    assert not plugin_inventory._runtime_problem("graphics/cinetic")


def test_keeps_personal_files(studio, tmp_path, monkeypatch):
    folder = tmp_path / "personal"
    folder.mkdir()
    for name in ("kinetic.py", "lettering.py"):
        (folder / name).write_text("pass")
    monkeypatch.setenv("RUSHES_CINETIC_DIR", str(folder))
    for action in ("disconnect", "keep"):
        assert studio.post("/api/plugins", json={"id": EID, "action": action}).status_code == 200
        row = studio.get("/api/plugins").json()["data"]["plugins"][0]
        assert row["disconnected"] == (action == "disconnect") and row["kept"] == (action == "keep")
        assert row["personal"] and not row["ready"]
    assert studio.post("/api/plugins", json={"id": EID, "action": "remove"}).status_code == 400
    assert (folder / "kinetic.py").read_text() == "pass"


def test_sample_files_are_checked(studio, monkeypatch, tmp_path):
    from rushes.serve import plugins

    assert studio.get("/api/plugins/samples/cinetic.webm", headers={"range": "bytes=0-99"}).status_code == 206
    assert studio.get("/api/plugins/samples/hyperframes.webp").status_code == 200
    assert studio.get("/api/plugins/samples/bloodshot.webp").status_code == 200
    assert studio.get("/api/plugins/samples/before.webm").status_code == 404
    record = util.jload(plugins.SAMPLES / "manifest.json")
    monkeypatch.setattr(plugins, "SAMPLES", tmp_path)
    p = tmp_path / "cinetic.webm"
    p.write_bytes(b"sample")
    record["files"][p.name] = plugins.digest(p)
    util.jsave(tmp_path / "manifest.json", record)
    path = "/api/plugins/samples/cinetic.webm"
    assert studio.get(path).content == b"sample"
    p.write_bytes(b"changed")
    assert studio.get(path).status_code == 404
    assert studio.get("/api/plugins/samples/manifest.json").status_code == 404


def test_sample_requires_an_actual_card(tmp_path, monkeypatch):
    req = plugin_samples.request(EID)
    engine = SimpleNamespace(probe=lambda _: True, run=lambda *_: GraphicsRes(tmp_path / "clip.mov", 75))
    monkeypatch.setattr(plugin_render, "program", lambda *_: engine)
    monkeypatch.setattr(plugin_render.media, "probe_media", lambda _: {"streams": []})
    with pytest.raises(EngineError, match="unexpected clip"):
        plugin_render.sample(EID, req, tmp_path)


def test_cli_allowlist(monkeypatch):
    seen = []
    monkeypatch.setattr(plugin_install, "install", seen.append)
    assert cli.call(["plugins", "install", "bad", "--yes"])[1] == 2
    assert cli.call(["plugins", "install", EID])[1] == 2
    assert cli.call(["plugins", "install", EID, "--yes"])[1] == 0
    assert seen == [EID]


def test_windows_install_has_no_console(tmp_path, monkeypatch):
    import subprocess

    from rushes import media, procs
    from rushes.serve import runs
    from rushes.stages import qa

    hidden = 0x08000000
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", hidden, raising=False)
    flags = []

    def start(_cmd, **kwargs):
        flags.append(kwargs["creationflags"])
        raise OSError("test launch")

    monkeypatch.setattr(subprocess, "Popen", start)
    monkeypatch.setattr(runs, "os", SimpleNamespace(name="nt", environ={}, getpid=lambda: 123))
    monkeypatch.setattr(runs, "_locked", lambda _: None)
    monkeypatch.setattr(runs, "_key", str)
    with pytest.raises(runs.RushesError, match="could not start"):
        runs.Runs(tmp_path).start("setup", "tools", tmp_path, ["plugins", "install", EID], False)
    clip = tmp_path / "clip.mov"
    for check in (media.probe, media.count_frames, lambda p: qa._overlay_frame(p, 1, 30)):
        with pytest.raises(OSError, match="test launch"):
            check(clip)
    assert flags == [procs.start_flags() | hidden, hidden, hidden, hidden]
