"""desktop/engine/get_ffmpeg.py: FFmpeg for the desktop app, without an administrator or a terminal (docs/desktop.md)."""

import hashlib
import importlib.util
import io
import re
import sys
import tarfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from .clock import sleep_here

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "desktop" / "engine"
spec = importlib.util.spec_from_file_location("get_ffmpeg", ENGINE / "get_ffmpeg.py")
gf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gf)

WORKS = b"#!/bin/sh\necho ffmpeg version 9\n"
unix = pytest.mark.skipif(sys.platform == "win32", reason="the stand-in programs are shell scripts")


def _archive(folder: Path, kind: str, files: dict[str, bytes]) -> dict:
    path = folder / f"build.{kind}"
    if kind == "zip":
        with zipfile.ZipFile(path, "w") as z:
            for name, content in files.items():
                z.writestr(name, content)
    else:
        with tarfile.open(path, "w:xz") as t:
            for name, content in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(content)
                t.addfile(info, io.BytesIO(content))
    return {"url": path.as_uri(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "programs": ["ffmpeg", "ffprobe"]}


@unix
@pytest.mark.parametrize("kind", ["zip", "tar.xz"])
def test_only_the_named_programs_are_installed_and_they_run(tmp_path, kind):
    files = {"b/bin/ffmpeg": WORKS, "b/bin/ffprobe": WORKS, "b/bin/ffplay": WORKS, "../../escaped": WORKS}
    to = tmp_path / "app" / "ffmpeg"
    gf.install([_archive(tmp_path, kind, files)], to)
    assert sorted(p.name for p in to.iterdir()) == ["ffmpeg", "ffprobe"]
    assert all(p.stat().st_mode & 0o111 for p in to.iterdir())
    assert [p.name for p in to.parent.iterdir()] == ["ffmpeg"], "nothing of the download stays"


@unix
@pytest.mark.parametrize(
    ("change", "says"),
    [
        (lambda b: b | {"sha256": "0" * 64}, "not the expected file"),
        (lambda b: b | {"programs": ["ffmpeg", "nothing"]}, "has no nothing"),
        (lambda b: b | {"url": b["url"] + ".gone"}, "could not be downloaded"),
    ],
)
def test_a_wrong_download_leaves_what_was_there(tmp_path, monkeypatch, change, says):
    sleep_here(monkeypatch, lambda s: None)
    build = _archive(tmp_path, "zip", {"ffmpeg": WORKS, "ffprobe": WORKS})
    to = tmp_path / "app" / "ffmpeg"
    gf.install([build], to)
    with pytest.raises(gf.Refused, match=says):
        gf.install([change(build)], to)
    assert sorted(p.name for p in to.iterdir()) == ["ffmpeg", "ffprobe"]


def test_the_download_names_the_app(tmp_path):
    """The server of the Mac builds answers 403 to Python's default name."""
    names = []

    class Server(BaseHTTPRequestHandler):
        def do_GET(self):
            names.append(self.headers["User-Agent"])
            self.send_response(200)
            self.send_header("Content-Length", str(len(WORKS)))
            self.end_headers()
            self.wfile.write(WORKS)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Server) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        gf.download(f"http://127.0.0.1:{server.server_port}/f", hashlib.sha256(WORKS).hexdigest(), tmp_path / "f")
        server.shutdown()
    assert names == ["rushes-desktop"]


@unix
def test_a_program_that_does_not_run_here_is_refused(tmp_path):
    build = _archive(tmp_path, "zip", {"ffmpeg": b"#!/bin/sh\nexit 1\n", "ffprobe": WORKS})
    with pytest.raises(gf.Refused, match="does not run on this computer"):
        gf.install([build], tmp_path / "app" / "ffmpeg")
    assert not (tmp_path / "app" / "ffmpeg").exists()


def test_every_system_of_the_app_has_a_pinned_build():
    import json

    sys.path.insert(0, str(ROOT / "scripts"))
    import desktop_manifest  # noqa: PLC0415

    pins = json.loads((ENGINE / "ffmpeg.json").read_text(encoding="utf-8"))
    assert set(pins) == set(desktop_manifest.PLATFORMS)
    for system, builds in pins.items():
        end = ".exe" if "windows" in system else ""
        assert [p for b in builds for p in b["programs"]] == [f"ffmpeg{end}", f"ffprobe{end}"]
        for b in builds:
            assert b["url"].startswith("https://") and re.fullmatch(r"[0-9a-f]{64}", b["sha256"])


def test_the_app_never_sends_anyone_to_a_terminal():
    boot = (ROOT / "desktop" / "src-tauri" / "src" / "boot.rs").read_text(encoding="utf-8")
    assert not re.search(r"\b(sudo|winget|brew|apt|dnf|pacman)\b", boot)
