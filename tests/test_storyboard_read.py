"""The light read (rushes.storyboard.read): order of partial results, damage, cache, sound without speech."""

import importlib.machinery
import json
import subprocess
import sys
import types

import numpy as np
import pytest

from rushes.engines import asr
from rushes.storyboard import read
from rushes.storyboard.propose import rules_plan
from rushes.storyboard.read import Reader, copy_fps, give_roles, material, pieces_of, shots_of
from tests.test_plan_package_text import _ctx

SENTENCE = "The bridge was closed for nine years and nobody could say why .".split()


def _clip(path, seconds=3, tone=True, color="gray", extra=()):
    sound = ["-f", "lavfi", "-i", f"sine=300:d={seconds}"] if tone else []
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color={color}:s=320x180:r=25:d={seconds}", *sound, *extra,
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", *(["-c:a", "aac"] if tone else []), str(path)],
        check=True,
    )  # fmt: skip


@pytest.fixture
def heard(monkeypatch):
    """A recogniser that hears one sentence in every sound; ``calls`` counts how often it ran."""
    calls = []

    class Fake:
        def run(self, req, ctx):
            calls.append(req)
            words = [{"w": w, "t0": round(0.2 * k, 2), "t1": round(0.2 * k + 0.15, 2)} for k, w in enumerate(SENTENCE)]
            return asr.AsrRes(words, "en")

    from rushes import voice_activity

    installed = types.ModuleType("faster_whisper")  # the recogniser above stands in for it, also where it is not installed
    installed.__spec__ = importlib.machinery.ModuleSpec("faster_whisper", None)
    monkeypatch.setitem(sys.modules, "faster_whisper", installed)
    monkeypatch.setattr(voice_activity, "speech_spans", lambda wav: [(0.0, 3.0)])
    monkeypatch.setattr(read, "_aligned", lambda words, wav, threads: (words, "aligned"))
    monkeypatch.setattr("rushes.stages.transcribe.align_mode", lambda ctx, engine: ("none", "not in this test"))
    monkeypatch.setattr("rushes.transcript_fit.speech_spans", lambda wav: [])
    monkeypatch.setattr("rushes.engines.Engines.select", lambda self, *a, **k: Fake(), raising=False)
    return calls


def _reader(ctx, monkeypatch):
    told = []
    monkeypatch.setattr("rushes.stages.analyze._select_face", lambda ctx: (None, "not in this test"))
    return Reader(ctx, lambda kind, **data: told.append((kind, data)), threads=2), told


def test_partial_results_arrive_in_order(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "clip 10.mp4")
    _clip(ctx.take / "clip 2.mp4")
    reader, told = _reader(ctx, monkeypatch)
    early = []
    look = reader.read(lambda: early.append(len(told)))
    kinds = [k for k, _ in told]
    assert [d["file"] for k, d in told[:2]] == ["clip 2.mp4", "clip 10.mp4"] and kinds[:2] == ["file", "file"]
    assert kinds[-1] == "read" and kinds.count("words") == 2 and kinds.count("pictures") == 2
    for name in ("clip 2.mp4", "clip 10.mp4"):
        mine = [k for k, d in told if d.get("file") == name]
        assert mine.index("file") < mine.index("copy") < mine.index("pictures")
    at = [d["at"] for _, d in told]
    assert at == sorted(at)
    assert [r["name"] for r in look["files"]] == ["clip 2.mp4", "clip 10.mp4"]
    assert all(r["copies"] and r["shots"][0]["still"] for r in look["files"])


def test_a_damaged_file_does_not_stop_the_rest(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "good.mp4")
    (ctx.take / "broken.mp4").write_bytes(b"not a video" * 100)
    reader, told = _reader(ctx, monkeypatch)
    look = reader.read()
    rows = {r["name"]: r for r in look["files"]}
    assert rows["good.mp4"]["words"] and rows["good.mp4"]["shots"]
    assert rows["broken.mp4"]["role"] == "unreadable" and "broken.mp4" in rows["broken.mp4"]["problem"]
    assert str(ctx.take) not in rows["broken.mp4"]["problem"]
    assert any(k == "problem" and d["file"] == "broken.mp4" for k, d in told)


def test_only_damaged_files_is_an_error_with_a_way_out(tmp_path, monkeypatch, heard):
    from rushes.contract import RushesError

    ctx = _ctx(tmp_path)
    (ctx.take / "broken.mp4").write_bytes(b"no")
    with pytest.raises(RushesError) as e:
        _reader(ctx, monkeypatch)[0].read()
    assert e.value.fix


def test_a_second_read_is_a_cache_hit(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "a.mp4")
    first = _reader(ctx, monkeypatch)[0].read()
    assert len(heard) == 2 and heard[0].detect_only and all(req.all_threads for req in heard)
    ran = []
    monkeypatch.setattr(read, "run", lambda *a, **k: ran.append(a))
    second = _reader(ctx, monkeypatch)[0].read()
    assert len(heard) == 2 and not ran
    assert json.dumps(second["files"], sort_keys=True) == json.dumps(first["files"], sort_keys=True)


@pytest.mark.parametrize("silent", [False, True])
def test_no_words_without_a_voice(tmp_path, monkeypatch, heard, silent):
    from rushes import voice_activity

    monkeypatch.setattr(voice_activity, "speech_spans", lambda wav: [(0.2, 0.9)] if silent else [])
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "a.mp4", extra=("-af", "volume=0") if silent else ())
    row = _reader(ctx, monkeypatch)[0].read()["files"][0]
    assert row["words"] == [] and row["role"] == "footage"
    assert bool(heard) != silent
    if silent:
        assert row["timing"] == "none"


def test_the_sketch_reads_a_recording_in_its_own_language(tmp_path, monkeypatch):
    """ "Er" and "um" are German words and English sounds: read as English, the sketch lost the first word."""
    from rushes.storyboard import board

    said = "Er geht um das Haus herum . Sie wohnt in der Sch- in der Schule .".replace(" .", ".").split()
    words = [{"w": w, "t0": round(0.1 + 0.2 * k, 2), "t1": round(0.25 + 0.2 * k, 2)} for k, w in enumerate(said)]
    ctx = _ctx(tmp_path)
    ctx.profile.values.update({"transcribe.language": "de", "cut.fillers": "remove", "cut.false_starts": "remove"})
    _clip(ctx.take / "a.mp4", seconds=4)
    (ctx.take / "transcript.json").write_text(json.dumps({"words": words}), encoding="utf-8")
    look = _reader(ctx, monkeypatch)[0].read()
    board.number_shots(look)
    text = " ".join(u["text"] for u in board.units_of(look, ctx.profile))
    assert text == " ".join(said)  # a plausible false start is no licence to remove a word


def test_the_read_measures_where_the_video_can_start_and_end(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "a.mp4")
    (row,) = _reader(ctx, monkeypatch)[0].read()["files"]
    assert row["edges"]["starts"].keys() <= {str(k) for k in range(len(row["words"]))} and row["edges"]["starts"]
    assert read.edges_kept(ctx.take.__class__(row["dir"]), row["words"], read.edges_tag(ctx.profile)) == row["edges"]


def test_a_line_the_recogniser_dropped_is_heard_again(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path, **{"transcribe.language": "en"})
    _clip(ctx.take / "a.mp4", seconds=20)
    late = [{"w": w, "t0": 4.2 + k, "t1": 4.8 + k} for k, w in enumerate("nobody saw the red boats".split())]
    asked = []

    class Drops:
        def run(self, req, ctx):
            asked.append(read.probe(req.audio)["format"]["duration"])
            first = [{"w": w, "t0": 0.2 * k, "t1": 0.2 * k + 0.15} for k, w in enumerate(SENTENCE)]
            return asr.AsrRes(late if len(asked) > 1 else first, "en")

    monkeypatch.setattr("rushes.transcript_fit.speech_spans", lambda wav: [(0.0, 2.6), (6.0, 10.4)])
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda wav: [(0.0, 2.6), (6.0, 10.4)])
    monkeypatch.setattr("rushes.engines.Engines.select", lambda self, *a, **k: Drops(), raising=False)
    row = _reader(ctx, monkeypatch)[0].read()["files"][0]
    assert [w["w"] for w in row["words"]] == [*SENTENCE, "nobody", "saw", "the", "red", "boats"]
    assert len(asked) == 2 and float(asked[1]) < 11 and row["unclear"] == []


def test_speech_nobody_understood_is_told(tmp_path, monkeypatch, heard):
    from rushes.storyboard import board

    ctx = _ctx(tmp_path, **{"transcribe.language": "en"})
    _clip(ctx.take / "a.mp4", seconds=12)
    monkeypatch.setattr("rushes.transcript_fit.speech_spans", lambda wav: [(0.0, 2.6), (6.0, 10.0)])
    first = [{"w": w, "t0": 0.2 * k, "t1": 0.2 * k + 0.15} for k, w in enumerate(SENTENCE)]
    monkeypatch.setattr(
        "rushes.stages.transcribe.faster_whisper", lambda ctx, wav, *a, **k: first if wav.stem == "heard16" else []
    )
    reader, told = _reader(ctx, monkeypatch)
    look = reader.read()
    assert look["files"][0]["unclear"] == [[6.0, 10.0]]
    assert [d["message"] for k, d in told if k == "problem" and "understood" in d["message"]] == [
        "Somebody speaks in a.mp4 at 0:06, but the words were not understood."
    ]
    board.number_shots(look)
    units = board.units_of(look, ctx.profile)
    doc = board.lay_out(look, units, rules_plan(look, units, ctx.profile), ctx.profile)
    out = next(b for b in doc["left_out"] if b.get("title") == "Speech not understood")
    assert (out["at"]["t0"], out["at"]["t1"], out["keep"]) == (6.0, 10.0, False)
    assert out["why"] == "somebody speaks here, but the words were not understood"
    assert "words were not understood" in " ".join(board.show(doc).split())


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (subprocess.CalledProcessError(3, ["whisper-cli"]), "the speech recognition tool failed"),
        (RuntimeError("the sound file is damaged"), "RuntimeError"),
        (KeyError("transcription"), "KeyError"),
    ],
)
def test_a_recogniser_that_fails_on_one_file_does_not_stop_the_others(tmp_path, monkeypatch, heard, error, said):
    """whisper-cli ends with an error on one recording: that one is named, the other still has its words."""
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "a.mp4")
    _clip(ctx.take / "b.mp4", seconds=4)
    first = [{"w": w, "t0": 0.2 * k, "t1": 0.2 * k + 0.15} for k, w in enumerate(SENTENCE)]

    def whisper(ctx, wav, *a, **k):
        if "4." in read.probe(wav)["format"]["duration"][:2]:
            raise error
        return [dict(w) for w in first]

    monkeypatch.setattr("rushes.stages.transcribe.asr_engine", lambda ctx, sidecar=True: "whisper.cpp")
    monkeypatch.setattr("rushes.stages.transcribe.whisper_cpp", whisper)
    reader, told = _reader(ctx, monkeypatch)
    a, b = reader.read()["files"]
    assert len(a["words"]) == len(SENTENCE) and a["problem"] is None
    assert b["words"] == [] and b["problem"] == f"The words of b.mp4 could not be read: {said}."
    assert b["shots"] and [k for k, _ in told][-1] == "read"


def test_clean_speech_is_listened_to_once(tmp_path, monkeypatch, heard):
    """Listening again costs a second storyboard: only a stretch with speech and no words is worth it."""
    ctx = _ctx(tmp_path, **{"transcribe.language": "en"})
    _clip(ctx.take / "a.mp4")
    monkeypatch.setattr("rushes.transcript_fit.speech_spans", lambda wav: [(0.0, 2.6)])
    assert _reader(ctx, monkeypatch)[0].read()["files"][0]["words"] and len(heard) == 1


def test_a_drawn_out_uh_is_no_speech_that_was_not_understood():
    uh = [{"w": "back,", "t0": 1.0, "t1": 1.4}, {"w": "uh,", "t0": 2.5, "t1": 2.52}, {"w": "then", "t0": 2.9, "t1": 3.1}]
    assert read.unclear([{"t0": 1.4, "t1": 2.5, "speech_s": 1.1}], uh) == []
    assert read.unclear([{"t0": 1.4, "t1": 4.5, "speech_s": 3.0}], uh) == [[1.4, 4.5]]
    assert read.unclear([{"t0": 1.4, "t1": 2.5, "speech_s": 1.1}], uh[::2]) == [[1.4, 2.5]]


def test_the_originals_are_never_written_to(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "a.mp4")
    before = {p.name: p.read_bytes() for p in ctx.take.iterdir() if p.is_file()}
    _reader(ctx, monkeypatch)[0].read()
    assert {p.name: p.read_bytes() for p in ctx.take.iterdir() if p.is_file()} == before


def test_material_sorts_numbers_by_value(tmp_path):
    for name in ("b 10.mp4", "b 9.mp4", ".hidden.mp4", "notes.txt", "a.wav", "c.jpg"):
        (tmp_path / name).touch()
    assert [p.name for p in material(tmp_path)] == ["a.wav", "b 9.mp4", "b 10.mp4", "c.jpg"]


def test_pieces_cover_the_picture_once():
    row = {"picture_s": 61.0, "duration": 61.0}
    pieces = pieces_of(row)
    assert pieces[0][1] == 0.0 and pieces[-1][2] == 61.0
    assert all(a[2] == b[1] for a, b in zip(pieces, pieces[1:]))


def test_copy_fps_keeps_the_rhythm_of_the_original():
    assert copy_fps(25.0) == 25.0 and copy_fps(60.0) == 30.0 and copy_fps(50.0) == 25.0


def _look(diffs, faces, luma=0.5, detail=0.2):
    n = len(diffs)
    return {"from": 0.0, "to": n / read.CUT_FPS, "diffs": diffs, "luma": [luma] * n if np.isscalar(luma) else luma,
            "detail": [detail] * n, "faces": faces, "first": [[0.5]], "last": [[0.5]]}  # fmt: skip


def test_a_hard_cut_makes_a_new_shot():
    diffs = [0.005] * 100
    diffs[50] = 0.4
    row = {"name": "a.mp4", "picture_s": 10.0, "duration": 10.0, "width": 320, "height": 180}
    shots = shots_of(row, [_look(diffs, [[0, 0.0]] * 50)])
    assert len(shots) == 2 and shots[1]["t0"] == pytest.approx(5.0, abs=0.15)
    assert shots[0]["t0"] == 0.0 and shots[-1]["t1"] == pytest.approx(10.0, abs=0.01)


def test_a_slow_blend_is_a_new_shot_and_a_pan_is_not():
    a, b = np.full(40, 60.0), np.linspace(60, 200, 40)
    mix = np.clip((np.arange(100) - 45) / 10, 0, 1)[:, None]
    assert read.blends_of(a * (1 - mix) + b * mix) == pytest.approx([50], abs=3)
    pan = np.array([60 + 100 * np.sin(np.arange(40) / 6 + k / 12) ** 2 for k in range(100)])
    assert read.blends_of(pan) == []


def test_a_silent_picture_is_footage_and_a_voice_is_talk():
    base = {"shots": [], "problem": None, "sound": True, "duration": 9.0}
    rows = [
        {**base, "name": "a", "kind": "video", "words": [{"w": w, "t0": k * 0.3, "t1": k * 0.3 + 0.2} for k, w in enumerate(SENTENCE)]},
        {**base, "name": "b", "kind": "video", "words": []},
        {**base, "name": "c", "kind": "still", "words": []},
    ]  # fmt: skip
    give_roles(rows)
    assert [r["role"] for r in rows] == ["talk", "footage", "still"]


def test_no_thread_is_left_over_while_words_and_pictures_are_read(tmp_path):
    reader = Reader(_ctx(tmp_path), threads=3)
    reader.rows = [{"kind": "video"}, {"kind": "sound"}]
    assert (reader.share_of("words"), reader.share_of("pictures")) == (2, 1)
    reader.seconds["pictures"] = 1.0
    assert reader.share_of("words") == 3
    for threads, words, pictures in ((1, 1, 1), (2, 1, 1), (4, 2, 2), (7, 4, 3)):
        reader = Reader(_ctx(tmp_path), threads=threads)
        reader.rows = [{"kind": "video"}]
        assert (reader.share_of("words"), reader.share_of("pictures")) == (words, pictures)
        reader.rows = [{"kind": "sound"}]
        assert reader.share_of("words") == threads


def test_a_sound_is_heard_with_the_model_loaded_once(tmp_path, monkeypatch):
    """Listening again to a few seconds must not cost another load of the model; afterwards it is gone."""
    import soundfile as sf

    from rushes.stages import transcribe as T

    loaded, asked, freed = [], [], []

    class Model:
        def __init__(self, *a, **k):
            loaded.append(a)

        def transcribe(self, audio, **k):
            asked.append(len(audio))
            word = types.SimpleNamespace(word=" hello", start=0.2, end=0.9, probability=1.0)
            return iter([types.SimpleNamespace(words=[word])]), types.SimpleNamespace(language="en")

    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    monkeypatch.setattr(asr, "release_model", freed.append)
    monkeypatch.setattr(asr, "cuda_devices", lambda: 0)
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda wav: [(0.1, 11.0)])
    monkeypatch.setattr("rushes.transcript_fit.speech_spans", lambda wav: [(0.1, 1.0), (8.0, 11.0)])
    wav = tmp_path / "a.wav"
    sf.write(wav, np.zeros(16000 * 12, "float32"), 16000)
    ctx = _ctx(tmp_path, **{"transcribe.language": "en"})
    for n in (1, 2):
        got = T.hear(ctx, wav, "faster-whisper", "none", local=True)
        assert got["words"] and len(asked) == 3 * n and len(loaded) == n == len(freed)


def test_more_threads_never_change_what_is_asked(tmp_path, monkeypatch):
    """The storyboard takes every thread it is given; the recogniser is asked for the same search as in the full run."""
    import soundfile as sf

    from rushes.engines.ports import EngineCtx

    seen = []

    class Model:
        def __init__(self, *a, **k):
            seen.append(k)

        def transcribe(self, audio, **k):
            seen.append(k)
            return iter([]), types.SimpleNamespace(language="en")

    monkeypatch.setattr("rushes.speech_model.verified_path", lambda model, **kw: tmp_path)
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    seeds = []
    monkeypatch.setitem(sys.modules, "ctranslate2", types.SimpleNamespace(set_random_seed=seeds.append))
    wav = tmp_path / "a.wav"
    sf.write(wav, np.zeros(16000, "float32"), 16000)
    for every in (False, True):
        asr.faster_whisper.fn(asr.AsrReq(wav, "small.en", all_threads=every), EngineCtx("cpu", tmp_path, {}, lambda m: None))
    assert seeds == [42, 42]  # its random guesses are the same every time
    (load, ask), (load_all, ask_all) = seen[:2], seen[2:]
    assert ask == ask_all and load_all == load | {"cpu_threads": 1}


def test_a_shout_in_one_of_several_clips_leaves_them_all_footage():
    shout = {"name": "jump.mp4", "kind": "video", "duration": 12.0, "words": [{"w": "Woo!", "t0": 3.0, "t1": 3.6}], "shots": []}
    ride = {"name": "ride.mp4", "kind": "video", "duration": 20.0, "words": [], "shots": []}
    talk = [{"w": f"word{i}", "t0": i * 0.5, "t1": i * 0.5 + 0.4} for i in range(20)]
    host = {"name": "host.mp4", "kind": "video", "duration": 12.0, "words": talk, "shots": []}
    still = {"name": "map.png", "kind": "still", "duration": 0.0, "words": [], "shots": []}

    def roles(*rows):
        rows = [dict(r, language="en") for r in rows]
        give_roles(rows)
        return [r["role"] for r in rows]

    assert roles(shout, ride) == ["footage", "footage"]
    assert roles(shout, host) == ["footage", "talk"]
    assert roles(shout) == ["talk"] and roles(shout, still) == ["talk", "still"]  # as the full edit takes a single recording


def test_only_the_recording_with_sound_gets_the_transcript(tmp_path, monkeypatch, heard):
    from rushes import speech_model

    ctx = _ctx(tmp_path, **{"transcribe.language": "en"})
    _clip(ctx.take / "view.mp4", tone=False)
    _clip(ctx.take / "talk.mp4")
    (ctx.take / "transcript.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nWelcome aboard.\n")
    assert speech_model.state(ctx.profile, ctx.take)["state"] == "ready"
    reader, _ = _reader(ctx, monkeypatch)
    talk, view = reader.files()
    reader.words()
    assert not heard and talk["timing"] == "sidecar" and not view["words"]
    assert talk["words"][0]["w"] == "Welcome"
