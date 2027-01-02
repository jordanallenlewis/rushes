"""Desktop release scripts and the first start of the installed app."""

import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from .clock import sleep_in

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import app_version  # noqa: E402
import desktop_manifest as dm  # noqa: E402
import desktop_smoke  # noqa: E402
import desktop_stage  # noqa: E402

# ---------------------------------------------------------------------------------------------------- app_version


@pytest.mark.parametrize(
    ("python", "sem"),
    [
        ("0.4.0", "0.4.0"),
        ("0.4.0rc1", "0.4.0-rc.1"),
        ("1.0.0b12", "1.0.0-beta.12"),
        ("1.0.0a2", "1.0.0-alpha.2"),
        ("0.4.7.1", "0.4.8-0.1"),
        ("0.5.0.dev20270102", "0.5.0-0.dev.20270102"),
        ("0.5.0rc2.dev20270102", "0.5.0-rc.1.dev.20270102"),
    ],
)
def test_versions_are_written_both_ways(python, sem):
    assert app_version.semver(python) == sem
    assert app_version.python_version(sem) == python


@pytest.mark.parametrize("bad", ["0.4", "v0.4.0", "0.4.0.dev1", "0.4.0-rc.1", "0.4.0\n"])
def test_other_versions_are_refused(bad):
    with pytest.raises(ValueError):
        app_version.semver(bad)


@pytest.fixture
def tree(tmp_path):
    for name in {p[0] for p in app_version.PLACES}:
        if (ROOT / name).is_file():
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, tmp_path / name)
    return tmp_path


def test_set_writes_every_copy_and_nothing_else(tree):
    before = {name: (tree / name).read_text(encoding="utf-8") for name, *_ in app_version.PLACES if (tree / name).is_file()}
    old = app_version._find(before["pyproject.toml"], app_version.PLACES[0][1])
    app_version.write("9.8.7rc6", tree)
    assert app_version.differing(tree) == []
    for name, text in before.items():
        changed = [
            (a, b)
            for a, b in zip(text.splitlines(), (tree / name).read_text(encoding="utf-8").splitlines(), strict=True)
            if a != b
        ]
        assert 1 <= len(changed) <= 3, name
        # the release number only: npm and Cargo write a pre-release the SemVer way (0.4.0b1 is 0.4.0-beta.1), and Windows
        # Installer as one number (0.4.301)
        olds = (re.match(r"\d+\.\d+\.\d+", old)[0], app_version.semver(old), app_version.msi_version(old))
        assert all(any(o in a for o in olds) and "9.8.7" in b for a, b in changed), name


def test_check_names_the_file_that_differs(tree):
    path = tree / "desktop" / "package.json"
    path.write_text(path.read_text(encoding="utf-8").replace('"version": "', '"version": "9', 1), encoding="utf-8")
    (line,) = app_version.differing(tree)
    assert line.startswith("desktop/package.json: 9")


# ---------------------------------------------------------------------------------------------------- desktop_stage


def _wheel(folder, version="1.2.3", studio=True):
    path = folder / f"rushes-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("rushes/__init__.py", "")
        if studio:
            z.writestr("rushes/data/ui/index.html", "<html>")
    return path


def test_a_wheel_of_another_version_or_without_the_studio_is_refused(tmp_path):
    desktop_stage.check_wheel(_wheel(tmp_path), "1.2.3")
    with pytest.raises(desktop_stage.Refused, match="one commit"):
        desktop_stage.check_wheel(_wheel(tmp_path), "1.2.4")
    with pytest.raises(desktop_stage.Refused, match="no studio"):
        desktop_stage.check_wheel(_wheel(tmp_path, "2.0.0", studio=False), "2.0.0")
    with pytest.raises(desktop_stage.Refused, match="not a rushes wheel"):
        desktop_stage.check_wheel(tmp_path / "other-1.2.3-py3-none-any.whl", "1.2.3")


def test_each_computer_has_its_target():
    assert desktop_stage.host_triple("Linux", "x86_64") == "x86_64-unknown-linux-gnu"
    assert desktop_stage.host_triple("Darwin", "arm64") == "aarch64-apple-darwin"
    assert desktop_stage.host_triple("Windows", "AMD64") == "x86_64-pc-windows-msvc"
    with pytest.raises(desktop_stage.Refused):
        desktop_stage.host_triple("Linux", "riscv64")


# ---------------------------------------------------------------------------------------------------- desktop_manifest


def _minisign(key: bytes, signature: bool) -> str:
    """The shape of Tauri's signature or public key, for a key that does not exist."""
    body = base64.b64encode((b"ED" if signature else b"Ed") + key + bytes(64 if signature else 32)).decode()
    text = f"untrusted comment: x\n{body}\n" + (
        f"trusted comment: y\n{base64.b64encode(bytes(64)).decode()}\n" if signature else ""
    )
    return base64.b64encode(text.encode()).decode()


KEY, OTHER = b"12345678", b"87654321"


@pytest.fixture
def files(tmp_path):
    """What the three builds hand in, as `tauri build` leaves it and `collect` names it."""
    made = {
        "x86_64-unknown-linux-gnu": ["appimage/Rushes_1.2.3_amd64.AppImage*", "deb/Rushes_1.2.3_amd64.deb"],
        "aarch64-apple-darwin": ["dmg/Rushes_1.2.3_aarch64.dmg", "macos/Rushes.app.tar.gz*"],
        "x86_64-pc-windows-msvc": ["msi/Rushes_1.2.3_x64_en-US.msi*"],
    }
    out = tmp_path / "out"
    for triple, names in made.items():
        bundle = tmp_path / triple
        for name in names:
            path = bundle / name.rstrip("*")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(triple)
            if name.endswith("*"):
                path.with_name(path.name + ".sig").write_text(_minisign(KEY, True))
        dm.collect(bundle, triple, out)
    return out


def test_the_files_have_one_name_per_platform(files):
    assert sorted(p.name for p in files.iterdir() if p.suffix != ".sig") == [
        "Rushes-linux-x86_64.AppImage",
        "Rushes-linux-x86_64.deb",
        "Rushes-macos-arm64.app.tar.gz",
        "Rushes-macos-arm64.dmg",
        "Rushes-windows-x64.msi",
    ]


def test_every_download_link_names_a_file_of_the_release(files):
    """The buttons in the docs point at the newest release, so a renamed file would break them for everyone."""
    links = set()
    for page in ("README.md", "docs/desktop.md"):
        links |= set(re.findall(r"releases/latest/download/([\w.-]+)", (dm.ROOT / page).read_text(encoding="utf-8")))
    # the Mac app may come after the others, and has no link until then
    assert {n for n in links if n.startswith("Rushes-")} - {"Rushes-macos-arm64.dmg"} == {
        "Rushes-windows-x64.msi",
        "Rushes-linux-x86_64.AppImage",
        "Rushes-linux-x86_64.deb",
    }
    assert all((files / n).is_file() for n in links if n.startswith("Rushes-"))


def test_an_unsigned_build_has_installers_only(tmp_path):
    (tmp_path / "dmg").mkdir()
    (tmp_path / "dmg" / "Rushes_1.2.3_aarch64.dmg").write_text("x")
    assert dm.collect(tmp_path, "aarch64-apple-darwin", tmp_path / "out") == ["Rushes-macos-arm64.dmg"]
    with pytest.raises(dm.Refused, match="0 files"):
        dm.collect(tmp_path, "x86_64-unknown-linux-gnu", tmp_path / "out")


def test_the_manifest_is_what_the_updater_reads(files):
    m = dm.make(files, "v1.2.3", 10, _minisign(KEY, False), datetime(2027, 1, 2, tzinfo=UTC))
    assert (m["version"], m["pub_date"], m["rollout"]) == ("1.2.3", "2027-01-02T00:00:00Z", {"percent": 10})
    assert set(m["platforms"]) == {"linux-x86_64", "darwin-aarch64", "windows-x86_64"}
    for p in m["platforms"].values():
        assert p["url"].startswith("https://github.com/jordanallenlewis/rushes/releases/download/v1.2.3/")
        assert (files / p["url"].rsplit("/", 1)[1]).is_file()
        assert p["signature"] == _minisign(KEY, True)


def test_the_manifest_says_in_one_line_what_is_new(files):
    log = "# Changelog\n\n## [1.2.3b1] - x\n\nIt cuts\nfaster.\n\n### Added\n\n- y\n\n## [1.2.2] - x\n\n### Fixed\n\n- z\n"
    assert dm.summary("v1.2.3-beta.1", log) == dm.summary("v1.2.3b1", log) == "It cuts faster."
    assert dm.summary("v1.2.2", log) == dm.summary("v9.9.9", log) == ""
    assert dm.make(files, "v1.2.3", 10, _minisign(KEY, False), news="It cuts faster.")["summary"] == "It cuts faster."
    assert "summary" not in dm.make(files, "v1.2.3", 10, _minisign(KEY, False))


def test_a_manifest_no_app_could_use_is_not_written(files):
    with pytest.raises(dm.Refused, match="no updater public key"):
        dm.make(files, "v1.2.3", 10, "")
    with pytest.raises(dm.Refused, match="another key"):
        dm.make(files, "v1.2.3", 10, _minisign(OTHER, False))
    (files / "Rushes-windows-x64.msi.sig").unlink()
    with pytest.raises(dm.Refused, match="missing: Rushes-windows-x64.msi.sig"):
        dm.make(files, "v1.2.3", 10, _minisign(KEY, False))


def _without(files: Path, part: str) -> None:
    for path in files.glob(f"*{part}*"):
        path.unlink()


def test_a_release_does_not_wait_for_the_mac_app(files):
    _without(files, "macos")
    m = dm.make(files, "v1.2.3", 10, _minisign(KEY, False))
    assert set(m["platforms"]) == {"linux-x86_64", "windows-x86_64"}


@pytest.mark.parametrize("part", ["linux", "windows", "x86_64.deb", "macos-arm64.dmg", "app.tar.gz", "app.tar.gz.sig"])
def test_linux_and_windows_and_a_whole_mac_app_or_nothing(files, part):
    _without(files, part)
    with pytest.raises(dm.Refused, match="missing: "):
        dm.make(files, "v1.2.3", 10, _minisign(KEY, False))


def test_the_apps_get_a_small_release_with_three_numbers(files):
    m = dm.make(files, "v0.4.7.1", 10, _minisign(KEY, False))
    assert m["version"] == "0.4.8-0.1" and m["notes"].endswith("/tag/v0.4.7.1")
    assert dm.share({"version": "0.4.8-0.1", "rollout": {"percent": 40}}, "v0.4.7.1", 10) == 40


@pytest.mark.parametrize(
    ("version", "there", "then"), [("1.2.3", 50, 50), ("1.2.3", 100, 100), ("1.2.3", 0, 0), ("1.2.3-beta.2", 100, 10)]
)
def test_the_mac_app_later_leaves_the_share_as_it_is(files, tmp_path, monkeypatch, version, there, then):
    conf = tmp_path / "tauri.conf.json"
    conf.write_text(json.dumps({"plugins": {"updater": {"pubkey": _minisign(KEY, False)}}}))
    monkeypatch.setattr(dm, "CONF", conf)
    before = tmp_path / "before.json"
    dm.write(before, {"version": version, "rollout": {"percent": there}, "platforms": {}})
    assert dm.main(["make", str(files), "--tag", "v1.2.3", "--percent", "10", "--before", str(before)]) == 0
    now = json.loads((files / "latest.json").read_text())
    assert now["rollout"] == {"percent": then} and "darwin-aarch64" in now["platforms"]


def test_a_share_nobody_understands_stops_it():
    with pytest.raises(dm.Refused, match="'all' percent"):
        dm.share({"version": "1.2.3", "rollout": {"percent": "all"}}, "v1.2.3", 10)


def test_the_rollout_changes_only_the_percentage(files, capsys):
    path = files / "latest.json"
    dm.write(path, dm.make(files, "v1.2.3", 10, _minisign(KEY, False)))
    before = json.loads(path.read_text())
    assert dm.main(["rollout", str(path), "--percent", "50"]) == 0
    after = json.loads(path.read_text())
    assert after.pop("rollout") == {"percent": 50}
    before.pop("rollout")
    assert after == before
    assert "10% -> 50%" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        dm.main(["rollout", str(path), "--percent", "101"])


def test_a_tool_the_engine_works_without_is_listed_apart():
    text = "anyio==4.0 \\\n    --hash=sha256:aa\nauto-editor==31.12.0 \\\n    --hash=sha256:bb\nav==19.0.2 ; python_version >= '3.11' \\\n    --hash=sha256:cc\n"
    needed, optional = desktop_stage.split_optional(text)
    assert optional == "auto-editor==31.12.0 \\\n    --hash=sha256:bb\n"
    assert "auto-editor" not in needed and needed.count("--hash") == 2


def test_a_system_without_the_packages_is_refused(tmp_path, monkeypatch):
    seen = []

    def run(cmd, env, **kw):  # noqa: ANN001, ANN003, ANN202
        seen.append((cmd[cmd.index("--python-platform") + 1], env.get("MACOSX_DEPLOYMENT_TARGET")))
        return subprocess.CompletedProcess(cmd, int("darwin" in seen[-1][0]), "", "no wheels for av")

    monkeypatch.setattr(desktop_stage.subprocess, "run", run)
    with pytest.raises(desktop_stage.Refused, match=r"aarch64-apple-darwin 15\.0: no wheels for av"):
        desktop_stage.check_platforms(tmp_path / "requirements.txt")
    assert seen == list(desktop_stage.SUPPORTED)


def test_a_lock_with_a_version_for_each_system_gives_each_its_own():
    """The newest packages: 13.5 on Windows, 13.2 elsewhere, and the older one has files for Windows too."""
    rest = ["python_full_version == '3.13.*' and sys_platform != 'win32'", "python_full_version < '3.12'"]
    windows = [
        "python_full_version >= '3.14' and sys_platform == 'win32'",
        "python_full_version == '3.13.*' and sys_platform == 'win32'",
    ]
    for markers, system in ((rest, "linux"), (windows, "windows")):
        assert any(desktop_stage.meant_for(m, system) for m in markers)
        assert not any(desktop_stage.meant_for(m, "linux" if system == "windows" else "windows") for m in markers)
    either = "(platform_machine == 'arm64' or sys_platform == 'linux') and platform_python_implementation != 'PyPy'"
    assert desktop_stage.meant_for(either, "linux") and not desktop_stage.meant_for(either, "windows")
    assert not desktop_stage.meant_for("python_full_version >= '3.13.1'", "linux")
    assert desktop_stage.meant_for("python_version >= '3.13'", "linux") and desktop_stage.meant_for(
        "python_full_version < '3.14'", "linux"
    )
    for odd in ("extra == 'cuda'", "sys_platform in 'linux'", "__import__('os')"):
        with pytest.raises(desktop_stage.Refused):
            desktop_stage.meant_for(odd, "linux")


def test_graphics_downloads_are_separate_and_locked(tmp_path):
    out = tmp_path / "engine"
    about = desktop_stage.stage_engine(_wheel(tmp_path), out, "1.2.3")
    cpu = (out / about["requirements"]).read_text()
    assert "onnxruntime==" in cpu and "faster-whisper==" in cpu
    assert "nvidia-" not in cpu and "onnxruntime-gpu" not in cpu
    packages = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
    wheels = {w["hash"]: w for p in packages for w in p.get("wheels", [])}
    for system in ("linux", "windows"):
        cuda = about["graphics"][system]
        assert cuda["mb"] > 500
        lines = (out / cuda["requirements"]).read_text().splitlines()
        assert all("==" in line and "--hash=sha256:" in line for line in lines)
        selected = [wheels[line.split("--hash=")[1]] for line in lines]
        assert all(("win_amd64" if system == "windows" else "manylinux") in w["url"] for w in selected)
        assert cuda["mb"] == (sum(w["size"] for w in selected) + 999_999) // 1_000_000
        names = {line.split("==")[0] for line in lines}
        assert len(names) == len(lines), "each library once"
        assert {"onnxruntime-gpu", "nvidia-cuda-runtime", "nvidia-cublas", "nvidia-cudnn-cu13", "nvidia-cufft"} <= names
        assert "onnxruntime" not in names
        assert "nvidia-cublas-cu12" in names
        assert ("nvidia-curand" in names) == (system == "linux")


@pytest.mark.skipif(not shutil.which("dpkg-deb"), reason="needs dpkg-deb")
@pytest.mark.parametrize("version,want", [("1.2.3-beta.1", "1.2.3~beta.1"), ("1.2.3", "1.2.3")])
def test_a_beta_package_counts_as_older_than_the_finished_one(tmp_path, version, want):
    control = tmp_path / "package" / "DEBIAN" / "control"
    control.parent.mkdir(parents=True)
    control.write_text(f"Package: rushes\nVersion: {version}\nArchitecture: all\nMaintainer: Rushes\nDescription: test\n")
    (tmp_path / "package" / "file").write_text("kept")
    deb = tmp_path / "Rushes_1.2.3_all.deb"
    subprocess.run(["dpkg-deb", "--root-owner-group", "-b", tmp_path / "package", deb], check=True, capture_output=True)
    subprocess.run([ROOT / "scripts" / "deb_version.sh", deb], check=True, capture_output=True)
    field = subprocess.run(["dpkg-deb", "-f", deb, "Version"], check=True, capture_output=True, text=True)
    assert field.stdout.strip() == want
    listing = subprocess.run(["dpkg-deb", "-c", deb], check=True, capture_output=True, text=True)
    assert "./file" in listing.stdout


def test_desktop_smoke_waits_for_and_runs_the_installed_probe(tmp_path, monkeypatch):
    probe = tmp_path / "ffmpeg" / ("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
    probe.parent.mkdir()
    monkeypatch.setattr(shutil, "which", lambda name, path: None)
    assert desktop_smoke.check_ffmpeg(tmp_path, seconds=0) == "no ffprobe after 0 s"
    sleep_in(monkeypatch, desktop_smoke, lambda _: probe.touch())
    seen = []

    def run(cmd, **kwargs):
        assert probe.is_file()
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert desktop_smoke.check_ffmpeg(tmp_path, seconds=1) is None
    assert seen == [[probe, "-version"]]
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1))
    assert desktop_smoke.check_ffmpeg(tmp_path) == "the installed ffprobe failed to run"


def test_desktop_smoke_accepts_only_a_working_pair(tmp_path, monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name, path: name.removesuffix(".exe"))
    monkeypatch.setattr(desktop_smoke, "runs", lambda program: program == "ffmpeg")
    assert desktop_smoke.check_ffmpeg(tmp_path, seconds=0) == "no ffprobe after 0 s"
    monkeypatch.setattr(desktop_smoke, "runs", lambda program: True)
    assert desktop_smoke.check_ffmpeg(tmp_path, seconds=0) is None
    (tmp_path / "ffmpeg").mkdir()
    (tmp_path / "ffmpeg" / "copy").touch()
    assert "despite a working copy" in desktop_smoke.check_ffmpeg(tmp_path)


def _smoke_answers(tmp_path, monkeypatch, doctor):
    python = tmp_path / "engines" / "1" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    python.parent.mkdir(parents=True)
    python.touch()
    start = Mock()
    start.return_value.stdout.readline.return_value = b'{"port": 8765, "token": "test"}'
    monkeypatch.setattr(subprocess, "Popen", start)
    replies = {"/api/hardware": b'{"ok":true,"data":{}}', "/api/doctor": doctor}
    monkeypatch.setattr(desktop_smoke.urllib.request, "urlopen", lambda ask, timeout: io.BytesIO(replies.pop(ask.selector)))
    problem = desktop_smoke.answers(tmp_path, tmp_path)
    assert not replies
    start.return_value.stdin.close.assert_called_once()
    start.return_value.wait.assert_called_once()
    start.return_value.kill.assert_called_once()
    return problem, start.call_args.kwargs.get("env", os.environ)["PATH"]


@pytest.mark.parametrize(
    ("ffmpeg", "encoder_ok"),
    [({"version": "ffmpeg version 5.1"}, True), ({"filters": {"ass": False}}, True), ({}, False)],
    ids=["old-ffmpeg", "missing-ass", "failed-encoder"],
)
def test_desktop_smoke_reports_doctor_failure_even_on_http_success(tmp_path, monkeypatch, ffmpeg, encoder_ok):
    from rushes.contract import envelope
    from rushes.firstaid import check_ffmpeg

    tools = {"ffmpeg": True, "ffprobe": True}
    error = check_ffmpeg({"tools": tools, "ffmpeg": ffmpeg}, encoder_ok)
    assert error is not None
    reply = envelope("serve doctor", True, {"ok": False, "error": error.as_dict(), "report": {"caps": {"tools": tools}}})
    problem, _ = _smoke_answers(tmp_path, monkeypatch, json.dumps(reply).encode())
    assert problem and error.message in problem and error.fix in problem


@pytest.mark.parametrize(
    "body",
    [b"invalid", b'{"ok":false,"data":{"ok":true}}', b'{"ok":true}', b'{"ok":true,"data":{"ok":"false"}}'],
)
def test_desktop_smoke_needs_a_clear_doctor_result(tmp_path, monkeypatch, body):
    problem, _ = _smoke_answers(tmp_path, monkeypatch, body)
    assert problem and "/api/doctor" in problem


@pytest.mark.parametrize("system_runs", [True, False])
def test_desktop_smoke_checks_the_same_ffmpeg_as_the_app(tmp_path, monkeypatch, system_runs):
    # The computer had ffmpeg but no ffprobe, so the app downloaded both.
    system = tmp_path / "system"
    folder = tmp_path / "ffmpeg"
    folder.mkdir()
    monkeypatch.setenv("PATH", str(system))
    monkeypatch.setattr(shutil, "which", lambda name, path: (system if name.startswith("ffmpeg") else folder) / name)
    monkeypatch.setattr(desktop_smoke, "runs", lambda program: program.parent == folder or system_runs)
    problem, path = _smoke_answers(tmp_path, monkeypatch, b'{"ok":true,"data":{"ok":true}}')
    assert problem is None
    folders = path.split(os.pathsep)
    if system_runs:
        assert folders.index(str(system)) < folders.index(str(folder))
    else:
        assert folders[0] == str(folder)
