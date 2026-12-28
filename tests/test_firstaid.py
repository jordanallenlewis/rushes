"""The first-run checks and the error when a command needs a missing program."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from rushes import firstaid, hardware
from rushes.artifacts import write_artifact
from rushes.cli import call, main

SYSTEMS = [
    ("win32", "winget install Gyan.FFmpeg"),
    ("darwin", "brew install ffmpeg-full"),
    ("linux", "sudo apt install ffmpeg"),
]


@pytest.mark.parametrize(("system", "step"), SYSTEMS)
@pytest.mark.parametrize("name", ["ffprobe", "ffmpeg"])
def test_missing_program_at_launch(system, step, name, sample_take, monkeypatch, capsys):
    # CreateProcess on Windows can fail without setting filename.
    monkeypatch.setattr(firstaid, "sys", SimpleNamespace(platform=system))
    monkeypatch.setattr(firstaid, "shutil", SimpleNamespace(which=lambda tool: tool == "apt"))

    def missing(*a, **kw):
        raise FileNotFoundError(2, "missing", None if system == "win32" else name)

    monkeypatch.setattr(subprocess.Popen, "_execute_child", missing)
    if name == "ffmpeg":
        monkeypatch.setattr("rushes.sync_probe._probe_duration", lambda path: 60.0)
    assert main(["doctor", "sync", str(sample_take / "take.mp4")]) == 127
    err = capsys.readouterr().err
    assert name in err and err.splitlines()[-1] == f"fix: {step}" and "Traceback" not in err


@pytest.mark.parametrize("steps", [[], ["--only", "ingest"], ["--to", "ingest"]])
def test_real_ingest_missing_ffprobe(sample_take, monkeypatch, steps):
    monkeypatch.setenv("PATH", "")
    env, rc = call(["run", str(sample_take), *steps])
    error = env["error"]
    assert rc == 127 and error["kind"] == "missing_tool" and error["stage"] == "ingest"
    assert "ffprobe" in error["message"] and error["fix"]
    assert "Traceback" not in str(env)


@pytest.mark.parametrize("args", [["draft"], ["doctor", "sync"]])
def test_other_commands_missing_ffprobe(sample_take, args, monkeypatch):
    monkeypatch.setenv("PATH", "")
    target = sample_take if args == ["draft"] else sample_take / "take.mp4"
    env, rc = call([*args, str(target)])
    error = env["error"]
    assert rc == 127 and error["kind"] == "missing_tool"
    assert "ffprobe" in error["message"] and error["fix"]


def test_plan_without_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "")
    work = tmp_path / "_rushes" / "talking-head" / "work"
    write_artifact(work / "sentences.json", "sentences", [{"id": 0, "t0": 0, "t1": 1, "text": "A short film."}])
    write_artifact(work / "flags.json", "flags", {})
    for _ in range(2):
        env, rc = call(["run", str(tmp_path), "--only", "plan"])
        assert rc == 0 and env["ok"], env
        assert (work / "plan.json").is_file()


def test_other_errors_do_not_start_printing_fixes(tmp_path, capsys):
    assert main(["qa", str(tmp_path / "My Take"), "--out", str(tmp_path / "Chosen Output")]) != 0
    assert "fix:" not in capsys.readouterr().err


def test_unrelated_missing_file():
    assert firstaid.missing_program(FileNotFoundError(2, "missing", "recording.mp4")) is None
    assert firstaid.missing_program(FileNotFoundError(2, "missing")) is None


def _caps(**ffmpeg):
    tools = {"ffmpeg": "/x/ffmpeg", "ffprobe": "/x/ffprobe"} if ffmpeg.get("present", True) else {"ffmpeg": None, "ffprobe": None}
    ff = {
        "present": True,
        "version": "ffmpeg version 7.1 Copyright",
        "hwaccels": [],
        "encoders": ["libx264"],
        "working_encoders": {"libx264": True},
        "filters": {"ass": True},
    }
    return {
        "os": "Linux",
        "machine": "x86_64",
        "cpu_count": 4,
        "gpus": {},
        "vulkan": False,
        "vaapi_device": None,
        "ffmpeg": ff | ffmpeg,
        "tools": tools,
        "node": "",
        "python": {},
        "onnxruntime_providers": [],
        "gpu_devices": [],
        "device_hints": [],
    }


@pytest.mark.parametrize(
    ("ffmpeg", "message", "fix"),
    [
        ({"present": False}, "ffmpeg", "ffmpeg"),
        ({"version": "ffmpeg version 5.1-local-build"}, "too old", "6 or newer"),
        ({"filters": {"ass": False}}, "captions", "libass"),
        ({"encoders": [], "working_encoders": {}}, "H.264", "libx264"),
        ({"working_encoders": {"libx264": False}}, "H.264", "libx264"),
        ({"working_encoders": {"libx264": False, "h264_other": True}}, "H.264", "libx264"),
    ],
)
def test_doctor_reports_a_problem(ffmpeg, message, fix, monkeypatch, capsys):
    monkeypatch.setattr(hardware, "detect", lambda **kw: _caps(**ffmpeg))
    env, rc = call(["doctor"])
    assert rc == main(["doctor"]) == 127
    error = env["error"]
    assert not env["ok"] and error["kind"] == "missing_tool" and message in error["message"]
    assert fix in error["fix"].lower() and "local-build" not in str(error)
    out = capsys.readouterr().out
    assert out.endswith(f"Not ready: {error['message']}\nfix: {error['fix']}\n")
    assert "Ready." not in out
    if message == "H.264":
        assert "unavailable" in env["data"]["plan"]["render/shorts encode"]


@pytest.mark.parametrize("missing", [True, False])
def test_doctor_requires_ffprobe(missing, monkeypatch):
    caps = _caps()
    if missing:
        del caps["tools"]["ffprobe"]
    else:
        caps["tools"]["ffprobe"] = None
    monkeypatch.setattr(hardware, "detect", lambda **kw: caps)
    env, rc = call(["doctor"])
    assert rc == 127 and "ffprobe" in env["error"]["message"] and env["error"]["fix"]


def test_doctor_checks_the_encoder_of_a_render_kept_on_the_cpu(tmp_path, monkeypatch):
    mine = tmp_path / "mine.toml"
    mine.write_text('extends = "talking-head"\n[hardware.where]\nrender = "cpu"\n', encoding="utf-8")
    ff = {"encoders": ["libx264", "h264_nvenc"], "working_encoders": {"libx264": False, "h264_nvenc": True}}
    monkeypatch.setattr(hardware, "detect", lambda **kw: _caps(**ff))
    assert call(["doctor"])[1] == 0
    env, rc = call(["doctor", "--profile", str(mine)])
    assert rc == 127 and "libx264" in env["data"]["plan"]["render/shorts encode"]


def test_a_missing_file_with_the_name_of_a_program_is_no_missing_program(monkeypatch):
    lost = FileNotFoundError(2, "missing", "ffmpeg")
    monkeypatch.setattr(firstaid, "shutil", SimpleNamespace(which=lambda tool: f"/usr/bin/{tool}"))
    assert firstaid.missing_program(lost) is None
    monkeypatch.setattr(firstaid, "shutil", SimpleNamespace(which=lambda tool: None))
    assert firstaid.missing_program(lost).kind == "missing_tool"


@pytest.mark.parametrize("encoder", ["libx264", "h264_nvenc", "h264_videotoolbox"])
def test_doctor_uses_the_selected_encoder(encoder, monkeypatch, capsys):
    ff = {"encoders": [encoder], "working_encoders": {"libx264": False, encoder: True}}
    monkeypatch.setattr(hardware, "detect", lambda **kw: _caps(**ff))
    env, rc = call(["doctor"])
    assert rc == main(["doctor"]) == 0 and env["ok"]
    assert encoder in env["data"]["plan"]["render/shorts encode"]
    out = capsys.readouterr().out
    assert "settings file:" not in out and "cache: " not in out
    assert out.rstrip().endswith("FFmpeg checks passed.")


def test_long_version_is_unknown(monkeypatch):
    monkeypatch.setattr(hardware, "detect", lambda **kw: _caps(version="ffmpeg version " + "9" * 4500 + ".1"))
    assert call(["doctor"])[1] == 0


def test_studio_first_check_and_placeholder(tmp_path, monkeypatch):
    from .test_serve_api import AUTH, make_client

    client = make_client(tmp_path)
    monkeypatch.setattr(hardware, "detect", lambda **kw: _caps(working_encoders={"libx264": False}))
    response = client.get("/api/doctor", headers=AUTH).json()["data"]
    assert not response["ok"] and response["error"] == call(["doctor"])[0]["error"]
    assert "/x/" not in str(response)
    monkeypatch.setattr(hardware, "detect", lambda **kw: 1 / 0)
    failed = client.get("/api/doctor", headers=AUTH).json()["data"]
    assert not failed["ok"] and failed["error"]["kind"] == "internal"
    assert failed["report"] is None and failed["error"]["fix"]
    page = client.get("/", headers=AUTH).text
    assert "studio" in page and "rushes doctor" not in page
    assert firstaid.INSTALL_PAGE + '#from-git"' in page
