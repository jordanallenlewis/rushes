"""A disk that is full, one nobody may write on, a folder that belongs to somebody else: a run says so in one plain sentence,
and goes on where it stopped once there is room."""

from __future__ import annotations

import errno
import io
import json
import os
import shlex
import shutil
import subprocess
import sys

import pytest
import soundfile as sf

from rushes import cli, contract
from rushes.contract import RushesError
from rushes.pipeline import REGISTRY, Ctx, StageFailed, load_state, run
from rushes.profiles import load

from .conftest import SAMPLE

FULL = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
READ_ONLY = OSError(errno.EROFS, os.strerror(errno.EROFS), "/somewhere/take/_rushes")
FFMPEG = subprocess.CalledProcessError(1, ["ffmpeg"], stderr=b"av_interleaved_write_frame(): No space left on device\n")


def _in_place_of(e: Exception, cause: Exception) -> Exception:
    e.__cause__ = cause
    return e


@pytest.mark.parametrize(
    ("e", "says"),
    [
        (FULL, "the disk is full"),
        (READ_ONLY, "nothing can be written in /somewhere/take: the disk is read-only"),
        (FFMPEG, "the disk is full"),
        (subprocess.CalledProcessError(256 - errno.ENOSPC, ["ffmpeg"]), "the disk is full"),
        (StageFailed("render: ffmpeg failed: x.mkv: No space left on device"), "the disk is full"),
        (_in_place_of(StageFailed("the picture could not be written"), FULL), "the disk is full"),
        (PermissionError(errno.EACCES, "Permission denied", "/somewhere/take"), "no permission to use /somewhere/take"),
    ],
)
def test_the_disk_is_named_whoever_noticed_it(e, says):
    got = contract.disk_error(e)
    assert got is not None and got.message.startswith(says) and got.fix


def test_any_other_error_is_left_alone(tmp_path):
    for e in (
        ValueError("x"),
        FileNotFoundError(2, "no", "x"),
        StageFailed("the edit is empty"),
        RushesError("usage", "no such file"),
    ):
        assert contract.disk_error(e, tmp_path) is None
    # a step with words of its own for a file it may not read keeps them
    assert contract.disk_error(_in_place_of(StageFailed("the music cannot be read"), PermissionError(13, "no", "a.mp3"))) is None


def test_a_sound_file_that_cannot_be_written_counts_only_on_a_full_disk(tmp_path, monkeypatch):
    """libsndfile says "System error" of everything."""
    e = sf.LibsndfileError(2)
    assert "System error" in str(e)
    space = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(contract.shutil, "disk_usage", lambda _p: space._replace(free=1 << 40))
    assert contract.disk_error(e, tmp_path) is None
    monkeypatch.setattr(contract.shutil, "disk_usage", lambda _p: space._replace(free=100))
    assert "the disk is full" in contract.disk_error(e, tmp_path).message


@pytest.mark.parametrize("e", [FULL, FFMPEG, READ_ONLY])
def test_a_step_that_meets_a_full_disk_fails_plainly(tmp_path, monkeypatch, e):
    def full(_ctx):
        raise e

    take = tmp_path / "take"
    take.mkdir()
    shutil.copy(SAMPLE / "take.mp4", take)
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    monkeypatch.setattr(REGISTRY["ingest"], "fn", full)
    assert run(ctx, None, "ingest") is False
    said = load_state(ctx)["stages"]["ingest"]
    assert said["kind"] == "stage_failed" and "Traceback" not in said["error"] and "bug" not in said["fix"]
    assert "disk is" in said["error"] and said["reportable"] is False


def test_a_program_that_gives_up_is_quoted_without_its_command(tmp_path, monkeypatch):
    def refused(_ctx):
        raise subprocess.CalledProcessError(1, ["ffmpeg", "-i", "a.mp4"], stderr="noise\nUnknown decoder 'x'\n")

    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    (tmp_path / "a.mp4").write_bytes(b"x")
    monkeypatch.setattr(REGISTRY["ingest"], "fn", refused)
    assert run(ctx, None, "ingest") is False
    said = load_state(ctx)["stages"]["ingest"]
    assert said["error"] == "ffmpeg could not finish: Unknown decoder 'x'" and said["reportable"] is True


def test_a_command_outside_a_run_says_it_too(monkeypatch, capsys):
    monkeypatch.setattr(cli, "cmd_contract", lambda _a: (_ for _ in ()).throw(FULL))
    assert cli.main(["contract"]) == 1
    said = capsys.readouterr().err
    assert "Traceback" not in said and "the disk is full" in said and "fix: free some space" in said


def test_what_ffmpeg_says_stays_with_the_error_and_on_the_screen(tmp_path, capsys):
    from rushes import util

    with pytest.raises(subprocess.CalledProcessError) as e:
        util.run(["ffmpeg", "-v", "error", "-y", "-i", tmp_path / "none.mp4", tmp_path / "x.wav"])
    assert b"No such file" in e.value.stderr and "No such file" in capsys.readouterr().err


class _Full:
    """A file on a disk that is full: it cannot even be closed without a fuss."""

    closed = 0

    def write(self, _text: str) -> None:
        raise FULL

    def flush(self) -> None:
        raise FULL

    def close(self) -> None:
        self.closed += 1
        raise FULL


def test_the_event_stream_lets_go_of_a_file_it_cannot_write(tmp_path):
    """Else Python tries once more at the end of the program, and prints a trace."""
    from rushes.events import Events

    sink = _Full()
    events = Events(sinks=[sink])
    events.start_run(tmp_path, ["ingest"], take="t", profile="p", cut_mode="words", mode="serial", deps={})
    assert sink.closed == 1 and events.sinks == []


def test_a_run_that_cannot_even_note_its_failure_still_says_why(tmp_path, monkeypatch):
    """The step fails on the full disk, and so does the note about it: the stream carries the plain words."""
    from rushes import pipeline
    from rushes.events import Events

    take = tmp_path / "take"
    take.mkdir()
    shutil.copy(SAMPLE / "take.mp4", take)
    ctx = Ctx(take=take, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    seen = io.StringIO()
    ctx.events = Events(sinks=[seen])
    real, state = pipeline.write_artifact, {"full": False}

    def write(path, name, doc, **k):
        if state["full"] and name == "state":
            raise FULL
        return real(path, name, doc, **k)

    def full(_ctx):
        state["full"] = True
        raise FULL

    monkeypatch.setattr(pipeline, "write_artifact", write)
    monkeypatch.setattr(REGISTRY["ingest"], "fn", full)
    with pytest.raises(OSError, match="No space left"):
        run(ctx, None, "ingest")
    errors = [e for e in map(json.loads, seen.getvalue().splitlines()) if e["type"] == "error"]
    assert errors and all("the disk is full" in e["message"] and e["kind"] == "stage_failed" for e in errors)


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="needs a file that is always full")
def test_no_step_writes_into_a_mapped_file_there_is_no_room_for(tmp_path):
    """The system ends a program that does that, without a word."""
    import numpy as np

    from rushes.stages.ingest import silence_bursts

    x = np.zeros(48000, np.float32)
    x[100] = 30.0
    sf.write(tmp_path / "v.wav", x, 48000, subtype="FLOAT")
    real, mapped = np.memmap, []

    def memmap(file, dtype, mode, shape):
        """A file that was only made as long as it is to be takes no room yet."""
        st = os.stat(file)
        mapped.append((mode, st.st_size, st.st_blocks * 512 >= st.st_size))
        return real(file, dtype, mode, shape=shape)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(np, "memmap", memmap)
        silence_bursts(tmp_path / "v.wav", lambda _t, _s: [])
    assert mapped == [("r+", 4 * 48000, True)]
    sf.write(tmp_path / "v.wav", x, 48000, subtype="FLOAT")
    (tmp_path / ".v.raw").symlink_to("/dev/full")
    with pytest.raises(OSError, match="No space left"):
        silence_bursts(tmp_path / "v.wav", lambda _t, _s: [])


def test_the_studio_says_it_too(tmp_path, monkeypatch):
    pytest.importorskip("starlette")
    from rushes.serve import home

    from .test_serve_api import AUTH, make_client

    def full(*_a):
        raise FULL

    (tmp_path / "root" / "take1").mkdir(parents=True)
    studio = make_client(tmp_path / "root")
    monkeypatch.setattr(home, "write_all", full)
    r = studio.put("/api/takes/take1/upload/a.mp4", content=b"x", headers=AUTH)
    assert r.status_code == 507 and "the disk is full" in r.json()["error"]["message"]


def _own_mounts() -> list[str] | None:
    """The start of a command that may mount a disk of its own, or None where nobody lets a test do that."""
    if sys.platform != "linux" or not shutil.which("unshare"):
        return None
    for start in (["unshare", "-m"], ["unshare", "-rm"]):
        with_mount = [*start, "sh", "-c", "mount -t tmpfs -o size=1m tmpfs /mnt"]
        if subprocess.run(with_mount, capture_output=True, check=False, cwd="/").returncode == 0:
            return start
    return None


def _on_a_disk(tmp_path, size: str, *steps: str) -> str:
    """``steps`` in a shell, in a folder on a disk of ``size`` that holds the sample take. {run}: edit it."""
    if (start := _own_mounts()) is None:
        pytest.skip("this computer does not let a test mount a small disk")
    disk = tmp_path / "disk"
    disk.mkdir()
    given = tmp_path / "given"
    given.mkdir()
    for name in ("take.mp4", "transcript.json"):
        shutil.copy(SAMPLE / name, given)
    q = shlex.quote
    edit = f"$RUSHES_PYTHON -m rushes run {q(str(disk / 'take'))} -p talking-head --set moves.style=off --set captions.burn=false"
    head = [f"mount -t tmpfs -o size={size} tmpfs {q(str(disk))}", f"cd {q(str(disk))}", "mkdir take"]
    head += [f"cp {q(str(given))}/* take/"]
    script = "\n".join([*head, *(s.replace("{run}", edit) for s in steps)])
    env = {**os.environ, "RUSHES_PYTHON": sys.executable}
    r = subprocess.run(
        [*start, "sh", "-c", script], capture_output=True, encoding="utf-8", errors="replace", check=False, env=env, cwd=tmp_path
    )
    return r.stdout + r.stderr


def test_a_disk_that_fills_up_at_the_first_step(tmp_path):
    said = _on_a_disk(tmp_path, "6m", "{run} --to ingest; echo ended $?")
    assert "ended 1" in said and "the disk is full: nothing more can be written in" in said
    assert "Traceback" not in said and "bug" not in said and "Exception ignored" not in said


def test_a_disk_nobody_may_write_on(tmp_path):
    said = _on_a_disk(tmp_path, "6m", "mount -o remount,ro .", "{run} --to ingest; echo ended $?")
    assert "ended 1" in said and "the disk is read-only" in said and "Traceback" not in said


FILM = "ffmpeg -v error -i take/_rushes/talking-head/out/master.mp4 -f md5 -"


@pytest.fixture(scope="module")
def film(tmp_path_factory) -> str:
    """The film of the sample take on a disk with room."""
    said = _on_a_disk(tmp_path_factory.mktemp("room"), "400m", "{run}; echo ended $?", FILM)
    assert "ended 0" in said, said
    return next(ln for ln in said.splitlines() if ln.startswith("MD5="))


@pytest.mark.e2e
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize("size", ["14m", "30m", "56m", "66m"])
def test_an_edit_goes_on_where_a_full_disk_stopped_it(tmp_path, film, size):
    """The disk fills up at another step each time (a picture, a sound, the film, a Short)."""
    again = ["mount -o remount,size=400m .", "{run} > second.txt 2>&1; echo second $?", FILM]
    said = _on_a_disk(tmp_path, size, "{run}; echo first $?", *again)
    assert "first 1" in said and "second 0" in said and "the disk is full" in said
    assert "Traceback" not in said and "bug" not in said and "Exception ignored" not in said
    assert film in said
