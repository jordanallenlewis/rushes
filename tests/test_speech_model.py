"""The speech model: offered before it is needed, fetched where it can be watched, and named plainly when it cannot come."""

from __future__ import annotations

import errno
import hashlib
import importlib.machinery
import json
import re
import socket
import sys
import threading
import time
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from rushes import copies, models, profiles, readiness
from rushes import speech_model as S
from rushes.contract import RushesError
from rushes.engines.asr import ASR, MODEL_REVISIONS, AsrReq
from rushes.engines.ports import EngineCtx, EngineError
from tests.test_storyboard_read import _clip

from .conftest import has_ffmpeg

hub = pytest.importorskip("huggingface_hub")
for _part_of in ("constants", "errors"):
    pytest.importorskip(f"huggingface_hub.{_part_of}")
REFUSED = "Got: ProxyError: 403 Forbidden for url https://hub.example/api/models"
WEIGHTS = bytes(range(256)) * 8192  # 2 MB
SMALL = {"config.json": b"{}", "tokenizer.json": b"{}", "vocabulary.txt": b"a\n"}


def _prof(**values):
    return SimpleNamespace(get=lambda k, d=None: values.get(k, d))


EN, DE = _prof(), _prof(**{"transcribe.language": "de"})


@pytest.fixture(autouse=True)
def here(tmp_path, monkeypatch):
    """faster-whisper is installed, no other recogniser and no other computer; the model folder is empty."""
    fake = types.ModuleType("faster_whisper")
    fake.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path / "models"))
    for name in ("RUSHES_WHISPER_MODEL", "RUSHES_WHISPER_BIN", "RUSHES_REMOTE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("rushes.stages.transcribe._a_worker", lambda: False)
    monkeypatch.setattr(hub.constants, "HF_HUB_OFFLINE", False)
    monkeypatch.setattr(hub.constants, "HF_HUB_CACHE", str(tmp_path / "hub"))
    files = tuple((name, len(data), hashlib.sha256(data).hexdigest()) for name, data in {**SMALL, S.BIG: WEIGHTS}.items())
    for name in ("small", "small.en"):
        monkeypatch.setitem(S.PACKAGES, name, (MODEL_REVISIONS[name], files))
    monkeypatch.setattr(S, "WAIT_S", 0.01)
    return fake


def _put(root: Path, model: str, names=(*SMALL, S.BIG)) -> Path:
    folder = root / f"models--{S.repo_of(model).replace('/', '--')}" / "snapshots" / MODEL_REVISIONS[model]
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(SMALL.get(name, WEIGHTS))
    return folder


# ------------------------------------------------------------------------------------------------------------- the state
def test_the_state_follows_the_recogniser_that_will_run(tmp_path, monkeypatch):
    assert S.state(EN) == {"state": "missing", "size": S.SIZES["small.en"], "name": "English speech model"}
    with monkeypatch.context() as m:  # whisper.cpp with its own model file
        (tmp_path / "ggml.bin").write_bytes(b"x")
        m.setenv("RUSHES_WHISPER_MODEL", str(tmp_path / "ggml.bin"))
        m.setattr("rushes.stages.transcribe.which", lambda name: "/bin/true")
        assert S.state(EN)["state"] == "ready"
    with monkeypatch.context() as m:
        m.setattr("rushes.stages.transcribe.faster_whisper_here", lambda: False)
        m.setattr("rushes.stages.transcribe.asr_engine", lambda ctx, sidecar=True: "none")
        assert S.state(EN)["state"] == "none"
        m.setattr("rushes.stages.transcribe._a_worker", lambda: True)
        assert S.state(EN)["state"] == "ready"
    folder = tmp_path / "own-model"
    folder.mkdir()
    assert S.state(_prof(**{"transcribe.model": str(folder)}))["state"] == "missing"
    for file, body in {**SMALL, S.BIG: WEIGHTS}.items():
        (folder / file).write_bytes(body)
    assert S.state(_prof(**{"transcribe.model": str(folder)}))["state"] == "ready"
    _put(tmp_path / "models", "small.en", names=(*SMALL,))  # without the weights it is not there
    assert S.state(EN)["state"] == "missing" and not readiness.speech_cached()
    _put(tmp_path / "models", "small.en")
    assert S.state(EN)["state"] == "ready" and readiness.speech_cached("small.en")
    assert not readiness.speech_cached()
    auto = _prof(**{"transcribe.language": "auto"})
    assert S.state(auto)["size"] == readiness.speech_part()["size"] == S.SIZES["small"]
    _put(tmp_path / "models", "small")
    assert readiness.speech_cached() and S.state(auto)["state"] == "ready"


def test_the_language_decides_which_model(tmp_path):
    _put(tmp_path / "models", "small.en")
    assert S.state(EN)["state"] == "ready"
    assert S.state(DE) == {"state": "missing", "size": S.SIZES["small"], "name": "Speech model"}
    turbo = _prof(**{"transcribe.model": "large-v3-turbo"})
    assert S.state(turbo)["size"] == S.SIZES["large-v3-turbo"]
    assert S.state(_prof(**{"transcribe.model": "somebody/a-model"}))["size"] is None
    assert set(S.SIZES) == set(MODEL_REVISIONS)


def test_the_pinned_models_are_where_the_recogniser_looks(monkeypatch):
    monkeypatch.delitem(sys.modules, "faster_whisper")
    known = pytest.importorskip("faster_whisper.utils")._MODELS
    for name in MODEL_REVISIONS:
        ours, theirs = S.repo_of(name), known[name]
        assert ours == theirs, name


def test_a_transcript_in_the_folder_needs_no_model(tmp_path):
    take = tmp_path / "take"
    take.mkdir()
    assert S.state(EN, take)["state"] == "missing"  # nothing in it yet: offered
    (take / "a.mp4").write_bytes(b"x")
    assert S.state(EN, take)["state"] == "missing"
    for name in ("transcript.json", "words.json", "transcript.srt", "transcript.vtt", "a.srt", "a.vtt", "a.json"):
        (take / name).write_text("x")
        assert S.state(EN, take)["state"] == "ready", name
        (take / name).unlink()
    (take / "transcript.srt").write_text("x")
    (take / "b.mp4").write_bytes(b"x")  # the storyboard cannot tell which of two recordings it belongs to
    assert S.state(EN, take)["state"] == "missing"
    (take / "a.srt").write_text("x")
    (take / "b.vtt").write_text("x")
    assert S.state(EN, take)["state"] == "ready"


def test_the_state_opens_no_connection(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a connection")

    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    S.state(EN)
    began = time.perf_counter()
    for _ in range(20):
        S.state(EN)
    assert (time.perf_counter() - began) / 20 < 0.1


# ---------------------------------------------------------------------------------------------------------- the download
@pytest.fixture
def server(monkeypatch):
    """A hub on this computer: ``ask`` holds the range of every request, ``pace`` waits before each 64 KB, ``cut`` ends the
    next answers early, ``code`` refuses, ``body`` is what it sends."""
    own = SimpleNamespace(
        ask=[],
        pace=lambda sent: None,
        cut=[],
        code=0,
        body=WEIGHTS,
        small=[],
        revisions=[],
        helpers=dict(SMALL),
        refused=False,
        names=[],
    )

    class Answer(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            repo, path = self.path.lstrip("/").split("/resolve/")
            revision, name = path.split("/")
            assert "Authorization" not in self.headers
            own.names.append(name)
            if name != S.BIG:
                own.small.append(revision)
                if own.refused:
                    self.send_error(403)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(own.helpers[name])))
                self.end_headers()
                self.wfile.write(own.helpers[name])
                return
            own.revisions.append((repo, revision))
            own.ask.append(self.headers.get("Range"))
            if own.code:
                self.send_error(own.code)
                return
            at = int(re.findall(r"\d+", self.headers["Range"])[0]) if self.headers.get("Range") else 0
            self.send_response(206 if at else 200)
            self.send_header("Content-Length", str(len(own.body) - at))
            self.end_headers()
            end = own.cut.pop(0) if own.cut else len(own.body)
            try:
                for k in range(at, end, 65536):
                    own.pace(k)
                    self.wfile.write(own.body[k : min(end, k + 65536)])
            except OSError:
                pass

    original = S.entry

    def local(model):
        record = original(model)
        for f in record["files"]:
            assert f["url"].startswith("https://huggingface.co/")
            f["url"] = f["url"].replace("https://huggingface.co", f"http://127.0.0.1:{web.server_port}")
        return record

    web = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
    web.daemon_threads = True
    threading.Thread(target=web.serve_forever, daemon=True).start()
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.setenv(name, "127.0.0.1")
    monkeypatch.setattr(S, "entry", local)
    yield own
    web.shutdown()
    web.server_close()


def _until(what, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := what():
            return got
        time.sleep(0.01)
    raise AssertionError("it did not come to that")


def _ended(fetch, prof=EN):
    return _until(lambda: (v := fetch.view(prof))["state"] != "downloading" and v)


def _part(tmp_path) -> Path | None:
    return next(iter((tmp_path / "models").rglob(S.BIG + ".part")), None)


def test_a_download_makes_the_model_ready(tmp_path, server):
    fetch = S.Fetch()
    assert fetch.start(EN)["state"] in ("downloading", "ready")
    assert _ended(fetch)["state"] == "ready"
    pin = MODEL_REVISIONS["small.en"]
    assert server.revisions == [("Systran/faster-whisper-small.en", pin)] and server.small == [pin] * len(SMALL)
    assert server.names == [*SMALL, S.BIG]
    folder = tmp_path / "models" / S.entry("small.en")["id"]
    assert folder == S.verified_path("small.en")
    assert not list(folder.glob("*.part*"))
    assert (folder / S.BIG).read_bytes() == WEIGHTS and _part(tmp_path) is None
    assert fetch.start(EN)["state"] == "ready" and len(server.ask) == 1


def test_the_progress_moves_and_stop_stops(tmp_path, server):
    go = threading.Event()
    server.pace = lambda sent: time.sleep(0.02) if sent < 1 << 20 else go.wait(30)  # then the line goes quiet
    fetch = S.Fetch()
    fetch.start(EN)
    seen = {_until(lambda n=n: (v := fetch.view(EN)).get("done", 0) > n and v["done"]) for n in (0, 200_000, 600_000)}
    assert len(seen) == 3
    _until(lambda: fetch.view(EN).get("done", 0) >= 1 << 20)
    time.sleep(1.0)
    view = fetch.view(EN)
    assert view["total"] == len(WEIGHTS) + sum(map(len, SMALL.values())) and view["left"] > 0
    thread = fetch._job.thread
    began = time.monotonic()
    fetch.stop()
    assert time.monotonic() - began < 2 and not thread.is_alive()
    assert fetch.view(EN)["state"] == "missing"
    assert _part(tmp_path).read_bytes() == WEIGHTS[: 1 << 20]
    go.set()


def test_the_next_try_goes_on_where_it_stopped(tmp_path, server):
    server.cut = [1 << 20]  # the line drops half way; it goes on by itself
    fetch = S.Fetch()
    fetch.start(EN)
    assert _ended(fetch)["state"] == "ready" and server.ask == [None, f"bytes={1 << 20}-"]
    # and what an earlier program left behind is used as well
    done = next((tmp_path / "models").rglob(S.BIG))
    record = S.entry("small.en")
    part = done.rename(done.with_suffix(".bin.part"))
    models._identity(part).write_text(models._pin(record, record["files"][-1]))
    with open(_part(tmp_path), "r+b") as f:
        f.truncate(1000)
    assert S.remaining("small.en") == len(WEIGHTS) - 1000
    again = S.Fetch()
    again.start(EN)
    assert _ended(again)["state"] == "ready" and server.ask[-1] == "bytes=1000-"
    assert done.read_bytes() == WEIGHTS


def test_a_wrong_file_is_never_used(tmp_path, server):
    server.body = b"x" * len(WEIGHTS)
    fetch = S.Fetch()
    fetch.start(EN)
    view = _ended(fetch)
    assert (view["state"], view["reason"], view["message"]) == ("failed", "other", S.OTHER)
    assert _part(tmp_path) is None and not list((tmp_path / "models").rglob(S.BIG))


def test_pressing_twice_is_one_download(server):
    go = threading.Event()
    server.pace = lambda sent: go.wait(10)
    fetch = S.Fetch()
    assert fetch.start(EN)["state"] == "downloading"
    thread = fetch._job.thread
    assert fetch.start(EN)["state"] == "downloading" and fetch._job.thread is thread
    other = fetch.start(DE)  # another project in another language
    assert other["state"] == "failed" and other["message"] == S.ANOTHER and fetch.view(DE)["state"] == "missing"
    go.set()
    assert _ended(fetch)["state"] == "ready" and len(server.ask) == 1 and len(server.revisions) == 1


def _plain(text: str) -> None:
    assert not re.search(r"\d{3}\b(?! MB)|https?:|Forbidden|Error|hub", text), text
    assert "Your footage is safe" in text


@pytest.mark.parametrize("where", ["helper", "file", "offline"])
def test_a_refused_connection_is_told_in_plain_words(monkeypatch, server, where):
    if where == "helper":
        server.refused = True
    elif where == "file":
        server.code = 403
    else:
        monkeypatch.setattr(hub.constants, "HF_HUB_OFFLINE", True)
    fetch = S.Fetch()
    fetch.start(EN)
    view = _ended(fetch)
    assert (view["state"], view["reason"], view["message"]) == ("failed", "network", S.NO_NETWORK)
    _plain(view["message"])
    assert len(re.findall(r"[.!?]", view["message"])) == 1
    if where == "offline":
        assert not server.revisions and not server.ask
    server.code = 0
    if where == "file":  # and it can be tried again
        fetch.start(EN)
        assert _ended(fetch)["state"] == "ready"


def test_a_full_disk_says_how_much_room_it_needs(monkeypatch, server):
    monkeypatch.setattr(copies, "disk_room", lambda path: (1_500_000, 500_000))
    fetch = S.Fetch()
    fetch.start(EN)
    view = _ended(fetch)
    assert view["reason"] == "disk" and "It needs 3 MB. You can free at least 2 MB" in view["message"]
    assert not server.ask and not server.small
    _plain(view["message"])


def test_speech_reports_the_space_needed_for_a_small_remainder(monkeypatch):
    monkeypatch.setattr(copies, "disk_room", lambda _: (400, 2000))
    assert "100 bytes" in S._no_room(500)


def test_a_full_disk_is_recognised_without_quota_support(monkeypatch):
    monkeypatch.delattr(errno, "EDQUOT", raising=False)
    assert S._why(OSError(errno.ENOSPC, "full")) == "disk"


# ---------------------------------------------------------------------------------------------------- where it is needed
@pytest.fixture
def refused(here, monkeypatch, tmp_path):
    """The recogniser is asked to load a model it cannot get."""
    _put(tmp_path / "models", "small.en")
    _put(tmp_path / "models", "small")  # new projects detect the spoken language
    monkeypatch.setattr(models, "fetch", lambda *a, **k: pytest.fail("no network"))
    tried = []

    class WhisperModel:
        def __init__(self, *a, **k):
            tried.append(k["device"])
            raise hub.errors.LocalEntryNotFoundError(REFUSED)

    here.WhisperModel = WhisperModel
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda wav: [(0.0, 3.0)])
    monkeypatch.setattr("rushes.engines.asr.cuda_devices", lambda: 0)
    return tried


@pytest.mark.parametrize(
    ("error", "says"),
    [
        (hub.errors.LocalEntryNotFoundError(REFUSED), S.NO_NETWORK),
        (hub.errors.OfflineModeIsEnabled(REFUSED), S.NO_NETWORK),
        (ConnectionResetError(REFUSED), S.NO_NETWORK),
        (OSError(errno.ENOSPC, "No space left on device"), "There is not enough room for the speech model."),
        (RuntimeError("CUDA failed with error out of memory"), None),
        (ValueError("Invalid model size"), None),
    ],
)
def test_the_recogniser_names_the_missing_model(here, monkeypatch, tmp_path, error, says):
    def load(*a, **k):
        raise error

    _put(tmp_path / "models", "small.en")
    here.WhisperModel = type("WhisperModel", (), {"__init__": load})
    sf.write(tmp_path / "v.wav", np.zeros(1600, np.float32), 16000)
    with pytest.raises(Exception) as e:  # noqa: PT011 - which one is what is asked
        ASR.engines()["asr/faster-whisper"].fn(
            AsrReq(tmp_path / "v.wav", "small.en"), EngineCtx("cpu", tmp_path, {}, lambda m: None)
        )
    if says is None:
        assert e.value is error
        return
    assert isinstance(e.value, EngineError) and says in e.value.message and e.value.fix and not e.value.fallback
    assert e.value.envelope_kind == "missing_tool" and e.value.cause == S.REASON
    _plain(e.value.message)


def test_a_storyboard_is_not_made_without_its_words(tmp_path, monkeypatch, capsys, refused):
    from rushes.cli import main

    logged = []
    monkeypatch.setattr(S, "log", logged.append)

    take = tmp_path / "take"
    take.mkdir()
    _clip(take / "a.mp4")
    _clip(take / "b.mp4")
    assert main(["storyboard", "make", str(take), "--sketch", "--json"]) != 0
    out = capsys.readouterr().out
    error = json.loads(out)["error"]
    assert (error["kind"], error["reason"], error["message"], error["fix"]) == (
        "missing_tool",
        "speech_model",
        S.NO_NETWORK,
        S.FIX,
    )
    assert "403" not in out and "https" not in out and "403 Forbidden" in logged[0]  # the technical text is in the log
    assert len(refused) == 1 and not list(take.rglob("proposal.json"))


def test_a_run_says_it_too(tmp_path, ctx_factory, refused):
    from rushes import pipeline
    from rushes.stages import transcribe as T

    ctx = ctx_factory(**{"hardware.accel": "cpu"})
    ctx.work.mkdir(parents=True, exist_ok=True)
    tone = (0.2 * np.sin(np.arange(48000) / 20)).astype(np.float32)
    sf.write(ctx.w("voice.wav"), tone, 16000)
    step = pipeline.Stage("transcribe", T.transcribe, [], [], [], "words")
    assert pipeline._run_stage(ctx, step, True, None) is False
    row = pipeline.load_state(ctx)["stages"]["transcribe"]
    assert (row["error"], row["detail"], row["kind"], row["fix"]) == (S.NO_NETWORK, S.NO_NETWORK, "missing_tool", S.FIX)
    assert row["title"] == "Rushes could not write the transcript" and row["reportable"] is False


def test_the_error_is_one_of_the_known_kinds():
    assert isinstance(S.NoSpeechModel(S.NO_NETWORK), RushesError)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_a_recording_without_sound_needs_no_model(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setattr(S, "cached", lambda model: False)
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=s=64x64:r=5:d=1"]
    subprocess.run([*cmd, str(tmp_path / "a.mp4")], check=True)
    assert S.state(profiles.load("talking-head"), tmp_path)["state"] == "ready"
    subprocess.run(
        [*cmd[:-2], "-f", "lavfi", "-i", "color=s=64x64:r=5:d=1", "-f", "lavfi", "-i", "sine=d=1", str(tmp_path / "b.mp4")],
        check=True,
    )
    assert S.state(profiles.load("talking-head"), tmp_path)["state"] in ("missing", "none")


def test_english_only_cpp_weights_cannot_be_offered_for_detection(tmp_path, monkeypatch):
    from rushes.pipeline import StageFailed

    path = tmp_path / "ggml-small.en-q5_0.bin"
    path.write_bytes(b"x")
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(path))
    monkeypatch.setattr("rushes.stages.transcribe.which", lambda name: "/bin/true")
    assert S.state(EN)["state"] == "ready"
    with pytest.raises(StageFailed, match="only understands English"):
        S.state(_prof(**{"transcribe.language": "auto"}))


def test_pause_and_resume(server):
    server.pace = lambda sent: time.sleep(0.025)
    fetch = S.Fetch()
    fetch.start(EN)
    _until(lambda: fetch.view(EN).get("done", 0) > 100000)
    fetch.pause(EN, True)
    _until(lambda: fetch._job.over)
    assert fetch.view(EN)["paused"] and not fetch.downloading()
    assert fetch.start(EN)["paused"]
    fetch.pause(EN, False)
    assert _ended(fetch)["state"] == "ready"
    assert server.ask[1].startswith("bytes=")


@pytest.mark.parametrize("name", [*SMALL, S.BIG])
def test_every_file_is_verified_in_the_read_only_hub_cache(tmp_path, name):
    folder = _put(tmp_path / "hub", "small.en")
    blobs = folder.parents[1] / "blobs"
    blobs.mkdir()
    file = folder / name
    blob = file.rename(blobs / "hash")
    file.symlink_to(blob)
    assert S.verified_path("small.en") == folder
    assert S.remaining("small.en") == 0
    blob.write_bytes(b"!" * blob.stat().st_size)
    assert not S.cached("small.en")
    with pytest.raises(EngineError):
        S.verified_path("small.en")
    assert not (tmp_path / "models").exists()
    assert not list(folder.glob("*.sha256"))


def test_hub_links_cannot_leave_the_repository_and_extra_helpers_do_not_load(tmp_path):
    folder = _put(tmp_path / "hub", "small.en")
    config = folder / "config.json"
    outside = config.rename(tmp_path / "personal")
    config.symlink_to(outside)
    assert not S.cached("small.en")
    config.unlink()
    outside.rename(config)
    assert S.cached("small.en")
    (folder / "preprocessor_config.json").write_text("{}")
    assert not S.cached("small.en")


def test_bad_helper_stops_before_the_large_download_and_changed_helpers_never_load(server):
    server.helpers["tokenizer.json"] = b"[]"
    with pytest.raises(RushesError, match="sha256"):
        S.fetch_reviewed("small.en")
    assert not server.ask and not S.cached("small.en")
    server.helpers.update(SMALL)
    seen = []
    folder = S.fetch_reviewed("small.en", lambda *args: seen.append(args))
    assert seen[-1] == (S.entry("small.en")["id"], S.BIG, len(WEIGHTS), len(WEIGHTS))
    assert S.cached("small.en")
    (folder / "vocabulary.txt").write_bytes(b"b\n")
    assert not S.cached("small.en")


def test_a_partial_from_another_revision_is_not_resumed(tmp_path, server):
    record = S.entry("small.en")
    part = tmp_path / "models" / record["id"] / "model.bin.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(WEIGHTS[:1000])
    old = {**record, "pinned_version": "a" * 40}
    models._identity(part).write_text(models._pin(old, record["files"][-1]))
    assert S.remaining("small.en") == len(WEIGHTS) + sum(map(len, SMALL.values()))
    assert S.fetch_reviewed("small.en") == part.parent
    assert server.ask == [None] and not models._identity(part).exists()


def test_first_use_only_fetches_the_reviewed_default(monkeypatch, server):
    from rushes.engines import remote

    for model in ("unreviewed/repository", "medium", "tiny", "large-v3-turbo"):
        assert not S.auto_fetch(model)
        with pytest.raises(EngineError, match="transcript"):
            S.verified_path(model, fetch=True)
        assert S.Fetch().start(_prof(**{"transcribe.model": model}), automatic=True)["state"] == "failed"
    assert S.Fetch().start(_prof(**{"transcribe.model": "unreviewed/repository"}))["state"] == "failed"
    for variable in (remote.SERVING_ENV, "RUSHES_AGENT_GUARD"):
        with monkeypatch.context() as m:
            m.setenv(variable, "1")
            with pytest.raises(EngineError, match="transcript"):
                S.verified_path("small.en", fetch=True)
    assert not server.names
    assert S.auto_fetch("small") and S.auto_fetch("small.en")
    assert S.verified_path("small.en", fetch=True) == S.verified_path("small.en")
    assert server.names == [*SMALL, S.BIG]


def test_the_speech_bar_finishes_only_after_the_last_file_check(tmp_path, monkeypatch):
    # Publishing the final stamp makes the model readable just before the installer returns.
    seen = threading.Event()
    release = threading.Event()

    def finish(job):
        _put(tmp_path / "models", job.model)
        seen.set()
        release.wait(5)

    monkeypatch.setattr(S, "_fetch", finish)
    fetch = S.Fetch()
    fetch.start(EN)
    try:
        assert seen.wait(5)
        assert S.cached("small.en")
        assert fetch.view(EN)["state"] == "downloading"
    finally:
        release.set()
    assert _ended(fetch)["state"] == "ready"
