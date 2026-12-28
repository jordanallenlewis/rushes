"""What a new user reads when the computer is in the way: one sentence, one next step, and a command that fits."""

from __future__ import annotations

import errno
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import __version__, firstaid, hardware, newest, pipeline, util
from rushes.artifacts import write_artifact
from rushes.cli import main
from rushes.contract import RushesError, envelope

from .conftest import has_ffmpeg

FULL = OSError(errno.ENOSPC, "No space left on device", "/x/master.mp4")


# ---------------------------------------------------------------------------------------------- errors from outside
@pytest.mark.parametrize(
    ("error", "says", "step"),
    [
        (FULL, "disk is full: there is no room left to write /x/master.mp4", "free some space"),
        (subprocess.CalledProcessError(1, "ffmpeg", stderr=b"av_interleaved_write_frame(): No space left on device"), "disk is full", "free some"),
        (RuntimeError("its clip could not be written: There is not enough space on the disk."), "disk is full", "free some"),
        (PermissionError(errno.EACCES, "Permission denied", "/x"), "no permission to use /x", "a folder of your own"),
        (OSError(errno.EROFS, "Read-only file system", "/x"), "no permission to use /x", "a folder of your own"),
        (NotADirectoryError(errno.ENOTDIR, "Not a directory", "/x/file/models"), "/x/file/models cannot be made", "another folder"),
        (urllib.error.URLError(socket.gaierror(-2, "Name or service not known")), "could not be reached", "internet connection"),
        (urllib.error.HTTPError("https://example.org/a", 403, "no", None, None), "example.org refused the download (HTTP 403)", "firewall"),
        (urllib.error.HTTPError("https://example.org/a", 429, "no", None, None), "HTTP 429", "wait five minutes"),
        (urllib.error.URLError(ssl.SSLCertVerificationError("self-signed")), "does not trust the certificate", "SSL_CERT_FILE"),
    ],
)  # fmt: skip
def test_an_error_from_outside_is_one_sentence_and_a_step(error, says, step):
    plain = firstaid.explain(error)
    assert plain is not None and says in plain.message and step in plain.fix
    assert "\n" not in plain.message and "Errno" not in plain.message and "report" not in plain.fix


def _cert(code, said):
    e = ssl.SSLCertVerificationError(1, f"[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: {said} (_ssl.c:1000)")
    e.verify_code, e.verify_message = code, said
    return urllib.error.URLError(e)


NET = "https://models.example.org/w.bin"


@pytest.mark.parametrize(
    ("error", "says", "step"),
    [
        (urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")), "models.example.org could not be reached: Connection refused.", "internet connection"),
        (urllib.error.URLError(socket.gaierror(-2, "Name or service not known")), "models.example.org could not be reached: Name or service not known.", "internet connection"),
        (urllib.error.URLError(TimeoutError("timed out")), "models.example.org could not be reached: timed out.", "internet connection"),
        (urllib.error.URLError(OSError("Tunnel connection failed: 403 Forbidden")), "could not be reached: Tunnel connection failed: 403 Forbidden.", "internet"),
        (ConnectionResetError(104, "Connection reset by peer"), "The connection to models.example.org broke: Connection reset by peer.", "internet"),
        (http.client.IncompleteRead(b"x", 9), "The connection to models.example.org broke: IncompleteRead(1 bytes read, 9 more expected).", "internet"),
        (TimeoutError("The read operation timed out"), "The connection to models.example.org broke: The read operation timed out.", "internet"),
        (_cert(10, "certificate has expired"), "The certificate of models.example.org has expired.", "date and the time"),
        (_cert(9, "certificate is not yet valid"), "The certificate of models.example.org is not valid yet.", "date and the time"),
        (_cert(62, "Hostname mismatch"), "The certificate that came is not the one of models.example.org.", "another network"),
        (_cert(20, "unable to get local issuer certificate"), "does not trust the certificate of models.example.org (unable to get local", "SSL_CERT_FILE"),
    ],
)  # fmt: skip
def test_a_failed_download_names_the_host_and_the_cause(error, says, step, monkeypatch):
    monkeypatch.setattr(urllib.request, "getproxies", dict)
    plain = firstaid.explain(error, NET)
    assert plain is not None and says in plain.message and step in plain.fix
    assert "[" not in plain.message and "_ssl" not in plain.message and "proxy" not in plain.fix


def test_a_failed_download_names_the_proxy_without_its_password(monkeypatch):
    refused = urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
    for by in ("http://jane:secret@example.org:3128", "example.org:3128"):
        monkeypatch.setattr(urllib.request, "getproxies", lambda by=by: {"https": by})
        monkeypatch.setattr(urllib.request, "proxy_bypass", lambda host: False)
        plain = firstaid.explain(refused, NET)
        assert plain.message.endswith("could not be reached through the proxy example.org:3128: Connection refused.")
        assert "HTTPS_PROXY" in plain.fix and "secret" not in str(plain.as_dict())


def test_a_folder_of_someone_else_in_the_container(monkeypatch):
    monkeypatch.setattr(firstaid, "method", lambda: "docker")
    plain = firstaid.explain(PermissionError(errno.EACCES, "Permission denied", "/work/my-take/_rushes"))
    assert "/work/my-take/_rushes" in plain.message and plain.fix.startswith('add --user "$(id -u):$(id -g)"')


@pytest.mark.parametrize("error", [ValueError("x"), FileNotFoundError(2, "No such file", "/x/plan.json"), KeyError("ffmpeg")])
def test_a_fault_of_rushes_is_not_explained_away(error):
    assert firstaid.explain(error) is None


@pytest.mark.parametrize("named", ["ffmpeg", None])
def test_a_missing_ffmpeg_is_named_also_where_the_system_does_not(named, monkeypatch):
    monkeypatch.setattr(firstaid.shutil, "which", lambda name: None)
    e = FileNotFoundError(2, "not found", named) if named else FileNotFoundError(2, "The system cannot find the file specified")
    if named is None:
        e.winerror = 2  # what Windows sets, without a name
    plain = firstaid.explain(e)
    assert plain is not None and plain.kind == "missing_tool" and "ffmpeg not found" in plain.message


@pytest.mark.parametrize(
    ("system", "has", "step"),
    [("win32", "", "winget install"), ("darwin", "", "brew install ffmpeg-full"), ("linux", "apt", "sudo apt install ffmpeg"),
     ("linux", "dnf", "RPM Fusion"), ("linux", "", "package manager")],
)  # fmt: skip
def test_the_ffmpeg_step_is_the_one_of_this_system(system, has, step, monkeypatch):
    monkeypatch.setattr(firstaid.sys, "platform", system)
    monkeypatch.setattr(firstaid.shutil, "which", lambda name: "/bin/x" if name == has else None)
    assert step in firstaid.ffmpeg_step()


def test_without_ffmpeg_a_run_says_so_and_leaves_nothing_behind(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PATH", str(tmp_path))
    take = tmp_path / "take"
    take.mkdir()
    (take / "a.mp4").write_bytes(b"x")
    assert main(["run", str(take)]) == 127
    err = capsys.readouterr().err
    assert "ffmpeg not found" in err and "\nfix: " in err and "Traceback" not in err and "report" not in err
    assert not (take / "_rushes").exists()


@pytest.mark.parametrize(
    ("steps", "needs"),
    [(["--only", "plan"], False), (["--from", "package", "--to", "package"], False), (["--only", "scan"], False), ([], True)],
)  # fmt: skip
def test_a_step_that_works_on_text_needs_no_ffmpeg(steps, needs, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    monkeypatch.setattr(pipeline, "run", lambda *a, **k: True)
    assert (main(["run", str(tmp_path), *steps]) == 127) == needs == ("ffmpeg not found" in capsys.readouterr().err)


def test_a_full_disk_in_a_step_is_said_in_the_result(ctx_factory, monkeypatch):
    for n, error in enumerate((FULL, pipeline.StageFailed("ffmpeg: No space left on device", fix="report a bug"))):
        ctx = ctx_factory()

        def fail(ctx, error=error):
            raise error

        monkeypatch.setattr(pipeline, "load_stages", lambda f=fail: {"cut": pipeline.Stage("cut", f, [], [], [], "cut")})
        assert not pipeline.run(ctx, only=["cut"], force=True), n
        state = pipeline.load_state(ctx)["stages"]["cut"]
        assert "disk is full" in state["error"] and "Traceback" not in state["error"] and "free some space" in state["fix"]
        assert not state.get("reportable")


def test_a_schedule_that_cannot_be_written_is_said_once(ctx_factory, monkeypatch, capsys):
    from rushes import cache, util

    def full(*a, **k):
        raise FULL

    monkeypatch.setattr(util, "QUIET", False)
    monkeypatch.setattr(cache, "atomic_write", full)
    schedule = pipeline.Schedule(ctx_factory(), ["cut"], {}, "serial")
    for state in ("running", "done"):
        schedule.update("cut", state, None, [])
    err = capsys.readouterr().err
    assert err.count("cannot write work/schedule.json") == 1 and "The disk is full" in err and "Errno" not in err


# ------------------------------------------------------------------------------------------- the terminal shows the step
def test_every_failed_command_prints_its_next_step(tmp_path, capsys):
    assert main(["run", str(tmp_path / "nothing")]) == 2
    assert "\nfix: pass the folder that holds the take's video file\n" in capsys.readouterr().err


def test_a_fault_of_rushes_says_where_to_report_it(monkeypatch, capsys):
    monkeypatch.setattr("rushes.cli.cmd_stages", lambda args: 1 / 0)
    assert main(["stages"]) == 1
    err = capsys.readouterr().err
    assert "Traceback" in err and "Something went wrong inside Rushes: ZeroDivisionError" in err
    assert err.rstrip().endswith("fix: report it with the lines above: https://github.com/jordanallenlewis/rushes/issues")


# --------------------------------------------------------------------------------- commands for this very installation
ASR = 'faster-whisper is not installed: pip install "rushes[asr]"'
BOTH = "pip install 'rushes[cards]' && playwright install chromium"
GIT = {"url": "https://example.org/r", "vcs_info": {"vcs": "git", "requested_revision": "main", "commit_id": "a" * 40}}


@pytest.fixture
def installed(monkeypatch, tmp_path):
    def make(how, *, extras=None, more=""):
        monkeypatch.setattr(firstaid, "method", lambda: how)
        monkeypatch.setattr(firstaid.sys, "prefix", str(tmp_path))
        monkeypatch.setattr(firstaid.sys, "executable", "/env/bin/python")
        monkeypatch.setattr(firstaid.shutil, "which", lambda name: None)
        monkeypatch.setattr(firstaid.importlib.metadata, "requires", lambda name: [])
        monkeypatch.setattr(newest, "_direct", dict)
        if extras is not None:
            (tmp_path / "uv-receipt.toml").write_text(
                f"[tool]\nrequirements = [{{ name = 'rushes', extras = {extras}{more} }}]\n"
            )

    return make


@pytest.mark.parametrize(
    ("how", "asr"),
    [
        ("pipx", 'pipx runpip rushes install "rushes[asr]"'),
        ("uvx", f'uvx --from "rushes[asr]=={__version__}" rushes'),
        ("pip", '/env/bin/python -m pip install "rushes[asr]"'),
        ("source", 'pip install "rushes[asr]"'),
        ("menu", 'pip install "rushes[asr]"'),
    ],
)
def test_a_missing_part_is_added_the_way_rushes_was_installed(how, asr, installed, monkeypatch):
    installed(how)
    monkeypatch.setattr(firstaid.importlib.util, "find_spec", lambda name: object())
    assert firstaid.fit(ASR) == f"faster-whisper is not installed: {asr}"


def test_uv_keeps_the_parts_that_are_there(installed):
    installed("uv", extras=["serve", "align"])
    assert firstaid.fit(ASR).endswith('uv tool install "rushes[align,asr,serve]"')


def test_uv_with_a_version_or_an_own_build(installed):
    installed("uv", extras=[], more=", specifier = '==0.4.0b2'")
    assert firstaid.fit(ASR).endswith('uv tool install "rushes[asr]==0.4.0b2"')
    installed("uv", extras=[], more=", git = 'https://example.org/x'")  # the release must not take the place of a build
    assert "uv tool install" not in firstaid.fit(ASR) and "/env/bin/python" in firstaid.fit(ASR)


def test_the_container_says_that_the_part_is_not_in_it(installed):
    installed("docker")
    assert "pip install" not in firstaid.fit(ASR) and "not in the container" in firstaid.fit(ASR)


def test_a_tool_of_the_environment_is_started_from_it(installed, monkeypatch):
    installed("pipx")
    monkeypatch.setattr(firstaid.sys, "platform", "linux")  # PowerShell's && has a test of its own
    assert firstaid.fit(BOTH) == "pipx runpip rushes install 'rushes[cards]' && /env/bin/python -m playwright install chromium"


@pytest.mark.parametrize(("how", "want"), [("pipx", "pipx upgrade rushes"), ("uv", "uv tool upgrade rushes")])
def test_an_update_is_the_one_of_the_installer(how, want, installed):
    installed(how)
    assert (
        firstaid.fit("Run python -m pip install -U 'rushes[serve,lan]' and restart Rushes.") == f"Run {want} and restart Rushes."
    )


def test_pip_in_its_active_environment_stays_short(monkeypatch):
    monkeypatch.setattr(firstaid, "method", lambda: "pip")
    monkeypatch.setattr(firstaid.shutil, "which", lambda name: os.path.join(os.path.dirname(sys.executable), name))
    assert firstaid.fit(ASR) == ASR


def test_uvx_is_known_by_its_folder(monkeypatch):
    monkeypatch.setattr(newest, "method", lambda: "pip")
    monkeypatch.setattr(firstaid.sys, "prefix", "/u/.cache/uv/archive-v0/abc")
    assert firstaid.method() == "uvx"
    monkeypatch.setattr(firstaid.sys, "prefix", "/u/env")
    assert firstaid.method() == "pip"


def test_the_answer_for_programs_carries_the_same_command(installed):
    installed("pipx")
    env = envelope("run", False, {}, RushesError("missing_tool", ASR, fix='pip install "rushes[asr]"'), warnings=[ASR])
    assert env["error"]["fix"] == 'pipx runpip rushes install "rushes[asr]"'
    assert (
        env["error"]["message"]
        == env["warnings"][0]
        == 'faster-whisper is not installed: pipx runpip rushes install "rushes[asr]"'
    )


# ------------------------------------------------------------------------------------------------------------- doctor
def _caps(**ffmpeg):
    tools = {"ffmpeg": "/x/ffmpeg", "ffprobe": "/x/ffprobe"} if ffmpeg.get("present", True) else {"ffmpeg": None, "ffprobe": None}
    ff = {"present": True, "version": "ffmpeg version 7.1 Copyright", "hwaccels": [], "encoders": [], "working_encoders": {},
          "filters": {"ass": True}} | ffmpeg  # fmt: skip
    return {
        "os": "Linux", "machine": "x86_64", "cpu_count": 4, "gpus": {}, "vulkan": False, "vaapi_device": None, "ffmpeg": ff,
        "tools": tools, "node": "", "python": {}, "onnxruntime_providers": [], "gpu_devices": [], "device_hints": [],
    }  # fmt: skip


@pytest.mark.parametrize(
    ("ffmpeg", "says"),
    [
        ({"version": "ffmpeg version 5.1.8-0+deb12u1 Copyright"}, "ffmpeg 5.1.8-0+deb12u1 is too old: install ffmpeg 6 or newer"),
        ({"filters": {"ass": False}}, "cannot draw captions"),
        ({"encoders": ["h264_vaapi"], "working_encoders": {"h264_vaapi": False}}, "cannot write H.264"),
        ({"encoders": ["h264_nvenc"], "working_encoders": {"h264_nvenc": True}}, ""),
        ({"encoders": ["libx264"], "working_encoders": {"libx264": True}}, ""),
        ({"version": "ffmpeg version 6.0 Copyright"}, ""),
        ({"version": "ffmpeg version N-113456-gabcdef Copyright"}, ""),
    ],
)
def test_doctor_warns_about_an_ffmpeg_that_cannot_do_it(ffmpeg, says, monkeypatch, capsys):
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: _caps(**ffmpeg))
    assert main(["doctor", "--json"]) == 0
    warned = [w for w in json.loads(capsys.readouterr().out)["warnings"] if w.startswith(("ffmpeg ", "this ffmpeg"))]
    assert len(warned) == bool(says) and all(says in w for w in warned)
    assert main(["doctor"]) == 0
    last = capsys.readouterr().out.rstrip().splitlines()[-1]
    assert last.startswith("Almost ready: ") and says in last if says else last.startswith("Ready")


def test_doctor_ends_with_the_next_step_when_ffmpeg_is_missing(monkeypatch, capsys):
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: _caps(present=False))
    assert main(["doctor"]) == 127
    *_, verdict, step = capsys.readouterr().out.rstrip().splitlines()
    assert verdict.startswith("Not ready: ffmpeg not found") and step == f"fix: {firstaid.ffmpeg_step()}"


def test_the_page_without_the_studio_says_how_to_get_it(monkeypatch):
    pytest.importorskip("starlette")
    from rushes.serve import app

    monkeypatch.setattr(firstaid, "method", lambda: "pipx")
    monkeypatch.setattr(newest, "_direct", lambda: GIT)
    page = app._placeholder()
    assert "pipx runpip rushes install --force-reinstall" in page and "Node.js 22" in page and "can be older" in page
    assert "Start <code>rushes serve --open</code> again" in page
    assert "%" not in page.split("</style>")[1]
    monkeypatch.setattr(newest, "_direct", lambda: {"url": "file:///x/<b>&amp"})
    assert "file:///x/&lt;b&gt;&amp;amp&quot;</pre>" in app._placeholder(), "a folder's name is text, not a part of the page"
    monkeypatch.setattr(newest, "_direct", lambda: GIT)
    monkeypatch.setattr(firstaid, "method", lambda: "uvx")  # there is no `rushes` to start, and the kept copy stays as it is
    page = app._placeholder()
    assert "rushes serve --open</pre>" in page and "Start <code>" not in page and "every time" in page
    assert "%" not in page.split("</style>")[1]
    monkeypatch.setattr(firstaid, "method", lambda: "source")
    assert "npm --prefix ui run build" in app._placeholder() and "can be older" not in app._placeholder()


# --------------------------------------------------------------------------------------- what the first review broke
@pytest.mark.parametrize("how", ["pipx", "uv", "uvx", "pip", "docker"])
@pytest.mark.parametrize("text", [ASR, BOTH, "pip install 'rushes[asr]' and python -m pip install torch"])
@pytest.mark.parametrize("pip", [True, False])
def test_a_text_that_passes_twice_stays_the_same(how, text, pip, installed, monkeypatch):
    installed(how)
    monkeypatch.setattr(firstaid.importlib.util, "find_spec", lambda name: object() if pip else None)
    for exe in ("/env/bin/python", "/env/bin/python3.13", "C:\\Users\\Jane Doe\\env\\Scripts\\python.exe"):
        monkeypatch.setattr(firstaid.sys, "executable", exe)
        assert firstaid.fit(firstaid.fit(text)) == firstaid.fit(text)


def test_a_path_with_a_space_starts_in_powershell(installed, monkeypatch):
    installed("pip")
    monkeypatch.setattr(firstaid.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(firstaid.sys, "platform", "win32")
    monkeypatch.setattr(firstaid.sys, "executable", "C:\\Users\\Jane Doe\\env\\Scripts\\python.exe")
    said = firstaid.fit(BOTH)
    assert said.startswith('& "C:\\Users\\Jane Doe\\env\\Scripts\\python.exe" -m pip install') and "&&" not in said


def test_the_container_says_whole_sentences(installed):
    installed("docker")
    said = firstaid.fit("Run python -m pip install 'rushes[asr]' in the Rushes environment and restart Rushes.")
    assert said.startswith("this part is not in the container") and "Run" not in said and "environment" not in said
    assert firstaid.fit("pip install torch") == "pip install torch"


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError(2, "No such file", "/x/take/ffmpeg.json"),
        ValueError("the log says No space left on device"),
        OSError(errno.ENOSPC, "inotify watch limit reached"),
    ],
)
def test_words_alone_are_no_proof(error, monkeypatch):
    monkeypatch.setattr(firstaid.shutil, "which", lambda name: None)
    assert firstaid.explain(error) is None


def test_a_window_of_the_render_that_finds_no_room_is_a_full_disk():
    from rushes.render.compose import WindowFailed

    assert firstaid.disk_full(WindowFailed("window 1-9 failed:\nav_write_trailer: No space left on device", 228))


@pytest.mark.parametrize("code", [228, pytest.param(4294967268, id="windows")])
def test_an_ffmpeg_whose_last_words_found_no_room_either(code):
    """Its messages go to a file on the same disk, so only its exit code tells."""
    assert firstaid.disk_full(RuntimeError(util.last_words(code, b"").decode()))
    assert firstaid.disk_full(RuntimeError(util.last_words(code, b"[out#0 @ 0x1] Error wri").decode())), "cut off in a line"
    assert util.last_words(code, b"x: No space left on device") == b"x: No space left on device"
    assert util.last_words(1, b"") == b"" and util.last_words(-9, b"killed") == b"killed"


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for ffmpeg")
def test_both_ways_to_start_ffmpeg_pass_a_full_disk_on(tmp_path):
    from rushes import ffpipe, ffprogress

    fake = tmp_path / "ffmpeg"
    fake.write_text("#!/bin/sh\nexit 228\n", encoding="utf-8")
    fake.chmod(0o755)
    r = ffprogress.run([str(fake)], text=True, scratch=tmp_path, stall_s=30)
    assert r.returncode == 228 and "No space left on device" in r.stderr
    code, said = ffpipe.Pipe([str(fake)]).finish()
    assert code == 228 and "No space left on device" in said


def test_the_full_disk_of_another_computer_is_not_this_one():
    from rushes.engines.ports import EngineError

    assert not firstaid.disk_full(EngineError("unavailable", "worker gpu1: No space left on device"))


def _caught(first, second, *, cause=False, hide=False):
    """``second``, raised while ``first`` was handled."""
    try:
        try:
            raise first
        except Exception as e:
            if cause:
                raise second from e
            if hide:
                raise second from None
            raise second  # noqa: B904 - what a call inside the handler does
    except Exception as e:  # noqa: BLE001
        return e


ELSEWHERE = "remote worker: asr/faster-whisper on cuda: OSError: [Errno 28] No space left on device"


@pytest.mark.parametrize("link", [{"cause": True}, {}, {"hide": True}])
def test_a_step_that_passes_an_engines_words_on_says_nothing_of_this_disk(link):
    from rushes.engines.ports import EngineError

    engine = EngineError("failed", ELSEWHERE.removeprefix("remote worker: "))
    assert not firstaid.disk_full(_caught(engine, pipeline.StageFailed(f"transcribe: {engine.message}"), **link))


@pytest.mark.parametrize("said", [ELSEWHERE, "remote worker: ffmpeg failed:\nError muxing: No space left on device"])
def test_the_words_of_another_computer_stay_its_own_without_the_engines_error(said):
    """A step that keeps only the text, or gets it from a process of its own."""
    assert not firstaid.disk_full(pipeline.StageFailed(f"skin: EngineError: {said}"))
    assert firstaid.disk_full(pipeline.StageFailed(f"render: x.mp4: No space left on device\n{said}")), "before it: here"


def test_a_download_that_found_no_room_is_a_full_disk_and_a_hidden_network_error_is_none():
    assert firstaid.disk_full(urllib.error.URLError(FULL))
    lost = ConnectionResetError(104, "Connection reset by peer")
    assert firstaid.network_error(_caught(lost, OSError("x")), NET) is not None
    assert firstaid.network_error(_caught(lost, OSError("x"), hide=True), NET) is None


def test_an_engine_that_finds_no_room_here_is_still_a_full_disk():
    from rushes.engines.ports import EngineError

    engine = _caught(FULL, EngineError("unavailable", f"matte/x on cuda: OSError: {FULL}"), cause=True)
    assert firstaid.disk_full(engine)
    assert firstaid.disk_full(_caught(engine, pipeline.StageFailed(f"matte: {engine}"), cause=True))


def test_a_full_disk_here_is_named_also_after_the_paired_computer_was_lost(ctx_factory, monkeypatch):
    """The engine here starts while the other one's error is handled: that error is behind everything that follows."""
    from rushes.engines.ports import BoundEngine, EngineError

    def lost(self, req, ctx):
        raise EngineError("unavailable", "remote worker closed the connection before the result")

    class Here:
        def run(self, req, ctx):
            raise error

    monkeypatch.setattr(BoundEngine, "attempt", lost)
    monkeypatch.setattr(BoundEngine, "to_local", lambda self, e, ctx: Here())
    engine = SimpleNamespace(manifest=SimpleNamespace(unit="whole", id="x"))
    away = BoundEngine(engine, ("remote:cuda",), local=Here())
    monkeypatch.setattr(
        pipeline, "load_stages", lambda: {"cut": pipeline.Stage("cut", lambda c: away.run(None, c), [], [], [], "cut")}
    )
    for error in (
        subprocess.CalledProcessError(1, "ffmpeg", stderr="Error muxing a packet: No space left on device\n"),
        pipeline.StageFailed("layout: x.mp4 failed:\nError muxing a packet: No space left on device"),
    ):
        ctx = ctx_factory()
        assert not pipeline.run(ctx, only=["cut"], force=True)
        state = pipeline.load_state(ctx)["stages"]["cut"]
        assert state["error"] == "The disk is full." and "free some space" in state["fix"], error


def test_the_words_of_a_program_started_here_count_below_an_engines_error():
    from rushes.engines.ports import EngineError

    ffmpeg = subprocess.CalledProcessError(1, "ffmpeg", stderr=b"x.mov: No space left on device")
    engine = _caught(ffmpeg, EngineError("unavailable", "matte/x on cuda: No space left on device"), cause=True)
    assert firstaid.disk_full(_caught(engine, pipeline.StageFailed(f"matte: {engine}"), cause=True))


@pytest.mark.parametrize(
    "said",
    [
        "package: the title 'No space left on device' is too long",
        "package: ['title: \"No space left on device\" has 23 characters']",
        "scan: sentence 4 says No space left on device and is not cut",
        "No space left on device is no name for a chapter",
        "ffmpeg failed:\n    title           : No space left on device\nInvalid data found when processing input",
    ],
)
def test_a_step_that_only_quotes_the_words_is_no_full_disk(said):
    assert not firstaid.disk_full(pipeline.StageFailed(said))
    assert not firstaid.disk_full(RuntimeError(said))


@pytest.mark.parametrize(
    "said",
    [
        "av_interleaved_write_frame(): No space left on device",
        "[out#0/mp4 @ 0x55d0] Error writing trailer: No space left on device\nConversion failed!",
        "Error opening output /x/a.mp4: No space left on device.",
        "[vost#0:0/libx264 @ 0x1] Task finished with error code: -28 (No space left on device)",
        "render: window 1-9 failed:\nNo space left on device",
        "spokentype: a.mov could not be written: ... trailer: Disk quota exceeded\r\n",
        "could not write: [Errno 28] No space left on device: '/x/a.wav'",
        "could not write: [WinError 112] There is not enough space on the disk: 'C:\\x'",
        "Error: ENOSPC: no space left on device, write",
        "error: failed to write /x: No space left on device (os error 28)",
        "write failed: No space left on device (28)",
        "filesystem error: cannot copy: No space left on device [/x]",
    ],
)
def test_the_last_words_of_a_program_are_a_full_disk(said):
    assert firstaid.disk_full(pipeline.StageFailed(said))
    assert firstaid.disk_full(RuntimeError(said))
    assert firstaid.disk_full(subprocess.CalledProcessError(1, "ffmpeg", stderr=said.encode()))


@pytest.mark.parametrize("first", [FULL, pipeline.StageFailed("ffmpeg: No space left on device")])
def test_an_error_after_a_handled_full_disk_is_its_own(first):
    """What was caught, and gone on after, is not why the later one happened. Neither is what was hidden on purpose."""
    for later in (ValueError("the plan has no sentences"), pipeline.StageFailed("cut: nothing is left to play")):
        assert not firstaid.disk_full(_caught(first, later))
        assert not firstaid.disk_full(_caught(first, type(later)("other"), hide=True))
        assert firstaid.disk_full(_caught(first, type(later)("the real one"), cause=True))


@pytest.mark.parametrize("how", ["pipx", "uv", "uvx", "pip", "docker"])
def test_a_command_for_another_computer_stays(how, installed):
    installed(how)
    for text in ("(pip install -U rushes on the worker machine)", "run pip install 'rushes[asr]' on the worker machine"):
        assert firstaid.fit(text) == text


@pytest.mark.parametrize("how", ["pipx", "uv", "uvx", "pip", "docker"])
@pytest.mark.parametrize(
    "text",
    [
        "On mac-mini, run: python -m pip install 'rushes[gpu]'",
        "The step runs here. On Jane's PC (2), run: python -m pip install 'rushes[gpu]'",
        'asr: remote worker: faster-whisper is not installed: pip install "rushes[asr]"',
        "On the other computer: install the matte extra (pip install 'rushes[matte]')",
        "Then cd app && pip install -r requirements.txt && make",
        f"On mac-mini, run: {BOTH}",
        f"On gpu1, run: {BOTH}; On gpu2, run: {BOTH}",
        f"On the other computer: {BOTH}. On gpu2, run: {BOTH}",
        "So you type pip install numpy, and then playwright install, and it works.",
        'He says "pip install rushes" and then pip install -U rushes, and python -m pip install torch.',
    ],
)
@pytest.mark.parametrize("system", ["linux", "win32"])
def test_words_of_people_and_steps_for_another_computer_stay(how, text, system, installed, monkeypatch):
    installed(how)
    monkeypatch.setattr(firstaid.sys, "platform", system)
    assert firstaid.fit(text) == text


def test_only_the_step_after_the_other_computers_line_is_changed(installed):
    """Also in one text of several lines."""
    installed("pipx")
    text = f"On mac-mini, run: {BOTH}\n{ASR}"
    assert (
        firstaid.fit(text)
        == f'On mac-mini, run: {BOTH}\nfaster-whisper is not installed: pipx runpip rushes install "rushes[asr]"'
    )


def test_a_command_before_the_other_computers_one_and_one_on_the_next_line_are_changed(installed):
    installed("pipx")
    mine = 'pipx runpip rushes install "rushes[asr]"'
    assert firstaid.fit(f"{ASR}. On mac-mini, run: {ASR}\n{ASR}\r\n") == (
        f"faster-whisper is not installed: {mine}. On mac-mini, run: {ASR}\nfaster-whisper is not installed: {mine}\r\n"
    )
    assert (
        firstaid.fit('On the other computer: start it.\npip install "rushes[asr]"') == f"On the other computer: start it.\n{mine}"
    )
    text = 'pip install "rushes[asr]" or, On mac-mini, run: it on the worker'
    assert firstaid.fit(text) == text, "the whole line says where"


def test_a_line_that_joins_the_steps_of_every_check_is_changed(installed):
    from rushes import gatehelp

    installed("pipx")
    _, fix = gatehelp.failure("qa", list(gatehelp.GATE_HELP))
    asked = fix.count('pip install "rushes[')
    assert len(fix) > 10_000 and asked
    assert firstaid.fit(fix).count('pipx runpip rushes install "rushes[') == asked


P = 'pip install "rushes[asr]" '
HOSTILE = {
    "one line": P * 20_000,
    "many lines": (P + "\n") * 20_000,
    "other computers": ("On x " * 4 + P) * 10_000,
    "the word of another one": "remote worker : " * 20_000 + P * 5_000,
    "short lines of it": ("On x " * 400 + P * 60 + "\n") * 150,
    "lines just short enough": (P * 1100 + " on the worker\n") * 25,
    "long lines of other computers": ("On x " * 5500 + P * 60 + "\n") * 25,
    "other parts": "".join(f'pip install "rushes[a{n}]"\n' for n in range(20_000)),
    "never closed": 'pip install "rushes[' * 20_000 + P,
    "on the worker": "pip install " * 40_000 + " on the worker",
    "the browser too": (P + "&& playwright install \n") * 10_000,
    "full disks": "[Errno 28] No space left on device: 'a" * 10_000 + P,
}


@pytest.mark.parametrize("how", ["pipx", "uv", "uvx", "pip", "docker"])
@pytest.mark.parametrize("text", HOSTILE.values(), ids=HOSTILE)
def test_a_hostile_text_does_not_hold_the_studio_up(how, text, installed, tmp_path):
    """It may be the message of a paired computer. 69 KB took 27 s; these are 0.3 to 0.8 MB, and the limit leaves room for a busy computer."""
    installed(how, extras=["serve"])
    child = threading.Thread(target=lambda: (firstaid.in_log(text), firstaid.disk_full(RuntimeError(text))), daemon=True)
    child.start()
    child.join(5)
    assert not child.is_alive()


@pytest.mark.parametrize("how", ["pipx", "pip"])
def test_the_few_other_packages_that_rushes_names_go_to_its_own_environment(how, installed, monkeypatch):
    from rushes.engines.asr import CT2_CUDA_FIX
    from rushes.generate.earshot_sfx import INSTALL
    from rushes.hardware import opencv_conflict

    installed(how)
    monkeypatch.setattr(firstaid.importlib.util, "find_spec", lambda name: object())
    head = {"pipx": "pipx runpip rushes install ", "pip": "/env/bin/python -m pip install "}[how]
    for text in (CT2_CUDA_FIX, INSTALL, opencv_conflict(["opencv-python", "opencv-contrib-python"])):
        assert "pip install " in text and firstaid.fit(text) == text.replace("pip install ", head, 1), text


def test_the_browser_for_the_cards_belongs_to_the_same_way(installed):
    installed("docker")
    assert "playwright" not in firstaid.fit(BOTH) and "not in the container" in firstaid.fit(BOTH)
    installed("uvx")
    copy = f'uvx --from "rushes[cards]=={__version__}"'  # `rushes` alone ends with an error, and && would stop there
    assert firstaid.fit(BOTH) in [f"{copy} rushes --version{then}{copy} playwright install chromium" for then in (" && ", "; ")]


def test_uv_keeps_the_packages_beside_rushes(installed, tmp_path):
    installed("uv")
    row = "[tool]\nrequirements = [{ name = 'cowsay', specifier = '==6.1' }, { name = 'rushes', extras = ['serve'] }, %s]\n"
    (tmp_path / "uv-receipt.toml").write_text(row % "{ name = 'httpx', extras = ['http2'] }")
    assert firstaid.fit(ASR).endswith('uv tool install "rushes[asr,serve]" --with "cowsay==6.1" --with "httpx[http2]"')
    (tmp_path / "uv-receipt.toml").write_text(row % "{ name = 'mine', directory = '/x' }")  # more than a name can say
    assert "uv tool install" not in firstaid.fit(ASR) and "/env/bin/python" in firstaid.fit(ASR)


def test_a_pipe_that_breaks_inside_is_still_an_error(monkeypatch, capsys):
    def broken(args):
        raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr("rushes.cli.cmd_stages", broken)
    assert main(["stages", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "internal"


NO_CAPTIONS = {
    "captions.burn=false": {"captions.burn": False},
    "captions.mode=off": {"captions.mode": "off"},
    'stages.skip=["captions"]': {"stages.skip": ["captions"]},
    'stages.skip=["render"]': {"stages.skip": ["render"]},
}


@pytest.fixture
def no_libass(monkeypatch):
    monkeypatch.setattr("rushes.util.QUIET", False)
    monkeypatch.setattr(firstaid, "need_ffmpeg", lambda: None)
    monkeypatch.setattr(firstaid, "ffmpeg_can", lambda name: name != "ass")
    ran = []
    monkeypatch.setattr(pipeline, "run", lambda ctx, *a, **k: ran.append(ctx) or True)
    return ran


def _spoken(take, words=("hello",)):
    said = [{"w": w, "t0": float(n), "t1": n + 0.5} for n, w in enumerate(words)]
    (take / "transcript.json").write_text(json.dumps({"words": said}), encoding="utf-8")
    return take


@pytest.mark.parametrize(
    ("how", "where"),
    [*((how, "--set") for how in NO_CAPTIONS), *((how, "edits.json") for how in NO_CAPTIONS if "skip" not in how)],
)
def test_a_run_that_burns_no_captions_needs_no_caption_filter(how, where, tmp_path, no_libass, capsys):
    take = _spoken(tmp_path)
    if where == "edits.json":  # a choice kept with the take
        (take / "edits.json").write_text(json.dumps({"profile": NO_CAPTIONS[how]}), encoding="utf-8")
    main(["run", str(take), *(["--set", how] if where == "--set" else [])])
    assert len(no_libass) == 1 and "cannot draw captions" not in capsys.readouterr().err


@pytest.mark.parametrize("words", [None, ()])
def test_nobody_is_refused_captions_for_a_recording_that_may_be_silent(words, tmp_path, no_libass, capsys):
    if words is not None:
        _spoken(tmp_path, words)
    main(["run", str(tmp_path)])
    assert len(no_libass) == 1
    ctx = no_libass[0]
    pipeline._caption_filter(ctx, {}, ["cut", "render"], {}, True)
    err = capsys.readouterr().err
    assert "WARNING: This ffmpeg cannot draw captions" in err and "captions.mode=off" in err
    write_artifact(ctx.w("words.json"), "words", [])
    pipeline._stop_without_caption_filter(ctx, "cut")  # nothing is said: the edit goes on
    write_artifact(ctx.w("words.json"), "words", [{"w": "hello", "t0": 0.0, "t1": 1.0, "i": 0}])
    pipeline._stop_without_caption_filter(ctx, "transcribe")
    with pytest.raises(RushesError, match="cannot draw captions"):
        pipeline._stop_without_caption_filter(ctx, "cut")


@pytest.mark.parametrize(
    ("burn", "events", "can", "burned"),
    [(True, 1, True, True), (False, 1, True, True), (False, 1, False, False), (True, 0, False, False), (True, 1, False, True)],
)
def test_a_short_asks_for_the_caption_filter_only_when_it_draws_one(burn, events, can, burned, ctx_factory, monkeypatch):
    """`captions.mode = "off"` is what the printed step says: the Short must then be made too."""
    import pysubs2

    from rushes.stages import shorts

    monkeypatch.setattr(shorts, "ffmpeg_can", lambda name: can)
    ctx = ctx_factory(**{"captions.burn": burn})
    subs = pysubs2.SSAFile()
    subs.events = [pysubs2.SSAEvent(0, 1000, "hello")] * events
    ass = ctx.w("short1.ass")
    assert shorts._burned(ctx, subs, ass) == (ass if burned else None) and ass.is_file()


@pytest.mark.parametrize("said", [True, False])
def test_a_run_stops_at_the_first_words_it_cannot_draw(said, ctx_factory, monkeypatch):
    """The whole way through the pipeline: the transcript is made and kept, and `cut` does not start."""
    ran = []

    def transcribe(ctx):
        ran.append("transcribe")
        write_artifact(ctx.w("words.json"), "words", [{"w": "hello", "t0": 0.0, "t1": 1.0, "i": 0}] if said else [])

    def cut(ctx):
        ran.append("cut")
        ctx.w("cut.txt").write_text("x")

    stages = {
        "transcribe": pipeline.Stage("transcribe", transcribe, [], [], ["work/words.json"], "words"),
        "cut": pipeline.Stage("cut", cut, [], ["work/words.json"], ["work/cut.txt"], "cut"),
        "render": pipeline.Stage("render", lambda ctx: ran.append("render"), [], ["work/cut.txt"], [], "render"),
    }
    monkeypatch.setattr(pipeline, "load_stages", lambda: stages)
    ctx = ctx_factory()
    ctx._shared["no_caption_filter"] = True
    assert pipeline.run(ctx, only=list(stages)) is not said
    state = pipeline.load_state(ctx)["stages"]
    assert state["transcribe"]["status"] == "done" and ("cut" in ran) is not said
    if said:
        assert "cannot draw captions" in state["cut"]["error"]
        ran.clear()
        ctx._shared["no_caption_filter"] = True
        with pytest.raises(RushesError, match="cannot draw captions"):  # known from the start now
            pipeline.run(ctx, only=list(stages))
        assert ran == [] and pipeline.load_state(ctx)["stages"] == state, "no step began, and no record changed"
        end = json.loads(ctx.w("events.ndjson").read_text(encoding="utf-8").splitlines()[-1])
        assert end["type"] == "run_end" and "cannot draw captions" in json.dumps(end)


def test_a_project_that_is_there_is_judged_by_what_would_be_made(ctx_factory, tmp_path, monkeypatch):
    """The steps that stand decide, not files of an earlier transcript."""
    ctx = ctx_factory()
    stands: set[str] = set()
    monkeypatch.setattr(pipeline, "_standing", lambda c, s, n, d, of: {x for x in stands if of(x)})

    def judge(force=False):
        ctx._shared["no_caption_filter"] = True
        pipeline._caption_filter(ctx, {}, ["transcribe", "cut", "render"], {}, force)
        return ctx._shared["no_caption_filter"]

    write_artifact(ctx.w("words.json"), "words", [{"w": "hello", "t0": 0.0, "t1": 1.0, "i": 0}])
    _spoken(ctx.take, ())
    assert judge() is True  # the words are of an older transcript, and the new one has none: `cut` looks again
    stands.add("transcribe")
    with pytest.raises(RushesError, match="cannot draw captions"):
        judge()
    stands.add("render")
    assert judge() is False  # the video is finished
    _spoken(ctx.take)
    with pytest.raises(RushesError, match="cannot draw captions"):
        judge(force=True)


AGAIN = "--force-reinstall --no-deps --no-cache-dir"
UV = "uv pip install --python /env/bin/python"


@pytest.mark.parametrize(("url", "what"), [("git", f"git+https://example.org/r@{'a' * 40}"), ("folder", "file:///x/my%20rushes")])
@pytest.mark.parametrize(
    ("how", "pip", "head"),
    [
        ("pipx", True, "pipx runpip rushes install"),
        ("uv", False, UV),
        ("pip", True, "/env/bin/python -m pip install"),
        ("pip", False, UV),
    ],
)
def test_the_studio_step_changes_rushes_alone(how, pip, head, url, what, installed, monkeypatch):
    """The parts that were added stay (`uv tool upgrade` and `pipx reinstall` remove them), and no kept build comes back.
    The commit, not the branch: a newer one can need packages that ``--no-deps`` does not bring."""
    installed(how)
    monkeypatch.setattr(newest, "_direct", lambda: GIT if url == "git" else {"url": what, "dir_info": {}})
    monkeypatch.setattr(firstaid.importlib.util, "find_spec", lambda name: object() if pip else None)
    assert firstaid.studio_step() == f'{head} {AGAIN} "{what}"'


@pytest.mark.parametrize("direct", [{}, {"url": "file:///x/rushes-0-py3-none-any.whl", "archive_info": {}}])
@pytest.mark.parametrize(("how", "head"), [("pipx", "pipx runpip rushes install"), ("uv", UV), ("pip", UV)])
def test_the_studio_of_a_release_comes_from_the_release(how, head, direct, installed, monkeypatch):
    """A wheel without the pages has none the next time either."""
    installed(how)
    monkeypatch.setattr(newest, "_direct", lambda: direct)
    monkeypatch.setattr(firstaid.importlib.util, "find_spec", lambda name: None)
    assert firstaid.studio_step() == f'{head} {AGAIN} "rushes=={__version__}"'
    installed("uvx")
    monkeypatch.setattr(newest, "_direct", lambda: direct)
    assert firstaid.studio_step() == f'uvx --no-cache --from "rushes[serve]=={__version__}" rushes serve --open'


def test_uvx_without_a_kept_build_stays_so(installed, monkeypatch):
    """This copy may have the studio only because it was built past the kept one."""
    installed("uvx")
    monkeypatch.setattr(newest, "_direct", lambda: GIT)
    monkeypatch.setattr(firstaid.sys, "prefix", "/tmp/.tmpAb12Cd/archive-v0/xyz")
    assert 'uvx --no-cache --from "rushes[asr] @ git+' in firstaid.fit(ASR)
    assert firstaid.studio_step().count("--no-cache") == 1


def test_a_source_checkout_gets_its_studio_from_any_folder(installed, monkeypatch, tmp_path):
    """The page says to open a new terminal, which is not in the checkout."""
    installed("source")
    root = tmp_path / "Jane's code" / "rushes"
    monkeypatch.setattr(firstaid, "__file__", str(root / "src" / "rushes" / "firstaid.py"))
    step = firstaid.studio_step()
    assert step == f'cd "{root}"; npm --prefix ui ci; npm --prefix ui run build'
    if sys.platform != "win32":
        (root / "ui").mkdir(parents=True)
        (tmp_path / "npm").write_text('#!/bin/sh\ntest -d ui && echo "$@" >> asked\n', encoding="utf-8")
        (tmp_path / "npm").chmod(0o755)
        env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
        subprocess.run(["sh", "-c", step], cwd=tmp_path, env=env, check=True)
        assert (root / "asked").read_text(encoding="utf-8") == "--prefix ui ci\n--prefix ui run build\n"


ODD = [
    "O'Brien",
    "Jane Doe",
    "a$HOME",
    "a`b",
    'say "hi"',
    "one;two",
    "wow!",
    "back\\slash",
    "(x86)",
    "ünïcode",
    "it's $5",
    "a*b",
    "a#b",
]


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for python")
@pytest.mark.parametrize("name", ODD)
def test_a_command_works_from_every_folder(name, installed, monkeypatch, tmp_path):
    """The printed command, run by a real shell."""
    exe = tmp_path / name / "bin" / "python"
    exe.parent.mkdir(parents=True)
    exe.write_text('#!/bin/sh\necho "$@"\n', encoding="utf-8")
    exe.chmod(0o755)
    installed("pip")
    monkeypatch.setattr(firstaid.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(firstaid.sys, "executable", str(exe))
    command = firstaid.fit(BOTH)
    for shell in ["sh", *(["bash"] if shutil.which("bash") else [])]:
        said = subprocess.run([shell, "-c", command], capture_output=True, text=True, encoding="utf-8", cwd=tmp_path)
        assert said.stdout == "-m pip install rushes[cards]\n-m playwright install chromium\n", said.stderr
    assert firstaid.fit(command) == command


@pytest.mark.parametrize(
    ("folder", "written"),
    [
        ("C:\\env", "C:\\env\\python.exe"),
        ("C:\\Users\\JANEDO~1\\env", "C:\\Users\\JANEDO~1\\env\\python.exe"),
        ("C:\\Users\\O'Brien\\env", '& "C:\\Users\\O\'Brien\\env\\python.exe"'),
        ("C:\\a;b\\env", '& "C:\\a;b\\env\\python.exe"'),
        ("C:\\it's $5\\env", "& 'C:\\it''s $5\\env\\python.exe'"),  # "..." would put a variable in
    ],
)
def test_powershell_starts_a_python_in_every_folder(folder, written, installed, monkeypatch):
    installed("pip")
    monkeypatch.setattr(firstaid.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(firstaid.sys, "platform", "win32")
    monkeypatch.setattr(firstaid.sys, "executable", f"{folder}\\python.exe")
    assert firstaid.fit('pip install "rushes[asr]"') == f'{written} -m pip install "rushes[asr]"'
    monkeypatch.setattr(firstaid.importlib.util, "find_spec", lambda name: None)
    want = f'uv pip install --python {written.removeprefix("& ")} "rushes[asr]"'
    assert firstaid.fit('pip install "rushes[asr]"') == want


@pytest.mark.parametrize("how", ["pipx", "uv", "uvx", "pip"])
@pytest.mark.parametrize(
    ("direct", "clean"),
    [
        ({"url": "https://example.org/w/rushes-0-py3-none-any.whl?token=SECRET", "archive_info": {}}, ""),
        ({"url": "https://example.org/w/rushes-0.tar.gz?a=1&sig=SECRET#x=SECRET", "archive_info": {}}, "https://example.org/w/rushes-0.tar.gz"),
        (GIT | {"url": "https://example.org/r?private_token=SECRET"}, f"git+https://example.org/r@{'a' * 40}"),
        ({"url": "https://jane:SECRET@example.org/w/rushes-0.zip", "archive_info": {}}, "https://example.org/w/rushes-0.zip"),
        ({"url": "https://example.org/w/rushes-0.zip#token=SECRET", "archive_info": {}}, "https://example.org/w/rushes-0.zip"),
        ({"url": "ftp://jane:SECRET@example.org/w/rushes-0.zip", "archive_info": {}}, "ftp://example.org/w/rushes-0.zip"),
        ({"url": "HTTPS://SECRET@example.org/w/rushes-0.zip", "archive_info": {}}, "HTTPS://example.org/w/rushes-0.zip"),
        (GIT | {"url": "ssh://git:SECRET@example.org/r"}, f"git+ssh://git@example.org/r@{'a' * 40}"),
        (GIT | {"url": "ssh://git@example.org/r"}, f"git+ssh://git@example.org/r@{'a' * 40}"),
    ],
)  # fmt: skip
def test_no_command_shows_a_secret_of_the_address(how, direct, clean, installed, monkeypatch):
    """A signed address, or a token in it: the page and `doctor` are shown to others."""
    installed(how)
    monkeypatch.setattr(newest, "_direct", lambda: direct)
    step = firstaid.studio_step()
    assert "SECRET" not in step + firstaid.fit(ASR)
    assert (clean or f"rushes{'[serve]' if how == 'uvx' else ''}=={__version__}") in step


def test_pipx_with_a_suffix_is_named_by_its_folder(installed, monkeypatch):
    installed("pipx")
    monkeypatch.setattr(firstaid.sys, "prefix", "/u/pipx/venvs/rushes-git")
    assert firstaid.fit(ASR).endswith('pipx runpip rushes-git install "rushes[asr]"')
    assert "pipx upgrade rushes-git" in firstaid.fit("Run pip install -U 'rushes[serve]'")


def test_uvx_builds_the_studio_past_the_kept_build(installed, monkeypatch):
    """`--refresh-package` is not enough: uv never builds one commit twice."""
    installed("uvx")
    monkeypatch.setattr(newest, "_direct", lambda: GIT)
    want = f'uvx --no-cache --from "rushes[serve] @ git+https://example.org/r@{"a" * 40}" rushes serve --open'
    assert firstaid.studio_step() == want


@pytest.mark.parametrize(
    ("direct", "here"),
    [
        ({}, f"=={__version__}"),
        (GIT, f" @ git+https://example.org/r@{'a' * 40}"),
        ({"url": "file:///x/rushes-0-py3-none-any.whl", "archive_info": {}}, " @ file:///x/rushes-0-py3-none-any.whl"),
    ],
)
def test_uvx_keeps_the_version_and_the_parts(direct, here, installed, monkeypatch):
    installed("uvx")
    monkeypatch.setattr(newest, "_direct", lambda: direct)
    monkeypatch.setattr(firstaid, "_parts", lambda: ["serve"])
    assert firstaid.fit(ASR).endswith(f'uvx --from "rushes[asr,serve]{here}" rushes')
    assert firstaid.fit(BOTH).endswith(f'uvx --from "rushes[cards,serve]{here}" playwright install chromium')


@pytest.mark.parametrize(
    ("there", "parts"),
    [
        ("", []),
        ("cryptography", ["hub"]),
        ("starlette uvicorn cryptography", ["serve"]),  # hub comes with it
        ("Faster_Whisper requests onnxruntime", ["asr"]),  # align too
        ("onnxruntime", ["align"]),
        ("onnxruntime onnxconverter-common", ["matte"]),  # on ARM, where mediapipe has no package
        ("onnxruntime onnxconverter-common mediapipe faster-whisper requests starlette uvicorn cryptography", ["asr", "matte", "serve"]),
    ],
)  # fmt: skip
def test_the_parts_that_are_there_are_known_by_their_packages(there, parts, monkeypatch):
    rows = {
        "rushes": [
            "numpy>=1.26", "faster-whisper>=1.2; extra == 'asr'", "requests>=2.32; extra == 'asr'", "onnxruntime>=1.18; extra == 'align'",
            "onnxruntime>=1.18; extra == 'matte'", "onnxconverter_common>=1; extra == 'matte'",
            "mediapipe<0.10.34,>=0.10.14; (platform_machine != 'aarch64') and extra == 'matte'",
            "onnxruntime-rocm>=1.18; platform_system == 'Linux' and extra == 'rocm'",
            "starlette>=0.46; extra == 'serve'", "uvicorn>=0.34; extra == 'serve'", "cryptography>=42; extra == 'serve'",
            "cryptography>=42; extra == 'hub'",
        ],
        "faster-whisper": ["onnxruntime<2,>=1.14"],
    }  # fmt: skip
    has = {x.lower().replace("_", "-") for x in there.split()}

    def requires(name):
        if name != "rushes" and name not in has:
            raise firstaid.importlib.metadata.PackageNotFoundError(name)
        return rows.get(name)

    monkeypatch.setattr(firstaid.importlib.metadata, "requires", requires)
    assert firstaid._parts() == parts


def test_a_reader_that_goes_away_is_no_fault(tmp_path):
    code = "import sys; from rushes.cli import main; sys.exit(main(['stages']))"
    p = subprocess.Popen([sys.executable, "-c", code], cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    p.stdout.close()
    err = p.stderr.read()
    p.wait(60)
    assert b"Traceback" not in err and b"wrong inside" not in err


def test_a_reader_that_goes_away_is_known_on_windows_too(monkeypatch):
    """There a broken pipe is "Invalid argument", and nothing but another write tells whose pipe it was."""
    from rushes import cli

    error = OSError(errno.EINVAL, "Invalid argument")
    assert not cli._reader_gone(error)
    monkeypatch.setattr(sys, "platform", "win32")
    for gone in (True, False):
        r, w = os.pipe()
        with open(w, "w", encoding="utf-8") as out:
            monkeypatch.setattr(sys, "stdout", out)
            if gone:
                os.close(r)
            assert cli._reader_gone(error) == gone
            assert not cli._reader_gone(OSError(errno.ENOENT, "No such file"))
        if not gone:
            os.close(r)


@pytest.mark.skipif(sys.platform == "win32", reason="no poll there")
@pytest.mark.parametrize(("says", "gone"), [("POLLERR", True), ("POLLHUP", True), ("POLLOUT", False)])
def test_a_reader_that_goes_away_is_known_on_every_unix(says, gone, monkeypatch):
    """Linux calls it an error, macOS a hang-up."""
    import select

    from rushes import cli

    class Poll:
        def register(self, *a):
            pass

        def poll(self, timeout):
            return [(1, getattr(select, says))]

    monkeypatch.setattr(select, "poll", Poll)
    r, w = os.pipe()
    with open(w, "w", encoding="utf-8") as out:
        monkeypatch.setattr(sys, "stdout", out)
        assert cli._reader_gone(BrokenPipeError(32, "Broken pipe")) == gone
    os.close(r)


def test_a_command_without_any_output_open_still_does_its_work(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    assert main(["stages"]) == 0


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs a file that is always full")
@pytest.mark.parametrize("to", ["/dev/full", None])
def test_an_answer_for_programs_that_nobody_can_read_is_no_traceback(to, monkeypatch, capsys):
    out = open(to, "w", encoding="utf-8") if to else None  # noqa: SIM115
    monkeypatch.setattr(sys, "stdout", out)
    assert main(["stages", "--json"]) == (1 if to else 0)
    err = capsys.readouterr().err
    assert "Traceback" not in err and ("disk is full" in err) == bool(to)
    if out:
        with pytest.raises(OSError):
            out.close()


def test_doctor_without_ffprobe_fails_as_it_says(monkeypatch, capsys):
    caps = _caps()
    caps["tools"]["ffprobe"] = None
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: caps)
    assert main(["doctor"]) == 127
    assert "Not ready: ffprobe not found" in capsys.readouterr().out
    assert main(["doctor", "--json"]) == 127
    assert "ffprobe" in json.loads(capsys.readouterr().out)["error"]["message"]


def test_an_ffmpeg_without_captions_is_said_before_the_work(tmp_path, no_libass, capsys):
    assert main(["run", str(_spoken(tmp_path))]) == 127 and no_libass == []
    err = capsys.readouterr().err
    assert "cannot draw captions" in err and "\nfix: " in err and "captions.mode=off" in err
    assert not (tmp_path / "_rushes").exists()


def test_a_step_that_misses_the_caption_filter_says_so(ctx_factory, monkeypatch):
    def fail(ctx):
        raise pipeline.StageFailed("render: window 0-918 failed: No such filter: 'ass'")

    monkeypatch.setattr(pipeline, "load_stages", lambda: {"render": pipeline.Stage("render", fail, [], [], [], "render")})
    ctx = ctx_factory()
    assert not pipeline.run(ctx, only=["render"])
    state = pipeline.load_state(ctx)["stages"]["render"]
    assert "cannot draw captions" in state["error"] and "captions.mode=off" in state["fix"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_ffmpeg_is_asked_for_a_filter():
    assert firstaid.ffmpeg_can("scale") and not firstaid.ffmpeg_can("no-such-filter")


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs a file that is always full")
@pytest.mark.parametrize("how", [{"subtype": "FLOAT", "format": "WAV"}, {"subtype": "PCM_24", "format": "FLAC"}])
def test_a_sound_that_finds_no_room_says_the_disk_is_full(how):
    """libsndfile says only "System error." for it."""
    import numpy as np

    from rushes.media import write_sound

    with pytest.raises(OSError) as e:
        write_sound("/dev/full", np.random.default_rng(1).random(200_000, "float32"), 48000, **how)
    plain = firstaid.explain(e.value)
    assert plain is not None and plain.message == "The disk is full: there is no room left to write /dev/full."


def test_a_sound_with_another_fault_keeps_its_own_error(tmp_path):
    import soundfile as sf

    from rushes.media import write_sound

    with pytest.raises(sf.LibsndfileError):
        write_sound(tmp_path / "x.wav", [[0.0] * 2000], 48000)  # more channels than a file can have
    with pytest.raises(OSError) as e:
        write_sound(tmp_path / "gone" / "x.wav", [0.0], 48000)
    assert e.value.errno == errno.ENOENT


def test_every_sound_is_written_by_the_one_that_knows_why_it_failed():
    root = Path(firstaid.__file__).parent
    direct = [
        f.name for f in root.rglob("*.py") if re.search(r"\bsf\.write\(|\bsoundfile\.write\(", f.read_text(encoding="utf-8"))
    ]
    assert direct == ["media.py"]


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs a file that is always full")
def test_a_log_file_that_no_longer_fits_is_given_up_quietly(monkeypatch):
    import gc

    from rushes.events import Events

    ignored = []
    monkeypatch.setattr(sys, "unraisablehook", ignored.append)
    events = Events()
    events._work = open("/dev/full", "w", encoding="utf-8")  # noqa: SIM115
    events._write("one line\n")
    gc.collect()
    assert events._work is None and ignored == []


@pytest.mark.parametrize("error", [FULL, OSError("[WinError 112] There is not enough space on the disk: 'C:\\\\x'")])
def test_a_line_of_the_log_has_no_system_code_for_a_full_disk(error, monkeypatch, capsys):
    from rushes import util

    monkeypatch.setattr(util, "QUIET", False)
    util.log(f"ingest: not kept in the take store ({error})")
    assert capsys.readouterr().err.rstrip().endswith("ingest: not kept in the take store (the disk is full)")
