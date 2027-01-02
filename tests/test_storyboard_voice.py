"""The storyboard plays and recognises the microphone saved for each recording."""

import json
import shutil
from pathlib import Path

import pytest
import soundfile as sf

from rushes import hearing, languages, media, sources
from rushes.artifacts import read_artifact
from rushes.contract import RushesError
from rushes.serve.storyboard import KEY, Boards
from rushes.stages import ingest, transcribe
from rushes.storyboard import read

from .conftest import has_ffmpeg
from .test_ingest_tracks import _dominant_hz, _multitrack

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


@pytest.fixture
def recognised(monkeypatch):
    """Stand in for the model only. Each microphone says its own word."""
    calls = []

    def hear(ctx, wav, engine, amode, *, local=False):
        assert sf.info(wav).samplerate == 16000
        hz = round(_dominant_hz(wav))
        calls.append(hz)
        word = {300: "first", 700: "second", 1100: "third"}[hz]
        return {"words": [{"w": word, "t0": 0.3, "t1": 0.8}], "gaps": [], "record": languages.decision("en"), "ran": {}}

    monkeypatch.setattr(transcribe, "hear", hear)
    monkeypatch.setattr(read, "_aligned", lambda words, wav, threads: (words, "aligned"))
    return calls


def _read(ctx):
    reader = read.Reader(ctx, threads=1)
    rows = reader.files()
    reader.words()
    assert not any(r["problem"] for r in rows)
    return rows


def test_saved_voice_replaces_cached_playback_and_words(ctx_factory, recognised):
    ctx = ctx_factory(**{"ingest.audio_track": 0, "transcribe.engine": "faster-whisper", "transcribe.align": "none"})
    path = ctx.take / "take.mkv"
    _multitrack(path, ["Raw Mic", "Spare"], [300, 700])
    boards = Boards()
    (first,) = _read(ctx)
    assert first["words"][0]["w"] == "first"

    sources.save(ctx.take, [{"file": path.name, "audio_track": 1}])
    (second,) = _read(ctx)
    files = boards.files(ctx.take, ctx.profile.name)
    key = files[path.name]["key"]
    assert KEY.fullmatch(key) and files[path.name]["voice"]
    play = ctx.take / "_rushes" / read.LOOK_DIR / key / "voice24.wav"
    assert sf.info(play).samplerate == 24000
    assert _dominant_hz(play) == pytest.approx(700, abs=5)
    assert second["words"][0]["w"] == boards.words(ctx.take, files)[path.name][0]["w"] == "second"
    assert recognised == [300, 700]

    ingest.ingest(ctx)
    assert _dominant_hz(ctx.w("voice.wav")) == pytest.approx(700, abs=5)
    transcribe.transcribe(ctx.for_stage("transcribe"))
    assert read_artifact(ctx.w("transcribe.json"), "transcribe")["from"] == "storyboard"
    assert read_artifact(ctx.w("words.json"), "words")[0]["w"] == "second"

    sources.save(ctx.take, [{"file": path.name, "audio_track": 0}])
    (again,) = _read(ctx)
    assert again["dir"] == first["dir"] and again["words"] == first["words"]
    assert recognised == [300, 700]
    assert hearing.shown(ctx)[0]["w"] == "second"  # the existing edit still uses the ingested selection


def test_swapped_microphones_follow_each_clip(ctx_factory, recognised):
    ctx = ctx_factory(**{"transcribe.engine": "faster-whisper", "transcribe.align": "none"})
    _multitrack(ctx.take / "a.mkv", ["Desktop Mix", "Raw Mic"], [300, 700])
    _multitrack(ctx.take / "b.mkv", ["Raw Mic", "Desktop Mix"], [1100, 1500])
    sources.save(ctx.take, [{"file": "a.mkv"}, {"file": "b.mkv"}])
    rows = _read(ctx)
    assert [_dominant_hz(Path(r["dir"]) / "voice24.wav") for r in rows] == pytest.approx([700, 1100], abs=5)
    assert recognised == [700, 1100]
    ingest.ingest(ctx)
    assert [w["w"] for w in hearing.shown(ctx)] == ["second", "third"]


def test_a_silent_microphone_never_uses_the_mix(ctx_factory, recognised):
    ctx = ctx_factory(**{"transcribe.align": "none"})
    path = ctx.take / "silent.mkv"
    _multitrack(path, ["Mix", "Mic"], [300, 0])
    sources.save(ctx.take, [{"file": path.name, "audio_track": "Mic"}])
    (row,) = _read(ctx)
    assert not recognised and row["words"] == [] and row["speech"]["silent"]
    assert all(media.holds_nothing(wav) for wav in read.voice_files(row))


def test_identical_files_can_use_different_microphones(ctx_factory, recognised):
    ctx = ctx_factory(**{"ingest.sync": "none", "transcribe.align": "none"})
    main, recorder = ctx.take / "main.mkv", ctx.take / "recorder.mkv"
    _multitrack(main, ["Mix", "Mic"], [300, 700])
    shutil.copyfile(main, recorder)
    sources.save(ctx.take, [{"file": main.name, "audio_track": 0}, {"file": recorder.name, "role": "audio", "audio_track": 1}])
    rows = _read(ctx)
    read.give_roles(rows)
    assert recognised == [300, 700] and [r["role"] for r in rows] == ["footage", "talk"]
    files = Boards().files(ctx.take, ctx.profile.name)
    assert files[main.name]["key"] != files[recorder.name]["key"]
    ingest.ingest(ctx)
    assert [w["w"] for w in hearing.shown(ctx)] == ["second"]


@pytest.mark.parametrize("missing", [None, 2])
def test_an_unavailable_voice_cannot_reuse_the_mix(ctx_factory, recognised, missing):
    ctx = ctx_factory(**{"transcribe.align": "none"})
    path = ctx.take / "take.mkv"
    _multitrack(path, ["Mix", "Mic"], [300, 700])
    sources.save(ctx.take, [{"file": path.name, "audio_track": 0}])
    _read(ctx)
    record = ctx.take / sources.FILE
    doc = json.loads(record.read_text())
    doc["sources"][0]["audio_track"] = missing
    record.write_text(json.dumps(doc))
    with pytest.raises(RushesError, match=path.name) as error:
        read.Reader(ctx, threads=1).files()
    assert error.value.kind == "bad_input" and error.value.fix
    with pytest.raises(RushesError, match=path.name):
        Boards().files(ctx.take, ctx.profile.name)
    assert recognised == [300]
