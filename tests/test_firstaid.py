"""What a new user reads when the computer is in the way: one sentence, one next step, and an install guide."""

from __future__ import annotations

import errno
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from rushes import firstaid, hardware, newest, pipeline, util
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
    monkeypatch.setattr(newest, "method", lambda: "docker")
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


@pytest.mark.parametrize("engine", ["none", "whisper.cpp", "faster-whisper"])
def test_an_ignored_transcript_needs_no_caption_filter(engine, tmp_path, no_libass):
    main(["run", str(_spoken(tmp_path)), "--profile", "talking-head", "--set", f"transcribe.engine={engine}"])
    assert len(no_libass) == 1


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


def test_a_reader_that_goes_away_is_no_fault(tmp_path):
    p = subprocess.Popen([sys.executable, "-m", "rushes", "stages"], cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    p.stdout.close()
    err = p.stderr.read()
    p.wait(60)
    assert b"Traceback" not in err and b"wrong inside" not in err


def test_a_reader_that_goes_away_is_known_on_windows_too(monkeypatch):
    """On Windows a broken pipe can report "Invalid argument". A working pipe gets only the requested output."""
    from rushes import cli

    error = OSError(errno.EINVAL, "Invalid argument")
    assert not cli._reader_gone(error)
    monkeypatch.setattr(sys, "platform", "win32")
    for gone in (True, False):
        r, w = os.pipe()
        with open(w, "w", encoding="utf-8") as out:
            out.write("answer")
            monkeypatch.setattr(sys, "stdout", out)
            if gone:
                os.close(r)
            assert cli._reader_gone(error) == gone
            assert not cli._reader_gone(OSError(errno.ENOENT, "No such file"))
        if not gone:
            assert os.read(r, 32) == b"answer"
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
def test_a_sound_that_finds_no_room_says_the_disk_is_full(how, monkeypatch):
    """libsndfile says only "System error." for it."""
    import tempfile

    import numpy as np

    from rushes.media import write_sound

    # The probe must see the same full disk as the sound file.
    monkeypatch.setattr(tempfile, "TemporaryFile", lambda *, dir: open("/dev/full", "wb"))
    with pytest.raises(OSError) as e:
        write_sound("/dev/full", np.random.default_rng(1).random(200_000, "float32"), 48000, **how)
    plain = firstaid.explain(e.value)
    assert plain is not None and plain.message == "The disk is full: there is no room left to write /dev/full."


def test_unreadable_sound_leaves_the_destination_alone(tmp_path, monkeypatch):
    import tempfile

    import soundfile as sf

    from rushes.render.sound_peaks import _turned_down

    dst = tmp_path / "keep.wav"
    dst.write_bytes(b"keep")
    monkeypatch.setattr(tempfile, "TemporaryFile", lambda **kw: pytest.fail("probed output for an input error"))
    with pytest.raises(sf.LibsndfileError):
        _turned_down(tmp_path / "missing.wav", dst, [], [], 1)
    assert dst.read_bytes() == b"keep"


def test_a_failed_sound_write_probes_beside_the_destination(tmp_path, monkeypatch):
    import soundfile as sf

    from rushes.media import write_sound

    dst = tmp_path / "keep.wav"
    dst.write_bytes(b"keep")

    def fail(*args):
        raise sf.LibsndfileError(2)

    monkeypatch.setattr(sf, "write", fail)
    with pytest.raises(sf.LibsndfileError):
        write_sound(dst, [0.0], 48000)
    assert dst.read_bytes() == b"keep" and list(tmp_path.iterdir()) == [dst]


def test_reading_a_sound_block_does_not_probe_the_output(tmp_path, monkeypatch):
    import tempfile
    from unittest.mock import Mock

    import soundfile as sf

    from rushes.stages.render import fill_tail

    src = tmp_path / "source.wav"
    sf.write(src, [0.0] * 4800, 48000)
    monkeypatch.setattr(sf.SoundFile, "blocks", Mock(side_effect=sf.LibsndfileError(2)))
    monkeypatch.setattr(tempfile, "TemporaryFile", lambda **kw: pytest.fail("probed output for an input error"))
    with pytest.raises(sf.LibsndfileError):
        fill_tail(src, tmp_path / "out.wav")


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


def test_windows_sharing_error_survives_retries(monkeypatch):
    from unittest.mock import Mock

    from rushes import cache

    locked = PermissionError(errno.EACCES, "denied")
    locked.winerror = 32
    monkeypatch.setattr(cache, "_on_windows", lambda: True)
    monkeypatch.setattr(cache, "_sleep", lambda delay: None)
    with pytest.raises(PermissionError) as failed:
        cache._sharing_retry(Mock(side_effect=locked), Path("model"), "replace")
    assert "open in another program" in firstaid.explain(failed.value).message


def test_disk_advice_names_the_range_cache():
    fix = firstaid.full_disk_error().fix
    assert "range cache" in fix and "rushes cache info" in fix


@pytest.mark.parametrize("words", [None, (), ("hello",)])
def test_transcript_never_blocks_a_cut(words, tmp_path, no_libass):
    if words is not None:
        _spoken(tmp_path, words)
    assert main(["run", str(tmp_path)]) == 0
    assert len(no_libass) == 1


def test_existing_project_cuts_all_speech(ctx_factory, monkeypatch):
    from rushes.stages.captions import caption_stream

    words = [{"w": "hello", "t0": 0.2, "t1": 0.7, "i": 0}]
    edl = {"pieces": [{"src0": 1, "src1": 8, "out0": 0, "out1": 7}]}
    ctx = ctx_factory()

    def transcribe(ctx):
        write_artifact(ctx.w("words.json"), "words", words)

    def cut(ctx):
        assert caption_stream(words, edl, [])[0] == []
        ctx.w("cut.txt").write_text("silent")

    stages = {
        "transcribe": pipeline.Stage("transcribe", transcribe, [], [], ["work/words.json"], "words"),
        "cut": pipeline.Stage("cut", cut, [], ["work/words.json"], ["work/cut.txt"], "cut"),
        "render": pipeline.Stage("render", lambda ctx: None, [], ["work/cut.txt"], [], "render"),
    }
    monkeypatch.setattr(pipeline, "load_stages", lambda: stages)
    assert pipeline.run(ctx, only=["transcribe"])
    ctx._shared["no_caption_filter"] = True
    assert pipeline.run(ctx, only=list(stages))
    assert ctx.w("cut.txt").read_text() == "silent"
