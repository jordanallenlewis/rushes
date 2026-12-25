"""What a new user reads when the computer is in the way: one sentence, one next step, and a command that fits."""

from __future__ import annotations

import errno
import json
import os
import socket
import ssl
import subprocess
import sys
import urllib.error

import pytest

from rushes import firstaid, hardware, pipeline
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


@pytest.fixture
def installed(monkeypatch, tmp_path):
    def make(how, *, extras=None, more=""):
        monkeypatch.setattr(firstaid, "method", lambda: how)
        monkeypatch.setattr(firstaid.sys, "prefix", str(tmp_path))
        monkeypatch.setattr(firstaid.sys, "executable", "/env/bin/python")
        monkeypatch.setattr(firstaid.shutil, "which", lambda name: None)
        if extras is not None:
            (tmp_path / "uv-receipt.toml").write_text(
                f"[tool]\nrequirements = [{{ name = 'rushes', extras = {extras}{more} }}]\n"
            )

    return make


@pytest.mark.parametrize(
    ("how", "asr"),
    [
        ("pipx", 'pipx runpip rushes install "rushes[asr]"'),
        ("uvx", 'uvx --from "rushes[asr]" rushes'),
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


def test_a_tool_of_the_environment_is_started_from_it(installed):
    installed("pipx")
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
    from rushes import newest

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
    page = app._placeholder()
    assert "pipx reinstall rushes" in page and "Node.js 22" in page and "can be older" in page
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


def test_the_full_disk_of_another_computer_is_not_this_one():
    from rushes.engines.ports import EngineError

    assert not firstaid.disk_full(EngineError("unavailable", "worker gpu1: No space left on device"))


@pytest.mark.parametrize("how", ["pipx", "uv", "uvx", "pip", "docker"])
def test_a_command_for_another_computer_stays(how, installed):
    installed(how)
    for text in ("(pip install -U rushes on the worker machine)", "run pip install 'rushes[asr]' on the worker machine"):
        assert firstaid.fit(text) == text


def test_the_studio_step_of_pipx_takes_no_kept_build(installed, monkeypatch):
    """pipx and pip keep the wheel that was built without Node.js, and would install it again."""
    from rushes import newest

    installed("pipx")
    git = {"url": "https://example.org/r", "vcs_info": {"vcs": "git", "requested_revision": "b", "commit_id": "a" * 40}}
    monkeypatch.setattr(newest, "_direct", lambda: git)
    want = 'pipx runpip rushes install --force-reinstall --no-deps --no-cache-dir "git+https://example.org/r@b"'
    assert firstaid.studio_step() == want


def test_a_pipe_that_breaks_inside_is_still_an_error(monkeypatch, capsys):
    def broken(args):
        raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr("rushes.cli.cmd_stages", broken)
    assert main(["stages", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "internal"


def test_a_run_without_the_captions_step_needs_no_caption_filter(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(firstaid, "ffmpeg_can", lambda name: False)
    for change in ('stages.skip=["captions"]', "captions.mode=off"):
        main(["run", str(tmp_path), "--set", change])
        assert "cannot draw captions" not in capsys.readouterr().err, change


@pytest.mark.parametrize(
    ("how", "step"), [("pipx", "pipx reinstall rushes"), ("uv", "uv tool upgrade --reinstall --no-cache rushes")]
)
def test_the_studio_step_keeps_this_version(how, step, installed):
    installed(how)
    assert firstaid.studio_step() == step


def test_the_studio_step_of_pip_names_where_it_came_from(installed, monkeypatch):
    from rushes import newest

    installed("pip")
    monkeypatch.setattr(firstaid.importlib.util, "find_spec", lambda name: object())
    git = {"url": "https://example.org/r", "vcs_info": {"vcs": "git", "requested_revision": "b", "commit_id": "a" * 40}}
    monkeypatch.setattr(newest, "_direct", lambda: git)
    step = '/env/bin/python -m pip install --force-reinstall --no-deps --no-cache-dir "git+https://example.org/r@b"'
    assert firstaid.studio_step() == step


def test_a_reader_that_goes_away_is_no_fault():
    code = "import sys; from rushes.cli import main; sys.exit(main(['stages']))"
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    p.stdout.close()
    err = p.stderr.read()
    p.wait(60)
    assert b"Traceback" not in err and b"wrong inside" not in err


def test_doctor_without_ffprobe_fails_as_it_says(monkeypatch, capsys):
    caps = _caps()
    caps["tools"]["ffprobe"] = None
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: caps)
    assert main(["doctor"]) == 127
    assert "Not ready: ffprobe not found" in capsys.readouterr().out
    assert main(["doctor", "--json"]) == 127
    assert "ffprobe" in json.loads(capsys.readouterr().out)["error"]["message"]


def test_an_ffmpeg_without_captions_is_said_before_the_work(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(firstaid, "need_ffmpeg", lambda: None)
    monkeypatch.setattr(firstaid, "ffmpeg_can", lambda name: False)
    assert main(["run", str(tmp_path)]) == 127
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
