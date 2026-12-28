"""What a new user reads when the computer is in the way: one sentence, one next step, and an install guide."""

from __future__ import annotations

import errno
import json
import sys
from pathlib import Path

import pytest

from rushes import firstaid, hardware, newest, pipeline
from rushes.cli import main
from rushes.contract import RushesError, envelope


@pytest.mark.parametrize(
    ("system", "has", "step"),
    [("win32", "", "winget install Gyan.FFmpeg"), ("darwin", "", "brew install ffmpeg-full"), ("linux", "apt", "sudo apt install ffmpeg"),
     ("linux", "dnf", "sudo dnf install ffmpeg"), ("linux", "", "package manager")],
)  # fmt: skip
def test_the_ffmpeg_step_is_the_one_of_this_system(system, has, step, monkeypatch):
    monkeypatch.setattr(firstaid.sys, "platform", system)
    monkeypatch.setattr(firstaid.shutil, "which", lambda name: "/bin/x" if name == has else None)
    error = firstaid.missing_ffmpeg()
    assert step == error.fix if has or system != "linux" else step in error.fix
    if has == "dnf":
        assert "RPM Fusion" in error.message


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


# ------------------------------------------------------------------------------------------- the terminal shows the step
def test_every_failed_command_prints_its_next_step(tmp_path, capsys):
    assert main(["run", str(tmp_path / "nothing")]) == 2
    assert "\nfix: pass the folder that holds the take's video file\n" in capsys.readouterr().err


# --------------------------------------------------------------------------------- installation help
ASR = 'faster-whisper is not installed: pip install "rushes[asr]"'


def test_feedback_show_preserves_install_commands(tmp_path, capsys):
    note = {"t": 1.0, "text": "Please show pip install 'rushes[serve]' on screen"}
    doc = {"schema": "rushes.feedback/1", "decisions": [], "notes": [note]}
    (tmp_path / "feedback.json").write_text(json.dumps(doc), encoding="utf-8")
    assert main(["feedback", "show", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out) == doc


@pytest.mark.parametrize("system", ["win32", "darwin", "linux"])
@pytest.mark.parametrize("private", [True, False])
@pytest.mark.parametrize("stream", [True, False])
def test_worker_install_commands_stay_portable(system, stream, private, monkeypatch):
    from unittest.mock import Mock

    from rushes import worker
    from rushes.engines.ports import EngineError

    monkeypatch.setattr(sys, "platform", system)
    if system == "win32":
        monkeypatch.setattr(sys, "executable", r"C:\env\Scripts\python.exe")
    error = EngineError("unavailable", ASR, fix="pip install 'rushes[matte]'")
    if private:
        error.fix = f"{sys.executable} -m pip install 'rushes[asr]'"

    def fail(msg, send, controls):
        send({"log": sys.executable if private else ASR})
        raise error

    work = Mock(pairing=None, run=fail, root=Path("work-root"))
    if stream:
        seen = []
        worker._stream_run(work, {}, seen.append)
        assert sys.executable not in seen[0]["log"]
        reply = seen[-1]
    else:
        server = Mock()
        monkeypatch.setattr(worker, "ThreadingHTTPServer", server)
        worker.make_server(work, "", 0)
        handler = server.call_args.args[1]
        request = Mock()
        handler._err(request, 400, error)
        reply = request._json.call_args.args[1]
    sent = reply["error"]
    assert all(sys.executable not in value for value in sent.values())
    assert sent["message"] == ASR
    assert firstaid.INSTALL_PAGE in sent["fix"] if private else sent["fix"] == error.fix


# ------------------------------------------------------------------------------------------------------------- doctor
def _caps(**ffmpeg):
    tools = {"ffmpeg": "/x/ffmpeg", "ffprobe": "/x/ffprobe"} if ffmpeg.get("present", True) else {"ffmpeg": None, "ffprobe": None}
    ff = {"present": True, "version": "ffmpeg version 7.1 Copyright", "hwaccels": [], "encoders": ["libx264"], "working_encoders": {},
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
        ({"encoders": []}, "cannot write H.264"),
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


def test_doctor_without_ffprobe_fails_as_it_says(monkeypatch, capsys):
    caps = _caps()
    caps["tools"]["ffprobe"] = None
    monkeypatch.setattr(hardware, "detect", lambda probe_encoders=True, **_: caps)
    assert main(["doctor"]) == 127
    assert "Not ready: ffprobe not found" in capsys.readouterr().out
    assert main(["doctor", "--json"]) == 127
    assert "ffprobe" in json.loads(capsys.readouterr().out)["error"]["message"]


@pytest.mark.parametrize("install", ["uvx", "broken-receipt"])
@pytest.mark.parametrize("json_mode", [True, False])
def test_serve_help_needs_no_installer_metadata(install, json_mode, tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "uvicorn", None)
    monkeypatch.setattr(newest, "_checkout", lambda: None)
    monkeypatch.setattr(newest, "_direct", dict)
    if install == "broken-receipt":
        (tmp_path / "uv-receipt.toml").write_text('[tool]\nrequirements = [{name="rushes", extras=1}]')
    else:
        tmp_path = tmp_path / "archive-v0" / "tool"
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    assert main(["serve", *(["--json"] if json_mode else [])]) == 127
    out = capsys.readouterr()
    fix = json.loads(out.out)["error"]["fix"] if json_mode else out.err.partition("fix: ")[2]
    assert "serve" in fix and firstaid.INSTALL_PAGE + "#add-a-part-update" in fix


@pytest.mark.parametrize("system", ["win32", "darwin", "linux"])
def test_cards_help_is_independent_of_the_shell(system, monkeypatch, tmp_path):
    from rushes.stages.cards import INSTALL_FIX

    monkeypatch.setattr(newest, "method", lambda: "pip")
    monkeypatch.setattr(sys, "platform", system)
    folder = tmp_path / "a'b$Work"
    monkeypatch.setattr(sys, "executable", str(folder / "python"))
    monkeypatch.setattr(firstaid.shutil, "which", lambda name: str(folder / name) if system == "win32" else None)
    fix = envelope("run", False, {}, RushesError("missing_tool", "browser", fix=INSTALL_FIX))["error"]["fix"]
    assert "&&" not in fix and "$Work" not in fix and firstaid.INSTALL_PAGE in fix


@pytest.mark.parametrize("system", ["win32", "darwin", "linux"])
def test_studio_help_contains_no_install_paths(system, monkeypatch, tmp_path):
    pytest.importorskip("starlette")
    from rushes.serve import app

    monkeypatch.setattr(newest, "method", lambda: "pip")
    monkeypatch.setattr(newest, "_direct", lambda: {"url": (tmp_path / "private-source").as_uri()})
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "private-python"))
    monkeypatch.setattr(firstaid.shutil, "which", lambda name: None)
    page = app._placeholder()
    assert "private-python" not in page and "private-source" not in page
    assert firstaid.INSTALL_PAGE + "#from-git-without-node" in page


@pytest.mark.parametrize("filename", ["project.toml", "shared/options.toml"])
def test_doctor_names_only_the_settings_file(filename, monkeypatch, capsys):
    monkeypatch.setenv("RUSHES_SETTINGS", filename)
    monkeypatch.setattr(hardware, "detect", lambda **kwargs: _caps())
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert f"settings file: {Path(filename)}" in out and "folders of Rushes" not in out


def test_whisper_cli_alone_cannot_transcribe(monkeypatch, capsys):
    caps = _caps()
    caps["tools"]["whisper-cli"] = "whisper-cli"
    monkeypatch.delenv("RUSHES_WHISPER_MODEL", raising=False)
    monkeypatch.setattr(hardware, "detect", lambda **kwargs: caps)
    assert main(["doctor"]) == 0
    assert "asr" in capsys.readouterr().out.splitlines()[-1]


def test_doctor_checks_the_selected_whisper_program(tmp_path, monkeypatch, capsys):
    model = tmp_path / "speech.bin"
    model.touch()
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(model))
    monkeypatch.setenv("RUSHES_WHISPER_BIN", str(tmp_path / "gone"))
    monkeypatch.setattr(hardware, "detect", lambda **kwargs: _caps())
    assert main(["doctor"]) == 0
    assert "asr" in capsys.readouterr().out.splitlines()[-1]


@pytest.mark.parametrize("system", ["linux", "darwin", "win32"])
def test_permission_without_filename(system, monkeypatch, capsys):
    from rushes.cli import _as_error

    monkeypatch.setattr(sys, "platform", system)
    err = _as_error(PermissionError(errno.EACCES, "denied"))
    assert err.kind == "bad_input" and "permission" in err.message.lower() and err.fix
    assert "None" not in err.message and not capsys.readouterr().err


@pytest.mark.parametrize("system", ["darwin", "win32", "linux"])
def test_worker_keeps_file_errors_private(system, monkeypatch):
    from unittest.mock import Mock

    from rushes import worker

    folder = r"D:\data\private-store" if system == "win32" else "/Volumes/private-store"
    monkeypatch.setenv("RUSHES_MODELS", folder)
    monkeypatch.setattr(sys, "platform", system)
    error = PermissionError(errno.EACCES, "denied", folder)

    def fail(msg, send, controls):
        send({"log": str(error), "warning": folder})
        send({"diagnostics": {"provider_retry": {"attempt": 2, "reason": str(error)}}})
        raise error

    seen = []
    worker._stream_run(Mock(run=fail, root=Path("work-root")), {}, seen.append)
    assert "private-store" not in str(seen)
    assert not seen[-1]["ok"]


@pytest.mark.parametrize("detail", ["/Volumes/private-store", r"D:\private-store", "private-proxy"])
def test_model_notice_keeps_local_details_private(detail, ctx_factory, monkeypatch):
    from unittest.mock import Mock

    from rushes import models

    failure = RushesError("stage_failed", f"download failed: {detail}", fix=f"check {detail}")
    monkeypatch.setattr(models, "fetch", Mock(side_effect=failure))
    ctx = ctx_factory(**{"models.auto_fetch_core": True})
    ctx.events = Mock()
    assert not models.degraded(ctx, ["yunet"], "No face tracking")
    notice = ctx.events.notice.call_args
    assert "private-" not in str(notice)
    assert notice.kwargs["fix"] == models.CORE_CMD


def test_worker_keeps_proxy_out_of_diagnostics(monkeypatch):
    from rushes import worker
    from rushes.engines.ports import EngineError

    monkeypatch.setenv("HTTPS_PROXY", "http://private-proxy:3128")
    error = EngineError("unavailable", "Cannot connect to private-proxy", fix="check private-proxy:3128")
    assert "private-proxy" not in str(worker._worker_error(error))


def test_worker_keeps_public_install_links():
    from rushes import worker

    step = firstaid.add_extra("agent")
    assert worker._worker_text(step) == step
