"""Inventory works with the network and subprocesses disabled, including when mounts change."""

import hashlib
import json
import subprocess
import urllib.request

import pytest

from rushes import plugin_inventory as inv
from rushes import tools, util
from rushes.engines import graphics_cinetic

TITLE = "graphics/cinetic"
WORDS = "graphics/hyperframes"


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    def unexpected(*args, **kwargs):
        pytest.fail("Listing plugins attempted to run a program or download a file")

    monkeypatch.setattr(subprocess, "Popen", unexpected)
    monkeypatch.setattr(urllib.request, "urlopen", unexpected)
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("RUSHES_HYPERFRAMES_DIR", str(tmp_path / "browser"))
    monkeypatch.setattr(graphics_cinetic, "candidate_dirs", lambda: [tmp_path / "scripts"])
    monkeypatch.setattr(inv.hardware, "free_memory_bytes", lambda: 6 << 30)
    monkeypatch.setattr(inv.copies, "disk_room", lambda p: (10 << 30, 1 << 30))
    monkeypatch.setattr(tools, "_platform", lambda: "linux-x64")
    # A studio test can run even on hosts without FFmpeg.
    for name in ("ffmpeg", "ffprobe"):
        (tmp_path / name).write_bytes(name.encode())
    monkeypatch.setattr(inv.shutil, "which", lambda name: str(tmp_path / name) if (tmp_path / name).exists() else None)


def test_listing(tmp_path):
    rows = inv.inventory(work=tmp_path / "a project")
    assert {r["id"] for r in rows} == {TITLE, WORDS, "graphics/bloodshot"}
    for row in rows:
        assert row["installable"] and row["state"] == "install" and not row["ready"] and not row["managed"]
    for eid in ("cinetic", "graphics/unknown", "graphics/../../elsewhere"):
        with pytest.raises(ValueError):
            inv.managed_dir(eid)
    assert not util.user_data_dir().exists()


def test_personal(tmp_path):
    (tmp_path / "scripts").mkdir()
    for name in graphics_cinetic.NEEDED:
        (tmp_path / "scripts" / name).write_text("raise AssertionError", encoding="utf-8")
    hf = tools.hyperframes_bin(tools.install_dir())
    hf.parent.mkdir(parents=True)
    hf.write_bytes(b"unexpected")
    for row in inv.inventory():
        if row["id"] == "graphics/bloodshot":
            assert not row["personal"] and row["state"] == "install"
            continue
        assert row["personal"] and row["installable"] and row["state"] == "unverified"
        assert not row["managed"] and not row["ready"] and not row["files_sha256"]
        assert str(tmp_path) not in json.dumps(row)


def test_receipt(monkeypatch, tmp_path):
    spec = inv.plugin(TITLE)
    root = inv.managed_dir(TITLE)
    (root / "scripts").mkdir(parents=True)
    for name in graphics_cinetic.NEEDED:
        (root / "scripts" / name).write_bytes(name.encode())
    sample = tmp_path / "sample.mov"
    sample.write_bytes(b"checked frames")
    with pytest.raises(ValueError, match="reviewed release"):
        inv.record_test(TITLE, sample)
    spec["files"] = {name: hashlib.sha256(name.encode()).hexdigest() for name in graphics_cinetic.NEEDED}
    monkeypatch.setattr(inv, "plugin", lambda eid: spec)
    # Substitute the private test runtime for the shared Python wheels.
    monkeypatch.setattr(inv, "_helpers", lambda eid, path: {"ffmpeg": inv._file(tmp_path / "ffmpeg")})
    inv.record_test(TITLE, sample)
    row = inv.status(TITLE)
    assert row["managed"] and row["ready"] and row["installed_bytes"] > 0 and row["download_bytes"] == 0
    assert row["tested_at"] and row["sample_sha256"] == hashlib.sha256(sample.read_bytes()).hexdigest()
    assert len(row["files_sha256"]) == 64 and not row["personal"] and not row["installable"]
    assert str(tmp_path) not in json.dumps(row)

    spec["adapter"] += 1
    assert inv.status(TITLE)["state"] == "update"
    spec["adapter"] -= 1
    (tmp_path / "ffmpeg").write_bytes(b"changed")
    assert inv.status(TITLE)["state"] == "unverified"
    (tmp_path / "ffmpeg").write_bytes(b"ffmpeg")
    assert inv.status(TITLE)["ready"]
    (root / "extra").write_bytes(b"new")
    assert not inv.status(TITLE)["ready"]
    (root / "extra").unlink()
    (root / "scripts" / "kinetic.py").write_bytes(b"kinetic.pz")
    assert inv.status(TITLE)["state"] == "unverified"
    # A locally altered receipt cannot override the catalogue pin.
    path = inv.receipt_path(TITLE)
    receipt = util.jload(path)
    receipt["files"]["scripts/kinetic.py"] = hashlib.sha256(b"kinetic.pz").hexdigest()
    util.jsave(path, receipt)
    assert not inv.status(TITLE)["ready"]
    for broken in (None, [], {"id": TITLE}, {**receipt, "tested_at": "never"}, {**receipt, "sample_sha256": ""}):
        util.jsave(path, broken)
        assert not inv.status(TITLE)["managed"]


def test_hyperframes_receipt(tmp_path, monkeypatch):
    root = inv.managed_dir(WORDS)
    binary = tools.hyperframes_bin(root)
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"checked")
    util.jsave(binary.parent.parent / "package.json", {"version": tools.HYPERFRAMES_PIN})
    node = tmp_path / "node"
    node.write_bytes(b"runtime")
    chrome = root / "chrome" / "binary"
    chrome.parent.mkdir()
    chrome.write_bytes(b"browser")
    lock = root / "package-lock.json"
    lock.write_bytes((tools.LOCK_DIR / lock.name).read_bytes())
    digest = tools.shell_digest(chrome.parent)
    monkeypatch.setattr(tools, "CHROME_DIGESTS", {digest})
    util.jsave(
        root / tools.MANIFEST,
        {"node": str(node), "chrome": str(chrome), "chrome_digest": digest, "lock_sha256": inv._file(lock)},
    )
    inv.record_test(WORDS, binary)
    assert inv.status(WORDS)["ready"]
    node.write_bytes(b"different")
    assert not inv.status(WORDS)["ready"]
    node.write_bytes(b"runtime")
    assert inv.status(WORDS)["ready"]
    chrome.write_bytes(b"broken")
    assert not inv.status(WORDS)["ready"]


def test_local_limits(monkeypatch):
    def check(reason):
        row = inv.status(TITLE)
        assert not row["ready"] and not row["installable"] and reason in row["reason"]

    monkeypatch.setattr(inv.copies, "disk_room", lambda p: (1 << 30, 1 << 30))
    check("disk space")
    monkeypatch.setattr(inv.hardware, "free_memory_bytes", lambda: 0)
    check("memory")
    monkeypatch.setattr(inv.shutil, "which", lambda name: None)
    check("FFmpeg")
    monkeypatch.setattr(tools, "_platform", lambda: "untested")
    check("system")


def test_folder_link(tmp_path):
    root = inv.managed_dir(TITLE)
    root.parent.mkdir(parents=True)
    try:
        root.symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("No permission to create symlinks")
    assert not inv.status(TITLE)["installable"]
    with pytest.raises(ValueError):
        inv.record_test(TITLE, tmp_path / "ffmpeg")
