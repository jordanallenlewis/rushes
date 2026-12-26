"""What works elsewhere and went wrong on Windows only: programs that end early, command lines, ports, links, folders."""

from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from rushes import procs, util
from rushes.contract import RushesError

from .conftest import has_ffmpeg


def _windows(**more) -> SimpleNamespace:  # noqa: ANN003
    """``os`` as a module sees it there."""
    return SimpleNamespace(**(vars(os) | {"name": "nt"} | more))


# ------------------------------------------------------------------------------------- a program that ended early
def test_an_ended_reader_is_known_by_either_of_its_errors(monkeypatch):
    broken, invalid = BrokenPipeError(errno.EPIPE, "Broken pipe"), OSError(errno.EINVAL, "Invalid argument")
    monkeypatch.setattr(util, "os", _windows())
    assert util.pipe_ended(broken) and util.pipe_ended(invalid) and not util.pipe_ended(OSError(errno.ENOSPC, "full"))
    monkeypatch.setattr(util, "os", SimpleNamespace(name="posix"))
    assert util.pipe_ended(broken) and not util.pipe_ended(invalid)


class _Refusing:
    """The input of an encoder that has ended, as Windows reports it."""

    def __init__(self, real):  # noqa: ANN001
        self.real = real

    def write(self, _data: bytes) -> None:
        raise OSError(errno.EINVAL, "Invalid argument")

    def close(self) -> None:
        self.real.close()


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_encoders_own_words_are_told_and_not_the_pipes(tmp_path, monkeypatch):
    from rushes import montage
    from rushes.ffpipe import Pipe

    def pipe(cmd: list[str], **k) -> Pipe:  # noqa: ANN003
        made = Pipe([*cmd[:-1], "-c:v", "no-such-encoder", cmd[-1]], **k)
        made.stdin = made.proc.stdin = _Refusing(made.stdin)
        return made

    monkeypatch.setattr(util, "os", _windows())
    monkeypatch.setattr(montage, "Pipe", pipe)
    plan = SimpleNamespace(size=(64, 64), W=64, H=64, width=64, height=64, fps=30.0)
    with pytest.raises(RushesError, match="no-such-encoder"):
        montage._encode(plan, iter([b"\0" * 6144] * 3), 3, tmp_path / "out.mp4")


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_clip_whose_pictures_fail_ends_its_encoder_and_tells_the_reason(tmp_path, monkeypatch):
    """ffmpeg went on writing the clip that was to be removed: on Windows "Access is denied" stood in the place of the
    reason, and ffmpeg stayed."""
    from rushes.stages import spokentype as st

    made = []
    real = st.Pipe
    monkeypatch.setattr(st, "Pipe", lambda *a, **k: made.append(real(*a, **k)) or made[-1])

    def colours(_a: int, _b: int, size: tuple[int, int]) -> Iterator[tuple[int, np.ndarray]]:
        yield 0, np.zeros((size[1], size[0], 3), np.uint8)
        raise RuntimeError("the recording could not be decoded")

    ctx = SimpleNamespace(w=lambda rel: tmp_path / rel)
    under = SimpleNamespace(src=(640, 360), fps=25.0, colours=colours)
    with pytest.raises(RuntimeError, match="could not be decoded"):
        st.quick_people(ctx, under, SimpleNamespace(f0=0, f1=5))
    assert made[0].proc.poll() is not None and not list(tmp_path.rglob("*.mkv"))


def test_a_job_that_is_done_is_no_failure_when_its_files_are_in_use(tmp_path, monkeypatch):
    """Two jobs on one recording share its file: the first one could not remove its inputs, and was reported as failed."""
    from rushes import worker as W

    from .test_worker_isolation import WorkerIsolationReq, _run, _worker

    real, refused = W._rmtree, []

    def held(path: Path, **k) -> None:  # noqa: ANN003
        if path.name in ("in", "inputs"):
            refused.append(path)
            raise PermissionError(13, "in use")
        real(path, **k)

    monkeypatch.setattr(W, "_rmtree", held)
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    assert _run(_worker(tmp_path), "0", WorkerIsolationReq())[1].pid == os.getpid()
    assert refused


def test_a_file_in_use_is_not_called_a_missing_right(monkeypatch):
    from rushes import cli

    refused = PermissionError(13, "in use", "C:/takes/one/master.mp4")
    monkeypatch.setattr(cli.sys, "platform", "linux")
    assert "allow this user" in cli._as_error(refused).fix
    monkeypatch.setattr(cli.sys, "platform", "win32")
    said = cli._as_error(refused)
    assert "master.mp4" in said.message and "another program" in said.message and "close the programs" in said.fix


# ------------------------------------------------------------------------------------------------- command lines
@pytest.mark.parametrize(
    ("argv", "misread"),
    [
        (["C:/tools/tool.cmd", "-p", "D:/Films & more"], True),
        (["C:/tools/tool.CMD", "-p", "100%"], True),
        (["C:/tools/tool.cmd", "-p", '{"mcpServers": {"a": ["D:/My films"]}}'], False),
        (["C:/bin/tool.exe", "-p", "D:/Films & more"], False),
    ],
)
def test_a_batch_file_gets_no_sign_it_would_run_as_a_command(monkeypatch, argv, misread):
    monkeypatch.setattr(procs, "WINDOWS", True)
    assert procs.batch_misreads(argv) is misread
    monkeypatch.setattr(procs, "WINDOWS", False)
    assert not procs.batch_misreads(argv)


def test_an_agent_is_not_started_with_such_a_folder(tmp_path, monkeypatch):
    from rushes.agent import AgentSession, get_adapter

    agent = get_adapter("claude-code")
    monkeypatch.setattr(procs, "WINDOWS", True)
    monkeypatch.setattr("rushes.agent.headless.shutil.which", lambda _n: "C:/tools/agent.cmd")
    monkeypatch.setattr(agent, "build_argv", lambda _s, exe: [exe, "--root", "D:/Q&A"])
    monkeypatch.setattr("rushes.agent.headless.procs.popen", lambda *_a, **_k: pytest.fail("it was started"))
    with pytest.raises(RushesError, match="misread a folder name"):
        agent.run(AgentSession(prompt="x", cwd=tmp_path))


def test_the_owners_command_keeps_its_backslashes(monkeypatch):
    from rushes.serve import main

    monkeypatch.setattr(main.shutil, "which", lambda name: name)
    line = r'"C:\My tools\queue.exe" --to C:\takes\new --name="a b"'
    monkeypatch.setattr(main, "os", _windows())
    assert main.runner(line) == [r"C:\My tools\queue.exe", "--to", r"C:\takes\new", "--name=a b"]
    monkeypatch.setattr(main, "os", SimpleNamespace(name="posix"))
    assert main.runner(r"/opt/my\ tools/queue --x '#1'") == ["/opt/my tools/queue", "--x", "#1"]


def test_a_call_too_long_for_a_windows_command_line_is_refused_in_words(monkeypatch):
    from rushes.agent import tools

    quotes = ["rushes", "--do=" + '{"a":"b"}' * 3000]  # 27,000 characters, and 12,000 more once each quote is written as two
    monkeypatch.setattr(tools, "os", _windows())
    with pytest.raises(RushesError, match="too long"):
        tools._check_line(quotes)
    tools._check_line(["rushes", "x" * 27_000])
    monkeypatch.setattr(tools, "os", _windows(name="posix"))
    tools._check_line(quotes)


def test_a_folder_with_a_comma_in_its_name_is_opened_itself(monkeypatch):
    from rushes.serve import app

    opened = []
    monkeypatch.setattr(app.sys, "platform", "win32")
    monkeypatch.setattr(app.os, "startfile", lambda *a: opened.append(a), raising=False)
    app.launch_folder(Path("Films,2026"))
    assert opened == [(Path("Films,2026"), "explore")]


# --------------------------------------------------------------------------------------------- ports and links
def test_two_workers_never_share_one_port(tmp_path):
    from rushes import worker as W

    from .test_worker_isolation import _worker

    first = W.make_server(_worker(tmp_path / "a"), "127.0.0.1", 0)
    try:
        with pytest.raises(OSError):
            W.make_server(_worker(tmp_path / "b"), "127.0.0.1", first.server_address[1])
    finally:
        first.server_close()


def test_windows_is_asked_for_a_port_of_its_own(monkeypatch):
    """There, the option that is right elsewhere lets a second program take the same port."""
    from rushes import worker as W
    from rushes.serve import main

    set_: list[int] = []
    sock = SimpleNamespace(setsockopt=lambda _level, name, _on: set_.append(name), bind=lambda _a: None, listen=lambda _n: None)
    own = getattr(main.socket, "SO_EXCLUSIVEADDRUSE", -5)
    fake = SimpleNamespace(**(vars(main.socket) | {"SO_EXCLUSIVEADDRUSE": own, "socket": lambda *_a: sock}))
    monkeypatch.setattr(main, "socket", fake)
    for name, option in (("nt", own), ("posix", fake.SO_REUSEADDR)):
        monkeypatch.setattr(main, "os", _windows(name=name))
        main.listen("127.0.0.1", 0)
        assert set_.pop() == option and not set_
    assert W._Server.allow_reuse_address == W._SharedServer.allow_reuse_address == (os.name != "nt")


def test_two_studios_never_share_one_port():
    from rushes.serve import main

    first = main.listen("127.0.0.1", 0)
    try:
        with pytest.raises(RushesError, match="cannot bind"):
            main.listen("127.0.0.1", first.getsockname()[1])
    finally:
        first.close()


def test_the_early_captions_need_no_right_to_make_links(sample_run, monkeypatch):
    """Windows gives that right to administrators only: the captions of a new cut never came before the captions step."""
    import json

    from rushes.serve import live_plan

    from .test_live_plan import built, ctx_of

    def refused(*_a, **_k) -> None:  # noqa: ANN002, ANN003
        raise OSError(errno.EPERM, "A required privilege is not held by the client")

    state = json.loads((sample_run.out / "state.json").read_text())
    state["stages"]["captions"]["status"] = "running"
    (sample_run.out / "state.json").write_text(json.dumps(state))
    monkeypatch.setattr(os, "symlink", refused)
    assert built(ctx_of(sample_run))["captions"]["events"]
    assert list((sample_run.out / "work" / live_plan.EARLY).glob("*/work/voice.wav"))
