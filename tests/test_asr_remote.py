"""Finding 10 (ADR 0020): speech recognition is the ``asr`` engine family, so a remote worker with CUDA takes it."""

from __future__ import annotations

import importlib.util
import json
import threading
from pathlib import Path

import pytest

from rushes.engines import asr as asr_mod
from rushes.engines.asr import ASR, AsrReq, AsrRes
from rushes.pipeline import load_stages, placement
from rushes.stages import transcribe as tr
from rushes.worker import Worker, make_server

TOKEN = "test-token-0123456789"
WORDS = [{"w": "hello", "t0": 0.1, "t1": 0.4}, {"w": "there.", "t0": 0.5, "t1": 0.9}]


@pytest.fixture(autouse=True)
def _in_process_engines(monkeypatch):
    """The fake engine below lives in this process; child-process isolation has its own tests (test_worker_isolation)."""
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")


@pytest.fixture
def fake_whisper(monkeypatch):
    """faster-whisper replaced by a recorder: any backend 'works' (the worker and the client share this process)."""
    eng = ASR.engines()["asr/faster-whisper"]
    seen: list[str] = []

    def fn(req: AsrReq, ctx):
        seen.append(ctx.backend)
        assert Path(req.audio).read_bytes() == b"RIFF-fake"
        return AsrRes([dict(w) for w in WORDS], "en")

    monkeypatch.setattr(eng, "fn", fn)
    monkeypatch.setattr(eng, "_probe", lambda b: True)
    return seen


@pytest.fixture
def worker(tmp_path):
    w = Worker(token=TOKEN, root=tmp_path / "worker", engines=["asr/faster-whisper"])
    server = make_server(w, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _wav(ctx) -> Path:
    p = ctx.w("voice16.wav")
    p.write_bytes(b"RIFF-fake")
    return p


def test_asr_is_a_core_port_with_cuda_and_cpu():
    eng = ASR.engines()["asr/faster-whisper"]
    assert eng.manifest.backends == ("cuda", "cpu") and eng.manifest.licence == "MIT"
    st = load_stages()["transcribe"]
    assert st.engine == "asr"


def test_transcription_goes_to_the_worker_first(worker, fake_whisper, ctx_factory, monkeypatch, capsys):
    monkeypatch.setenv("RUSHES_REMOTE_URL", worker)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    ctx = ctx_factory(**{"hardware.accel": "cuda", "transcribe.model": "small", "transcribe.engine": "faster-whisper"})
    ctx.stage = "transcribe"
    language = {}
    words = tr.faster_whisper(ctx, _wav(ctx), language_out=language)
    assert words == WORDS
    assert language == {"language": "en"}
    assert fake_whisper == ["cuda"]  # ran by the worker's in-process engine on its CUDA backend
    used = ctx.state["stages"]["transcribe"]["engines"]
    assert used[0]["engine"] == "asr/faster-whisper" and used[0]["backend"].startswith("remote:")
    assert "no CUDA device" not in capsys.readouterr().err
    assert placement(ctx, load_stages()["transcribe"]).lane.startswith("remote:")


def test_an_unreachable_worker_falls_back_to_this_machine(fake_whisper, ctx_factory, monkeypatch):
    monkeypatch.setenv("RUSHES_REMOTE_URL", "http://127.0.0.1:9")  # nothing listens there
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    monkeypatch.setenv("RUSHES_REMOTE_PROBE_TIMEOUT", "1")
    ctx = ctx_factory(**{"transcribe.engine": "faster-whisper"})
    ctx.stage = "transcribe"
    assert tr.faster_whisper(ctx, _wav(ctx)) == WORDS
    assert fake_whisper and not fake_whisper[-1].startswith("remote:")


def test_the_full_disk_of_a_paired_computer_is_not_called_this_ones(worker, ctx_factory, monkeypatch):
    """The whole way: the paired computer finds no room, its answer comes over the connection, and the real step fails.
    "The disk is full. Free some space" would send the person to clean the wrong computer."""
    from rushes import pipeline
    from rushes.engines.ports import EngineError

    from .conftest import heard_voice

    def no_room(req: AsrReq, ctx):
        raise EngineError("failed", "asr/faster-whisper on cuda: OSError: [Errno 28] No space left on device")

    eng = ASR.engines()["asr/faster-whisper"]
    monkeypatch.setattr(eng, "fn", no_room)
    monkeypatch.setattr(eng, "_probe", lambda b: True)
    monkeypatch.setattr(tr, "run", lambda *a, **k: None)  # the sound is made below
    monkeypatch.setenv("RUSHES_REMOTE_URL", worker)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    ctx = ctx_factory(**{"hardware.accel": "cuda", "transcribe.model": "small", "transcribe.engine": "faster-whisper"})
    heard_voice(ctx.w("voice.wav"))
    heard_voice(ctx.w("voice16.wav"))
    assert not pipeline.run(ctx, only=["transcribe"], force=True)
    state = pipeline.load_state(ctx)["stages"]["transcribe"]
    assert "remote worker: " in state["error"] and "No space left on device" in state["error"]
    assert "The disk is full" not in json.dumps(state) and "rushes cache gc" not in json.dumps(state)


def test_no_backend_for_the_accel_runs_on_the_cpu_without_the_cuda_warning(ctx_factory, monkeypatch, capsys):
    eng = ASR.engines()["asr/faster-whisper"]
    monkeypatch.setattr(eng, "fn", lambda req, ctx: AsrRes([dict(WORDS[0])]))
    monkeypatch.setattr(asr_mod, "cuda_devices", lambda: 0)
    monkeypatch.setattr(eng, "_probe", lambda b: b == "cpu")
    monkeypatch.delenv("RUSHES_REMOTE_URL", raising=False)
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: object() if name == "faster_whisper" else real(name, *a))
    ctx = ctx_factory(**{"hardware.accel": "cuda"})
    ctx.stage = "transcribe"
    assert tr.faster_whisper(ctx, _wav(ctx)) == [WORDS[0]]
    assert "no CUDA device" not in capsys.readouterr().err


def test_the_key_holds_the_asr_engine_only_when_faster_whisper_runs(ctx_factory, tmp_path):
    from rushes.pipeline import engine_in_use

    st = load_stages()["transcribe"]
    ctx = ctx_factory(**{"transcribe.engine": "faster-whisper"})
    assert engine_in_use(ctx, st)
    side = ctx_factory(**{"transcribe.engine": "sidecar"})
    assert not engine_in_use(side, st)


def test_a_remote_stage_is_placed_on_the_worker_lane_and_re_admitted_where_it_falls_back(
    fake_whisper, worker, ctx_factory, monkeypatch
):
    """Review (#10): placement names the worker's lane (it claims almost nothing here); when the worker refuses at run
    time, the engine layer reports the local backend before it runs there, and the runner re-admits the stage on that
    lane with that backend's claim (rushes.pipeline.backend_placement)."""
    from rushes.pipeline import backend_placement

    monkeypatch.setenv("RUSHES_REMOTE_URL", worker)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    ctx = ctx_factory(**{"hardware.accel": "cuda", "transcribe.engine": "faster-whisper"})
    pl = placement(ctx, load_stages()["transcribe"])
    assert pl.lane.startswith("remote:") and pl.mem_gb == pytest.approx(0.25)

    monkeypatch.setenv("RUSHES_REMOTE_URL", "http://127.0.0.1:9")  # the worker is gone by run time
    monkeypatch.setenv("RUSHES_REMOTE_PROBE_TIMEOUT", "1")
    run_ctx = ctx_factory(**{"transcribe.engine": "faster-whisper"})
    run_ctx.stage = "transcribe"
    asked = []
    run_ctx.on_backend = lambda bound, b: asked.append(backend_placement(run_ctx, bound, b))
    assert tr.faster_whisper(run_ctx, _wav(run_ctx)) == WORDS
    assert asked and not asked[-1].lane.startswith("remote:")


# ---- the worker offers asr/faster-whisper on CUDA only when CTranslate2 can load its CUDA libraries


@pytest.fixture
def ct2_env(monkeypatch, tmp_path):
    """faster-whisper "installed", one CUDA device, CTranslate2 4.x, no NVIDIA wheels and nothing on the system path:
    each test adds what it needs. Records every library load (by full path or by name)."""
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, *a: object() if name == "faster_whisper" else real(name, *a))
    monkeypatch.setattr(asr_mod, "cuda_devices", lambda: 1)
    monkeypatch.setattr(asr_mod, "_ct2_major", lambda: 4)
    monkeypatch.setattr(asr_mod, "_platform", "win32")
    monkeypatch.setattr(asr_mod, "_nvidia_roots", lambda: [])
    monkeypatch.setattr(asr_mod, "_add_dll_dir", lambda d: None)
    asr_mod.cuda_libs_missing.cache_clear()
    loaded: list[str] = []
    system: set[str] = set()

    def load(name: str) -> None:
        if Path(name).is_absolute() and Path(name).is_file() or name in system:
            loaded.append(name)
            return
        raise OSError(f"cannot load {name}")

    monkeypatch.setattr(asr_mod, "_load_library", load)
    yield {"loaded": loaded, "system": system, "root": tmp_path / "site" / "nvidia"}
    asr_mod.cuda_libs_missing.cache_clear()


def _offered_backends(tmp_path) -> list[str]:
    w = Worker(token=TOKEN, root=tmp_path / "w", engines=["asr/faster-whisper"])
    return w.health()["engines"]["asr/faster-whisper"]["backends"]


def test_cuda_is_not_offered_when_cublas_12_and_cudnn_9_are_missing(ct2_env, tmp_path, capsys):
    """The PC worker had a CUDA driver (ctranslate2 counts the device) but only the CUDA 13 wheels onnxruntime uses: a
    transcription there would fail at the first cuBLAS call. It must advertise CPU only, and say what is missing."""
    eng = ASR.engines()["asr/faster-whisper"]
    assert not eng.probe("cuda") and eng.probe("cpu")
    assert _offered_backends(tmp_path) == ["cpu"]
    err = capsys.readouterr().err
    assert "cublas64_12.dll" in err and "nvidia-cublas-cu12" in err


def test_cuda_is_offered_with_the_nvidia_wheels_loaded_by_full_path(ct2_env, tmp_path, monkeypatch):
    import os

    root = ct2_env["root"]
    for rel in asr_mod.CT2_CUDA_LIBS["win32"]:
        sub = "cublas/bin" if rel.startswith("cublas") else "cudnn/bin"
        (root / sub).mkdir(parents=True, exist_ok=True)
        (root / sub / rel).write_bytes(b"MZ")
    dirs: list[str] = []
    monkeypatch.setattr(asr_mod, "_nvidia_roots", lambda: [root])
    monkeypatch.setattr(asr_mod, "_add_dll_dir", dirs.append)
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))
    eng = ASR.engines()["asr/faster-whisper"]
    assert eng.probe("cuda")
    assert _offered_backends(tmp_path) == ["cuda", "cpu"]
    assert ct2_env["loaded"] and all(Path(p).is_absolute() for p in ct2_env["loaded"])  # the wheel copy first
    assert sorted(dirs) == sorted({str(root / "cublas" / "bin"), str(root / "cudnn" / "bin")})
    assert str(root / "cublas" / "bin") in os.environ["PATH"].split(os.pathsep)  # for CTranslate2's by-name loads


def test_system_cuda_libraries_count_too(ct2_env):
    ct2_env["system"].update(asr_mod.CT2_CUDA_LIBS["win32"])
    assert ASR.engines()["asr/faster-whisper"].probe("cuda")


def test_linux_names_and_unknown_ctranslate2_majors(ct2_env, monkeypatch):
    monkeypatch.setattr(asr_mod, "_platform", "linux")
    assert "libcublas.so.12" in asr_mod.cuda_libs_missing()
    asr_mod.cuda_libs_missing.cache_clear()
    monkeypatch.setattr(asr_mod, "_ct2_major", lambda: 5)  # built against another CUDA: trust the device count
    assert asr_mod.cuda_libs_missing() == ()
    assert ASR.engines()["asr/faster-whisper"].probe("cuda")


def test_no_cuda_device_never_touches_the_libraries(ct2_env, monkeypatch):
    monkeypatch.setattr(asr_mod, "cuda_devices", lambda: 0)
    assert not ASR.engines()["asr/faster-whisper"].probe("cuda")
    assert ct2_env["loaded"] == []


def test_desktop_processor_fallback_ignores_system_cuda(ct2_env, monkeypatch):
    ct2_env["system"].update(asr_mod.CT2_CUDA_LIBS["win32"])
    monkeypatch.setenv("RUSHES_DESKTOP", "cpu")
    assert not ASR.engines()["asr/faster-whisper"].probe("cuda")
    assert not ct2_env["loaded"]
