import contextlib
import io
import json
import os
import shutil
import socket
import sys
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

import pytest

from . import outside, sharding
from .programs import without_agent_programs

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "sample-take"
os.environ.setdefault("RUSHES_QUIET", "1")
# the suite decides the schedule itself (hardware.schedule, --serial): a RUSHES_SERIAL=1 in the shell would turn the
# DAG tests (and the session sample run) serial
os.environ.pop("RUSHES_SERIAL", None)
# CI runs deterministic only: no test probes a developer's local LLM server (tests that want one turn this on and
# start their own fake, tests/fake_llm.py)
os.environ["RUSHES_LLM_DETECT"] = "0"
# nor does `rushes doctor` start the agent programs (claude, codex, ...) a developer has on PATH
os.environ["RUSHES_AGENT_DETECT"] = "0"
# nor do a developer's own device and AI choices (~/.config/rushes/settings.toml) reach a test
os.environ["RUSHES_SETTINGS"] = str(ROOT / "tests" / "no-settings.toml")
# and no test ever asks the real site for shared styles (tests that want a hub start their own, the ``fake_hub`` fixture)
os.environ["RUSHES_HUB_URL"] = "none"
os.environ.pop("RUSHES_HUB_KEY", None)


# the controller of a parallel run does this once; its workers inherit the result
os.environ["PATH"] = without_agent_programs(os.environ.get("PATH", ""))


def _one_math_thread(argv: list[str]) -> None:
    """In a parallel run (-n) every worker gets one processor's worth of the maths libraries' threads. They start one per
    processor each: with four workers on four processors 16 threads then wait for each other in busy loops, which made
    the torch tests more than five times slower. A run without workers, so the time budgets too, keeps them all. The
    libraries read this when they are loaded, so it is set before any of them is."""
    if any(a.startswith("-n") and a not in ("-n0", "-n=0") for a in argv) or os.environ.get("PYTEST_XDIST_WORKER"):
        for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ.setdefault(name, "1")


_one_math_thread(sys.argv[1:])


def _import_every_stage() -> None:
    """Stage modules bind media helpers by name when first imported (``from ..media import probe``). Import them all
    before any test runs: a stage imported for the first time inside a test that monkeypatches ``rushes.media`` would
    keep that fake for the rest of the worker's session (a profile-builder test's fake probe, with no duration, once
    made the shared sample run fail at ingest for every later test on its worker)."""
    from rushes.pipeline import load_stages

    load_stages()


_import_every_stage()


def _import_every_engine() -> None:
    """Every engine of Rushes is registered before any test runs. One that is registered for the first time inside a test
    would go again with that test's stand-ins (``_engines_as_before``) and never come back."""
    from rushes.engines import builtin_ports

    builtin_ports()


_import_every_engine()


@pytest.fixture(autouse=True)
def _engines_as_before():
    """The engines a test registers go when it ends. Where no real person finder can run, ``auto`` takes any engine that is
    registered: a stand-in that one test left behind once cut the subject out of another file's thumbnails."""
    from rushes.engines import PORTS

    before = {family: dict(port._engines) for family, port in PORTS.items()}  # noqa: SLF001
    yield
    for family, port in PORTS.items():
        if family in before and port._engines != before[family]:  # noqa: SLF001
            port._engines.clear()  # noqa: SLF001
            port._engines.update(before[family])  # noqa: SLF001


_LEFT_RUNNING: set[int] = set()  # told once, by the test that left it


@pytest.fixture(autouse=True)
def _no_recorder_left():
    """The thread that measures a run's use of the computer ends with its run. Two that earlier tests had left behind once
    wrote their warnings into another file's test (main, 2027-01-01), which then failed or passed by its timing."""
    yield
    left = [t for t in threading.enumerate() if t.name == "rushes-utilization" and id(t) not in _LEFT_RUNNING]
    for t in left:
        t.join(5)  # a last reading of the graphics card may still be under way
    left = [t for t in left if t.is_alive()]
    _LEFT_RUNNING.update(id(t) for t in left)
    assert not left, "this test left a utilization recorder running: stop it with finish() or disable()"


@pytest.fixture(scope="module")
def look_media(tmp_path_factory):
    """One clip store per pytest session, shared by workers and inherited by spawned readers."""
    import cv2

    root = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        root = root.parent
    threads = cv2.getNumThreads()
    with pytest.MonkeyPatch.context() as mp:
        folder = root / "look-media"
        mp.setenv("RUSHES_LOOK_SET", str(folder))
        # The readers already run in parallel. Avoid a second pool per worker.
        cv2.setNumThreads(1)
        try:
            yield folder
        finally:
            cv2.setNumThreads(threads)


@pytest.fixture
def sample_take(tmp_path: Path) -> Path:
    d = tmp_path / "take"
    d.mkdir()
    for f in ("take.mp4", "transcript.json"):
        shutil.copy(SAMPLE / f, d / f)
    return d


def _part_name(dst: Path) -> Path:
    """A scratch name beside ``dst`` (same directory, so os.replace is atomic) that keeps its extension for ffmpeg."""
    return dst.with_name(f".{dst.stem}.{os.getpid()}.part{dst.suffix}")


def atomic_copy(src: Path, dst: Path) -> Path:
    """Copy ``src`` to ``dst`` so a reader sees either nothing or the whole file, never a prefix."""
    part = _part_name(dst)
    try:
        shutil.copy(src, part)
        os.replace(part, dst)
    finally:
        part.unlink(missing_ok=True)
    return dst


def atomic_ffmpeg(dst: Path, *args, input: bytes | None = None) -> Path:  # noqa: A002
    """Run ffmpeg writing ``dst`` through a temp name in the same directory, then os.replace() it into place, so no
    test (or ingest) ever probes a half-written container. ``args`` are the ffmpeg arguments up to the output file;
    ``input`` is fed to ffmpeg's stdin."""
    import subprocess

    part = _part_name(Path(dst))
    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", *map(str, args), str(part)],
            check=True,
            capture_output=True,
            input=input,
        )
        os.replace(part, dst)
    finally:
        part.unlink(missing_ok=True)
    return Path(dst)


@pytest.fixture(scope="session")
def session_clip(tmp_path_factory):
    """Encode fixed inputs once, including across workers. Tests may overwrite their copies."""
    import hashlib

    from rushes.cache import file_lock

    root = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        root = root.parent

    def make(dst: Path, *args):
        key = hashlib.sha256(json.dumps(list(map(str, args))).encode()).hexdigest()
        src = root / "clips" / (key + dst.suffix)
        with file_lock(src.with_suffix(".lock")):
            if not src.exists():
                atomic_ffmpeg(src, *args)
        return atomic_copy(src, dst)

    return make


def pid_alive(pid: int) -> bool:
    """Whether process ``pid`` runs. On Windows ``os.kill(pid, 0)`` is a Ctrl+C, not a question, so ask for a handle."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: it has not ended
    finally:
        kernel.CloseHandle(handle)


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


os.environ.setdefault("RUSHES_VALIDATE_ARTIFACTS", "1")  # CI validates every artifact write

_REAL_MODELS = None  # the developer's model store, kept for `slow` tests (they skip when a model is missing)
_REAL_HYPERFRAMES = None  # the developer's pinned HyperFrames install, kept for `node` tests (they skip without it)


@pytest.fixture(autouse=True)
def _isolated_user_cache(tmp_path, monkeypatch, request):
    """Every test gets its own user cache (range cache, encoder probe) and an empty model store, so no test reads or
    fills the developer's ~/.cache/rushes. `slow` tests keep the real model store: they exist to run real models."""
    global _REAL_MODELS, _REAL_HYPERFRAMES
    if _REAL_MODELS is None:
        from rushes.models import models_dir
        from rushes.tools import install_dir

        _REAL_MODELS = str(models_dir())
        _REAL_HYPERFRAMES = str(install_dir())
    # a developer's remote worker (RUSHES_REMOTE_URL, _TOKEN, _WAKE, ...) never reaches a test: tests that want one
    # start their own and set the variables themselves
    for k in [k for k in os.environ if k.startswith("RUSHES_REMOTE_")]:
        monkeypatch.delenv(k)
    from rushes.engines.remote import reset_clients

    reset_clients()  # shared per-URL clients keep their health answer for the process: never across tests
    from rushes.llm import reset_probes

    reset_probes()  # cached local-LLM endpoint answers never cross tests either
    monkeypatch.setenv("RUSHES_LLM_DETECT", "0")
    monkeypatch.setenv("RUSHES_AGENT_DETECT", "0")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "user-cache"))
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "settings.toml"))
    monkeypatch.setenv("RUSHES_LEASE_DIR", str(tmp_path / "leases"))  # never the developer's real GPU lease
    real = request.node.get_closest_marker("slow") is not None
    monkeypatch.setenv("RUSHES_MODELS", _REAL_MODELS if real else str(tmp_path / "models"))
    if request.node.get_closest_marker("node") is not None:
        monkeypatch.setenv("RUSHES_HYPERFRAMES_DIR", str(_REAL_HYPERFRAMES))
    else:
        monkeypatch.setenv("RUSHES_HYPERFRAMES_DIR", str(tmp_path / "no-hyperframes"))
        monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "user-data"))  # no private Node of the developer's


@pytest.fixture(scope="session", autouse=True)
def _one_sound_pack(tmp_path_factory):
    """The built-in sounds are drawn once per session: 2 to 4 seconds, in every test that makes sound, since each has an
    empty user cache. A test's cache still gets files of its own, and whoever names a folder (the tests of the pack
    itself do) still has them drawn there."""
    from rushes.audio import soundpack
    from rushes.cache import file_lock

    root = tmp_path_factory.getbasetemp()
    root = root.parent if os.environ.get("PYTEST_XDIST_WORKER") else root
    draw = soundpack.materialise

    def materialise(folder: Path | None = None) -> Path:
        mine = soundpack.pack_dir()
        if folder is None and not mine.exists():
            drawn = draw(root / "sound")
            mine.parent.mkdir(parents=True, exist_ok=True)
            with file_lock(mine.with_name(".copy.lock")):  # two steps of one run ask at once
                if not mine.exists():
                    part = mine.with_name(".copy")
                    shutil.copytree(drawn, part)
                    part.rename(mine)
        return draw(folder)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(soundpack, "materialise", materialise)
        yield


@pytest.fixture
def subprocess_sounds(_isolated_user_cache):
    """Child interpreters cannot see the session patch. Give them their private pack before launch."""
    from rushes.audio import soundpack

    return soundpack.materialise()


@pytest.fixture
def fake_store(monkeypatch: pytest.MonkeyPatch):
    """Never touch the test runner's own credentials."""
    from rushes import credential_store, hub, hub_credentials

    values = {}

    def access(action, name, value="", *, unlock=False):
        if action == "write":
            values[name] = value
        if action == "delete":
            values.pop(name, None)
        return values.get(name, "")

    monkeypatch.setattr(credential_store, "access", access)
    monkeypatch.setattr(hub_credentials, "_MEMORY", {})
    monkeypatch.setattr(hub_credentials, "_SESSIONS", {})
    monkeypatch.setattr(hub, "_LOCKED", set())
    monkeypatch.setattr(hub, "_rests", {})
    return values


@pytest.fixture
def fake_hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_store):
    """A hub on loopback with one style in it, a signed-in-to-nothing person and an empty profiles folder."""
    pytest.importorskip("cryptography", exc_type=ImportError)
    from tests.hub_fake import FakeHub

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    (tmp_path / "home" / ".config" / "rushes" / "profiles").mkdir(parents=True)
    hub = FakeHub(tmp_path)
    monkeypatch.setenv("RUSHES_HUB_URL", hub.url)
    monkeypatch.setenv("RUSHES_HUB_KEY", hub.public)
    hub.add()
    yield hub
    hub.close()


@pytest.fixture
def ctx_factory(tmp_path: Path):
    """A Ctx on a bare profile holding only the given flat keys (plus hardware.accel and plugins.allow)."""
    from rushes.pipeline import Ctx
    from rushes.profiles import Profile

    def make(**values):
        prof = Profile(name="t", path=tmp_path / "t.toml", values={"hardware.accel": "auto", "plugins.allow": [], **values})
        take = tmp_path / "take"
        take.mkdir(exist_ok=True)
        return Ctx(take=take, outdir=take / "_rushes" / "t", profile=prof)

    return make


def heard_voice(path: Path, seconds: float = 1.0) -> None:
    """A stand-in ``voice.wav`` with something on it, for a test that fakes the recogniser: transcribe never gives a
    silent track to one."""
    import numpy as np
    import soundfile as sf

    t = np.arange(int(16000 * seconds)) / 16000
    sf.write(path, (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), 16000)


# ------------------------------------------------------------------------------------------------ one sample-take run
# The CC0 sample take goes through every stage once per test session (once per xdist worker group: the first worker
# builds it under a file lock, the others reuse it). Tests get a private copy of the take and its run folder, so they
# may re-run, corrupt or re-gate it freely. The run happens with the network blocked (every socket connect is recorded)
# and an empty model store, so it also proves `rushes run` never downloads.
SAMPLE_ARGS = [
    "--profile",
    "talking-head",
    "--hardware",
    "cpu",
    "--set",
    "render.width=640",
    "--set",
    "render.height=360",
    # The shared empty-model fixture exercises the classic fast path; presenter-finish stages have their own model tests.
    "--set",
    "matte.enabled=false",
    "--set",
    "skin.enabled=false",
    "--set",
    "bokeh.enabled=false",
]
# Keep every stage and the entire recording in integration tests that compare decisions, not delivery resolution.
SMALL_VIDEO = {"render": (320, 180), "shorts": (180, 320), "thumbnails": (480, 270)}
SMALL_SET = [f"{part}.{key}={v}" for part, size in SMALL_VIDEO.items() for key, v in zip(("width", "height"), size)]

# SAMPLE_ARGS' --set values, for `load(..., overrides=SAMPLE_SET)`: tests that rebuild the sample run's profile in process
# (a second, cached run; a draft beside it) must use these, or their stage keys differ from the session run's.
SAMPLE_SET = [v for k, v in zip(SAMPLE_ARGS, SAMPLE_ARGS[1:]) if k == "--set"]


@dataclass
class SampleRun:
    take: Path  # the take folder (take.mp4, transcript.json)
    out: Path  # its run folder, every stage done
    rc: int  # exit code of the session's `rushes run --json`
    envelope: dict  # its JSON envelope
    network: list[str]  # socket calls attempted during that run (must stay empty)
    seconds: float = 0.0  # wall time of that run
    base: Path | None = None  # the copy's root: session.json and access.json (what each stage read and wrote)


def _blocked(calls: list[str]):
    """Refuse and record every connection. A thread an earlier test left behind may still call its own test server on
    this computer; that is refused too but is no attempt of the run. Any other address counts, whoever asks."""
    older = set(threading.enumerate()) - {threading.current_thread()}

    def refuse(name):
        def f(*a, **k):
            target = a[1:2] if name == "connect" else a[:1]
            if threading.current_thread() in older and any(h in repr(target) for h in ("'127.0.0.1'", "'localhost'", "'::1'")):
                raise OSError("network blocked by the test session")
            calls.append(f"{name}{a[1:2] if name == 'connect' else a[:1]}")
            raise OSError("network blocked by the test session")

        return f

    return refuse


PHONE_TAGS = {"artist": "Invented Owner", "comment": "Invented Phone at +12.3456-098.7654/"}


def _forget_fake_tools() -> None:
    """A test without ffmpeg, or with a fake one, leaves its version in this process (`tool_fingerprint` asks once), and
    every step of the sample run would count as out of date."""
    from rushes.pipeline import tool_fingerprint

    tool_fingerprint.cache_clear()


def _build_sample_run(base: Path) -> None:
    from rushes.cli import main

    from .access_recorder import recording

    _forget_fake_tools()
    take = base / "take"
    take.mkdir(parents=True)
    atomic_copy(SAMPLE / "transcript.json", take / "transcript.json")
    # as from a phone: an (invented) position and owner in the file, which nothing in out/ may repeat (test_e2e.py)
    tags = [x for k, v in PHONE_TAGS.items() for x in ("-metadata", f"{k}={v}")]
    atomic_ffmpeg(take / "take.mp4", "-i", SAMPLE / "take.mp4", "-map", "0", "-c", "copy", *tags)
    calls: list[str] = []
    refuse = _blocked(calls)
    buf = io.StringIO()
    with pytest.MonkeyPatch.context() as mp, contextlib.redirect_stdout(buf):
        mp.setenv("RUSHES_MODELS", str(base / "models"))  # an empty model store: nothing may be fetched
        mp.setenv("RUSHES_CACHE", str(base / "usercache"))
        mp.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")
        mp.setattr(socket.socket, "connect", refuse("connect"))
        mp.setattr(socket.socket, "connect_ex", refuse("connect_ex"))
        mp.setattr(socket, "create_connection", refuse("create_connection"))
        mp.setattr(socket, "getaddrinfo", refuse("getaddrinfo"))
        t0 = time.perf_counter()
        with recording(base / "out") as access:  # ADR 0020: the declarations are checked against this
            rc = main(["run", str(take), *SAMPLE_ARGS, "--out", str(base / "out"), "--json"])
        seconds = time.perf_counter() - t0
    info = {"rc": rc, "envelope": json.loads(buf.getvalue()), "network": calls, "seconds": seconds}
    (base / "access.json").write_text(json.dumps(access, indent=1))
    (base / "session.json").write_text(json.dumps(info))


def _chmod_tree(root: Path, writable: bool) -> None:
    """Make a tree read-only (the session base: no test may change it) or writable again (a test's private copy)."""
    for d, dirs, files in os.walk(root):
        for name in [*dirs, *files]:
            p = Path(d) / name
            if not p.is_symlink():
                p.chmod((p.stat().st_mode | 0o200) if writable else (p.stat().st_mode & ~0o222))
    root.chmod((root.stat().st_mode | 0o200) if writable else (root.stat().st_mode & ~0o222))


@pytest.fixture(scope="session")
def _sample_run_base(tmp_path_factory) -> Path:
    if not has_ffmpeg():
        pytest.skip("needs ffmpeg")
    root = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        root = root.parent  # shared by every worker of this session
    base = root / "sample-run"
    from rushes.cache import file_lock

    with file_lock(root / "sample-run.lock"):
        failed = root / "sample-run.failed"
        if not (base / "session.json").exists() and not failed.exists():
            shutil.rmtree(base, ignore_errors=True)
            try:
                _build_sample_run(base)
            except BaseException:  # the marker stops every other worker from building (and failing) it again
                failed.write_text(traceback.format_exc())
                raise
            _chmod_tree(base, writable=False)
        if failed.exists():
            pytest.fail(f"the session's sample-take run failed to build:\n{failed.read_text()}", pytrace=False)
    return base


@pytest.fixture
def sample_run(_sample_run_base, tmp_path, monkeypatch) -> SampleRun:
    """A private copy of the session's finished sample-take run (take folder + run folder, mtimes kept), with the same
    empty model store and user cache settings, so re-running a stage sees the engines the session run saw."""
    _forget_fake_tools()
    dst = tmp_path / "sample"
    shutil.copytree(_sample_run_base, dst, symlinks=True, ignore=shutil.ignore_patterns("usercache", "models", "*.lock"))
    _chmod_tree(dst, writable=True)
    monkeypatch.setenv("RUSHES_MODELS", str(dst / "models"))
    monkeypatch.setenv("RUSHES_CACHE", str(dst / "usercache"))
    info = json.loads((dst / "session.json").read_text())
    return SampleRun(dst / "take", dst / "out", info["rc"], info["envelope"], info["network"], info["seconds"], dst)


@pytest.fixture
def share_run(tmp_path_factory):
    """``share_run(name, run, make)``: what ``make()`` does to the private ``run`` (a `sample_run`) and returns (JSON),
    done once per test session. Every other test that asks for ``name`` gets a copy of the result in its own ``run``, so
    it may change it freely, as with the sample run itself."""
    from rushes.cache import file_lock

    root = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        root = root.parent

    def share(name: str, run: SampleRun, make):
        kept = root / f"shared-{name}"
        with file_lock(root / f"shared-{name}.lock"):
            if not (kept / "said.json").exists():
                shutil.rmtree(kept, ignore_errors=True)  # a copy that was cut short
                said = make()
                shutil.copytree(run.base, kept / "run", symlinks=True, ignore=shutil.ignore_patterns("*.lock"))
                (kept / "said.json").write_text(json.dumps(said))
                return said
        shutil.rmtree(run.base)
        shutil.copytree(kept / "run", run.base, symlinks=True)
        return json.loads((kept / "said.json").read_text())

    return share


# ------------------------------------------------------------------------------------- who reads outside the package
# tests/outside.py: a pull request that changes only the documents, the page or the desktop app runs only the test files
# that read there. A file that does and is not listed fails, here and on every pull request.
_watch = outside.Watch(ROOT)
if os.name != "nt":
    _watch.start()


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector):
    file = _file(collector) if isinstance(collector, pytest.Module) else None
    before, _watch.at = _watch.at, file
    try:
        report = yield
    finally:
        _watch.at = before
    if file and (found := _watch.undeclared(file)):
        report.outcome, report.longrepr = "failed", outside.complaint(file, found)
    return report


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item):
    _watch.begin(_file(item))
    return (yield)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item):
    try:
        return (yield)
    finally:
        _watch.at = None
        if found := _watch.undeclared(_file(item)):
            pytest.fail(outside.complaint(_file(item), found), pytrace=False)


@pytest.hookimpl(wrapper=True)
def pytest_collection_modifyitems(config, items):
    """CI sharding without a plugin: RUSHES_TEST_SHARD="2/3" keeps only the second of three deterministic slices, whole
    files each, balanced by measured times (tests/sharding.py) of the tests that run, so after -m has chosen. Every test
    lands in exactly one shard; unset = run everything. With several workers the slow tests come first, so no worker is
    left alone with one at the end."""
    every = [i.nodeid for i in items]
    result = yield
    known = sharding.times()
    if spec := os.environ.get("RUSHES_TEST_SHARD", ""):
        index, count = (int(x) for x in spec.split("/"))
        assert 1 <= index <= count, f"RUSHES_TEST_SHARD={spec!r}"
        extra = float(os.environ.get("RUSHES_TEST_FIRST_SHARD_EXTRA_S") or 0)
        owner = sharding.split(sharding.costs(every, [i.nodeid for i in items], known), count, extra)
        keep, deselected = [], []
        for i in items:
            (keep if owner[_file(i)] == index - 1 else deselected).append(i)
        config.hook.pytest_deselected(items=deselected)
        items[:] = keep
    workers = int(os.environ.get("PYTEST_XDIST_WORKER_COUNT") or 1)
    if workers > 1 and config.getoption("dist", "no") == "worksteal":
        tests = [(i.nodeid, frozenset(getattr(i, "fixturenames", ()))) for i in items]
        items[:] = [items[k] for k in sharding.order(tests, workers, known["slow"])]
    return result


def _file(item) -> str:
    return item.nodeid.split("::")[0]


@pytest.fixture
def cleared(ctx_factory):
    """A run bound for disclosure checks (rushes.disclosure) whose transcript is clean: remote model calls may go."""
    from rushes.artifacts import write_artifact
    from rushes.disclosure import bound

    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    write_artifact(ctx.w("sentences.json"), "sentences", [{"id": 0, "t0": 0.0, "t1": 1.0, "text": "a clean line"}])
    with bound(ctx):
        yield ctx


def answer(ask: dict, why: str = "", **more) -> dict:
    """What a step says about one approved item (``pins.record``): why it is not there, or nothing."""
    return {"key": ask["key"], "id": ask.get("id", ""), "why": why, **more}


def became(row: dict) -> str:
    """What such an answer comes to."""
    return "not_possible" if row["why"] else "adjusted" if row.get("note") else "followed"


def preview(beats: list[dict], rows: list[dict], clips: dict, fps: float = 30) -> list[dict]:
    """The pictures of these parts as ``rushes storyboard view`` gives them (``as_made``)."""
    from types import SimpleNamespace

    from rushes.storyboard import as_made, steer

    parts = [{"id": b["id"], "n": k, "join": "cut", **r} for k, (b, r) in enumerate(zip(beats, rows), 1)]
    by_id = {b["id"]: b for b in beats}
    length = lambda name: (clips.get(name) or {}).get("seconds")  # noqa: E731
    doc = {"laid": as_made.laid(as_made._pictures(parts, by_id, length, fps, lambda p, what: None), fps)}
    table = SimpleNamespace(doc=doc, beats=by_id)
    return [pic for p in parts for pic in steer._laid(table, p, clips, False)]
