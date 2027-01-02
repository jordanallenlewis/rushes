"""A saved selection determines the recordings and each recording's voice."""

import json
import shutil
from pathlib import Path

import pytest
import soundfile as sf

from rushes import canvas, hearing, media, pipeline, sources, sync_probe
from rushes.artifacts import read_artifact
from rushes.cache import rush_hash
from rushes.contract import RushesError
from rushes.stages import ingest
from rushes.storyboard import read

from .conftest import has_ffmpeg
from .test_hard_recordings import ingest as run_ingest
from .test_ingest_tracks import _dominant_hz, _multitrack
from .test_qa_v2 import _lip_run, _probe_reading
from .test_script_takes import clip, tone_at

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


def test_one_selected_recording_among_nine(ctx_factory, capsys):
    ctx = ctx_factory()
    for path in (Path(__file__).parent / "fixtures/real").iterdir():
        if path.suffix in media.VIDEO_EXT:
            shutil.copyfile(path, ctx.take / path.name)
    chosen = ctx.take / "studio.mp4"
    assert len(read.material(ctx.take)) == 9
    assert ingest.choose_rushes(ctx, ingest.media_files(ctx.take))[0].name == "rocket-frost.webm"
    sources.save(ctx.take, [{"file": chosen.name}])
    assert json.loads((ctx.take / sources.FILE).read_text()) == {
        "schema": "rushes.sources/1",
        "sources": [
            {
                "file": "studio.mp4",
                "role": "main",
                "state": "ready",
                "duration": 1.5,
                "audio_track": None,
                "hash": rush_hash(chosen, ctx.take / "_rushes" / "hashes.json"),
            }
        ],
    }
    answer, info = run_ingest(ctx.take, capsys)
    assert answer["ok"], answer
    assert Path(info["main"]) == chosen
    assert canvas.source_size(ctx) == (info["width"], info["height"])
    assert [p for p in ingest._inputs(ctx) if p.suffix in media.VIDEO_EXT] == [chosen]
    assert read.material(ctx.take) == [chosen]
    sources.save(ctx.take, [{"file": chosen.name}, {"file": "missing.mp4", "state": "pending"}])
    answer, info = run_ingest(ctx.take, capsys)
    assert not answer["ok"] and "missing.mp4" in str(answer["error"])


def test_join_uses_each_recordings_microphone(ctx_factory):
    ctx = ctx_factory(**{"ingest.clips": "*.mkv"})
    first, second = ctx.take / "a.mkv", ctx.take / "b.mkv"
    _multitrack(first, ["Desktop Mix", "Raw Mic"], [300, 700])
    _multitrack(second, ["Raw Mic", "Desktop Mix"], [1100, 1500])
    sources.save(ctx.take, [{"file": first.name}, {"file": second.name}])
    assert [r["audio_track"] for r in sources.read(ctx.take).rows] == [1, 0]
    ingest.ingest(ctx)
    samples, rate = sf.read(ctx.w("voice.wav"))
    assert [tone_at(samples, rate, t) for t in (1, 3)] == pytest.approx([700, 1100], abs=5)
    assert read_artifact(ctx.w("ingest.json"), "ingest")["sources"] == sources.read(ctx.take).rows
    rows = read.Reader(ctx, threads=1).files()
    assert [(r["name"], r["audio_track"]) for r in rows] == [("a.mkv", 1), ("b.mkv", 0)]


def test_join_preserves_the_selected_order(ctx_factory):
    ctx = ctx_factory(**{"ingest.clips": "*.mkv"})
    first, second = ctx.take / "b.mkv", ctx.take / "a.mkv"
    _multitrack(first, ["Mic"], [700])
    _multitrack(second, ["Mic"], [1100])
    sources.save(ctx.take, [{"file": first.name}, {"file": second.name}])
    ingest.ingest(ctx)
    assert [p for p, _, _ in hearing.sources(ctx)] == [first, second]
    assert read.material(ctx.take) == [first, second]


def test_selected_roles_win_over_globs_and_repeated_words(ctx_factory):
    ctx = ctx_factory(**{"ingest.cam": "*.mp4", "broll.inserts": {"detail": {"file": "*.mp4"}}})
    selected = [{"file": "main.mp4"}, {"file": "other.mp4"}, {"file": "detail.mp4", "role": "broll"}]
    for row in selected:
        clip(ctx.take / row["file"], 1, 500)
    sources.save(ctx.take, selected)
    main, cam, brolls = ingest.choose_rushes(ctx, ingest.media_files(ctx.take))
    assert (main.name, cam, brolls["detail"].name) == ("main.mp4", None, "detail.mp4")
    rows = read.Reader(ctx, threads=1).files()
    for row in rows:
        row["language"] = "en"
        row["words"] = [{"w": "word", "t0": i / 10, "t1": (i + 1) / 10} for i in range(8)]
    read.give_roles(rows)
    assert [r["role"] for r in rows] == ["talk", "talk", "footage"]


def test_saved_camera_and_recorder_use_their_own_tracks(ctx_factory, monkeypatch):
    ctx = ctx_factory(**{"ingest.sync": "xcorr", "ingest.audio_track": 0, "ingest.clips": "*.mkv"})
    rows = []
    for role, hz in (("main", 700), ("cam", 1100), ("audio", 1500)):
        name = f"{role}.mkv"
        _multitrack(ctx.take / name, ["Mic", "Spare"], [300, hz])
        rows.append({"file": name, "role": role, "audio_track": 1})
    sources.save(ctx.take, rows)
    seen = []
    monkeypatch.setattr("rushes.models.model_path", lambda _: ctx.take / "model")
    monkeypatch.setattr("rushes.sync_probe.measure", lambda path, **kw: seen.append((path.name, kw.get("audio_track", 0))) or {})
    ingest.ingest(ctx)
    info = read_artifact(ctx.w("ingest.json"), "ingest")
    assert Path(info["main"]).name == "main.mkv" and Path(info["cam"]).name == "cam.mkv"
    assert info["audio_track"]["file"] == "audio.mkv" and info["audio_track"]["index"] == 1
    assert _dominant_hz(ctx.w("voice.wav")) == pytest.approx(1500, abs=5)
    assert _dominant_hz(ctx.w("main_audio.wav")) == pytest.approx(700, abs=5)
    assert _dominant_hz(ctx.w("cam_audio.wav")) == pytest.approx(1100, abs=5)
    assert seen == [("cam.mkv", 1)]
    assert tone_at(sync_probe._audio(ctx.take / "cam.mkv", 0, 1, 1), sync_probe.SR, 0.5) == pytest.approx(1100, abs=5)


@pytest.mark.parametrize("joined", [False, True])
def test_lip_sync_checks_the_selected_voice(ctx_factory, monkeypatch, joined):
    from rushes.stages import qa

    ctx = ctx_factory()
    r = _lip_run(ctx)
    ing = r._arts["work/ingest.json"]
    if joined:
        ing["cam"] = None
        ing["sources"] = [{"role": "main", "audio_track": i} for i in [1, 0]]
    else:
        ing["sources"] = [{"role": "cam", "audio_track": 1}]
    measure = _probe_reading({"master.mp4": -4, "cam.mp4": -4, "main.mp4": -4})
    seen = []

    def check(path, **kw):
        seen.append((path.name, kw.get("audio"), kw.get("audio_track", 0)))
        return measure(path, **kw)

    monkeypatch.setattr("rushes.models.model_path", lambda _: Path("model"))
    monkeypatch.setattr(sync_probe, "measure", check)
    qa.lip_sync_gate(r)
    want = ("main.mp4", ctx.w("voice.wav"), 0) if joined else ("cam.mp4", None, 1)
    assert seen == [("master.mp4", None, 0), want]
    assert r.gates["lip_sync"]


def test_cache_follows_the_selection(ctx_factory):
    ctx = ctx_factory()
    stage = pipeline.REGISTRY["ingest"]
    _multitrack(ctx.take / "first.mkv", ["Mic", "Spare"], [300, 700])
    clip(ctx.take / "last.mp4", 1, 0, tracks=0)
    rows = [{"file": "first.mkv"}, {"file": "last.mp4"}]
    keys = [pipeline.cache_key(ctx, stage)]
    sources.save(ctx.take, rows)
    keys.append(pipeline.cache_key(ctx, stage))
    (ctx.take / "unused.mp4").write_bytes(b"unused")
    assert pipeline.cache_key(ctx, stage) == keys[-1]
    sources.save(ctx.take, rows[::-1], audio_track=0)
    keys.append(pipeline.cache_key(ctx, stage))
    rows[0]["audio_track"] = "Spare"
    sources.save(ctx.take, rows[::-1])
    keys.append(pipeline.cache_key(ctx, stage))
    assert len(set(keys)) == 4
    ingest.ingest(ctx)
    x, sr = sf.read(ctx.w("voice.wav"))
    assert not x[: sr // 2].any()
    assert tone_at(x, sr, 2) == pytest.approx(700, abs=5)


def test_bad_choice_keeps_the_last_selection(ctx_factory):
    ctx = ctx_factory()
    video = ctx.take / "take.mkv"
    _multitrack(video, ["Mic", "Other"], [300, 700])
    sources.save(ctx.take, [{"file": video.name}], audio_track=1)
    saved = sources.read(ctx.take)
    assert saved.rows[0]["audio_track"] == 1
    for bad in (-1, True, 2, "absent"):
        with pytest.raises(RushesError, match=video.name):
            sources.save(ctx.take, [{"file": video.name, "audio_track": bad}])
        assert sources.read(ctx.take) == saved
    with pytest.raises(RushesError):
        sources.save(ctx.take, [{"file": "../take.mkv"}])
    assert sources.read(ctx.take) == saved


@pytest.mark.parametrize("problem", ["missing", "changed", "pending", "invalid", "negative", "past", "duplicate", "unknown"])
def test_unusable_selection_stops_the_edit(ctx_factory, problem):
    ctx = ctx_factory()
    chosen = ctx.take / "studio.mp4"
    shutil.copyfile(Path(__file__).parent / "fixtures/real/studio.mp4", chosen)
    shutil.copyfile(chosen, ctx.take / "other.mp4")
    sources.save(ctx.take, [{"file": chosen.name}])
    record = ctx.take / sources.FILE
    doc = json.loads(record.read_text())
    if problem == "missing":
        chosen.unlink()
    elif problem == "changed":
        chosen.write_bytes(b"another recording")
    elif problem == "pending":
        sources.save(ctx.take, [{"file": chosen.name}, {"file": "more.mp4", "state": "pending"}])
    elif problem == "invalid":
        record.write_text("{")
    else:
        if problem == "duplicate":
            doc["sources"] *= 2
        elif problem == "unknown":
            doc["schema"] = "rushes.sources/9"
        else:
            doc["sources"][0]["audio_track"] = -1 if problem == "negative" else 1
        record.write_text(json.dumps(doc))
    with pytest.raises(RushesError) as error:
        ingest.ingest(ctx)
    assert error.value.kind == "bad_input" and error.value.fix
    assert not ctx.w("ingest.json").exists()
