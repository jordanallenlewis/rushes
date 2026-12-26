"""Each first-choice tool is really broken inside its own step: it is missing, it crashes, or it returns nothing. The step
stops and names the job and the tool, or the finished check does. Nothing goes on with a second choice in silence."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from rushes import crashed, toolreport
from rushes.artifacts import write_artifact
from rushes.engines.ports import PORTS, EngineError
from rushes.pipeline import load_stages, load_state, run_stage
from rushes.stages import audio, qa
from rushes.stages import transcribe as tr

from .conftest import has_ffmpeg, heard_voice
from .test_audio_chain import _stage_ctx, speechlike
from .test_spokentype_stage import run as large_words  # noqa: F401 - the fixture

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
posix = pytest.mark.skipif(os.name != "posix", reason="shell stand-ins for the programs")


def _program(folder: Path, fault: str) -> str:
    """A stand-in for a command line tool: it stops with an error, or ends well and writes nothing."""
    exe = folder / "broken-tool"
    exe.write_text("#!/bin/sh\n" + ("echo 'model is damaged' >&2; exit 3\n" if fault == "crash" else "exit 0\n"))
    exe.chmod(0o755)
    return str(exe)


def _noisy(ctx_factory, **values):
    x, words = speechlike(6.0, seed=1, room_db=-40.0)
    return _stage_ctx(ctx_factory, x, words, **values)


def _gate(ctx, ready=True):
    ctx._shared["tool_ready"] = {name: (ready, f"get {name}") for name in toolreport.machine(ctx.p)}
    r = qa.QARun(ctx=ctx, Q={}, master=ctx.o("master.mp4"), probe={})
    qa.tools_family(r)
    return r


def _stopped(ctx, stage: str, *names: str) -> dict:
    """The step failed, and what a person reads names all of ``names``."""
    failed = load_state(ctx)["stages"][stage]
    assert failed["status"] == "failed" and failed["kind"] == "stage_failed" and failed["fix"]
    for name in names:
        assert name in failed["error"], failed
    assert "traceback" not in failed["fix"] and names[-1] in failed["detail"]
    return failed


@posix
@pytest.mark.parametrize("chain", ["simple", "voice"])
@pytest.mark.parametrize("fault", ["crash", "empty"])
def test_deepfilternet_breaks(ctx_factory, tmp_path, monkeypatch, chain, fault):
    ctx = _noisy(ctx_factory, **{"audio.chain": chain, "audio.denoise": "auto"})
    program = _program(tmp_path, fault)
    monkeypatch.setattr(audio, "find_deep_filter", lambda: program)
    monkeypatch.setattr("rushes.audio.chain.find_deep_filter", lambda: program)
    assert not run_stage(ctx, load_stages()["audio"])
    failed = _stopped(ctx, "audio", "voice clean-up", "DeepFilterNet")
    assert ("exit code 3: model is damaged" if fault == "crash" else "wrote no sound") in failed["error"]


def test_deepfilternet_is_missing(ctx_factory, monkeypatch):
    ctx = _noisy(ctx_factory, **{"audio.chain": "simple", "audio.denoise": "auto"})
    monkeypatch.setattr(audio, "find_deep_filter", lambda: None)
    assert run_stage(ctx, load_stages()["audio"])
    r = _gate(ctx, ready=False)
    assert r.gates["first_choice"] and any("DeepFilterNet" in n and "ffmpeg afftdn" in n for n in r.notices)
    assert not _gate(ctx, ready=True).gates["first_choice"]  # it was there and something else did the job


@posix
@pytest.mark.parametrize("fault", ["crash", "empty"])
def test_ffmpeg_normalize_breaks(ctx_factory, tmp_path, monkeypatch, fault):
    ctx = _noisy(ctx_factory, **{"audio.chain": "simple", "audio.denoise": "off"})
    ctx.w("mix.wav").write_bytes(ctx.w("voice.wav").read_bytes())  # an earlier run's mix is not this one's
    monkeypatch.setattr(audio, "find_normalizer", lambda: _program(tmp_path, fault))
    assert not run_stage(ctx, load_stages()["audio"])
    _stopped(ctx, "audio", "loudness", "ffmpeg-normalize")


def _spoken(ctx_factory, monkeypatch, words=("hello", "there")):
    ctx = ctx_factory(**{"transcribe.engine": "faster-whisper", "transcribe.language": "en"})
    ctx.work.mkdir(parents=True, exist_ok=True)
    heard_voice(ctx.w("voice.wav"))
    write_artifact(
        ctx.w("ingest.json"), "ingest", {"main": "take.mp4", "duration": 1.0, "width": 640, "height": 360, "fps": 30.0}
    )
    monkeypatch.setattr(tr, "align_mode", lambda *a, **k: ("ctc", "ok"))
    rows = [{"w": w, "t0": 0.1 + 0.3 * k, "t1": 0.3 + 0.3 * k} for k, w in enumerate(words)]
    monkeypatch.setattr(tr, "faster_whisper", lambda *a, **k: rows)
    return ctx


@pytest.mark.parametrize("fault", ["crash", "empty"])
def test_word_alignment_breaks(ctx_factory, monkeypatch, fault):
    def align(*_a):
        if fault == "crash":
            raise RuntimeError("bad protobuf")
        return []

    ctx = _spoken(ctx_factory, monkeypatch)
    monkeypatch.setattr(tr, "align_ctc", align)
    assert not run_stage(ctx, load_stages()["transcribe"])
    _stopped(ctx, "transcribe", "word alignment", "CTC")


def test_a_recogniser_that_returns_nothing(tmp_path):
    def row(**doc):
        (tmp_path / "work").mkdir(exist_ok=True)
        (tmp_path / "work/transcribe.json").write_text(json.dumps({"engine": "faster-whisper", "words": 0, **doc}))
        ready = {name: (True, "get it") for name in toolreport.machine(lambda _k, d=None: d)}
        return next(r for r in toolreport.collect(tmp_path, lambda _k, d=None: d, ready) if r["job"] == "transcription")

    assert row(speech_gaps=[{"t0": 1.0, "t1": 4.0}])["status"] == "fallback"
    assert row()["status"] == "idle"  # a video without speech is no fault


@pytest.mark.parametrize("family", ["asr", "face", "matte", "graphics", "depth"])
def test_every_engine_that_crashes_is_named(ctx_factory, monkeypatch, family):
    """The one place all engines are called from: no crash leaves it as an unexplained error."""
    from rushes.engines import builtin_ports
    from rushes.engines.ports import BoundEngine

    builtin_ports()
    ctx = ctx_factory()
    ctx.work.mkdir(parents=True, exist_ok=True)
    for eid, engine in PORTS[family].engines().items():

        def broken(_req, _ectx):
            raise OSError("libGLESv2.so.2: cannot open shared object file: No such file or directory")

        monkeypatch.setattr(engine, "fn", broken, raising=False)
        bound = BoundEngine(engine, ("cpu",))
        with pytest.raises(EngineError) as e:
            bound.attempt(None, ctx)
        assert eid in e.value.message and e.value.crashed == eid
        assert e.value.fix == "install the system library libGLESv2.so.2, then run again"


def test_a_face_engine_that_crashes_stops_the_step_by_name(ctx_factory, sample_take, monkeypatch):
    from rushes.engines.face import FACE

    ctx = ctx_factory(**{"analyze.fps": 2.0, "analyze.width": 640})
    ctx.work.mkdir(parents=True, exist_ok=True)
    take = next(sample_take.glob("*.mp4"))
    write_artifact(
        ctx.w("ingest.json"), "ingest", {"main": str(take), "duration": 51.0, "width": 640, "height": 360, "fps": 30.0}
    )
    engine = FACE.engines()["face/yunet"]
    monkeypatch.setattr(engine, "fn", lambda *_a: (_ for _ in ()).throw(RuntimeError("session failed")))
    monkeypatch.setattr(engine, "probe", lambda _b: True, raising=False)
    assert not run_stage(ctx, load_stages()["analyze"])
    assert load_state(ctx)["stages"]["analyze"]["reportable"]
    _stopped(ctx, "analyze", "session failed", "face/yunet")


def test_the_face_landmarker_that_cannot_open_is_named(monkeypatch):
    from rushes.pipeline import StageFailed
    from rushes.stages import skin

    monkeypatch.setattr(skin, "_Landmarker", lambda _path: (_ for _ in ()).throw(RuntimeError("bad model")))
    with pytest.raises(StageFailed, match="skin retouch: MediaPipe stopped with an error .RuntimeError: bad model"):
        skin._NewLandmarker(Path("m"))()


@pytest.mark.parametrize("ready", [True, False])
def test_a_broken_encoder_keeps_its_preflight_readiness(ctx_factory, ready):
    ctx = ctx_factory()
    encoder = {"accel": "cpu", "encoder": "libx264", "failed": ["h264_nvenc"], "version": "7.1"}
    ctx.o("master.json").parent.mkdir(parents=True, exist_ok=True)
    ctx.o("master.json").write_text(json.dumps({"encoder": encoder}))
    r = _gate(ctx, ready)
    row = next(t for t in r.info["tools"] if t["job"] == "video export")
    assert (row["used"], row["status"], row["version"], row["ready"]) == ("libx264", "fallback", "7.1", ready)
    assert r.gates["first_choice"] is not ready and any("h264_nvenc" in n for n in r.notices)
    if ready:
        assert "video export" in r.info["first_choice"]["jobs"] and r.info["first_choice"]["fix"]


def test_an_error_is_told_in_one_line():
    try:
        subprocess.run(
            [sys.executable, "-c", "import sys; print('a\\nlast', file=sys.stderr); sys.exit(4)"], check=True, capture_output=True
        )
    except subprocess.CalledProcessError as e:
        assert crashed.why(e) == "exit code 4: last" and crashed.fix(e, "do this") == "do this"
    assert crashed.why(RuntimeError()) == "RuntimeError"
    assert crashed.why(OSError(f"{Path.home()}/clients/voice.wav")) == "OSError: voice.wav"


@pytest.mark.parametrize("silent", [True, False])
def test_what_a_program_wrote_is_looked_at(tmp_path, silent):
    import soundfile as sf

    from rushes.audio.chain import written_sound

    sf.write(tmp_path / "a.wav", np.zeros(100) if silent else np.full(100, 0.1), 48000)
    if silent:
        with pytest.raises(ValueError, match="empty or cut short"):
            written_sound(tmp_path / "a.wav", 10)
    else:
        assert len(written_sound(tmp_path / "a.wav", 100)) == 100


# ------------------------------------------------------------------------------------------- services that make media
FAULTS = ("missing", "crash", "empty")


@pytest.fixture
def generator():
    """A service that makes everything and breaks as asked; the only one there."""
    from rushes.generate import providers as GP

    class Broken(GP.Provider):
        name, kind, quality_rank = "broken", GP.ProviderKind.LOCAL, 10_000
        capabilities = frozenset({GP.Capability.IMAGE, GP.Capability.MUSIC, GP.Capability.VIDEO_CLIP, GP.Capability.SFX})
        limits = GP.Limits()
        fault = "crash"

        def available(self, settings=None):
            return self.fault != "missing"

        def generate(self, request):
            if self.fault == "crash":
                raise RuntimeError("server went away")
            return GP.Generated(request.output, model="m")  # and nothing is there

    made = GP.register(Broken(), replace=True)
    yield made
    GP.unregister(made.id)


@pytest.mark.parametrize("fault", FAULTS)
def test_a_music_service_breaks(ctx_factory, monkeypatch, generator, fault):
    generator.fault = fault
    ctx = ctx_factory(**{"audio.music_generate": "calm piano", "generate.enabled": True})
    ctx.work.mkdir(parents=True, exist_ok=True)
    told = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, text, **kw: told.append(text))
    rep = {"steps": []}
    assert audio.generated_bed(ctx, {"music_generate": "calm piano"}, rep) is None
    assert any("music" in text for text in told)
    ctx.w("audio.json").write_text(json.dumps(rep))
    assert "generated music (a music generator)" in _gate(ctx).info["first_choice"]["jobs"]


@pytest.mark.parametrize("fault", FAULTS)
def test_a_video_service_breaks(ctx_factory, generator, fault):
    from rushes.stages import ingest

    generator.fault = fault
    ask = {"generate": "waves", "generate_s": 2.0}
    ctx = ctx_factory(**{"broll.inserts": {"sea": ask}, "generate.enabled": True, "generate.provider": "auto"})
    ctx.work.mkdir(parents=True, exist_ok=True)
    assert ingest.generate_insert(ctx, "sea", ask, (320, 180)) == (None, None)
    assert "generated B-roll (a video generator)" in _gate(ctx).info["first_choice"]["jobs"]


@pytest.mark.parametrize("fault", FAULTS)
def test_an_image_service_breaks(ctx_factory, tmp_path, generator, fault):
    from rushes import generate

    generator.fault = fault
    got = generate.image("a boat", (320, 180), cache_dir=tmp_path, prompted=True)
    assert got.path is None or got.provider != generator.id  # and the scene is drawn with icons, by name:
    ctx = ctx_factory(**{"scenes.enabled": True, "scenes.style": "paper"})
    ctx.work.mkdir(parents=True, exist_ok=True)
    scene = {"id": "s", "style_why": "; ".join(got.notices) or "no picture", "only_drawn": False}
    ctx.w("scenes.json").write_text(json.dumps({"scenes": [scene]}))
    assert "pictures in drawn scenes (an image service)" in _gate(ctx).info["first_choice"]["jobs"]


@pytest.mark.parametrize("fault", FAULTS)
def test_the_scene_model_breaks(ctx_factory, tmp_path, monkeypatch, generator, fault):
    from rushes.stages import thumbnails

    generator.fault = fault
    ctx = ctx_factory(**{"generate.enabled": True})
    ctx.work.mkdir(parents=True, exist_ok=True)
    made, problem = thumbnails._scene(ctx, "a kitchen", (320, 180), 1, tmp_path)
    assert problem, made  # the stage then says so in ``staged``, which the check of the thumbnails reads


# -------------------------------------------------------------------------------------------------- reading and finding
@pytest.mark.parametrize("fault", ["crash", "empty"])
def test_reading_private_text_breaks(ctx_factory, tmp_path, monkeypatch, fault):
    from rushes.stages import scan

    from .test_redact import make_scan_inputs

    ctx = ctx_factory(**{"scan.ocr": True, "scan.secrets": True})
    src = tmp_path / "main.mkv"
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=320x180:r=30:d=3", "-c:v", "ffv1", str(src)]
    subprocess.run(cmd, check=True)
    make_scan_inputs(ctx, src=str(src), pieces=((0.0, 2.0),))

    def broken(_path):
        raise RuntimeError("bad session")

    monkeypatch.setattr(scan, "_ocr_engine", lambda: broken if fault == "crash" else None)
    if fault == "crash":
        assert not run_stage(ctx, load_stages()["scan"])
        _stopped(ctx, "scan", "private text on screen", "RapidOCR")
        return
    scan.scan(ctx)  # not there although it was at the start: the picture was not read
    assert "private text on screen (RapidOCR)" in _gate(ctx).info["first_choice"]["jobs"]


def test_a_sign_reader_that_crashes_keeps_the_transcript_and_fails_the_check(ctx_factory, monkeypatch, tmp_path):
    from rushes import signs

    ctx = _spoken(ctx_factory, monkeypatch)
    take = tmp_path / "x.mp4"
    take.write_bytes(b"x")
    write_artifact(ctx.w("ingest.json"), "ingest", {"main": str(take), "duration": 1.0, "width": 640, "height": 360, "fps": 30.0})
    monkeypatch.setattr(tr, "_sign_version", lambda _ctx: "3.10")
    monkeypatch.setattr(signs, "mentions", lambda *_a: {"anna": []})
    broke = signs.ReaderBroke("x")
    broke.__cause__ = RuntimeError("bad session")
    monkeypatch.setattr(signs, "evidence", lambda *_a: (_ for _ in ()).throw(broke))
    got = tr._sign_names(ctx, [])
    assert got == {"signs": {"missed": "RapidOCR stopped with an error (RuntimeError: bad session)", "broke": True}}
    ctx.w("transcribe.json").write_text(json.dumps({"engine": "faster-whisper", "words": 2, **got}))
    assert "names on signs (RapidOCR)" in _gate(ctx).info["first_choice"]["jobs"]
    monkeypatch.setattr(tr, "_sign_version", lambda _ctx: "")
    assert "not installed" in tr._sign_names(ctx, [])["signs"]["missed"]
    monkeypatch.setattr(tr, "_sign_version", lambda _ctx: "3.10")
    monkeypatch.setattr(signs, "evidence", lambda *_a: (_ for _ in ()).throw(ValueError("odd picture")))
    assert tr._sign_names(ctx, []) == {"signs": {"unread": "the picture could not be read"}}


@pytest.mark.parametrize("kind", ["unavailable", "failed"])
def test_the_people_finder_breaks(ctx_factory, monkeypatch, tmp_path, kind):
    from rushes.engines.select import Engines
    from rushes.stages import spokentype

    asked = []

    class Finder:
        def run(self, *_a):
            asked.append(kind)
            raise EngineError(kind, "bad model")

    ctx = ctx_factory(**{"graphics.type": {"where": "key"}})
    ctx.work.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(Engines, "select", lambda *_a, **_k: Finder())  # ``ctx.engines`` is a new one each time
    assert spokentype.quick_cut(ctx, tmp_path / "c.mkv", 3, 30.0) is None and asked == [kind]
    people = ctx._shared[spokentype.PEOPLE]
    assert people["missed"] == "bad model"
    ctx.w("type.json").write_text(json.dumps({"people": people}))
    assert "people behind large words (MediaPipe people finder)" in _gate(ctx).info["first_choice"]["jobs"]


def test_a_broken_encoder_hands_over_and_is_recorded(ctx_factory, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from rushes.hardware import EncoderChoice
    from rushes.render import fastpath

    ctx = ctx_factory(**{"render.audio_bitrate": "192k"})
    ctx.work.mkdir(parents=True, exist_ok=True)
    codes = iter([1, 0])
    monkeypatch.setattr(fastpath.ff, "delivery_encode", lambda *_a: SimpleNamespace(returncode=next(codes), stderr="no device"))
    monkeypatch.setattr(fastpath.sound_peaks, "hold", lambda *_a: None)
    monkeypatch.setattr(fastpath, "put_in_place", lambda *_a: None)
    choices = [EncoderChoice("cuda", "h264_nvenc", [], [], []), EncoderChoice("cpu", "libx264", [], [], [])]
    used = fastpath.encode(ctx, "format=yuv420p[v]", [], tmp_path / "a.wav", 30.0, 30, tmp_path / "m.mp4", choices=choices)
    assert used["encoder"] == "libx264" and used["failed"] == ["h264_nvenc"]


# ------------------------------------------------------------------------------------------- inside their own steps
@posix
@pytest.mark.parametrize("fault", ["crash", "empty"])
def test_whisper_cpp_breaks(ctx_factory, monkeypatch, tmp_path, fault):
    ctx = _spoken(ctx_factory, monkeypatch)
    ctx.profile.values["transcribe.engine"] = "whisper.cpp"
    (tmp_path / "ggml-small.bin").touch()
    monkeypatch.setenv("RUSHES_WHISPER_MODEL", str(tmp_path / "ggml-small.bin"))
    monkeypatch.setenv("RUSHES_WHISPER_BIN", _program(tmp_path, fault))
    ctx.w("whisper.json").write_text(json.dumps({"transcription": []}))  # what an earlier run left is no answer
    assert not run_stage(ctx, load_stages()["transcribe"])
    failed = _stopped(ctx, "transcribe", "transcription", "whisper.cpp")
    assert fault == "empty" or "model is damaged" in failed["error"]


def test_faster_whisper_crashes_in_its_step(ctx_factory, monkeypatch):
    from rushes.engines.ports import BoundEngine

    ctx = _spoken(ctx_factory, monkeypatch)
    monkeypatch.undo()  # the real recogniser step, with an engine that breaks

    def broken(_req, _ectx):
        raise RuntimeError("bad weights")

    from rushes.engines import builtin_ports

    builtin_ports()
    engine = PORTS["asr"].engines()["asr/faster-whisper"]
    monkeypatch.setattr(type(engine), "run", lambda _self, req, ectx: broken(req, ectx))
    monkeypatch.setattr(ctx.engines, "select", lambda *_a, **_k: BoundEngine(engine, ("cpu",)))
    monkeypatch.setattr("importlib.util.find_spec", lambda name, *a, _real=importlib.util.find_spec: _real(name, *a) or name)
    assert not run_stage(ctx, load_stages()["transcribe"])
    failed = _stopped(ctx, "transcribe", "bad weights", "faster-whisper")
    assert failed["reportable"] is True


def test_mediapipe_breaks_on_a_frame(ctx_factory, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from rushes.stages import skin

    from .test_skin import _ctx, _face_clip

    monkeypatch.setenv("RUSHES_CACHE", str(tmp_path / "usercache"))

    class Broken:
        def detect_for_video(self, *_a):
            raise RuntimeError("graph has errors")

        def close(self):
            pass

    def opened():
        made = object.__new__(skin._Landmarker)
        made.lm, made.ts = Broken(), -1
        made.mp = SimpleNamespace(Image=lambda **_k: None, ImageFormat=SimpleNamespace(SRGB=1))
        return made

    monkeypatch.setattr(skin, "open_models", lambda _ctx: (opened, None, {"landmarker": "x", "segmenter": None}))
    ctx, _ = _ctx(ctx_factory, _face_clip(tmp_path / "take.mkv", 12), 0.4, [(0.0, 0.4)])
    assert not run_stage(ctx, load_stages()["skin"])
    _stopped(ctx, "skin", "skin retouch", "graph has errors", "MediaPipe")


def test_the_skin_finder_breaks_on_a_frame():
    from types import SimpleNamespace

    from rushes.pipeline import StageFailed
    from rushes.stages import skin

    made = object.__new__(skin._Segmenter)
    made.seg = SimpleNamespace(segment=lambda *_a: (_ for _ in ()).throw(RuntimeError("graph has errors")))
    made.mp = SimpleNamespace(Image=lambda **_k: None, ImageFormat=SimpleNamespace(SRGB=1))
    with pytest.raises(StageFailed, match="skin retouch: MediaPipe stopped with an error .*graph has errors"):
        made.segment(np.zeros((32, 32, 3), np.uint8))


def test_the_cut_out_breaks_in_its_step(ctx_factory, monkeypatch, tmp_path):
    from rushes.engines.matte import MATTE

    from .test_matte import _ctx, _ramp_clip, fake_engine

    engine = fake_engine(pattern="luma")

    def broken(*_a):
        raise RuntimeError("out of video memory")

    monkeypatch.setattr(type(engine), "run", broken)
    MATTE.register(engine)
    try:
        ctx, _ = _ctx(ctx_factory, _ramp_clip(tmp_path / "take.mp4"), 2.0, [(0.2, 0.8)])
        assert not run_stage(ctx, load_stages()["matte"])
    finally:
        MATTE._engines.pop(engine.manifest.id, None)
    failed = load_state(ctx)["stages"]["matte"]
    assert engine.manifest.id in failed["error"] and "out of video memory" in failed["error"] and failed["fix"]


@pytest.mark.parametrize("ready", [True, False])
def test_the_thumbnail_step_checks_its_own_tools(ctx_factory, tmp_path, ready):
    """The pictures are finished after QA, so the step itself must look: a cut-out that is there and gave nothing."""
    from .test_thumbs import _stage_ctx as pictures

    ctx = pictures(ctx_factory, tmp_path, face=True)
    ctx._shared["tool_ready"] = {t: (ready, f"get {t}") for t in toolreport.machine(ctx.p)}
    assert run_stage(ctx, load_stages()["thumbnails"]) is not ready
    if ready:
        failed = load_state(ctx)["stages"]["thumbnails"]
        assert failed["kind"] == "gate_failed" and "first_choice" in failed["error"]


def test_large_words_record_what_found_the_people(large_words, monkeypatch):  # noqa: F811
    """What the step writes, not only what it remembers: the report reads work/type.json."""
    from rushes.stages import spokentype

    def seen(ctx, *_a):
        ctx._shared[spokentype.PEOPLE] = {"missed": "the people finder stopped"}

    monkeypatch.setattr(spokentype, "quick_people", seen)
    ctx, doc = large_words()
    assert doc["people"] == {"missed": "the people finder stopped"}
    assert "people behind large words (MediaPipe people finder)" in _gate(ctx).info["first_choice"]["jobs"]


@pytest.mark.e2e
def test_the_full_render_records_an_encoder_that_broke(sample_run, monkeypatch):
    from rushes.artifacts import read_artifact
    from rushes.hardware import EncoderChoice
    from rushes.media import output_colour
    from rushes.pipeline import StageFailed
    from rushes.stages import render

    from .test_live_plan import ctx_of

    ctx = ctx_of(sample_run)
    real = render.encode_delivery

    def once(listing, audio, choice, dst, **kw):
        if choice.encoder == "h264_nvenc":
            raise StageFailed("no device")
        return real(listing, audio, choice, dst, **kw)

    monkeypatch.setattr(render, "encode_delivery", once)
    cpu = render._delivery_choices(ctx)[-1]
    ing, edl, plan = (read_artifact(ctx.w(f"{n}.json"), n) for n in ("ingest", "edl", "picture"))
    broken = EncoderChoice("cuda", "h264_nvenc", [], [], [])
    got = render.window_path(
        *(ctx, ing, edl, plan, ctx.w("captions.ass"), None, output_colour(None, int(plan["height"]))),
        dst=ctx.w("again.mp4"),
        choices=[broken, cpu],
    )
    assert got["encoder"]["encoder"] == cpu.encoder and got["encoder"]["failed"] == ["h264_nvenc"]


@pytest.mark.e2e
def test_the_render_step_says_that_an_encoder_broke(sample_run, monkeypatch):
    """An encoder this computer does not have, first in the list: the video is written, and the person is told."""
    from rushes.hardware import EncoderChoice
    from rushes.stages import render

    from .test_live_plan import ctx_of

    ctx = ctx_of(sample_run, **{"skin.enabled": False})
    cpu = render._delivery_choices(ctx)[-1]
    broken = EncoderChoice("cpu", "no_such_encoder", [], [], ["-c:v", "no_such_encoder"])
    monkeypatch.setattr(render, "_delivery_choices", lambda *_a, **_k: [broken, cpu])
    monkeypatch.setattr("rushes.render.fastpath.delivery_choices", lambda *_a: [broken, cpu])
    told = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, text, **kw: told.append(text))
    assert run_stage(ctx, load_stages()["render"], force=True)
    assert json.loads(ctx.o("master.json").read_text())["encoder"]["failed"] == ["no_such_encoder"]
    assert any(t.startswith("video export: no_such_encoder stopped with an error; libx264 wrote") for t in told)


# ------------------------------------------------------------------------------------------------------------ the table
HERE = "test_tools_broken"
NAMED = "test_toolreport::test_every_job_names_its_tool_version_and_loss"
MATRIX = "test_toolreport::test_tool_failure_matrix"
# tool -> (missing, crash, empty): the test that breaks it so, or in brackets why that cannot happen
TABLE = {
    "faster-whisper": ("test_toolreport::test_the_run_says_what_is_missing_before_its_first_step",
                       f"{HERE}::test_faster_whisper_crashes_in_its_step", f"{HERE}::test_a_recogniser_that_returns_nothing"),
    "whisper.cpp": ("(an alternative the person sets up: without it faster-whisper is the first choice)",
                    *[f"{HERE}::test_whisper_cpp_breaks"] * 2),
    "CTC": ("test_toolreport::test_first_choice_gate", *[f"{HERE}::test_word_alignment_breaks"] * 2),
    "YuNet": (NAMED, f"{HERE}::test_a_face_engine_that_crashes_stops_the_step_by_name", "(no face found is an answer)"),
    "MediaPipe": ("test_toolreport::test_first_choice_gate", f"{HERE}::test_mediapipe_breaks_on_a_frame",
                  "test_toolreport::test_a_landmarker_that_gives_nothing_back_is_named"),
    "MediaPipe people finder": (*[f"{HERE}::test_the_people_finder_breaks"] * 2, "(nobody found is an answer)"),
    "RapidOCR": (NAMED, f"{HERE}::test_reading_private_text_breaks", "(no text found is an answer)"),
    "Cinetic": (MATRIX, *["test_graphics_cinetic_kinds::test_cinetic_failure_records_the_affected_card"] * 2),
    "HyperFrames": ("(the second choice of cards of words; graphics says when neither is there)",
                    f"{HERE}::test_every_engine_that_crashes_is_named", "test_cards::test_a_web_page_card_is_drawn_when_cinetic_is_the_first_choice"),
    "earshot": (MATRIX, "test_generate_sfx::test_stage_keeps_the_pack_sound_when_the_provider_fails", MATRIX),
    "DeepFilterNet": (f"{HERE}::test_deepfilternet_is_missing", *[f"{HERE}::test_deepfilternet_breaks"] * 2),
    "ffmpeg-normalize": (MATRIX, *[f"{HERE}::test_ffmpeg_normalize_breaks"] * 2),
    "BiRefNet cut-out": (MATRIX, f"{HERE}::test_the_cut_out_breaks_in_its_step", MATRIX),
    "BiRefNet portrait": (*[f"{HERE}::test_the_thumbnail_step_checks_its_own_tools"] * 2,
                          "test_toolreport::test_one_hard_picture_is_told_and_stops_nothing"),
    "a local scene model": tuple([f"{HERE}::test_the_scene_model_breaks"] * 3),
    "a video generator": tuple([f"{HERE}::test_a_video_service_breaks"] * 3),
    "a music generator": tuple([f"{HERE}::test_a_music_service_breaks"] * 3),
    "an image service": tuple([f"{HERE}::test_an_image_service_breaks"] * 3),
    "the chosen encoder": ("(chosen among those that work here)", f"{HERE}::test_a_broken_encoder_hands_over_and_is_recorded",
                           f"{HERE}::test_the_full_render_records_an_encoder_that_broke"),
}  # fmt: skip


def test_every_first_choice_is_broken_in_every_way():
    """A new first choice needs a test for each fault, or a written reason why it cannot happen."""
    import importlib

    assert set(TABLE) == set(toolreport.machine({"audio.chain": "simple"}.get))
    for tool, proofs in TABLE.items():
        assert len(proofs) == len(FAULTS), tool
        for proof in proofs:
            if not proof.startswith("("):
                file, test = proof.split("::")
                assert callable(getattr(importlib.import_module(f"tests.{file}"), test)), proof


@pytest.mark.parametrize(
    "stage, tool, values",
    [
        ("scan", "RapidOCR", {"scan.ocr": True}),
        ("spokentype", "MediaPipe people finder", {"graphics.type": {"where": "key"}}),
        ("scenes", "an image service", {"scenes.enabled": True, "scenes.style": "paper"}),
        ("audio", "a music generator", {"audio.music_generate": "calm piano"}),
        ("skin", "MediaPipe", {"skin.enabled": True}),
        ("thumbnails", "BiRefNet portrait", {"thumbnails.count": 3}),
        ("ingest", "a video generator", {"broll.inserts": {"sea": {"generate": "waves"}}, "generate.enabled": True}),
    ],
)
def test_a_step_that_went_without_a_tool_runs_again_once_it_is_there(ctx_factory, stage, tool, values):
    from rushes.pipeline import cache_key

    keys = {}
    for wanted in (True, False):
        ctx = ctx_factory(**(values if wanted else {}))
        ctx.work.mkdir(parents=True, exist_ok=True)
        for ready in (True, False):
            ctx._shared["tool_ready"] = {t: (ready or t != tool, "") for t in toolreport.machine(ctx.p)}
            keys[wanted, ready] = cache_key(ctx, load_stages()[stage])
    assert keys[True, True] != keys[True, False]
    ctx._shared["tools_here"] = ctx._shared.pop("tool_ready")  # a draft has no QA, and shares the results of a full run
    assert keys[False, False] == cache_key(ctx, load_stages()[stage])
    if stage in ("spokentype", "scenes", "audio", "ingest"):  # the others have the job on by default
        assert keys[False, True] == keys[False, False]


def test_an_error_never_names_the_home_folder_on_any_system(monkeypatch):
    for home, path in [("/people/alice", "/people/alice/a.mov"), ("D:\\People\\alice", "D:\\People\\alice\\take\\a.mov")]:
        monkeypatch.setattr(crashed.Path, "home", lambda home=home: home)
        for error in (OSError(2, "No such file", path), RuntimeError(path.replace("\\", "/")), RuntimeError(path.upper())):
            if "\\" in home or path.upper() not in str(error):
                assert "alice" not in crashed.why(error).casefold(), error


def test_a_full_disk_is_not_a_broken_installation():
    assert "disk space" in crashed.fix(OSError(28, "No space left on device"), "install it again")
    lib = subprocess.CalledProcessError(127, "x", stderr=b"x: libgomp.so.1: cannot open shared object file: No such file")
    assert "libgomp.so.1" in crashed.fix(lib, "install it again")
    assert "memory" in crashed.fix(MemoryError(), "install it again")
    assert crashed.fix(OSError(2, "gone"), "install it again") == "install it again"
