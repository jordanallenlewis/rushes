"""The storyboard and the full edit hear the same words (rushes.hearing, #1016)."""

import json
import os
import re
import subprocess
import sys
import types
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import align, hearing
from rushes.artifacts import read_artifact, write_artifact
from rushes.engines import asr
from rushes.stages import transcribe as T
from rushes.storyboard import read
from tests.test_plan_package_text import _ctx

RATE = 16000
SAID = "The bridge was closed for nine years and nobody could say why.".split()


def _voice(seconds, seed):
    """Sound that is unlike any other seed's: noise whose level goes up and down."""
    rng = np.random.default_rng(seed)
    at = np.arange(0, seconds + 1, 0.25)
    level = np.interp(np.arange(int(seconds * RATE)), at * RATE, rng.random(len(at)))
    x = np.convolve(rng.standard_normal(len(level)), np.ones(8) / 8, "same")
    return (0.3 * level * x).astype("float32")


@pytest.fixture
def take(tmp_path, monkeypatch):
    """A take of recordings and a recogniser that hears ``said`` in every sound; ``asked`` counts how often it ran."""
    ctx = _ctx(tmp_path)
    asked, said = [], {"words": SAID}

    def recognise(self, req, ctx):
        asked.append(req)
        words = [{"w": w, "t0": 0.5 + 0.3 * k, "t1": 0.7 + 0.3 * k} for k, w in enumerate(said["words"])]
        return asr.AsrRes(words, "en", version="1")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(__version__="1.2"))  # not in every install
    engine = type("Fake", (), {"run": recognise})
    monkeypatch.setattr("rushes.engines.Engines.select", lambda self, *a, **k: engine(), raising=False)
    monkeypatch.setattr(T, "asr_engine", lambda ctx, sidecar=True: "faster-whisper")
    monkeypatch.setattr(T, "align_mode", lambda ctx, engine, exact=False: ("none", "not in this test"))
    monkeypatch.setattr(read, "_aligned", lambda words, wav, threads: (words, "aligned"))
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda wav: said.get("voice", [(0.4, 5.6)]))
    monkeypatch.setattr("rushes.transcript_fit.speech_spans", lambda wav: said.get("speech", [(0.5, 4.3)]))
    return ctx, asked, said


def _record(ctx, **sounds):
    for name, x in sounds.items():
        sf.write(ctx.take / f"{name}.wav", x, RATE)


def _look(ctx, missing=None):
    for path in sorted(ctx.take.glob("*.wav")):
        row = read.look_at_file(path, ctx.take, ctx.take / "_rushes" / "hashes.json", ctx.take / "_rushes" / read.LOOK_DIR)
        if path.name == missing:
            read.voice_files(row)
        else:
            read.hear_words(row, ctx.for_stage("storyboard"), 1)


def _edit(ctx, voice, **ingest):
    sf.write(ctx.w("voice.wav"), voice, RATE)
    write_artifact(ctx.w("ingest.json"), "ingest", {"main": str(ctx.take / "a.wav"), "duration": len(voice) / RATE,
                                                    "width": 1280, "height": 720, "fps": 25.0, **ingest})  # fmt: skip
    ctx = ctx.for_stage("transcribe")
    T.transcribe(ctx)
    return read_artifact(ctx.w("words.json"), "words"), read_artifact(ctx.w("transcribe.json"), "transcribe")


def test_the_full_edit_takes_the_storyboards_transcript(take):
    ctx, asked, _ = take
    voice = _voice(6, 1)
    _record(ctx, a=voice)
    _look(ctx)
    words, record = _edit(ctx, voice)
    assert len(asked) == 1 and asked[0].all_threads
    assert [w["w"] for w in words] == SAID and record["from"] == "storyboard" and "heard_more" not in record
    assert not any(k.startswith("_") for w in words for k in w)


def test_only_the_same_sound_and_settings_are_reused(take):
    ctx, asked, _ = take
    _record(ctx, a=_voice(6, 1))
    _look(ctx)
    _, record = _edit(ctx, _voice(6, 2))  # another track or another microphone
    assert len(asked) == 2 and "from" not in record
    ctx.profile.values["transcribe.vocabulary"] = ["Rushes"]
    _, record = _edit(ctx, _voice(6, 1))
    assert len(asked) == 3 and "from" not in record


def test_what_the_edit_hears_in_addition_is_named(take, monkeypatch):
    ctx, _, said = take
    _record(ctx, a=_voice(6, 1))
    _look(ctx)
    ctx.profile.values["transcribe.vocabulary"] = ["Rushes"]
    said["words"] = [*SAID, "We", "uh,", "measured", "it."]
    notices = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, msg, **k: notices.append(msg))
    _, record = _edit(ctx, _voice(6, 1))
    assert [m["words"] for m in record["heard_more"]] == ["We measured it."]
    assert 'The edit heard words the storyboard does not have: "We measured it." at 0:04' in notices


def test_joined_clips_take_each_clips_transcript_at_its_place(take):
    ctx, asked, _ = take
    a, b = _voice(6, 1), _voice(6, 2)
    _record(ctx, a=a, b=b)
    _look(ctx)
    late = np.concatenate([a, np.zeros(800, "float32"), b])  # a joined file holds a little more than the clips
    clips = [{"file": "a.wav", "t0": 0.0, "t1": 6.0}, {"file": "b.wav", "t0": 6.0, "t1": 12.0}]
    words, record = _edit(ctx, late, clips=clips)
    assert len(asked) == 2 and record["from"] == "storyboard" and len(words) == 2 * len(SAID)
    assert words[len(SAID)]["t0"] == pytest.approx(6.55, abs=0.002)
    assert [w["i"] for w in words] == list(range(len(words)))


# ---------------------------------------------------------------------------------- the sound as the real ingest makes it
def _film(path, seconds, seed, layout="stereo", rate=48000, codec="aac", picture=0.0):
    """A recording with a picture (as long as its sound, or ``picture`` s), its channels unlike each other."""
    channels = {"mono": 1, "stereo": 2, "5.1": 6}[layout]
    common = _voice(seconds, seed)
    rows = [common + 0.3 * _voice(seconds, 1000 * seed + c) for c in range(channels)]
    sf.write(path.with_suffix(".tmp.wav"), np.stack(rows, 1)[: int(seconds * RATE)], RATE, subtype="FLOAT")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(path.with_suffix(".tmp.wav")), "-f", "lavfi", "-t", str(picture or seconds)]
        + ["-i", "color=c=gray:s=64x36:r=30000/1001", "-map", "1:v", "-map", "0:a", "-af", f"aformat=channel_layouts={layout}"]
        + ["-ar", str(rate), "-c:a", codec, "-c:v", "libx264", "-preset", "ultrafast", str(path)],
        check=True,
    )
    path.with_suffix(".tmp.wav").unlink()


def _look_and_edit(ctx, films):
    from rushes.stages.ingest import ingest

    for path in films:
        row = read.look_at_file(path, ctx.take, ctx.take / "_rushes" / "hashes.json", ctx.take / "_rushes" / read.LOOK_DIR)
        read.hear_words(row, ctx.for_stage("storyboard"), 1)
    ingest(ctx.for_stage("ingest"))
    T.transcribe(ctx.for_stage("transcribe"))
    return read_artifact(ctx.w("words.json"), "words"), read_artifact(ctx.w("transcribe.json"), "transcribe")


@pytest.mark.parametrize(
    ("layout", "rate"), [("mono", 48000), ("stereo", 48000), ("stereo", 44100), ("5.1", 48000), ("5.1", 44100), ("mono", 44100)]
)
def test_the_real_ingest_gives_a_sound_that_is_recognised(take, layout, rate):
    """Several channels come out of ingest 3 dB louder than a plain 16-bit mix: that is no other recording."""
    ctx, asked, _ = take
    _film(ctx.take / "a.mp4", 7, 1, layout, rate)
    words, record = _look_and_edit(ctx, [ctx.take / "a.mp4"])
    assert record.get("from") == "storyboard" and len(asked) == 1 and [w["w"] for w in words] == SAID
    (own,) = (ctx.take / "_rushes" / read.LOOK_DIR).glob("*/heard16.wav")
    ours, theirs = sf.read(own, dtype="int16")[0], sf.read(ctx.w("voice16.wav"), dtype="int16")[0]
    assert np.array_equal(ours, theirs)  # not only alike: the storyboard listens to what the edit listens to


def test_the_storyboard_listens_to_the_same_track_as_ingest(take):
    from tests.test_ingest_tracks import _dominant_hz, _multitrack

    ctx, asked, _ = take
    film = ctx.take / "talk.mkv"
    _multitrack(film, ["Desktop", "Mic", "Other"], [0, 440, 880], seconds=6)
    for setting, hz in (("auto", 440), ("Other", 880), (1, 440)):
        ctx.profile.values["ingest.audio_track"] = setting
        words, record = _look_and_edit(ctx, [film])
        assert record.get("from") == "storyboard" and [w["w"] for w in words] == SAID
        (play,) = (ctx.take / "_rushes" / read.LOOK_DIR).glob("*/voice24.wav")
        assert _dominant_hz(play) == pytest.approx(hz, abs=1)
    assert len(asked) == 2  # the last choice is the same microphone again


@pytest.mark.parametrize("titles", [["Other", "Mic"], ["Mic", "Other"]])
def test_an_approved_storyboard_keeps_its_microphone_when_another_style_listens(take, monkeypatch, titles):
    from rushes.contract import RushesError
    from rushes.profiles import load
    from rushes.stages import cut, ingest, retakes
    from rushes.storyboard import approve, propose, steer
    from tests.test_ingest_tracks import _dominant_hz, _multitrack
    from tests.test_live_plan import built

    ctx, _, said = take
    monkeypatch.setattr("rushes.stages.analyze._select_face", lambda ctx: (None, "not in this test"))
    _multitrack(ctx.take / "talk.mkv", titles, [440 if t == "Mic" else 880 for t in titles], seconds=6)
    ctx.profile.values["ingest.audio_track"] = "Mic"
    propose.Maker(ctx.take, ctx.profile, ctx.outdir, threads=1).make(model=False)
    approve.approve(ctx.take, ctx.outdir, ctx.profile.name)
    approved = approve.load(ctx.outdir)
    before = steer.view(ctx.take, ctx.outdir, ctx.profile)
    assert "bridge" in before["parts"][0]["text"]
    other = load("base", hardware="cpu")
    other.values["ingest.audio_track"] = "Other"
    said["words"] = ["tunnel" if w == "bridge" else w for w in SAID]
    propose.Maker(ctx.take, other, ctx.outdir.parent / other.name, threads=1).make(model=False)
    after = steer.view(ctx.take, ctx.outdir, ctx.profile)
    assert after["parts"] == before["parts"] and after["approval"]["state"] == "approved"
    assert approve.current(ctx.take, ctx.outdir, ctx.profile.name)[-1]["talk.mkv"][1]["w"] == "bridge"
    assert approve.load(ctx.outdir) == approved
    ingest.ingest(ctx.for_stage("ingest"))
    T.transcribe(ctx.for_stage("transcribe"))
    retakes.retakes(ctx.for_stage("retakes"))
    cut.cut(ctx.for_stage("cut"))
    look = ctx.take / "_rushes" / read.LOOK_DIR
    if titles[0] == "Other":
        next(look.glob("*/a1/voice24.wav")).unlink()
    sound = built(ctx)["sound"]
    assert sound["mix"] is None
    assert _dominant_hz(look / sound["voice"] / "voice24.wav") == pytest.approx(440, abs=1)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    del ing["audio_track"]
    write_artifact(ctx.w("ingest.json"), "ingest", ing)
    unsure = built(ctx)
    assert unsure["sound"]["voice"] is None and any("microphone" in s["say"] for s in unsure["stand_ins"])
    mic = next(look.glob(f"*/a{titles.index('Mic')}/words-*.json"))
    mic.unlink()
    with pytest.raises(RushesError, match="microphone"):
        steer.view(ctx.take, ctx.outdir, ctx.profile)


JOINS = {
    "one format": [(6.13, "stereo", 44100), (5.77, "stereo", 44100), (7.01, "stereo", 44100)],
    "48 kHz": [(6.13, "stereo", 48000), (5.77, "stereo", 48000)],
    "three formats": [(6.13, "stereo", 48000), (5.77, "mono", 44100), (5.31, "5.1", 48000), (5.5, "stereo", 44100)],
    "sound shorter than the picture": [(6.8, "stereo", 48000, 7.3), (6.5, "stereo", 48000, 7.8), (6.8, "stereo", 48000, 7.3)],
    "much shorter": [(6.0, "stereo", 44100, 9.0), (6.4, "stereo", 44100, 9.0), (6.2, "stereo", 44100, 9.0)],
    "shorter, of two formats": [(6.0, "stereo", 48000, 7.5), (6.4, "mono", 44100, 7.0), (6.2, "stereo", 48000, 7.0)],
    "many": [(5.0 + 0.137 * k, "stereo", 44100) for k in range(12)],
}


@pytest.mark.parametrize("name", JOINS)
def test_clips_joined_by_the_real_ingest_are_recognised(take, name):
    """The clips of a joined file start between two samples, and later and later: each is still found, and its words are
    where its sound is."""
    ctx, asked, _ = take
    ctx.profile.values["ingest.clips"] = "line*"
    films = [ctx.take / f"line{k + 1}.mp4" for k in range(len(JOINS[name]))]
    for k, (path, (seconds, layout, rate, *picture)) in enumerate(zip(films, JOINS[name])):
        _film(path, seconds, k + 1, layout, rate, picture=sum(picture))
    words, record = _look_and_edit(ctx, films)
    assert record.get("from") == "storyboard" and "listened_to" not in record and "heard_more" not in record
    assert len(asked) == len(films) and [w["w"] for w in words] == SAID * len(films)
    voice = sf.read(ctx.w("voice16.wav"), dtype="float32")[0]
    for k in range(len(films)):  # each clip's own sound at the time of its words
        at = words[k * len(SAID)]["t0"]
        own, _, _ = hearing._looked(ctx)[k]
        soft = lambda s: np.convolve(s, np.ones(16), "same")  # noqa: E731 - words are kept to a tenth of a millisecond
        x = sf.read(own / "heard16.wav", dtype="float32")[0][8000 : 8000 + 32000]
        y = voice[round(at * RATE) : round(at * RATE) + 32000]
        assert np.corrcoef(soft(x), soft(y))[0, 1] > 0.95


@pytest.mark.parametrize("level", [0.4, 0.9])
def test_a_sound_that_lies_between_two_samples_is_found_to_a_hundredth(tmp_path, level):
    x = _voice(8, 3)
    n = np.fft.rfftfreq(len(x) + 4000)
    for shift in (0.0, 0.5, 11.25, -7.37, 1600.4):
        spectrum = np.fft.rfft(np.concatenate([np.zeros(2000, "float32"), x, np.zeros(2000, "float32")]))
        moved = np.fft.irfft(spectrum * np.exp(-2j * np.pi * n * shift), len(x) + 4000)
        sf.write(tmp_path / "take.wav", level * moved, RATE)
        sf.write(tmp_path / "own.wav", 0.6 * x, RATE)
        got = hearing.shift_of(tmp_path / "take.wav", tmp_path / "own.wav", 2000 / RATE)
        assert got is not None
        assert got * RATE == pytest.approx(shift, abs=0.03)
    sf.write(tmp_path / "take.wav", np.concatenate([np.zeros(2000, "float32"), x + 0.2 * _voice(8, 4)[: len(x)]]), RATE)
    assert hearing.shift_of(tmp_path / "take.wav", tmp_path / "own.wav", 2000 / RATE) is None  # another microphone


def test_a_clip_that_is_not_found_is_never_cut_out_of_the_take(take):
    """Nothing says where the clips lie then: listening to one alone would cut into its neighbours."""
    ctx, asked, _ = take
    a, b, c = _voice(6, 1), _voice(6, 2), _voice(6, 3)
    clips = _clips(ctx, a, b, c)
    _look(ctx)
    asked.clear()
    _, record = _edit(ctx, np.concatenate([a, _voice(6, 9), c]), clips=clips)
    assert len(asked) == 1 and "from" not in record
    assert sf.info(ctx.w("voice16.wav")).duration == pytest.approx(18.0)


# ------------------------------------------------------------------------------------------ clips that are not like others
def _clips(ctx, *sounds):
    ends = np.cumsum([len(x) / RATE for x in sounds])
    names = "abcdef"
    _record(ctx, **dict(zip(names, sounds)))
    return [{"file": f"{n}.wav", "t0": float(e - len(x) / RATE), "t1": float(e)} for n, e, x in zip(names, ends, sounds)]


@pytest.mark.parametrize("silent", [False, True])
def test_a_clip_without_speech_never_blocks_the_others(take, monkeypatch, silent):
    ctx, asked, _ = take
    a, room, c = _voice(6, 1), np.zeros(5 * RATE) if silent else 0.02 * _voice(5, 2), _voice(6, 3)
    clips = _clips(ctx, a, room, c)
    quiet = lambda wav: [] if sf.info(wav).frames == 5 * RATE else [(0.5, 4.3)]  # noqa: E731
    monkeypatch.setattr("rushes.voice_activity.speech_spans", quiet)
    monkeypatch.setattr("rushes.transcript_fit.speech_spans", quiet)
    _look(ctx)
    words, record = _edit(ctx, np.concatenate([a, room, c]), clips=clips)
    assert len(asked) == (2 if silent else 3) and record["from"] == "storyboard" and "listened_to" not in record
    assert len(words) == 2 * len(SAID) and words[len(SAID)]["t0"] == pytest.approx(11.5, abs=0.001)


def test_only_the_clip_without_a_transcript_is_listened_to(take):
    """The storyboard has no transcript for one clip: the edit listens to that clip alone, and says what it heard."""
    ctx, asked, said = take
    a, b, c = _voice(6, 1), _voice(5, 2), _voice(6, 3)
    clips = _clips(ctx, a, b, c)
    _look(ctx, missing="b.wav")
    said |= {"speech": [(0.4, 1.6)], "voice": [(0.4, 1.6)], "words": ["Do", "not", "press", "that."]}
    words, record = _edit(ctx, np.concatenate([a, b, c]), clips=clips)
    assert len(asked) == 3 and record["listened_to"] == ["b.wav"]
    assert [w["w"] for w in words] == [*SAID, "Do", "not", "press", "that.", *SAID]
    assert words[len(SAID)]["t0"] == pytest.approx(6.5, abs=0.001)
    assert [m["words"] for m in record["heard_more"]] == ["Do not press that."]


def test_a_storyboard_that_heard_nothing_is_told_what_the_edit_heard(take):
    ctx, _, said = take
    _record(ctx, a=_voice(6, 1))
    said |= {"voice": [], "speech": [], "words": []}
    _look(ctx)
    said |= {"voice": [(0.4, 1.6)], "speech": [(0.4, 1.6)], "words": ["Do", "not", "press", "that."]}
    assert hearing.shown(ctx) is None  # no ingest yet: nothing says which recordings the take is made of
    words, record = _edit(ctx, _voice(6, 1))
    assert hearing.shown(ctx) == [] and len(words) == 4
    assert [m["words"] for m in record["heard_more"]] == ["Do not press that."]


def test_no_words_without_a_voice_in_the_edit_either(take):
    """A recogniser makes words up over an engine; with a voice elsewhere in the take they must not get in."""
    ctx, _, said = take
    said |= {"voice": [(2.05, 5.6)], "speech": [(1.7, 4.3)]}  # the first three words lie where nobody speaks
    _record(ctx, a=_voice(6, 1))
    alone, record = _edit(ctx, _voice(6, 1))
    assert "from" not in record and [w["w"] for w in alone] == SAID[4:]
    _look(ctx)
    both, record = _edit(ctx, _voice(6, 1))
    assert record["from"] == "storyboard" and [w["w"] for w in both] == SAID[4:]
    said |= {"voice": [], "speech": []}
    notices = []
    ctx.events.notice = lambda kind, msg, **k: notices.append(msg)
    words, record = _edit(ctx, _voice(6, 9))
    assert words == [] and " ".join(w["w"] for w in record["no_voice"]) == " ".join(SAID)
    assert notices[0].startswith('Left out because nobody was heard speaking there: "The bridge was') and "at 0:00" in notices[0]
    assert "Nobody was heard speaking" in notices[1]


def test_what_was_left_out_is_told_from_the_storyboards_transcript_too(take):
    ctx, _, said = take
    said |= {"voice": [(2.05, 5.6)], "speech": [(1.7, 4.3)]}
    _record(ctx, a=_voice(6, 1))
    _look(ctx)
    _, record = _edit(ctx, _voice(6, 1))
    assert record["from"] == "storyboard" and [w["w"] for w in record["no_voice"]] == SAID[:4]


def test_a_take_the_storyboard_heard_nobody_in_is_listened_to(take):
    """Somebody sings, and the voice detector does not know it: the edit listens as it does without a storyboard."""
    ctx, asked, said = take
    said |= {"voice": []}
    _record(ctx, a=_voice(6, 1))
    _look(ctx)
    assert asked
    asked.clear()
    _, record = _edit(ctx, _voice(6, 1))
    assert asked and "from" not in record and record["no_voice"]


def test_a_last_word_never_runs_into_the_next_clip():
    word = {"w": "end", "t0": 5.5, "t1": 6.4}
    doc = {"words": [word], "heard": HEARD}
    assert hearing._placed(doc, 10.0, 16.1)["words"] == [{"w": "end", "t0": 15.5, "t1": 16.1}]
    assert hearing._placed(doc, 10.0, None)["words"][0]["t1"] == 16.4


def test_the_aligners_letters_of_a_part_are_those_of_its_place(tmp_path, monkeypatch):
    monkeypatch.setattr(align, "onnx_emitter", lambda model, **k: lambda x: np.arange(len(x) // align.HOP)[:, None])
    monkeypatch.setattr("rushes.models.model_path", lambda name: tmp_path / name)
    sf.write(tmp_path / "a.wav", np.zeros(RATE * 4, "float32"), RATE)
    with T._Letters(tmp_path / "a.wav") as letters:
        assert letters.part(0, np.zeros(RATE * 4))[:, 0].tolist() == list(range(200))
        assert letters.part(100 * align.HOP, np.zeros(RATE))[:, 0].tolist() == list(range(100, 150))


def test_a_word_the_recogniser_repeats_in_no_time_is_not_heard_twice():
    row = [("and", 1.0, 1.2), ("The,", 1.3, 1.4), ("the,", 1.4, 1.5), ("the,", 1.5, 1.5), ("the.", 1.5, 1.5), ("end", 1.5, 1.5)]
    words = [{"w": w, "t0": a, "t1": b} for w, a, b in row]
    assert [w["w"] for w in T._in_time(words[:-1], 2.0)] == ["and", "The,", "the,"]
    late = [{"w": w, "t0": 2.1, "t1": 2.2} for w in ("a", "little")]
    once = [{"w": w, "t0": 1.9, "t1": 1.9} for w in ("um", "like", "a")]
    two = [{"w": w, "t0": 1.7, "t1": 1.7} for w in ("we", "do")]
    assert T._in_time([*two, *once, *late], 2.0) == [*two, *once]


def test_distinct_words_at_one_instant_are_kept_and_named(take, monkeypatch):
    ctx, _, said = take
    said["speech"] = [(2.4, 2.8)]
    words = [{"w": w, "t0": 2.6, "t1": 2.6} for w in ("it", "did", "did", "hold.")]
    monkeypatch.setattr(T, "faster_whisper", lambda *a, **kw: words)
    notices = []
    monkeypatch.setattr(ctx.events, "notice", lambda kind, msg, **kw: notices.append(msg))
    got, _ = _edit(ctx, _voice(6, 1))
    assert [w["w"] for w in got] == ["it", "did", "hold."]
    assert any("it did hold." in m and "2.60" in m for m in notices)
    assert any("Left out" in m and "'did' at 2.60s" in m for m in notices)


WORD = {"w": "a", "t0": 0.1, "t1": 0.2}
HEARD = {"gaps": [], "record": {}, "ran": {}}
WHOLE = {"words": [WORD], "timing": "asr", "heard": HEARD}
DAMAGED = {
    "empty": "",
    "cut off": json.dumps(WHOLE)[:60],
    "a list": [],
    "null": None,
    "no words": {**WHOLE, "words": None},
    "words a number": {**WHOLE, "words": 3},
    "a word a text": {**WHOLE, "words": ["a"]},
    "a word without times": {**WHOLE, "words": [{"w": "a"}]},
    "a time a text": {**WHOLE, "words": [{**WORD, "t1": "0.2"}]},
    "a time not a number": {**WHOLE, "words": [{**WORD, "t1": float("nan")}]},
    "backwards": {**WHOLE, "words": [{**WORD, "t1": 0.0}]},
    "no timing": {**WHOLE, "timing": None},
    "heard empty": {**WHOLE, "heard": {}},
    "heard nothing": {**WHOLE, "heard": None},
    "a gap without speech": {**WHOLE, "heard": {**HEARD, "gaps": [{"t0": 1, "t1": 2}]}},
    "a gap with no number": {**WHOLE, "heard": {**HEARD, "gaps": [{"t0": 1, "t1": 2, "speech_s": None}]}},
    "a bad stretch": {**WHOLE, "unclear": [[1]]},
    "not text": b"\xff\xfe\x00words",
}


def test_a_whole_kept_file_is_read(tmp_path):
    (tmp_path / "words-a.json").write_text(json.dumps(WHOLE))
    assert hearing.transcript(tmp_path / "words-a.json") == WHOLE == hearing.newest(tmp_path)


@pytest.mark.parametrize("how", [*DAMAGED, "the sound", "the sound cut off"])
def test_a_damaged_kept_file_is_heard_again(take, how):
    from rushes.serve.storyboard import Boards

    ctx, asked, _ = take
    voice = _voice(6, 1)
    _record(ctx, a=voice)
    _look(ctx)
    (doc,) = (ctx.take / "_rushes" / read.LOOK_DIR).glob("*/words-*.json")
    if how == "the sound":
        (doc.parent / "heard16.wav").write_bytes(b"RIFF nothing")
    elif how == "the sound cut off":
        (doc.parent / "heard16.wav").write_bytes((doc.parent / "heard16.wav").read_bytes()[:60000])
    else:
        bad = DAMAGED[how]
        doc.write_bytes(bad if isinstance(bad, bytes) else (bad if isinstance(bad, str) else json.dumps(bad)).encode())
        assert Boards.words(ctx.take, {"a.wav": {"key": doc.parent.name}}) == {"a.wav": []}
    words, record = _edit(ctx, voice)
    assert len(asked) == 2 and "from" not in record and [w["w"] for w in words] == SAID
    if how in DAMAGED:
        _look(ctx)  # and the storyboard hears it again
        assert len(asked) == 3 and hearing.transcript(doc) is not None


# ------------------------------------------------------------------------------------------- the storyboard after the edit
def _approve(ctx, by):
    from rushes.storyboard import pins

    write_artifact(pins.run_folder(ctx) / pins.FILE, "storyboard_approved", {
        "at": "2026-01-01T00:00:00Z", "by": by, "profile": "t", "proposal": "x", "title": "", "music": None, "spelling": [],
        "chapters": [], "heard": {}, "unsupported": [], "without_words": {"a.wav": [[4.0, 9.0]]},
        "parts": [{"id": "b1", "n": 1, "title": "", "file": "a.wav", "t0": 0.5, "t1": 2.0, "trims": [], "rank": 0.0, "again": False,
                   "seen": {"kind": "speaker"}, "cards": [], "camera": None, "next": "cut", "join": "cut", "text": "", "words": [],
                   "seconds": 1.5, "rev": "r", "approved": {"at": "2026-01-01T00:00:00Z", "by": by}}],
    })  # fmt: skip


def _key(ctx):
    return T._key_values(ctx.for_stage("transcribe"), {})


def test_an_approved_storyboard_made_after_the_edit_makes_it_take_its_words(take):
    ctx, asked, said = take
    voice = _voice(6, 1)
    _record(ctx, a=voice)
    said["words"] = [*SAID[:-1], "that?"]  # on another device, or in one piece with other clips
    _, record = _edit(ctx, voice)
    first = _key(ctx)
    said["words"] = SAID
    _look(ctx)
    assert _key(ctx) == first  # a storyboard nobody approved changes no finished edit
    _approve(ctx, "profile")
    assert _key(ctx) == first
    _approve(ctx, "person")
    asks = _key(ctx)
    assert asks != first
    words, record = _edit(ctx, voice)
    assert record["from"] == "storyboard" and [w["w"] for w in words] == SAID and len(asked) == 2
    assert _key(ctx) == asks  # and then it stands


def test_an_approved_storyboard_with_the_same_words_changes_nothing(take):
    ctx, _, _ = take
    voice = _voice(6, 1)
    _record(ctx, a=voice)
    _edit(ctx, voice)
    first = _key(ctx)
    _look(ctx)
    _approve(ctx, "person")
    assert _key(ctx) == first


def test_a_clip_without_a_transcript_is_no_reason_to_make_the_edit_again(take):
    ctx, _, _ = take
    a, b = _voice(6, 1), _voice(5, 2)
    clips = _clips(ctx, a, b)
    _look(ctx, missing="b.wav")
    _, record = _edit(ctx, np.concatenate([a, b]), clips=clips)
    first = _key(ctx)
    assert record["listened_to"] == ["b.wav"]
    _approve(ctx, "person")
    assert _key(ctx) == first


def test_a_clip_without_a_sound_track_is_not_listened_to(take):
    ctx, asked, _ = take
    a, c = _voice(6, 1), _voice(6, 3)
    clips = _clips(ctx, a, 0 * _voice(5, 2), c)
    _look(ctx)
    own = hearing.folder(ctx.take / "b.wav", ctx.take, ctx.take / "_rushes" / "hashes.json")
    (own / "file.json").write_text(json.dumps({"kind": "video", "sound": False}))
    for p in own.glob("w*"):
        p.unlink()
    (own / "heard16.wav").unlink()
    asked.clear()
    words, record = _edit(ctx, np.concatenate([a, np.zeros(5 * RATE, "float32"), c]), clips=clips)
    assert not asked and "listened_to" not in record and len(words) == 2 * len(SAID)


def test_an_older_or_damaged_record_never_stops_the_key(take):
    ctx, _, _ = take
    voice = _voice(6, 1)
    _record(ctx, a=voice)
    _edit(ctx, voice)
    path = ctx.w("transcribe.json")
    whole = json.loads(path.read_text())
    path.write_text(json.dumps({k: v for k, v in whole.items() if k != "said"}))  # made before it was kept
    first = _key(ctx)
    _look(ctx)
    _approve(ctx, "person")
    assert _key(ctx) == first
    for bad in ("", "[]", "{}", json.dumps(whole)[:200], "null"):
        path.write_text(bad)
        _key(ctx)
    assert _edit(ctx, voice)[1]["from"] == "storyboard"


def test_a_transcript_from_the_storyboard_keeps_its_key_when_the_light_read_goes(take):
    import shutil

    ctx, _, _ = take
    voice = _voice(6, 1)
    _record(ctx, a=voice)
    _look(ctx)
    _edit(ctx, voice)
    first = _key(ctx)
    _approve(ctx, "person")
    assert _key(ctx) == first
    shutil.rmtree(ctx.take / "_rushes" / read.LOOK_DIR)
    assert _key(ctx) == first


def test_only_what_the_approved_storyboard_showed_was_left_out_knowingly(take):
    from rushes.pipeline import StageFailed
    from rushes.stages import cut
    from rushes.storyboard import pins

    ctx, _, _ = take
    words = [{"w": "a", "t0": 0.0, "t1": 3.5}, {"w": "b", "t0": 9.5, "t1": 12.0}]
    pieces = [{"src0": 0.0, "src1": 3.6, "out0": 0.0, "out1": 3.6}, {"src0": 9.4, "src1": 12.0, "out0": 3.6, "out1": 6.2}]
    gap = {"t0": 4.0, "t1": 9.0, "speech_s": 5.0}
    for by, places in (
        ("profile", {"a.wav": 0.0}),
        ("person", {"b.wav": 0.0}),
        ("person", {"a.wav": 20.0}),
        (None, {"a.wav": 0.0}),
    ):
        if by:
            _approve(ctx, by)
        seen = pins.shown_without_words(ctx, places) if by else []
        with pytest.raises(StageFailed, match="speech missing"):
            cut.check_missing_speech([gap], pieces, words, seen)
    cut.check_missing_speech([gap], pieces, words, pins.shown_without_words(ctx, {"a.wav": 0.2}))


@pytest.mark.parametrize("change", ["engine", "amode", "model", "language", "batched", "vocabulary", "fillers"])
def test_everything_that_decides_the_words_is_in_the_key(tmp_path, monkeypatch, change):
    ctx = _ctx(tmp_path)
    model, engine, amode = "small", "faster-whisper", "none"
    monkeypatch.setattr(T, "faster_whisper_model", lambda ctx: model)
    before = T.hear_key(ctx, engine, amode)
    assert T.hear_key(ctx, engine, amode) == before
    if change == "model":
        model = "large-v3"
    engine = "whisper.cpp" if change == "engine" else engine
    amode = "ctc" if change == "amode" else amode
    ctx.profile.values |= {"language": {"transcribe.language": "de"}, "batched": {"transcribe.batched": "on"},
                           "vocabulary": {"transcribe.vocabulary": ["Rushes"]}, "fillers": {"transcribe.verbatim": "on"}}.get(change, {})  # fmt: skip
    if change == "amode":  # also with the same prompt
        ctx.profile.values["transcribe.verbatim"] = "off"
        before = T.hear_key(ctx, engine, "none")
    assert T.hear_key(ctx, engine, amode) != before


def test_a_word_heard_as_another_is_no_addition():
    row = lambda text: [{"w": w, "t0": k, "t1": k + 0.5} for k, w in enumerate(text.split())]  # noqa: E731
    assert hearing.added(row("the red boats"), row("the uh read boats")) == []
    assert hearing.added([], []) == []
    assert hearing.added(row("the last 2,000 years"), row("the last two thousand years")) == []
    assert [m["words"] for m in hearing.added(row("years ago"), row("years 100,000 ago"))] == ["100,000"]
    assert hearing.added(row("the boats"), row("the red boats")) == [{"t0": 1, "t1": 1.5, "words": "red"}]


# ------------------------------------------------------------------------------- the real recogniser on known speech
def _script():
    text = Path("scripts/make_sample_take.py").read_text(encoding="utf-8")
    lines = re.findall(r'^    \("(.*?)", [\d.]+\),$', text, re.M)
    return [t for t in (re.sub(r"[^a-z]", "", w) for w in " ".join(lines).lower().replace("levelled", "leveled").split()) if t]


@pytest.mark.slow
@pytest.mark.skipif(not os.environ.get("RUSHES_REAL_ASR"), reason="set RUSHES_REAL_ASR=1: needs the speech models")
def test_the_sample_take_is_heard_whole_and_the_same_every_time(tmp_path):
    """Three storyboards of the bundled take and its full transcript: the same words, and every word of its script."""
    pytest.importorskip("faster_whisper")
    if align.readiness() is not None:
        pytest.skip("needs the word aligner")
    heard = []
    for k in range(3):
        ctx = _ctx(tmp_path, f"take{k}")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", "examples/sample-take/take.mp4", "-ac", "1", str(ctx.take / "a.wav")],
                       check=True)  # fmt: skip
        row = read.look_at_file(ctx.take / "a.wav", ctx.take, tmp_path / f"m{k}.json", tmp_path / f"look{k}")
        got = read.hear_words(row, ctx.for_stage("storyboard"), 1 + k)
        assert got["unclear"] == []
        heard.append(json.dumps(got["words"]))
    assert heard[0] == heard[1] == heard[2]
    words = [re.sub(r"[^a-z]", "", w["w"].lower()) for w in json.loads(heard[0])]
    same = SequenceMatcher(None, _script(), words, autojunk=False).get_matching_blocks()
    assert sum(b.size for b in same) == len(_script())
