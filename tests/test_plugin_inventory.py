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
    monkeypatch.setattr(inv, "_runtime_problem", lambda _: "")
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


def test_setup_space(monkeypatch, tmp_path):
    rows = inv.inventory()
    inv.setup_options(rows)
    assert all(r["setup_eligible"] and r["setup_suggested"] and not r["setup_reason"] for r in rows)
    assert sum(r["download_bytes"] for r in rows) == 300_706_661
    assert {r["setup_disk"] for r in rows} == {tmp_path.stat().st_dev}
    assert {r["setup_available_bytes"] for r in rows} == {9 << 30}
    # Each plugin fits individually, but the browser cannot fit beside Cinetic.
    monkeypatch.setattr(inv.copies, "disk_room", lambda _: (3_000_000_000, 1_000_000_000))
    rows = inv.inventory()
    inv.setup_options(rows)
    assert all(r["setup_eligible"] for r in rows)
    assert [r["setup_suggested"] for r in rows] == [True, False, True]
    assert "disk space" in rows[1]["setup_reason"]
    # The verified copy needs only room for its sample, with no new download.
    rows[1].update(ready=True, managed=True, installable=False, download_bytes=0)
    inv.setup_options(rows)
    assert all(r["setup_suggested"] for r in rows)
    monkeypatch.setattr(inv.copies, "disk_room", lambda _: (1 << 30, 1 << 30))
    rows = inv.inventory()
    inv.setup_options(rows)
    assert all(not r["setup_eligible"] and not r["setup_suggested"] and "disk space" in r["setup_reason"] for r in rows)
    assert not util.user_data_dir().exists()


@pytest.mark.parametrize(
    "change",
    [
        {"tier": "reference"},
        {"licence": "GPL-3.0-only"},
        {"cost": 1},
        {"backends": ["cuda"]},
        {"vram_gb": 6},
        {"hidden": True},
        {"disconnected": True},
        {"managed": True, "state": "update"},
        {"busy": True},
    ],
)
def test_setup_excludes_ineligible(change):
    rows = inv.inventory()
    rows[0].update(change)
    inv.setup_options(rows)
    assert not rows[0]["setup_suggested"] and not rows[0]["setup_eligible"] and rows[0]["setup_reason"]
    assert all(r["setup_suggested"] for r in rows[1:])


def test_unsupported_setup(monkeypatch):
    monkeypatch.setattr(tools, "_platform", lambda: "unsupported")
    rows = inv.inventory()
    inv.setup_options(rows)
    assert all(not r["setup_suggested"] and not r["setup_eligible"] and "system" in r["setup_reason"] for r in rows)


def test_pending_film_is_manual_only(monkeypatch):
    monkeypatch.setattr(tools, "_platform", lambda: "darwin-arm64")
    monkeypatch.setattr(inv.platform, "mac_ver", lambda: ("13.0", (), "arm64"))
    eid = "graphics/bloodshot"
    spec = inv.plugin(eid)
    spec["files"]["reviewed"] = False
    archive = util.user_data_dir() / "downloads/bloodshot" / spec["files"]["name"]
    archive.parent.mkdir(parents=True)
    archive.write_bytes(bytes(spec["download_bytes"]))
    spec["files"]["archive_sha256"] = inv._file(archive)
    monkeypatch.setattr(inv, "plugin", lambda _: spec)
    room = spec["installed_estimate_bytes"] + spec["temp_bytes"]
    monkeypatch.setattr(inv.copies, "disk_room", lambda _: (room, 0))
    row = inv.status(eid)
    assert row["installable"] and not row["ready"], row["reason"]
    inv.setup_options([row])
    assert not row["setup_suggested"] and not row["setup_eligible"]
    assert "testing" in row["setup_reason"] and not row["download_bytes"]


def test_personal(tmp_path):
    (tmp_path / "scripts").mkdir()
    for name in graphics_cinetic.NEEDED:
        (tmp_path / "scripts" / name).write_text("raise AssertionError", encoding="utf-8")
    hf = tools.hyperframes_bin(tools.install_dir())
    hf.parent.mkdir(parents=True)
    hf.write_bytes(b"unexpected")
    rows = inv.inventory()
    inv.setup_options(rows)
    for row in rows:
        if row["id"] == "graphics/bloodshot":
            assert not row["personal"] and row["state"] == "install"
            continue
        assert row["personal"] and row["installable"] and row["state"] == "unverified"
        assert row["setup_eligible"] and not row["setup_suggested"]
        assert not row["managed"] and not row["ready"] and not row["files_sha256"]
        assert str(tmp_path) not in json.dumps(row)


@pytest.mark.parametrize("eid", [TITLE, "graphics/bloodshot"])
def test_glow_helpers(monkeypatch, tmp_path, eid):
    (tmp_path / "python").mkdir()
    wheels = inv.hardware.opencv_distributions()
    assert wheels and set(wheels) <= inv._helpers(eid, tmp_path).keys()
    monkeypatch.setattr(inv.hardware, "opencv_distributions", lambda: [])
    with pytest.raises(ValueError, match="OpenCV"):
        inv._helpers(eid, tmp_path)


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


def test_linux_film_receipt(monkeypatch, tmp_path):
    """The original Linux receipt covered the same archive and files, before the other builds existed."""
    from rushes.engines import bloodshot

    eid = "graphics/bloodshot"
    spec = inv.plugin(eid)
    root = inv.managed_dir(eid)
    root.mkdir(parents=True)
    pins = spec["files"]
    for name in pins["contents"]:
        (root / name).write_bytes(name.encode())
    (root / "film").chmod(0o755)
    pins["contents"] = inv._files(root)[0]
    monkeypatch.setattr(bloodshot, "PROGRAM", "film")
    monkeypatch.setattr(bloodshot, "FILES", set(pins["contents"]))
    monkeypatch.setattr(inv, "plugin", lambda _: spec)
    monkeypatch.setattr(inv, "_helpers", lambda *_: {"ffmpeg": inv._file(tmp_path / "ffmpeg")})
    inv.record_test(eid, tmp_path / "ffmpeg")
    old_files = {k: pins[k] for k in ("archive_sha256", "contents")}
    old = dict(spec, systems=["linux-x64"], licence_sha256="", files=old_files)
    path = inv.receipt_path(eid)
    util.jsave(path, dict(util.jload(path), manifest_sha256=inv._digest(old)))

    assert inv.status(eid)["ready"]
    spec["adapter"] += 1
    assert inv.status(eid)["state"] == "update"
    spec["adapter"] -= 1
    (tmp_path / "ffmpeg").write_bytes(b"changed")
    assert inv.status(eid)["state"] == "unverified"


@pytest.mark.parametrize("system", ["linux-x64", "win-x64", "darwin-arm64"])
def test_hyperframes_receipt(tmp_path, monkeypatch, system):
    monkeypatch.setattr(tools, "_platform", lambda: system)
    monkeypatch.setattr(inv.platform, "mac_ver", lambda: ("15.0", (), "arm64"))
    if system != "linux-x64":
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("RUSHES_DATA", "Vidéos du jour")
    root = inv.managed_dir(WORDS)
    binary = tools.hyperframes_bin(root)
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"checked")
    util.jsave(binary.parent.parent / "package.json", {"version": tools.HYPERFRAMES_PIN})
    node = tools.private_node_bin(tools.node_pin()["version"], system)
    node.parent.mkdir(parents=True)
    node.write_bytes(b"runtime")
    chrome = root / "chrome" / ("chrome-headless-shell.exe" if system == "win-x64" else "chrome-headless-shell")
    chrome.parent.mkdir()
    chrome.write_bytes(b"browser")
    lock = root / "package-lock.json"
    lock.write_bytes((tools.LOCK_DIR / lock.name).read_bytes())
    digest = tools.shell_digest(chrome.parent)
    monkeypatch.setattr(tools, "CHROME_DIGESTS", {digest})
    record = {
        "node": str(node.absolute()),
        "chrome": str(chrome.absolute()),
        "chrome_digest": digest,
        "lock_sha256": inv._file(lock),
    }
    if system != "linux-x64":
        build = tools.HYPERFRAMES_BUILDS[system]
        licence = tools.private_node_dir(tools.node_pin()["version"]) / "LICENSE"
        licence.write_bytes(b"notices")
        monkeypatch.setitem(build, "node_sha256", inv._file(node))
        monkeypatch.setitem(build, "node_licence_sha256", inv._file(licence))
        monkeypatch.setitem(build, "browser_sha256", digest)
        record["chrome_version"] = tools.CHROME_PIN
        personal = tmp_path / "other"
        personal.write_bytes(node.read_bytes())
        for changed in ({"node": str(personal)}, {"chrome_version": "older"}):
            util.jsave(root / tools.MANIFEST, record | changed)
            with pytest.raises(ValueError, match="reviewed release"):
                inv.record_test(WORDS, binary)
    util.jsave(root / tools.MANIFEST, record)
    inv.record_test(WORDS, binary)
    assert inv.status(WORDS)["ready"]
    node.write_bytes(b"different")
    assert not inv.status(WORDS)["ready"]
    node.write_bytes(b"runtime")
    assert inv.status(WORDS)["ready"]
    chrome.write_bytes(b"broken")
    assert not inv.status(WORDS)["ready"]
    if system != "linux-x64":
        chrome.write_bytes(b"browser")
        licence.unlink()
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


def test_linux_text_receipts():
    # Digests captured before adding any desktop systems, with the application version fixed for this test.
    for eid, before in (
        (TITLE, "3aa4f831cfe1b6def4f66df976c2403c083c50d3fb88775507f101f7be691f30"),
        (WORDS, "99c4def213af2452f1b39fa27e65e71113e768b83f5d4703c862f865cabdfda5"),
    ):
        spec = dict(inv.plugin(eid), rushes="0.4.4")
        assert inv._manifest_digest(spec) == before
        updated = dict(spec, files={"tree_sha256": "a" * 64}, revision="b" * 64)
        assert inv._manifest_digest(updated) == inv._digest(dict(updated, systems=["linux-x64"]))


@pytest.mark.parametrize("system", ["win-x64", "darwin-arm64"])
def test_text_systems(monkeypatch, system):
    monkeypatch.setattr(tools, "_platform", lambda: system)
    monkeypatch.setattr(inv.platform, "mac_ver", lambda: ("15.0", (), "arm64"))
    title, words = rows = [inv.status(eid) for eid in (TITLE, WORDS)]
    inv.setup_options(rows)
    assert all(row["installable"] and row["setup_suggested"] for row in rows)
    build = tools.HYPERFRAMES_BUILDS[system]
    assert words["download_bytes"] == build["download_bytes"]
    node = tools.private_node_bin(words["files"]["node"], system)
    node.parent.mkdir(parents=True)
    node.write_bytes(b"changed")
    damaged = inv.status(WORDS)
    assert not damaged["installable"] and tools.NODE_REPAIR in damaged["reason"]
    monkeypatch.setattr(tools, "private_node_ready", lambda _, *, installing: installing)
    warm = inv.status(WORDS)
    assert warm["download_bytes"] == words["download_bytes"] - build["node_download_bytes"]
    assert warm["installed_estimate_bytes"] == words["installed_estimate_bytes"] - build["node_installed_bytes"]
    assert inv.plugin(WORDS)["download_bytes"] == words["download_bytes"]
    assert inv.status(TITLE)["download_bytes"] == title["download_bytes"]
    monkeypatch.setattr(inv.cinetic_wheels, "build", lambda _: None)
    monkeypatch.setattr(tools, "hyperframes_build", lambda _: None)
    rows = [inv.status(eid) for eid in (TITLE, WORDS)]
    inv.setup_options(rows)
    assert all(not row["installable"] and not row["setup_eligible"] and not row["download_bytes"] for row in rows)
    assert "CPython" in rows[0]["reason"] and "browser" in rows[1]["reason"]


@pytest.mark.parametrize("system", ["win-arm64", "darwin-x64", "linux-arm64"])
def test_no_desktop_fallback(monkeypatch, system):
    monkeypatch.setattr(tools, "_platform", lambda: system)
    for eid in (TITLE, WORDS):
        row = inv.status(eid)
        assert not row["installable"] and not row["download_bytes"] and "system" in row["reason"]


def test_mac_chrome_floor(monkeypatch):
    monkeypatch.setattr(tools, "_platform", lambda: "darwin-arm64")
    monkeypatch.setattr(inv.platform, "mac_ver", lambda: ("12.3", (), "arm64"))
    assert inv.status(TITLE)["installable"]
    assert "macOS 13" in inv.status(WORDS)["reason"]
    monkeypatch.setattr(inv.platform, "mac_ver", lambda: ("10.15", (), "arm64"))
    assert "macOS 11" in inv.status(TITLE)["reason"]
